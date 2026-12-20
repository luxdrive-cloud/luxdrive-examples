"""FR-7.12 — alarm shelving.

Shelving is the one operator action that makes an alarm stop telling you about a
real condition, so almost all of this file is about the refusals and the expiry.
An unbounded or unexplained shelve is the failure ISA-18.2 is written about: an
alarm silenced "for now" and forgotten is indistinguishable from one that was
never configured.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pytest

from bimtwin_backend.alarms import MAX_SHELVE_SEC, AlarmEngine
from bimtwin_backend.sources import Reading
from bimtwin_backend.tags import PointSpec, Thresholds


@dataclass
class FakeTag:
    id: str
    spec: PointSpec
    asset_uid: str = "u1"
    asset_tag: str = "1F-EQ-001"
    element_id: int | None = 1
    role: str = "fan"
    system: str | None = "EXH"
    system_label: str | None = "배기"
    level: str | None = "1F"
    component: int | None = 0
    has_geometry: bool = True
    family: str | None = None
    type_name: str | None = None
    rated_kw: float | None = None
    rated_flow: float | None = None


@dataclass
class FakeModel:
    tags: dict = field(default_factory=dict)
    tags_by_asset: dict = field(default_factory=dict)
    assets_by_uid: dict = field(default_factory=dict)
    groups: dict = field(default_factory=dict)


def engine(consequence="process"):
    spec = PointSpec(
        "PT", "덕트정압", "Pa", "pressure", 250, (0, 500),
        Thresholds(lo=140, lo_lo=80), consequence=consequence,
    )
    tag = FakeTag(id="1F-EQ-001-PT", spec=spec)
    model = FakeModel(tags={tag.id: tag}, tags_by_asset={"u1": [tag.id]})
    return AlarmEngine(model=model), tag


def raise_alarm(eng, tag, value=100.0, t0=1000.0):
    """Drive the debounce until the alarm actually exists."""
    for i in range(6):
        eng.evaluate({tag.id: Reading(tag.id, value, "good", t0 + i)}, t0 + i)
    active = eng.active()
    assert active, "expected the condition to have raised an alarm"
    return active[0]


# --- the refusals ---------------------------------------------------------


def test_a_shelve_without_a_reason_is_refused():
    # The reason is the only thing that makes a silence auditable afterwards.
    eng, tag = engine()
    alarm = raise_alarm(eng, tag)
    result, refusal = eng.shelve(alarm.id, "operator", "", 600, 1100.0)
    assert result is None
    assert "reason" in refusal
    assert alarm.state != "shelved"


def test_a_whitespace_reason_is_refused():
    eng, tag = engine()
    alarm = raise_alarm(eng, tag)
    _, refusal = eng.shelve(alarm.id, "operator", "   ", 600, 1100.0)
    assert refusal is not None


def test_a_safety_alarm_cannot_be_shelved():
    # Loss of exhaust is a personnel-safety event. Offering a path to silence
    # it is exactly what PRD 4.3 exists to prevent.
    eng, tag = engine(consequence="safety")
    alarm = raise_alarm(eng, tag)
    result, refusal = eng.shelve(alarm.id, "operator", "정비 중", 600, 1100.0)
    assert result is None
    assert "safety" in refusal
    assert alarm.state != "shelved"


def test_an_unbounded_shelve_is_refused():
    eng, tag = engine()
    alarm = raise_alarm(eng, tag)
    assert eng.shelve(alarm.id, "operator", "r", 0, 1100.0)[1] is not None
    assert eng.shelve(alarm.id, "operator", "r", -1, 1100.0)[1] is not None


def test_a_shelve_longer_than_one_shift_is_refused():
    eng, tag = engine()
    alarm = raise_alarm(eng, tag)
    _, refusal = eng.shelve(alarm.id, "operator", "r", MAX_SHELVE_SEC + 1, 1100.0)
    assert "maximum" in refusal
    # The boundary itself is allowed.
    assert eng.shelve(alarm.id, "operator", "r", MAX_SHELVE_SEC, 1100.0)[1] is None


def test_an_inactive_alarm_cannot_be_shelved():
    eng, tag = engine()
    alarm = raise_alarm(eng, tag)
    alarm.state = "cleared"
    assert eng.shelve(alarm.id, "operator", "r", 600, 1100.0)[1] is not None


# --- what a shelve does ---------------------------------------------------


def test_shelving_records_who_why_and_until_when():
    eng, tag = engine()
    alarm = raise_alarm(eng, tag)
    shelved, refusal = eng.shelve(alarm.id, "hong", "필터 교체 중", 600, 1100.0)
    assert refusal is None
    assert shelved.state == "shelved"
    assert shelved.shelved_by == "hong"
    assert shelved.shelve_reason == "필터 교체 중"
    assert shelved.shelved_until == 1700.0


def test_a_shelved_alarm_drops_out_of_the_priority_counts():
    eng, tag = engine()
    alarm = raise_alarm(eng, tag)
    before = eng.counts()
    assert before["P1"] + before["P2"] + before["P3"] == 1

    eng.shelve(alarm.id, "operator", "r", 600, 1100.0)
    after = eng.counts()
    assert after["P1"] + after["P2"] + after["P3"] == 0
    # ...but is never invisible.
    assert after["shelved"] == 1
    assert eng.shelved() and eng.shelved()[0].id == alarm.id


def test_a_shelved_alarm_is_not_in_the_active_list():
    eng, tag = engine()
    alarm = raise_alarm(eng, tag)
    eng.shelve(alarm.id, "operator", "r", 600, 1100.0)
    assert [a.id for a in eng.active()] == []


# --- expiry ---------------------------------------------------------------


def test_a_shelve_expires_by_itself():
    # The whole point of bounding it: relying on the operator to remember is
    # the same as not bounding it.
    eng, tag = engine()
    alarm = raise_alarm(eng, tag)
    eng.shelve(alarm.id, "operator", "r", 600, 1100.0)

    assert eng.expire_shelves(1699.0) == []
    assert alarm.state == "shelved"

    expired = eng.expire_shelves(1700.0)
    assert [a.id for a in expired] == [alarm.id]
    assert alarm.state == "raised"
    assert alarm.shelve_reason is None


def test_expiry_returns_an_acked_alarm_to_acked_not_raised():
    # Shelving an acknowledged alarm must not un-acknowledge it on the way back.
    eng, tag = engine()
    alarm = raise_alarm(eng, tag)
    eng.acknowledge(alarm.id, "operator", 1050.0)
    assert alarm.state == "acked"

    eng.shelve(alarm.id, "operator", "r", 600, 1100.0)
    eng.expire_shelves(1700.0)
    assert alarm.state == "acked"


def test_unshelving_by_hand_brings_it_straight_back():
    eng, tag = engine()
    alarm = raise_alarm(eng, tag)
    eng.shelve(alarm.id, "operator", "r", 600, 1100.0)
    assert eng.unshelve(alarm.id, 1200.0).state == "raised"
    assert eng.counts()["shelved"] == 0


# --- the case shelving actually exists for -------------------------------


def test_a_chattering_alarm_stays_shelved_across_occurrences():
    """The reason anyone shelves anything.

    A nuisance alarm clears and re-raises. If the shelve were scoped to the
    instance on screen when the operator pressed the button, the next cycle
    would bring it straight back - defeated by exactly the behaviour it was
    meant to silence. So the silence is held against the alarm point.
    """
    eng, tag = engine()
    alarm = raise_alarm(eng, tag, value=100.0, t0=1000.0)
    eng.shelve(alarm.id, "operator", "채터링", 600, 1100.0)

    # Condition clears...
    for i in range(4):
        eng.evaluate({tag.id: Reading(tag.id, 260.0, "good", 1110.0 + i)}, 1110.0 + i)
    assert alarm.state == "cleared"

    # ...and comes straight back, still inside the shelve window.
    for i in range(6):
        eng.evaluate({tag.id: Reading(tag.id, 100.0, "good", 1120.0 + i)}, 1120.0 + i)

    fresh = [a for a in eng.alarms.values() if a.id != alarm.id and a.shelved]
    assert fresh, "the new occurrence should have been born shelved"
    assert fresh[0].shelve_reason == "채터링"
    assert eng.counts()["P1"] + eng.counts()["P2"] + eng.counts()["P3"] == 0


def test_after_the_window_the_point_alarms_again():
    eng, tag = engine()
    alarm = raise_alarm(eng, tag, t0=1000.0)
    eng.shelve(alarm.id, "operator", "채터링", 600, 1100.0)
    eng.expire_shelves(1700.0)

    for i in range(4):
        eng.evaluate({tag.id: Reading(tag.id, 260.0, "good", 1710.0 + i)}, 1710.0 + i)
    for i in range(6):
        eng.evaluate({tag.id: Reading(tag.id, 100.0, "good", 1720.0 + i)}, 1720.0 + i)

    assert any(a.state == "raised" for a in eng.alarms.values())


def test_unshelving_by_hand_also_lifts_the_point_silence():
    # Otherwise the operator brings one back and the next occurrence is
    # silenced again, with no obvious reason why.
    eng, tag = engine()
    alarm = raise_alarm(eng, tag, t0=1000.0)
    eng.shelve(alarm.id, "operator", "r", 600, 1100.0)
    eng.unshelve(alarm.id, 1150.0)

    for i in range(4):
        eng.evaluate({tag.id: Reading(tag.id, 260.0, "good", 1160.0 + i)}, 1160.0 + i)
    for i in range(6):
        eng.evaluate({tag.id: Reading(tag.id, 100.0, "good", 1170.0 + i)}, 1170.0 + i)

    assert not any(a.shelved for a in eng.alarms.values())
