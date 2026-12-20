"""Ties the source, the alarm engine, history and subscribers together.

Owns the tick. Everything else reacts to it.
"""

from __future__ import annotations

import asyncio
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from .alarms import Alarm, AlarmEngine
from .energy import EnergyLedger
from .model import TwinModel
from .simulator import Fault, Simulator
from .sources import Reading, TelemetrySource

#: Samples kept per tag for trend charts. 600 at 1 Hz is ten minutes, enough to
#: see a fault develop without holding the whole shift in memory.
HISTORY_DEPTH = 600


@dataclass
class Runtime:
    model: TwinModel
    source: TelemetrySource
    alarms: AlarmEngine
    interval: float = 1.0
    history: dict[str, deque] = field(default_factory=dict)
    _subscribers: set[asyncio.Queue] = field(default_factory=set)
    _task: asyncio.Task | None = None
    _ticks: int = 0
    _started_at: float = field(default_factory=time.time)
    energy: EnergyLedger | None = None

    def __post_init__(self) -> None:
        if self.energy is None:
            self.energy = EnergyLedger(self.model)

    # --- lifecycle -------------------------------------------------------

    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _loop(self) -> None:
        while True:
            start = time.perf_counter()
            try:
                self.tick()
            except Exception as exc:  # noqa: BLE001 - a bad tick must not kill the loop
                self._publish({"type": "error", "message": f"{type(exc).__name__}: {exc}"})
            # Hold the cadence regardless of how long the tick took.
            await asyncio.sleep(max(0.0, self.interval - (time.perf_counter() - start)))

    # --- the tick --------------------------------------------------------

    def tick(self) -> None:
        now = time.time()
        changed = self.source.step(now)
        self._ticks += 1
        latest = self.source.latest()

        # Sample every tag every tick, not just the ones that moved: a trend
        # chart with gaps wherever a value was steady is unreadable.
        for tag_id, reading in latest.items():
            buffer = self.history.get(tag_id)
            if buffer is None:
                buffer = self.history[tag_id] = deque(maxlen=HISTORY_DEPTH)
            buffer.append((reading.timestamp, reading.value))

        # Alarms evaluate the whole current state, never the delta. A latched
        # condition - equipment tripped and staying tripped - is reported once
        # by a change-only source and then never again, so a tick-counting
        # debounce fed on deltas would never arm. Trips are exactly the alarms
        # that must not be missed.
        # Expiry first: a shelve that ran out has to be back in the active set
        # before this tick's evaluation, or it stays silent for one more tick
        # than the operator asked for.
        alarm_changes = self.alarms.expire_shelves(now)
        alarm_changes.extend(self.alarms.evaluate(latest, now))

        # Energy runs on the full state for the same reason alarms do: a
        # change-only feed reports a steady 45 kW once and then never again,
        # and the integral would silently stop accumulating.
        if self.energy is not None:
            self.energy.observe(latest, self.interval)

        payload: dict[str, Any] = {
            "type": "tick",
            "t": now,
            "values": {tag_id: r.value for tag_id, r in changed.items()},
            "quality": {
                tag_id: r.quality for tag_id, r in changed.items() if r.quality != "good"
            },
        }
        if alarm_changes:
            payload["alarms"] = [alarm_to_dict(a) for a in alarm_changes]
            payload["alarmCounts"] = self.alarms.counts()
            payload["assetAlarmState"] = self.asset_alarm_state()
        self._publish(payload)

    # --- fan-out ---------------------------------------------------------

    def subscribe(self) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=64)
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue) -> None:
        self._subscribers.discard(queue)

    def _publish(self, payload: dict) -> None:
        for queue in list(self._subscribers):
            try:
                queue.put_nowait(payload)
            except asyncio.QueueFull:
                # A browser tab that cannot keep up loses frames rather than
                # stalling the simulation for everyone else.
                try:
                    queue.get_nowait()
                    queue.put_nowait(payload)
                except (asyncio.QueueEmpty, asyncio.QueueFull):
                    pass

    # --- views -----------------------------------------------------------

    def asset_alarm_state(self) -> dict[str, str]:
        """Worst active priority per elementId, for colouring the 3D scene."""
        worst: dict[str, str] = {}
        order = {"P1": 0, "P2": 1, "P3": 2}
        for alarm in self.alarms.alarms.values():
            if not alarm.active or alarm.element_id is None:
                continue
            key = str(alarm.element_id)
            current = worst.get(key)
            if current is None or order[alarm.priority] < order[current]:
                worst[key] = alarm.priority
        return worst

    def stats(self) -> dict[str, Any]:
        return {
            "ticks": self._ticks,
            "uptimeSec": round(time.time() - self._started_at, 1),
            "intervalSec": self.interval,
            "tags": len(self.model.tags),
            "subscribers": len(self._subscribers),
            "source": self.source.name,
            "activeFaults": len(getattr(self.source, "faults", {}) or {}),
        }


def alarm_to_dict(alarm: Alarm) -> dict[str, Any]:
    return {
        "id": alarm.id,
        "tagId": alarm.tag_id,
        "assetUid": alarm.asset_uid,
        "assetTag": alarm.asset_tag,
        "elementId": alarm.element_id,
        "system": alarm.system,
        "systemLabel": alarm.system_label,
        "level": alarm.level,
        "role": alarm.role,
        "condition": alarm.condition,
        "priority": alarm.priority,
        "message": alarm.message,
        "value": alarm.value,
        "limit": alarm.limit,
        "unit": alarm.unit,
        "state": alarm.state,
        "raisedAt": alarm.raised_at,
        "ackedAt": alarm.acked_at,
        "ackedBy": alarm.acked_by,
        "clearedAt": alarm.cleared_at,
        "shelvedAt": alarm.shelved_at,
        "shelvedBy": alarm.shelved_by,
        "shelveReason": alarm.shelve_reason,
        "shelvedUntil": alarm.shelved_until,
        "rootCauseId": alarm.root_cause_id,
        "derivedCount": alarm.derived_count,
    }


def reading_to_dict(reading: Reading) -> dict[str, Any]:
    return {"value": reading.value, "quality": reading.quality, "t": reading.timestamp}


def build(model: TwinModel, interval: float, speedup: float) -> Runtime:
    simulator = Simulator(model, speedup=speedup)
    return Runtime(model=model, source=simulator, alarms=AlarmEngine(model=model), interval=interval)


# --------------------------------------------------------------------------- #
# Fault scenarios - canned sequences so the alarm behaviour can be demonstrated
# and tested rather than waited for.
# --------------------------------------------------------------------------- #

SCENARIOS: dict[str, dict[str, Any]] = {
    "heat-source-trip": {
        "label": "열원설비 트립",
        "description": "VRF 실외기 한 대를 트립시킵니다. 이 건물에는 선언된 예비기가 "
                       "없어 그 실외기가 담당하던 구역이 그대로 냉방을 잃습니다. "
                       "트립 알람과 함께, 먹이던 실내기들이 영향 범위로 잡힙니다.",
        "role": "heat_source",
        "kind": "trip",
        "count": 1,
    },
    "condenser-block": {
        "label": "열원 응축기 막힘",
        "description": "응축온도가 분 단위로 상승해 상한 → 상한상한 순서로 알람이 올라옵니다. "
                       "계단식 알람 전개를 보기에 가장 좋습니다.",
        "role": "heat_source",
        "kind": "block",
        "count": 1,
        "severity": 1.0,
    },
    "exhaust-fan-fail": {
        "label": "배기팬 정지",
        "description": "배기팬이 멈춰 덕트 정압과 풍량이 함께 무너집니다. 사무소에서는 "
                       "환기 중단이므로 P2이며, 같은 설비에서 올라온 상관 알람들이 "
                       "하나의 근본 원인 아래로 묶이는 것을 보기에 좋습니다.",
        "role": "fan",
        "system": "EA",
        "kind": "stop",
        "count": 1,
    },
    "pump-degrade": {
        "label": "펌프 성능 저하",
        "description": "급수 증압펌프의 토출압력이 서서히 떨어집니다. 상층부터 수압이 "
                       "약해지는, 알아채기까지 시간이 걸리는 고장입니다.",
        "role": "pump",
        "kind": "degrade",
        "count": 1,
        "severity": 1.0,
    },
    "sensor-fail": {
        "label": "센서 고장",
        "description": "계측 품질이 bad로 바뀝니다. 설비 이상이 아니라 "
                       "'보이지 않는 상태'이므로 별도로 분류됩니다.",
        "role": "terminal_unit",
        "kind": "sensor_drift",
        "count": 1,
        "severity": 3.0,
    },
}


def run_scenario(runtime: Runtime, name: str) -> list[dict]:
    spec = SCENARIOS.get(name)
    if spec is None:
        raise KeyError(name)
    source = runtime.source
    if not isinstance(source, Simulator):
        raise RuntimeError("fault injection requires the simulator source")

    candidates = [
        asset for asset in runtime.model.assets_by_uid.values()
        if asset.get("role") == spec["role"]
        and (spec.get("system") is None or asset.get("system") == spec["system"])
    ]
    candidates.sort(key=lambda a: a.get("tag") or "")

    count = spec.get("count", 1)
    # No scenario sets this today - this building declares no duty pools, so
    # there is no spare count to exceed. Kept for a model that does.
    if spec.get("breach_redundancy"):
        group = next(
            (g for g in runtime.model.groups.values()
             if g.role == spec["role"] and g.system == spec.get("system", g.system)),
            None,
        )
        count = group.spare_count + 1 if group else 1
    chosen = candidates[:count]

    injected: list[dict] = []
    now = time.time()
    for asset in chosen:
        tag_id = None
        if spec["kind"] == "sensor_drift":
            tag_ids = runtime.model.tags_by_asset.get(asset["uid"], [])
            tag_id = next(
                (t for t in tag_ids if runtime.model.tags[t].spec.kind == "temperature"),
                tag_ids[0] if tag_ids else None,
            )
            if tag_id is None:
                continue
        fault = source.inject(Fault(
            kind=spec["kind"],
            asset_uid=asset["uid"],
            started=now,
            severity=spec.get("severity", 1.0),
            note=spec["label"],
            tag_id=tag_id,
        ))
        injected.append({
            "assetTag": asset.get("tag"),
            "assetUid": asset["uid"],
            "kind": fault.kind,
            "tagId": tag_id,
        })
    return injected
