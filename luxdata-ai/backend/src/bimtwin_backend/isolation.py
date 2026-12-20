"""S3 — isolation planning: the minimum cut, the order, and whether it is allowed.

The viewer already had a *boundary walk*: step outward from the target and stop
at the first isolation device on each path. On a radial network those devices
are the minimum cut, and the measured pump case returned exactly its suction and
discharge valves. On a trunk it over-reports - one riser valve yielded eleven -
because walking outward cannot tell a device that actually separates the target
from one that merely sits nearby.

This computes the real thing: the **smallest set of isolation devices that
separates the target from its supply sources**. That framing is what makes it
well-posed. "Isolate X" on its own has no answer - cutting X off from nothing in
particular is satisfied by closing nothing at all. Isolation means severing X
from where the energy comes from, and the sources are now designated
(`[[source]]` in the mapping), so the question has a definition.

Where no source is designated - fire protection and electrical on this model -
there is nothing to separate X *from*, and the planner falls back to the
boundary walk and says so rather than returning a confident empty answer.

Standard library only.
"""

from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Any, Literal

Method = Literal["min_cut", "boundary_walk", "none"]

#: Why the device list came out the way it did. An empty list is not one
#: answer - see `_situation_check`.
Situation = Literal[
    "cut",                   # a real minimum cut was found
    "boundary",              # the system designates no source; nearest devices
    "no_source_on_circuit",  # sources exist, none upstream of this target
    "no_device",             # a source is reachable and nothing can cut it off
    "no_boundary",           # no source to cut from and no device either
    "disconnected",          # the target has no connections in the model
]

#: Order the steps are executed in. Energy first, then fluid, then whatever is
#: still stored in the line - that sequence is what stops somebody opening a
#: pipe that a running machine is still pushing into.
STAGE_ORDER = ["electrical", "fluid", "residual"]

STAGE_LABEL = {
    "electrical": "전기 차단",
    "fluid": "유체 차단",
    "residual": "잔압·잔류 에너지 해소",
}

#: Roles whose devices cut electrical supply rather than flow.
ELECTRICAL_ROLES = {"distribution_panel", "breaker", "switchgear"}


@dataclass
class _Flow:
    """Residual network for the max-flow, keyed by split node names."""

    capacity: dict[tuple[str, str], float] = field(default_factory=dict)
    adjacency: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))

    def add(self, u: str, v: str, cap: float) -> None:
        self.capacity[(u, v)] = self.capacity.get((u, v), 0.0) + cap
        self.capacity.setdefault((v, u), 0.0)
        self.adjacency[u].add(v)
        self.adjacency[v].add(u)


INF = float("inf")


def minimum_device_cut(
    target: str,
    sources: set[str],
    adjacency: dict[str, set[str]],
    devices: set[str],
) -> tuple[set[str], bool]:
    """Smallest set of `devices` separating `target` from `sources`.

    Vertex capacities via node splitting: every node becomes `in -> out`, with
    capacity 1 on a device and infinite on anything else, so a minimum cut can
    only ever consist of devices. Max-flow then equals the number of devices
    that must close, and the cut itself is read off the residual graph.

    Returns `(cut, feasible)`. Infeasible means no set of devices can separate
    them - the target is wired to a source with no valve in between - which is a
    real answer and a very different one from "close nothing".
    """
    if target in sources:
        return set(), False

    flow = _Flow()
    for node, neighbours in adjacency.items():
        flow.add(f"{node}>in", f"{node}>out", 1.0 if node in devices else INF)
        for other in neighbours:
            flow.add(f"{node}>out", f"{other}>in", INF)

    super_source = "S*"
    for source in sources:
        if source in adjacency:
            flow.add(super_source, f"{source}>in", INF)
    sink = f"{target}>in"

    # Edmonds-Karp. Capacities are 1 or infinite and the cut is a handful of
    # valves, so the augmenting-path count is tiny.
    while True:
        parent: dict[str, str] = {super_source: super_source}
        queue = deque([super_source])
        while queue and sink not in parent:
            node = queue.popleft()
            for other in flow.adjacency[node]:
                if other in parent or flow.capacity.get((node, other), 0.0) <= 1e-9:
                    continue
                parent[other] = node
                queue.append(other)
        if sink not in parent:
            break

        # Push the bottleneck along the path.
        bottleneck = INF
        node = sink
        while node != super_source:
            bottleneck = min(bottleneck, flow.capacity[(parent[node], node)])
            node = parent[node]
        if bottleneck == INF:
            # An infinite-capacity path from a source to the target: no set of
            # devices can separate them.
            return set(), False
        node = sink
        while node != super_source:
            flow.capacity[(parent[node], node)] -= bottleneck
            flow.capacity[(node, parent[node])] += bottleneck
            node = parent[node]

    # Everything still reachable in the residual graph is on the source side.
    reachable: set[str] = set()
    queue = deque([super_source])
    reachable.add(super_source)
    while queue:
        node = queue.popleft()
        for other in flow.adjacency[node]:
            if other in reachable or flow.capacity.get((node, other), 0.0) <= 1e-9:
                continue
            reachable.add(other)
            queue.append(other)

    cut = {
        device
        for device in devices
        if f"{device}>in" in reachable and f"{device}>out" not in reachable
    }
    return cut, True


def boundary_devices(
    target: str, adjacency: dict[str, set[str]], devices: set[str]
) -> set[str]:
    """The nearest enclosing devices. Used when there is no source to cut from."""
    boundary: set[str] = set()
    seen = {target}
    queue = deque([target])
    while queue:
        node = queue.popleft()
        for other in adjacency.get(node, set()):
            if other in seen:
                continue
            seen.add(other)
            if other in devices:
                boundary.add(other)
                continue
            queue.append(other)
    return boundary


def reachable_without(
    target: str, adjacency: dict[str, set[str]], blocked: set[str]
) -> set[str]:
    """What is still connected to `target` once `blocked` has closed."""
    seen = {target}
    queue = deque([target])
    while queue:
        node = queue.popleft()
        if node in blocked and node != target:
            continue
        for other in adjacency.get(node, set()):
            if other in seen:
                continue
            seen.add(other)
            queue.append(other)
    return seen


def sequence(devices: list[dict]) -> list[dict[str, Any]]:
    """Group the cut into execution stages, with recovery in reverse.

    PRD S3: energy isolation, then fluid isolation, then relieving what is still
    stored in the line. The ordering is the safety content of the procedure -
    pulling a valve before the pump feeding it is stopped is how somebody gets
    hurt - so it is explicit rather than left to the order the graph happened to
    produce.

    A stage with no devices is omitted rather than shown empty: this model has
    no drain or vent valves, and printing "잔압 해소 (0건)" would read as a step
    that was checked and found unnecessary.
    """
    stages: list[dict[str, Any]] = []
    step = 1
    for stage in STAGE_ORDER:
        members = [d for d in devices if d["stage"] == stage]
        if not members:
            continue
        numbered = []
        for device in members:
            numbered.append({**device, "step": step})
            step += 1
        stages.append(
            {"stage": stage, "label": STAGE_LABEL[stage], "devices": numbered}
        )
    return stages


def stage_for(role: str | None, system: str | None) -> str:
    if role in ELECTRICAL_ROLES or system == "POWER":
        return "electrical"
    return "fluid"


# --------------------------------------------------------------------------- #
# The graph the planner runs on
# --------------------------------------------------------------------------- #


@dataclass
class IsolationGraph:
    """Adjacency over asset uids, plus the two node sets the planner needs.

    Built once per loaded model and cached on it. Confinement matches the
    importer and the viewer: a walk stays inside one system, and an asset
    with no system is transparent because a bare pipe carries whatever it is
    attached to.
    """

    adjacency: dict[str, set[str]]
    devices: set[str]
    sources: set[str]
    system_of: dict[str, str | None]

    def confined(self, origin: str | None) -> dict[str, set[str]]:
        """The sub-graph reachable without leaving `origin`'s system.

        Cooling water and sanitary drainage are physically joined on this model
        through the VRF condensate, so an unconfined cut would be allowed to run
        through the building's drains to reach a chiller.
        """
        if origin is None:
            return self.adjacency
        keep = {
            node
            for node, system in self.system_of.items()
            if system is None or system == origin
        }
        return {
            node: {other for other in neighbours if other in keep}
            for node, neighbours in self.adjacency.items()
            if node in keep
        }


def graph_for(twin) -> IsolationGraph:
    cached = getattr(twin, "_isolation_graph", None)
    if cached is not None:
        return cached

    adjacency: dict[str, set[str]] = defaultdict(set)
    for edge in twin.raw.get("edges") or []:
        a, b = edge.get("from"), edge.get("to")
        if not a or not b or a == b:
            continue
        adjacency[a].add(b)
        adjacency[b].add(a)

    devices: set[str] = set()
    sources: set[str] = set()
    system_of: dict[str, str | None] = {}
    for uid, asset in twin.assets_by_uid.items():
        system_of[uid] = asset.get("system")
        if asset.get("isolation"):
            devices.add(uid)
        if asset.get("isSource"):
            sources.add(uid)

    built = IsolationGraph(
        adjacency=dict(adjacency),
        devices=devices,
        sources=sources,
        system_of=system_of,
    )
    try:
        twin._isolation_graph = built
    except AttributeError:  # pragma: no cover - frozen model
        pass
    return built


# --------------------------------------------------------------------------- #
# Permissibility (FR-9.9)
# --------------------------------------------------------------------------- #

Severity = Literal["blocked", "caution", "clear"]

#: Order checks are reported in: the ones that stop the job first.
_SEVERITY_RANK = {"blocked": 0, "caution": 1, "clear": 2}


@dataclass
class Check:
    id: str
    severity: Severity
    title: str
    detail: str
    #: Assets the operator should look at for this check, as element ids.
    element_ids: list[int] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "severity": self.severity,
            "title": self.title,
            "detail": self.detail,
            "elementIds": self.element_ids,
        }


def _element_ids(twin, uids) -> list[int]:
    out = []
    for uid in uids:
        element = (twin.assets_by_uid.get(uid) or {}).get("elementId")
        if isinstance(element, int):
            out.append(element)
    return sorted(set(out))


def _running_state(twin, latest: dict, uid: str) -> tuple[str, str | None] | None:
    """`(state, tag_id)` from the asset's status point, or None if uninstrumented."""
    for tag_id in twin.tags_by_asset.get(uid, []):
        tag = twin.tags[tag_id]
        if tag.spec.kind != "status":
            continue
        reading = latest.get(tag_id)
        if reading is None:
            return "unknown", tag_id
        if reading.quality == "bad":
            return "unknown", tag_id
        if reading.value >= 2.0:
            return "tripped", tag_id
        return ("running" if reading.value >= 1.0 else "stopped"), tag_id
    return None


def permissibility(
    twin,
    target: str,
    cut: set[str],
    affected: set[str],
    latest: dict,
    open_work_orders: list,
    situation: Situation,
) -> list[Check]:
    """Whether this isolation may be executed now, and what it costs if it is.

    Four questions, in the order they can stop the job:

      1. Is there a cut at all? An infeasible plan is not a plan.
      2. Does it drop a redundancy group below its required count? That is the
         one failure mode where a correct-looking isolation takes the plant out.
      3. Is anything in the affected region still running? A valve closed on a
         running pump is dead-heading it.
      4. Does it collide with work somebody has already raised? Two crews on one
         circuit is how a lock-out gets removed from under somebody.

    Every check is reported, including the ones that pass, because "we looked at
    redundancy and it is fine" and "we never looked at redundancy" have to be
    distinguishable on the screen.
    """
    checks: list[Check] = [_situation_check(twin, cut, situation)]

    # 2. redundancy
    checks.append(_redundancy_check(twin, target, affected, latest))

    # 3. running equipment inside the region
    checks.append(_running_check(twin, target, affected, latest))

    # 4. open work orders on anything this touches
    checks.append(_work_order_check(twin, target, cut, affected, open_work_orders))

    checks.sort(key=lambda c: _SEVERITY_RANK[c.severity])
    return checks


def _situation_check(twin, cut: set[str], situation: Situation) -> Check:
    """Why the device list looks the way it does.

    The empty list is the one that has to be split out. It arises three ways,
    and they are not the same answer at all: nothing is connected, nothing
    upstream exists, or nothing installed can separate them. Reporting all three
    as "0 devices to close" would read as "ready to work" on a target that is
    still hard-piped to a running chiller.
    """
    if situation == "disconnected":
        return Check(
            id="feasible",
            severity="blocked",
            title="연결 정보 없음",
            detail=(
                "이 요소는 모델 안에서 어떤 것과도 결선되어 있지 않습니다. "
                "격리 범위를 계산할 근거가 없으므로 계획을 세울 수 없습니다 — "
                "'닫을 것이 없다'가 아니라 '알 수 없다'입니다."
            ),
        )
    if situation == "no_source_on_circuit":
        return Check(
            id="feasible",
            severity="caution",
            title="회로 상류에 공급원 없음 — 경계 탐색 결과",
            detail=(
                "이 설비가 속한 회로에는 지정된 공급원이 없습니다 — 이 설비 자체가 "
                "공급원이거나, 회로가 모든 공급원과 끊어져 있습니다. 분리할 대상이 "
                "없으므로 최소 차단 집합은 계산되지 않았고, 아래 목록은 작업 범위를 "
                f"둘러싸는 가장 가까운 차단 기기 {len(cut)}개입니다. 이 설비가 공급원인 "
                "경우 상류 측 에너지(전원 등)는 여기에 포함되지 않습니다."
            ),
            element_ids=_element_ids(twin, cut),
        )
    if situation == "no_device":
        return Check(
            id="feasible",
            severity="blocked",
            title="격리 불가",
            detail=(
                "이 자산과 지정 공급원 사이에 차단 가능한 기기가 없습니다. 설치된 "
                "밸브·차단기로는 분리할 수 없으므로, 계통 정지 없이는 작업할 수 없습니다."
            ),
        )
    if situation == "no_boundary":
        return Check(
            id="feasible",
            severity="blocked",
            title="차단 기기 없음",
            detail=(
                "이 설비가 속한 회로에 설치된 차단 기기가 하나도 없습니다. 작업 범위의 "
                "경계를 모델로는 정의할 수 없으므로 격리 계획을 도면에서 세워야 합니다. "
                "(이 회로 상류에 지정 공급원도 없으므로 최소 차단 집합 역시 "
                "계산되지 않았습니다.)"
            ),
        )
    if situation == "boundary":
        return Check(
            id="feasible",
            severity="caution",
            title="공급원 미지정 — 경계 탐색 결과",
            detail=(
                "이 계통에는 지정된 공급원이 없어 '무엇으로부터' 분리할지가 정의되지 "
                "않습니다. 가장 가까운 차단 기기를 모두 나열한 것이며, 최소 집합이라는 "
                "보장은 없습니다 — 필요 이상으로 닫을 수 있습니다."
            ),
            element_ids=_element_ids(twin, cut),
        )
    return Check(
        id="feasible",
        severity="clear",
        title="격리 가능",
        detail=f"차단 기기 {len(cut)}개로 지정 공급원과 분리됩니다.",
        element_ids=_element_ids(twin, cut),
    )


def _redundancy_check(twin, target: str, affected: set[str], latest: dict) -> Check:
    """Does taking this region out drop a duty pool below its required count?"""
    region = affected | {target}
    touched: list[tuple[Any, list[str]]] = []
    for group in twin.groups.values():
        members = [uid for uid in group.members if uid in region]
        if members:
            touched.append((group, members))

    if not twin.groups:
        # No declared duty pools anywhere in the model. That is not the same as
        # "this isolation costs no redundancy" - it means the question cannot be
        # answered, and saying `clear` here would read as reassurance.
        return Check(
            id="redundancy",
            severity="caution",
            title="이중화 판단 불가 — 선언된 예비 그룹 없음",
            detail=(
                "이 건물에는 설계상 예비기가 선언돼 있지 않습니다. VRF 실외기는 "
                "각자 담당 구역을 가지며 회로가 분리돼 있어 서로를 대신할 수 "
                "없습니다. 따라서 이 격리가 예비 여유를 깎는지 판단할 근거가 "
                "없습니다 — 영향이 없다는 뜻이 아닙니다."
            ),
        )

    if not touched:
        return Check(
            id="redundancy",
            severity="clear",
            title="예비 여유 영향 없음",
            detail="이 격리 범위에 이중화 그룹 구성원이 포함되지 않습니다.",
        )

    worst: Severity = "clear"
    lines: list[str] = []
    flagged: list[str] = []
    unproven = 0
    for group, members in touched:
        # Already down for another reason - tripped or stopped - plus what this
        # isolation would take. Counting them separately would double-count a
        # member that is both.
        unavailable = set(members)
        for uid in group.members:
            state = _running_state(twin, latest, uid)
            if state and state[0] in ("stopped", "tripped"):
                unavailable.add(uid)
            elif state and state[0] == "unknown":
                unproven += 1
        available = len(group.members) - len(unavailable)
        if available < group.required:
            worst = "blocked"
            flagged.extend(members)
            lines.append(
                f"{group.label}: 격리 후 가용 {available}대 / 필요 {group.required}대 "
                f"— 필요 대수 미달"
            )
        elif available == group.required:
            if worst != "blocked":
                worst = "caution"
            flagged.extend(members)
            lines.append(
                f"{group.label}: 격리 후 가용 {available}대 / 필요 {group.required}대 "
                f"— 예비 0대, 추가 고장을 감당할 수 없음"
            )
        else:
            lines.append(
                f"{group.label}: 격리 후 가용 {available}대 / 필요 {group.required}대 "
                f"(예비 {available - group.required}대)"
            )

    if unproven:
        # A member whose status signal is bad was counted as available. That is
        # the optimistic reading, so it cannot be left implicit.
        lines.append(
            f"구성원 {unproven}대의 운전상태가 불량 계측이며 가용으로 계산했습니다 "
            "— 현장 확인 필요"
        )
        if worst == "clear":
            worst = "caution"

    title = {
        "blocked": "이중화 필요 대수 미달",
        "caution": "예비 여유 소진" if not unproven else "예비 여유 미확정",
        "clear": "예비 여유 확보",
    }[worst]
    return Check(
        id="redundancy",
        severity=worst,
        title=title,
        detail=" / ".join(lines),
        element_ids=_element_ids(twin, flagged),
    )


def _running_check(twin, target: str, affected: set[str], latest: dict) -> Check:
    """Anything in the region that is still turning when the valves shut."""
    running: list[str] = []
    unknown: list[str] = []
    instrumented = 0
    for uid in affected | {target}:
        state = _running_state(twin, latest, uid)
        if state is None:
            continue
        instrumented += 1
        if state[0] in ("running", "tripped"):
            running.append(uid)
        elif state[0] == "unknown":
            unknown.append(uid)

    if instrumented == 0:
        return Check(
            id="running",
            severity="caution",
            title="운전 상태 확인 불가",
            detail=(
                "격리 범위 안에 운전 상태를 계측하는 설비가 없습니다. 기동 여부를 "
                "현장에서 확인해야 합니다 — 화면에서는 판단할 수 없습니다."
            ),
        )
    if not running and not unknown:
        return Check(
            id="running",
            severity="clear",
            title="범위 내 정지 확인",
            detail=f"계측된 설비 {instrumented}대 모두 정지 상태입니다.",
        )
    if not running:
        # A dead sensor reading zero is not a stopped machine. Clearing the
        # check on it would be the screen asserting something it cannot see.
        tags = sorted(
            (twin.assets_by_uid.get(uid) or {}).get("tag") or uid[:8] for uid in unknown
        )
        return Check(
            id="running",
            severity="caution",
            title="운전 상태 불명 — 계측 불량",
            detail=(
                f"{', '.join(tags[:6])}의 운전상태 신호가 불량(bad quality)입니다. "
                "정지 상태로 간주할 수 없으므로 현장 확인이 필요합니다."
            ),
            element_ids=_element_ids(twin, unknown),
        )

    tags = sorted(
        (twin.assets_by_uid.get(uid) or {}).get("tag") or uid[:8] for uid in running
    )
    return Check(
        id="running",
        severity="caution",
        title="운전 중 설비 포함",
        detail=(
            f"{', '.join(tags[:6])}"
            + (f" 외 {len(tags) - 6}대" if len(tags) > 6 else "")
            + " 가 운전 중입니다. 유체 차단 전에 정지시켜야 합니다 — "
            "운전 중인 펌프의 토출을 막으면 그 펌프를 망가뜨립니다."
        ),
        element_ids=_element_ids(twin, running),
    )


def _work_order_check(
    twin, target: str, cut: set[str], affected: set[str], open_work_orders: list
) -> Check:
    """Work somebody has already raised on this circuit."""
    region = affected | cut | {target}
    colliding = [wo for wo in open_work_orders if wo.asset_uid in region]
    if not colliding:
        return Check(
            id="work_orders",
            severity="clear",
            title="진행 중 작업 없음",
            detail="이 격리 범위에 미완료 작업지시가 없습니다.",
        )

    on_devices = [wo for wo in colliding if wo.asset_uid in cut]
    titles = [f"{wo.id} {wo.title}" for wo in colliding[:4]]
    if on_devices:
        return Check(
            id="work_orders",
            severity="blocked",
            title="차단 기기에 미완료 작업",
            detail=(
                "닫아야 할 차단 기기 자체에 작업지시가 열려 있습니다 — "
                "그 기기의 상태를 신뢰할 수 없습니다: " + ", ".join(titles)
            ),
            element_ids=[wo.element_id for wo in on_devices if wo.element_id],
        )
    return Check(
        id="work_orders",
        severity="caution",
        title="범위 내 미완료 작업",
        detail=(
            f"격리 범위에 미완료 작업지시 {len(colliding)}건이 있습니다. "
            "같은 계통에 두 조가 들어가지 않도록 조율이 필요합니다: "
            + ", ".join(titles)
        ),
        element_ids=[wo.element_id for wo in colliding if wo.element_id],
    )


def verdict_of(checks: list[Check]) -> str:
    if any(c.severity == "blocked" for c in checks):
        return "blocked"
    if any(c.severity == "caution" for c in checks):
        return "conditional"
    return "allowed"


# --------------------------------------------------------------------------- #
# The plan
# --------------------------------------------------------------------------- #

#: Collateral regions run to hundreds of fittings. The viewer gets the count and
#: a readable sample; the full set is what it already draws in 3D.
MAX_COLLATERAL = 40


def _describe(twin, uid: str, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    asset = twin.assets_by_uid.get(uid) or {}
    out = {
        "uid": uid,
        "tag": asset.get("tag"),
        "elementId": asset.get("elementId"),
        "role": asset.get("role"),
        "roleLabel": asset.get("roleLabel"),
        "system": asset.get("system"),
        "systemLabel": asset.get("systemLabel"),
        "level": asset.get("level"),
    }
    if extra:
        out.update(extra)
    return out


def plan(
    twin,
    target: str,
    latest: dict,
    open_work_orders: list | None = None,
) -> dict[str, Any]:
    """The full isolation plan for one asset: cut, order, cost, and permission.

    `target` is an asset uid. Returns a JSON-ready dict; raises KeyError if the
    uid is unknown so the API can answer 404 rather than an empty plan.
    """
    if target not in twin.assets_by_uid:
        raise KeyError(target)

    graph = graph_for(twin)
    origin = graph.system_of.get(target)
    adjacency = graph.confined(origin)
    devices = {uid for uid in graph.devices if uid in adjacency} - {target}

    # Only sources on the target's own circuit can be cut from. A designated
    # source elsewhere in the same system is already separated by construction,
    # and counting it would make every VRF circuit look infeasible.
    circuit = reachable_without(target, adjacency, set())
    sources = (graph.sources & circuit) - {target}

    method: Method
    situation: Situation
    if target not in adjacency:
        method, situation, cut, feasible = "none", "disconnected", set(), False
    elif sources:
        method = "min_cut"
        cut, feasible = minimum_device_cut(target, sources, adjacency, devices)
        situation = "cut" if feasible else "no_device"
    else:
        # Nothing on this circuit to cut *from*, so there is no minimum cut to
        # compute. The operator still needs the devices that bound the work
        # area, which is what the boundary walk gives - flagged as possibly
        # more than the minimum, because that is what it is.
        method = "boundary_walk"
        cut = boundary_devices(target, adjacency, devices)
        feasible = bool(cut)
        elsewhere = bool((graph.sources & set(adjacency)) - {target})
        if not cut:
            situation = "no_boundary"
        elif elsewhere or target in graph.sources:
            situation = "no_source_on_circuit"
        else:
            situation = "boundary"

    region = reachable_without(target, adjacency, cut)
    affected = region - {target} - cut

    staged = [
        _describe(
            twin,
            uid,
            {
                "stage": stage_for(
                    (twin.assets_by_uid.get(uid) or {}).get("role"),
                    graph.system_of.get(uid),
                ),
                "normallyOpen": (twin.assets_by_uid.get(uid) or {}).get("normallyOpen"),
            },
        )
        for uid in sorted(cut, key=lambda u: (twin.assets_by_uid[u].get("tag") or u))
    ]
    stages = sequence(staged)

    checks = permissibility(
        twin, target, cut, affected, latest, open_work_orders or [], situation
    )

    collateral_instrumented = sorted(
        uid for uid in affected if twin.tags_by_asset.get(uid)
    )

    return {
        "target": _describe(twin, target),
        "method": method,
        "situation": situation,
        "feasible": feasible,
        "sources": [_describe(twin, uid) for uid in sorted(sources)][:20],
        "sourceCount": len(sources),
        "devices": staged,
        "stages": stages,
        # Recovery is the same steps backwards: restore flow before energising,
        # so nothing is started into a closed valve.
        "recovery": [
            {**step, "step": index + 1}
            for index, step in enumerate(
                reversed([d for s in stages for d in s["devices"]])
            )
        ],
        "collateral": {
            "count": len(affected),
            "instrumentedCount": len(collateral_instrumented),
            "assets": [_describe(twin, uid) for uid in collateral_instrumented[:MAX_COLLATERAL]],
            "elementIds": _element_ids(twin, affected),
            "truncated": len(collateral_instrumented) > MAX_COLLATERAL,
        },
        "permissibility": {
            "verdict": verdict_of(checks),
            "checks": [c.to_dict() for c in checks],
        },
    }
