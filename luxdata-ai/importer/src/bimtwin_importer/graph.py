"""Topology graph primitives.

Separated from the transform because these are the operations the runtime
scenarios depend on - impact tracing (S2) walks this graph, isolation planning
(S3) cuts it - so they need to be testable on their own, against hand-built
graphs rather than an 88 MB Revit model.

Standard library only.
"""

from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass, field


class UnionFind:
    def __init__(self) -> None:
        self._parent: dict[str, str] = {}

    def add(self, node: str) -> None:
        self._parent.setdefault(node, node)

    def find(self, node: str) -> str:
        self.add(node)
        root = node
        while self._parent[root] != root:
            root = self._parent[root]
        # Path compression keeps repeated lookups cheap on wide graphs.
        while self._parent[node] != root:
            self._parent[node], node = root, self._parent[node]
        return root

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self._parent[ra] = rb

    def groups(self) -> list[list[str]]:
        buckets: dict[str, list[str]] = defaultdict(list)
        for node in self._parent:
            buckets[self.find(node)].append(node)
        return sorted(buckets.values(), key=lambda g: (-len(g), g[0]))


def _other(edge: dict, node: str) -> str:
    return edge["to"] if edge["from"] == node else edge["from"]


def propagate_flow(edges: list[dict], max_passes: int = 64) -> dict[str, int]:
    """Extend declared flow direction along linear runs.

    Revit declares `Connector.Direction` only where the system type implies one
    (gravity drainage, supply/exhaust air); a plain pipe segment in the middle of
    a run says Bidirectional. But a segment with exactly two connections cannot
    do anything except pass flow through, so direction known on one side is
    direction known on the other.

    Propagation stops at junctions. A tee with three connections splits or merges
    flow, and which branch goes where is a hydraulic question this data cannot
    answer - guessing there is how a trace starts looking authoritative and being
    wrong. Degree-2 only, iterated to a fixpoint.

    Mutates `edges` in place, setting `flowFrom` and `flowInferred`.
    """
    incident: dict[str, list[dict]] = defaultdict(list)
    for edge in edges:
        incident[edge["from"]].append(edge)
        incident[edge["to"]].append(edge)

    inferred = 0
    non_conduits: set[str] = set()
    passes = 0
    changed = True
    while changed and passes < max_passes:
        changed = False
        passes += 1
        for node, pair in incident.items():
            if len(pair) != 2:
                continue  # junction or dead end: nothing can be concluded
            a, b = pair
            a_in = a["flowFrom"] == _other(a, node)
            a_out = a["flowFrom"] == node
            b_in = b["flowFrom"] == _other(b, node)
            b_out = b["flowFrom"] == node

            # Both connections flowing the same way means the element is a
            # source or a sink, not a conduit - measured on the sample model
            # these are overwhelmingly air terminals, where a return grille
            # legitimately discharges into two duct branches. Nothing passes
            # through, so nothing propagates. Recorded per node, not per pass,
            # or iterating to a fixpoint inflates the count sixfold.
            if (a_in and b_in) or (a_out and b_out):
                non_conduits.add(node)
                continue

            for known_in, known_out, target in ((a_in, a_out, b), (b_in, b_out, a)):
                if target["flowFrom"] is not None:
                    continue
                if known_in:
                    target["flowFrom"] = node            # carry on outward
                elif known_out:
                    target["flowFrom"] = _other(target, node)   # feeding this node
                else:
                    continue
                target["flowInferred"] = True
                inferred += 1
                changed = True

    return {"inferred": inferred, "nonConduits": len(non_conduits), "passes": passes}


@dataclass
class FlowTrace:
    """Result of a directional walk, with how much of it direction actually constrained."""

    nodes: set[str]
    #: steps taken across an edge whose direction is known (declared or inferred)
    directed_steps: int = 0
    #: steps taken across an edge with no direction, traversed as undirected
    undirected_steps: int = 0
    #: neighbours refused because flow there runs the other way
    pruned: int = 0

    @property
    def confidence(self) -> float:
        """Fraction of the walk that direction actually governed, 0.0-1.0."""
        total = self.directed_steps + self.undirected_steps
        return (self.directed_steps / total) if total else 0.0


@dataclass
class Graph:
    """Adjacency over asset uids, undirected by default.

    Most edges genuinely have no direction: Revit records that two things are
    joined, and only declares `Connector.Direction` where the system type implies
    one. Measured on the sample model, 25.2% of edges carry a direction, and it
    is distributed by system rather than evenly - recirculated air 100%, exhaust
    43.5%, sanitary drainage 40.5%, but **circulating water 0%**. So a directed
    walk prunes where the model knows and falls back to undirected where it does
    not, and reports which of the two carried the result (`FlowTrace`).
    """

    adjacency: dict[str, set[str]]
    edge_media: dict[tuple[str, str], str]
    node_system: dict[str, str | None] = field(default_factory=dict)
    #: ordered pair -> the endpoint flow leaves. Absent when direction is unknown.
    flow_from: dict[tuple[str, str], str] = field(default_factory=dict)

    @classmethod
    def build(
        cls,
        uids: list[str],
        edges: list[dict],
        node_system: dict[str, str | None] | None = None,
    ) -> "Graph":
        adjacency: dict[str, set[str]] = {uid: set() for uid in uids}
        media: dict[tuple[str, str], str] = {}
        flow: dict[tuple[str, str], str] = {}
        for edge in edges:
            a, b = edge["from"], edge["to"]
            if a not in adjacency or b not in adjacency:
                continue
            adjacency[a].add(b)
            adjacency[b].add(a)
            media[(a, b)] = media[(b, a)] = edge.get("medium") or "UNKNOWN"
            source = edge.get("flowFrom")
            if source in (a, b):
                flow[(a, b)] = flow[(b, a)] = source
        return cls(adjacency, media, node_system or {}, flow)

    def flow_allows(self, frm: str, to: str, direction: str) -> bool | None:
        """May a `direction` walk step frm -> to? None when the edge has no direction."""
        source = self.flow_from.get((frm, to))
        if source is None:
            return None
        return source == frm if direction == "downstream" else source == to

    def _crossable(self, origin_system: str | None, node: str) -> bool:
        """Whether traversal may enter `node` when confined to one medium.

        Needed because physically-joined networks are not operationally joined.
        Measured on the sample model: a VRF outdoor unit reaches 1,001 assets,
        537 cooling-water and 464 drainage, because indoor-unit condensate
        drains into the sanitary stack. That connection is real but an operator
        asking "what loses cooling?" does not want the building's drains in the
        answer.

        Nodes with no system (bare pipes, fittings) are treated as transparent:
        they carry whatever they are attached to.
        """
        if origin_system is None:
            return True
        system = self.node_system.get(node)
        return system is None or system == origin_system

    def degree(self, uid: str) -> int:
        return len(self.adjacency.get(uid, ()))

    def components(self) -> list[list[str]]:
        uf = UnionFind()
        for uid, neighbours in self.adjacency.items():
            uf.add(uid)
            for other in neighbours:
                uf.union(uid, other)
        return uf.groups()

    def reachable(
        self,
        start: str,
        blocked: set[str] | None = None,
        confine_to_system: bool = False,
    ) -> set[str]:
        """Everything reachable from `start` without passing through `blocked`.

        `blocked` models closed valves: a closed device stops traversal but is
        itself still part of the result, because the operator needs to see which
        device did the stopping.

        `confine_to_system` keeps the walk inside the starting asset's FAB
        system. See `_crossable` for why that is not optional in practice.
        """
        return self.trace(
            start, blocked=blocked, confine_to_system=confine_to_system
        ).nodes

    def trace(
        self,
        start: str,
        blocked: set[str] | None = None,
        confine_to_system: bool = False,
        direction: str | None = None,
    ) -> FlowTrace:
        """`reachable`, plus how much of the walk flow direction governed.

        `direction` is None (undirected, the default), "downstream" or
        "upstream". A directed walk refuses to cross an edge against its known
        flow, and crosses edges with no known flow as if undirected - refusing
        those instead would return almost nothing on a system Revit never
        directed, which is most of the water side. `FlowTrace.confidence`
        reports the split so a caller can tell a constrained answer from a walk
        that was effectively undirected.
        """
        blocked = blocked or set()
        origin = self.node_system.get(start) if confine_to_system else None
        result = FlowTrace(nodes={start})
        # Each edge is tallied once. Counting every neighbour examination instead
        # biases confidence downward: an undirected edge is examined from both
        # ends and counted twice, while a directed one is pruned on the way back.
        counted: set[tuple[str, str]] = set()
        queue = deque([start])
        while queue:
            node = queue.popleft()
            if node in blocked and node != start:
                continue
            for neighbour in self.adjacency.get(node, ()):
                if confine_to_system and not self._crossable(origin, neighbour):
                    continue
                key = (node, neighbour) if node < neighbour else (neighbour, node)
                allowed = (
                    None if direction is None
                    else self.flow_allows(node, neighbour, direction)
                )
                if allowed is False:
                    if key not in counted:
                        counted.add(key)
                        result.pruned += 1
                    continue
                if key not in counted:
                    counted.add(key)
                    if allowed is True:
                        result.directed_steps += 1
                    else:
                        result.undirected_steps += 1
                if neighbour in result.nodes:
                    continue
                result.nodes.add(neighbour)
                queue.append(neighbour)
        return result

    def source_territory(
        self,
        sources: set[str],
        confine_to_system: bool = True,
    ) -> dict[str, set[str]]:
        """Which designated sources can supply each node.

        A multi-source walk, one BFS per source, confined to the source's own
        system. The answer is a *set* per node, not a winner, because a node two
        sources both reach is dual-fed and does not lose supply when one trips -
        which is the redundancy question S2 has to answer anyway.

        Why this and not edge orientation. Orienting edges outward from a source
        assumes a radial network. Measured here, the circulating-water system is
        looped (4-6 independent cycles per component) and carries no supply/return
        labelling to tell the legs apart, so an outward walk would run the return
        side backwards. Reachability from a source survives loops; a fabricated
        direction does not.
        """
        territory: dict[str, set[str]] = {}
        for source in sources:
            if source not in self.adjacency:
                continue
            for node in self.reachable(source, confine_to_system=confine_to_system):
                territory.setdefault(node, set()).add(source)
        return territory

    def supply_loss(
        self,
        source: str,
        territory: dict[str, set[str]],
    ) -> tuple[set[str], set[str]]:
        """Split a source's territory into what actually starves and what holds.

        Returns (starved, held). `held` is everything another source also reaches,
        so losing this one does not take it down. Without that split an impact
        trace reports the whole territory as lost and overstates every redundant
        system - the N+1 case reads identically to a single-fed one.
        """
        starved: set[str] = set()
        held: set[str] = set()
        for node, feeders in territory.items():
            if source not in feeders:
                continue
            if node == source:
                continue
            (held if len(feeders) > 1 else starved).add(node)
        return starved, held

    def isolating_set(
        self,
        target: str,
        candidates: set[str],
        confine_to_system: bool = False,
    ) -> set[str]:
        """Minimal-ish isolation set for `target`.

        Returns the candidate devices adjacent to the connected region around
        `target`: walk outward from the target, stopping at any candidate
        device, and collect the devices hit. Those are the ones that must close.

        This is a boundary walk, not a true minimum cut. For a radial utility
        network - which is what piping and duct systems are - the nearest
        enclosing devices *are* the minimum cut. On a meshed network with
        multiple feed paths it may return more devices than strictly necessary,
        which errs toward over-isolation. That is the right direction to err for
        a maintenance tool, but it is a limitation, not a theorem.
        """
        if target not in self.adjacency:
            return set()

        origin = self.node_system.get(target) if confine_to_system else None
        boundary: set[str] = set()
        seen = {target}
        queue = deque([target])
        while queue:
            node = queue.popleft()
            for neighbour in self.adjacency.get(node, ()):
                if neighbour in seen:
                    continue
                if confine_to_system and not self._crossable(origin, neighbour):
                    continue
                seen.add(neighbour)
                if neighbour in candidates:
                    boundary.add(neighbour)
                    continue  # stop here; this device will be closed
                queue.append(neighbour)
        return boundary

    def collateral(
        self, target: str, isolation: set[str], confine_to_system: bool = False
    ) -> set[str]:
        """Assets that lose supply when `isolation` closes, besides the target."""
        region = self.reachable(
            target, blocked=isolation, confine_to_system=confine_to_system
        )
        return region - {target} - isolation
