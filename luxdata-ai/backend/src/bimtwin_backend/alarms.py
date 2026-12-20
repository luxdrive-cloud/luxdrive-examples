"""Alarm state machine, priority classification, and flood suppression.

Three things here are not decoration:

**Debounce.** A limit crossed for one tick is noise. Alarms raise only after
the condition holds, and clear only after it has gone away by a deadband -
otherwise a value sitting exactly on a limit chatters forever and the operator
stops reading the panel.

**Priority from consequence, not from magnitude.** A fire main losing its
standing pressure is P1 because people get hurt, not because the number moved a
lot; a meeting room drifting two degrees is not, however large the excursion
looks. The consequence class travels with the point spec.

**Flood suppression.** One VRF outdoor unit tripping produces dozens of
correlated alarms across the indoor units it feeds.
Without grouping, the panel shows forty rows and hides the one that matters.
Alarms in the same system and the same connected component are collapsed under
a root cause, chosen as the equipment-state alarm that started it.

Standard library only.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from typing import Iterable, Literal

from .model import TwinModel
from .sources import Reading

Condition = Literal["hi_hi", "hi", "lo", "lo_lo", "trip", "stopped", "bad_quality", "redundancy"]
Priority = Literal["P1", "P2", "P3"]
State = Literal["raised", "acked", "shelved", "cleared"]

#: Longest a shelve may last. One shift. ISA-18.2 treats unbounded shelving as
#: the failure mode that matters: an alarm silenced "for now" and forgotten is
#: indistinguishable from one that was never configured.
MAX_SHELVE_SEC = 8 * 3600
#: Consequences that may never be shelved. A silenced personnel-safety alarm is
#: exactly what the safety boundary exists to prevent, so the engine refuses
#: rather than relying on the operator not to.
#:
#: This is why `safety` must be spent carefully. It used to be stamped on every
#: fan point, which made all 33 ventilation fans unshelvable - so a chattering
#: duct-static alarm during a filter change could not be silenced at all. In
#: this building only the fire main carries it.
UNSHELVABLE = ("safety",)

#: Ticks a condition must persist before it becomes an alarm.
DEBOUNCE_TICKS = 3
#: Fraction of a point's span the value must retreat past the limit to clear.
DEADBAND = 0.02


@dataclass
class Alarm:
    id: str
    tag_id: str | None
    asset_uid: str | None
    asset_tag: str | None
    element_id: int | None
    system: str | None
    system_label: str | None
    level: str | None
    role: str | None
    component: int | None
    condition: Condition
    priority: Priority
    message: str
    value: float | None
    limit: float | None
    unit: str
    state: State
    raised_at: float
    acked_at: float | None = None
    acked_by: str | None = None
    cleared_at: float | None = None
    root_cause_id: str | None = None
    derived_count: int = 0
    #: Shelving: silenced on purpose, with a reason and an expiry. Kept on the
    #: alarm rather than in a side table so it cannot drift out of sync with
    #: the alarm it silences.
    shelved_at: float | None = None
    shelved_by: str | None = None
    shelve_reason: str | None = None
    shelved_until: float | None = None
    #: The state to return to when the shelve expires.
    state_before_shelve: State | None = None

    @property
    def active(self) -> bool:
        return self.state in ("raised", "acked")

    @property
    def shelved(self) -> bool:
        return self.state == "shelved"


@dataclass
class _Shelve:
    """A silence applied to an alarm point, with who, why and until when."""

    by: str
    reason: str
    until: float
    at: float
    key: str


@dataclass
class _Pending:
    condition: Condition
    ticks: int = 0


@dataclass
class AlarmEngine:
    model: TwinModel
    alarms: dict[str, Alarm] = field(default_factory=dict)
    _pending: dict[str, _Pending] = field(default_factory=dict)
    _active_by_key: dict[str, str] = field(default_factory=dict)
    #: Shelves are held against the alarm POINT, not the instance that was on
    #: screen when the operator shelved it. The reason to shelve is almost
    #: always a chattering alarm, and a chattering alarm clears and re-raises -
    #: so an instance-scoped shelve would be undone by the very behaviour it
    #: was meant to silence. Key matches `_active_by_key`.
    _shelved_keys: dict[str, "_Shelve"] = field(default_factory=dict)
    _ids = itertools.count(1)

    # --- evaluation ------------------------------------------------------

    def evaluate(self, readings: dict[str, Reading], now: float) -> list[Alarm]:
        """Fold readings into alarm state. Returns alarms that changed."""
        changed: list[Alarm] = []

        for tag_id, reading in readings.items():
            tag = self.model.tags.get(tag_id)
            if tag is None:
                continue
            key = f"tag:{tag_id}"
            # What is already raised on this point, so the deadband can hold it.
            raised_id = self._active_by_key.get(key)
            raised = self.alarms[raised_id].condition if raised_id else None
            condition = self._condition_for(tag, reading, raised)

            if condition is None:
                changed.extend(self._resolve(key, now))
                self._pending.pop(key, None)
                continue

            pending = self._pending.get(key)
            if pending is None or pending.condition != condition:
                pending = _Pending(condition)
                self._pending[key] = pending
            pending.ticks += 1

            existing_id = self._active_by_key.get(key)
            if existing_id and self.alarms[existing_id].condition == condition:
                self.alarms[existing_id].value = reading.value
                continue

            if pending.ticks < DEBOUNCE_TICKS:
                continue

            # Condition escalated (hi -> hi_hi): close the old, raise the new.
            changed.extend(self._resolve(key, now))
            alarm = self._raise(tag, reading, condition, now, key)
            changed.append(alarm)

        changed.extend(self._evaluate_redundancy(now))
        self._suppress_flood()
        return changed

    def _condition_for(self, tag, reading: Reading, active: Condition | None = None) -> Condition | None:
        """The condition this reading represents, with hysteresis on clearing.

        `active` is the condition already raised on this point, if any. It only
        ever holds an alarm UP: a value that has crossed back over a limit but
        not yet retreated past it by `DEADBAND` of the span keeps the alarm it
        already raised. Without that, a value resting on a limit clears and
        re-raises every few ticks and the panel becomes unreadable.

        Note this is deliberately one-directional. The deadband never delays
        raising and never suppresses an escalation - `hi` to `hi_hi` is decided
        by the raw comparison below, so a worsening condition is always reported
        immediately.
        """
        spec = tag.spec
        if reading.quality == "bad":
            return "bad_quality"

        if spec.kind == "status":
            if reading.value == 2.0:
                return "trip"
            if reading.value == 0.0 and tag.role != "fire_pump":
                return "stopped"
            return None

        limits = spec.thresholds
        value = reading.value
        if limits.hi_hi is not None and value >= limits.hi_hi:
            return "hi_hi"
        if limits.lo_lo is not None and value <= limits.lo_lo:
            return "lo_lo"
        if limits.hi is not None and value >= limits.hi:
            return "hi"
        if limits.lo is not None and value <= limits.lo:
            return "lo"

        # Inside every limit by the raw comparison. Hold the existing alarm if
        # the value has not cleared it by the deadband yet.
        if active in ("hi", "hi_hi", "lo", "lo_lo"):
            limit = {
                "hi_hi": limits.hi_hi,
                "hi": limits.hi,
                "lo": limits.lo,
                "lo_lo": limits.lo_lo,
            }.get(active)
            if limit is not None:
                low, high = spec.span
                margin = DEADBAND * abs(high - low)
                if active in ("hi", "hi_hi") and value > limit - margin:
                    return active
                if active in ("lo", "lo_lo") and value < limit + margin:
                    return active
        return None

    def _raise(self, tag, reading: Reading, condition: Condition, now: float, key: str) -> Alarm:
        spec = tag.spec
        limit = {
            "hi_hi": spec.thresholds.hi_hi,
            "hi": spec.thresholds.hi,
            "lo": spec.thresholds.lo,
            "lo_lo": spec.thresholds.lo_lo,
        }.get(condition)

        alarm = Alarm(
            id=f"A{next(self._ids):05d}",
            tag_id=tag.id,
            asset_uid=tag.asset_uid,
            asset_tag=tag.asset_tag,
            element_id=tag.element_id,
            system=tag.system,
            system_label=tag.system_label,
            level=tag.level,
            role=tag.role,
            component=tag.component,
            condition=condition,
            priority=_priority_for(tag, condition),
            message=_message_for(tag, condition, reading.value, limit),
            value=reading.value,
            limit=limit,
            unit=spec.unit,
            state="raised",
            raised_at=now,
        )
        self.alarms[alarm.id] = alarm
        self._active_by_key[key] = alarm.id

        # Born shelved if this point is still within an active shelve.
        shelve = self._shelved_keys.get(key)
        if shelve and now < shelve.until:
            alarm.state_before_shelve = alarm.state
            alarm.state = "shelved"
            alarm.shelved_at = shelve.at
            alarm.shelved_by = shelve.by
            alarm.shelve_reason = shelve.reason
            alarm.shelved_until = shelve.until
        return alarm

    def _resolve(self, key: str, now: float) -> list[Alarm]:
        alarm_id = self._active_by_key.pop(key, None)
        if alarm_id is None:
            return []
        alarm = self.alarms[alarm_id]
        if alarm.state == "cleared":
            return []
        alarm.state = "cleared"
        alarm.cleared_at = now
        return [alarm]

    # --- redundancy ------------------------------------------------------

    def _evaluate_redundancy(self, now: float) -> list[Alarm]:
        changed: list[Alarm] = []
        for group in self.model.groups.values():
            unavailable = 0
            for uid in group.members:
                status_tag = self._status_tag_for(uid)
                if status_tag is None:
                    continue
                if self._active_by_key.get(f"tag:{status_tag}"):
                    alarm = self.alarms[self._active_by_key[f"tag:{status_tag}"]]
                    if alarm.condition in ("trip", "stopped"):
                        unavailable += 1

            available = len(group.members) - unavailable
            key = f"group:{group.id}"
            if available < group.required:
                if self._active_by_key.get(key):
                    continue
                alarm = Alarm(
                    id=f"A{next(self._ids):05d}",
                    tag_id=None,
                    asset_uid=None,
                    asset_tag=group.label,
                    element_id=None,
                    system=group.system,
                    system_label=None,
                    level=None,
                    role=group.role,
                    component=None,
                    condition="redundancy",
                    priority="P2",
                    message=(
                        f"{group.label}: 가용 {available}대 / 필요 {group.required}대 "
                        f"— 이중화 여유 없음"
                    ),
                    value=float(available),
                    limit=float(group.required),
                    unit="대",
                    state="raised",
                    raised_at=now,
                )
                self.alarms[alarm.id] = alarm
                self._active_by_key[key] = alarm.id
                changed.append(alarm)
            else:
                changed.extend(self._resolve(key, now))
        return changed

    def _status_tag_for(self, uid: str) -> str | None:
        for tag_id in self.model.tags_by_asset.get(uid, []):
            if self.model.tags[tag_id].spec.kind == "status":
                return tag_id
        return None

    # --- flood suppression -----------------------------------------------

    def _suppress_flood(self) -> None:
        active = [a for a in self.alarms.values() if a.active]
        for alarm in active:
            alarm.root_cause_id = None
            alarm.derived_count = 0

        buckets: dict[tuple, list[Alarm]] = {}
        for alarm in active:
            if alarm.condition == "redundancy":
                continue  # a group alarm is its own story
            buckets.setdefault((alarm.system, alarm.component), []).append(alarm)

        for members in buckets.values():
            if len(members) < 2:
                continue
            root = _pick_root(members)
            for alarm in members:
                if alarm.id != root.id:
                    alarm.root_cause_id = root.id
            root.derived_count = len(members) - 1

    # --- operator actions ------------------------------------------------

    def acknowledge(self, alarm_id: str, who: str, now: float) -> Alarm | None:
        alarm = self.alarms.get(alarm_id)
        if alarm is None or alarm.state != "raised":
            return None
        alarm.state = "acked"
        alarm.acked_at = now
        alarm.acked_by = who
        return alarm

    def shelve(
        self, alarm_id: str, who: str, reason: str, duration_sec: float, now: float
    ) -> tuple[Alarm | None, str | None]:
        """Silence an alarm for a bounded time. Returns (alarm, refusal reason).

        Three refusals, all deliberate:
          * no reason - a shelve nobody can justify later is an unexplained gap
            in the record, and the reason is the only thing that makes it auditable
          * safety consequence - see UNSHELVABLE
          * unbounded or over-long duration - the whole hazard of shelving
        """
        alarm = self.alarms.get(alarm_id)
        if alarm is None:
            return None, "no such alarm"
        if not alarm.active:
            return None, "alarm is not active"
        if not reason or not reason.strip():
            return None, "a reason is required"

        tag = self.model.tags.get(alarm.tag_id) if alarm.tag_id else None
        consequence = tag.spec.consequence if tag else None
        if consequence in UNSHELVABLE:
            return None, (
                f"'{consequence}' 등급 경보는 보류할 수 없습니다. "
                f"인적 안전에 직결되는 경보를 침묵시키는 경로를 두지 않습니다."
            )

        if duration_sec <= 0:
            return None, "duration must be positive"
        if duration_sec > MAX_SHELVE_SEC:
            return None, f"duration exceeds the {MAX_SHELVE_SEC // 3600}h maximum"

        until = now + duration_sec
        alarm.state_before_shelve = alarm.state
        alarm.state = "shelved"
        alarm.shelved_at = now
        alarm.shelved_by = who
        alarm.shelve_reason = reason.strip()
        alarm.shelved_until = until

        # Also hold it against the point, so a chattering alarm that clears and
        # re-raises inside the window comes back already shelved.
        key = self._key_of(alarm_id)
        if key:
            self._shelved_keys[key] = _Shelve(
                by=who, reason=reason.strip(), until=until, at=now, key=key
            )
        return alarm, None

    def _key_of(self, alarm_id: str) -> str | None:
        for key, active_id in self._active_by_key.items():
            if active_id == alarm_id:
                return key
        return None

    def unshelve(self, alarm_id: str, now: float) -> Alarm | None:
        """Bring a shelved alarm back, by hand or on expiry."""
        alarm = self.alarms.get(alarm_id)
        if alarm is None or not alarm.shelved:
            return None
        # Lift the point-level silence too, or the next occurrence would be
        # born shelved again after the operator explicitly brought this one back.
        key = self._key_of(alarm_id)
        if key:
            self._shelved_keys.pop(key, None)
        alarm.state = alarm.state_before_shelve or "raised"
        alarm.state_before_shelve = None
        alarm.shelved_at = None
        alarm.shelved_by = None
        alarm.shelve_reason = None
        alarm.shelved_until = None
        return alarm

    def expire_shelves(self, now: float) -> list[Alarm]:
        """Return expired shelves to the active list. Called every tick.

        The point of a bounded shelve is that it ends by itself; relying on the
        operator to remember is the same as not bounding it.
        """
        for key, shelve in list(self._shelved_keys.items()):
            if now >= shelve.until:
                del self._shelved_keys[key]

        expired = []
        for alarm in list(self.alarms.values()):
            if alarm.shelved and alarm.shelved_until and now >= alarm.shelved_until:
                restored = self.unshelve(alarm.id, now)
                if restored:
                    expired.append(restored)
        return expired

    def shelved(self) -> list[Alarm]:
        return sorted(
            (a for a in self.alarms.values() if a.shelved),
            key=lambda a: a.shelved_until or 0,
        )

    def active(self) -> list[Alarm]:
        return sorted(
            (a for a in self.alarms.values() if a.active),
            key=lambda a: (_PRIORITY_ORDER[a.priority], a.root_cause_id is not None, -a.raised_at),
        )

    def history(self, limit: int = 200) -> list[Alarm]:
        return sorted(self.alarms.values(), key=lambda a: -a.raised_at)[:limit]

    def counts(self) -> dict[str, int]:
        # Shelved alarms are deliberately absent from the priority tallies -
        # that is what shelving is - but counted separately so the number of
        # silenced alarms is never invisible.
        tally = {
            "P1": 0, "P2": 0, "P3": 0, "acked": 0, "suppressed": 0,
            "shelved": sum(1 for a in self.alarms.values() if a.shelved),
        }
        for alarm in self.alarms.values():
            if not alarm.active:
                continue
            tally[alarm.priority] += 1
            if alarm.state == "acked":
                tally["acked"] += 1
            if alarm.root_cause_id:
                tally["suppressed"] += 1
        return tally


_PRIORITY_ORDER = {"P1": 0, "P2": 1, "P3": 2}

#: Equipment-state alarms are causes; everything else in the same region is an
#: effect. Within a class, the oldest one started it.
_ROOT_RANK = {"trip": 0, "stopped": 1, "bad_quality": 5}


def _pick_root(members: Iterable[Alarm]) -> Alarm:
    return min(
        members,
        key=lambda a: (
            _ROOT_RANK.get(a.condition, 3),
            _PRIORITY_ORDER[a.priority],
            a.raised_at,
        ),
    )


def _priority_for(tag, condition: Condition) -> Priority:
    consequence = tag.spec.consequence

    if condition == "bad_quality":
        # A dead sensor is not an excursion, but on a safety point it means you
        # are flying blind on something that can hurt someone.
        return "P2" if consequence == "safety" else "P3"

    if condition in ("trip", "stopped"):
        if consequence == "safety":
            return "P1"
        return "P2" if consequence in ("service", "redundancy") else "P3"

    # The low side outranks the high side on a safety point because what makes
    # these life-safety here is loss of supply: a fire main that falls below its
    # standing pressure is not protecting anything.
    if consequence == "safety":
        return "P1" if condition in ("hi_hi", "lo_lo", "lo") else "P2"

    if consequence == "service":
        return "P1" if condition in ("hi_hi", "lo_lo") else "P2"

    if consequence == "redundancy":
        return "P2" if condition in ("hi_hi", "lo_lo") else "P3"

    return "P3"


_CONDITION_TEXT = {
    "hi_hi": "상한상한 초과",
    "hi": "상한 초과",
    "lo": "하한 미달",
    "lo_lo": "하한하한 미달",
    "trip": "트립",
    "stopped": "정지",
    "bad_quality": "계측 불량",
}


def _message_for(tag, condition: Condition, value: float, limit: float | None) -> str:
    label = tag.spec.label
    unit = tag.spec.unit
    text = _CONDITION_TEXT.get(condition, condition)

    if condition in ("trip", "stopped"):
        return f"{tag.asset_tag} {text}"
    if condition == "bad_quality":
        return f"{tag.asset_tag} {label} {text}"
    if limit is None:
        return f"{tag.asset_tag} {label} {text} ({value:.1f}{unit})"
    return f"{tag.asset_tag} {label} {text} — {value:.1f}{unit} (한계 {limit:.1f}{unit})"
