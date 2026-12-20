"""Physics-flavoured telemetry simulator.

Not random walks dressed up as data. Each point is derived from the state of
the equipment it belongs to:

  - stop a pump and its discharge pressure and flow collapse together, because
    they share a cause
  - power tracks load against the unit's rating, which is read from the Revit
    type name, so a 22.4 kW unit never draws 45 kW
  - a blocked condenser drives condensing temperature up over minutes, not in
    one tick, so the hi alarm precedes the hi-hi alarm the way a real one does

That coupling is what makes the alarm engine's flood suppression testable: one
fault has to produce many correlated alarms, or there is nothing to suppress.

Standard library only.
"""

from __future__ import annotations

import math
import random
import time
from dataclasses import dataclass, field

from .model import Tag, TwinModel
from .sources import Reading

RUNNING, STOPPED, TRIPPED = 1.0, 0.0, 2.0


@dataclass
class Fault:
    kind: str                 # trip | stop | block | degrade | stuck | sensor_drift
    asset_uid: str
    started: float
    severity: float = 1.0
    note: str = ""
    tag_id: str | None = None   # sensor_drift only


@dataclass
class AssetRuntime:
    status: float = RUNNING
    #: What the controller is holding to. Speed wanders around this, not away
    #: from it.
    speed_base: float = 45.0
    speed_setpoint: float = 45.0
    load: float = 0.65
    #: Multiplier applied to pressure/flow. Degradation pulls it below 1.
    performance: float = 1.0
    position: float = 100.0      # valves and dampers
    level: float = 35.0          # drain pits
    pumping_down: bool = False   # sump float switch state
    condenser_penalty: float = 0.0
    drift: dict[str, float] = field(default_factory=dict)


class Simulator:
    """Implements `TelemetrySource`."""

    name = "simulator"

    def __init__(self, model: TwinModel, seed: int = 20261121, speedup: float = 1.0):
        self.model = model
        self.rng = random.Random(seed)
        self.speedup = speedup
        self.started = time.time()
        self._runtime: dict[str, AssetRuntime] = {}
        self._latest: dict[str, Reading] = {}
        self.faults: dict[str, Fault] = {}

        for uid, tag_ids in model.tags_by_asset.items():
            runtime = AssetRuntime()
            asset = model.assets_by_uid[uid]
            if asset.get("role") == "fire_pump":
                runtime.status = STOPPED      # a fire pump rests until called
            runtime.speed_base = 42 + self.rng.random() * 8
            runtime.speed_setpoint = runtime.speed_base
            runtime.load = 0.5 + self.rng.random() * 0.3
            runtime.level = 25 + self.rng.random() * 25
            self._runtime[uid] = runtime
            del tag_ids  # only iterating for the uids

        self.step(self.started)

    # --- TelemetrySource -------------------------------------------------

    def tag_ids(self) -> list[str]:
        return list(self.model.tags)

    def latest(self) -> dict[str, Reading]:
        return self._latest

    def step(self, now: float) -> dict[str, Reading]:
        elapsed = (now - self.started) * self.speedup
        self._advance_assets(elapsed)

        changed: dict[str, Reading] = {}
        for tag in self.model.tags.values():
            runtime = self._runtime.get(tag.asset_uid)
            if runtime is None:
                continue
            value = self._value_for(tag, runtime, elapsed)
            quality = "bad" if self._sensor_failed(tag) else "good"
            reading = Reading(tag.id, round(value, 3), quality, now)
            previous = self._latest.get(tag.id)
            if (
                previous is None
                or previous.quality != quality
                or abs(previous.value - reading.value) > 1e-6
            ):
                changed[tag.id] = reading
            self._latest[tag.id] = reading
        return changed

    # --- faults ----------------------------------------------------------

    def inject(self, fault: Fault) -> Fault:
        key = f"{fault.kind}:{fault.asset_uid}:{fault.tag_id or ''}"
        self.faults[key] = fault
        runtime = self._runtime.get(fault.asset_uid)
        if runtime is not None:
            if fault.kind == "trip":
                runtime.status = TRIPPED
            elif fault.kind == "stop":
                runtime.status = STOPPED
            elif fault.kind == "stuck":
                runtime.position = 100.0 if fault.severity >= 0 else 0.0
        return fault

    def clear(self, key: str) -> bool:
        fault = self.faults.pop(key, None)
        if fault is None:
            return False
        runtime = self._runtime.get(fault.asset_uid)
        if runtime is not None and fault.kind in ("trip", "stop"):
            asset = self.model.assets_by_uid.get(fault.asset_uid, {})
            runtime.status = STOPPED if asset.get("role") == "fire_pump" else RUNNING
        if runtime is not None and fault.kind == "block":
            runtime.condenser_penalty = 0.0
        if runtime is not None and fault.kind == "degrade":
            runtime.performance = 1.0
        return True

    def clear_all(self) -> int:
        count = len(self.faults)
        for key in list(self.faults):
            self.clear(key)
        return count

    def active_faults(self) -> list[dict]:
        return [
            {
                "key": key,
                "kind": fault.kind,
                "assetUid": fault.asset_uid,
                "assetTag": self.model.assets_by_uid.get(fault.asset_uid, {}).get("tag"),
                "tagId": fault.tag_id,
                "severity": fault.severity,
                "note": fault.note,
                "startedAt": fault.started,
            }
            for key, fault in self.faults.items()
        ]

    # --- internals -------------------------------------------------------

    def _advance_assets(self, elapsed: float) -> None:
        # One slow diurnal cycle drives every load, so systems move together
        # the way a building does rather than independently jittering.
        day = math.sin(elapsed / 1800.0 * 2 * math.pi) * 0.18

        for uid, runtime in self._runtime.items():
            runtime.load = _clamp(0.62 + day + self.rng.gauss(0, 0.012), 0.05, 1.08)

            if runtime.status == RUNNING:
                # Mean-reverting, not a free random walk. An unanchored walk
                # drifts to the bottom of the band within minutes, and the
                # affinity law then drags flow and static pressure under their
                # low limits - producing a steady drizzle of false P1 alarms on
                # equipment nobody touched.
                pull = (runtime.speed_base - runtime.speed_setpoint) * 0.08
                runtime.speed_setpoint = _clamp(
                    runtime.speed_setpoint + pull + self.rng.gauss(0, 0.2), 25, 58
                )

            # A sump is not a random walk either. It fills steadily and a float
            # switch empties it, so the level saws between two bands. Letting it
            # wander freely sent pits to the top of their range within minutes
            # and raised high-level alarms on equipment nobody touched - the
            # same false-alarm failure as the unanchored fan speed.
            if runtime.pumping_down:
                runtime.level -= 1.6 + abs(self.rng.gauss(0, 0.2))
                if runtime.level <= 18:
                    runtime.pumping_down = False
            else:
                runtime.level += 0.22 + abs(self.rng.gauss(0, 0.06))
                if runtime.level >= 62:
                    runtime.pumping_down = True
            runtime.level = _clamp(runtime.level, 2, 99)
            del uid

        for fault in self.faults.values():
            runtime = self._runtime.get(fault.asset_uid)
            if runtime is None:
                continue
            age = max(elapsed - (fault.started - self.started) * self.speedup, 0.0)
            if fault.kind == "block":
                # Condensing temperature climbs toward a ceiling: hi first,
                # hi-hi later, which is what makes the alarm sequence readable.
                runtime.condenser_penalty = 22.0 * (1 - math.exp(-age / 90.0)) * fault.severity
            elif fault.kind == "degrade":
                runtime.performance = max(0.35, 1.0 - 0.5 * (1 - math.exp(-age / 120.0)) * fault.severity)
            elif fault.kind == "stuck":
                runtime.position = 100.0 if fault.severity >= 0 else 0.0

    def _sensor_failed(self, tag: Tag) -> bool:
        return any(
            fault.kind == "sensor_drift" and fault.tag_id == tag.id and fault.severity >= 2
            for fault in self.faults.values()
        )

    def _drift_for(self, tag: Tag) -> float:
        for fault in self.faults.values():
            if fault.kind == "sensor_drift" and fault.tag_id == tag.id:
                return fault.severity
        return 0.0

    def _value_for(self, tag: Tag, runtime: AssetRuntime, elapsed: float) -> float:
        spec = tag.spec
        kind = spec.kind
        running = runtime.status == RUNNING
        lo, hi = spec.span
        drift = self._drift_for(tag)

        if kind == "status":
            return runtime.status

        if kind == "position":
            return _clamp(runtime.position + self.rng.gauss(0, 0.05), 0, 100)

        if kind == "level":
            return _clamp(runtime.level + drift, lo, hi)

        if not running and spec.driven_by_status:
            # Stopped equipment reads zero on everything it drives. Keeping a
            # plausible-looking pressure here would hide the very failure the
            # operator needs to see.
            return 0.0

        speed_ratio = runtime.speed_setpoint / 50.0

        if kind == "speed":
            return _clamp(runtime.speed_setpoint + self.rng.gauss(0, 0.15) + drift, lo, hi)

        if kind == "load":
            return _clamp(runtime.load * 100 + self.rng.gauss(0, 0.6) + drift, lo, hi)

        if kind == "power":
            if tag.role in ("fan", "pump"):
                # Affinity law: shaft power goes with the CUBE of speed, while
                # flow goes with speed. Driving power from `load` while flow
                # followed `speed_ratio` left the two uncoupled, so specific fan
                # power was a ratio of independent random walks - S4 flagged all
                # 33 fans as degraded at once.
                base = spec.nominal / 0.9 * (speed_ratio ** 3)
                # Degradation (a loading filter) costs air, not watts: the fan
                # keeps drawing its power and moves less.
                return _clamp(base + self.rng.gauss(0, base * 0.02) + drift, lo, hi)

            base = spec.nominal / max(0.65, 1e-6) * runtime.load
            if tag.role == "heat_source":
                # Electrical input is thermal duty over COP, and COP falls as
                # the condenser loses its ability to reject heat. Without this
                # the condenser-block fault shows up only as a temperature
                # alarm, and S4 would report a machine working harder for the
                # same duty as perfectly efficient.
                base /= max(0.35, 1.0 - runtime.condenser_penalty / 55.0)
                base /= max(0.5, runtime.performance)
            return _clamp(base + self.rng.gauss(0, base * 0.02) + drift, lo, hi)

        if kind == "pressure":
            if not spec.driven_by_status:
                # A standing pressure is held by something other than this
                # machine - a jockey pump on a fire main, the city main on a
                # service. Coupling it to a stopped pump's speed produced a
                # permanent false low-pressure alarm at steady state.
                value = spec.nominal * runtime.performance
            else:
                # Affinity law: pressure goes with the square of speed.
                value = spec.nominal * (speed_ratio ** 2) * runtime.performance
            return _clamp(value + self.rng.gauss(0, spec.nominal * 0.01) + drift, lo, hi)

        if kind == "flow":
            if not spec.driven_by_status:
                value = spec.nominal * runtime.performance
                return _clamp(value + self.rng.gauss(0, spec.nominal * 0.015) + drift, lo, hi)
            value = spec.nominal * speed_ratio * runtime.performance
            if tag.role in ("isolation_damper", "air_terminal_supply", "air_terminal_return"):
                value *= runtime.position / 100.0
            return _clamp(value + self.rng.gauss(0, spec.nominal * 0.015) + drift, lo, hi)

        if kind == "temperature":
            if tag.role == "heat_source":
                value = spec.nominal + (runtime.load - 0.65) * 14 + runtime.condenser_penalty
            else:
                # Supply temperature rises as the heat source struggles.
                value = spec.nominal + (runtime.load - 0.65) * 1.6
                value += runtime.condenser_penalty * 0.08
                value += (1 - runtime.performance) * 2.4
            return _clamp(value + self.rng.gauss(0, 0.06) + drift, lo, hi)

        if kind == "efficiency":
            value = spec.nominal * runtime.performance - (runtime.load - 0.65) * 6
            return _clamp(value + self.rng.gauss(0, 0.4) + drift, lo, hi)

        if kind == "voltage":
            value = spec.nominal + math.sin(elapsed / 240.0) * 2.5
            return _clamp(value + self.rng.gauss(0, 0.5) + drift, lo, hi)

        if kind == "current":
            value = spec.nominal * runtime.load / 0.65 * runtime.performance
            return _clamp(value + self.rng.gauss(0, spec.nominal * 0.02) + drift, lo, hi)

        return _clamp(spec.nominal + self.rng.gauss(0, 0.1) + drift, lo, hi)


def _clamp(value: float, low: float, high: float) -> float:
    return low if value < low else high if value > high else value
