"""Alarm engine behaviour, on hand-built state.

Driving the real simulator would make these tests slow and non-deterministic;
the questions here are about classification and grouping logic, which is pure.
"""

from __future__ import annotations

import pytest

from bimtwin_backend.alarms import DEBOUNCE_TICKS, AlarmEngine
from bimtwin_backend.model import RedundancyGroup, Tag, TwinModel
from bimtwin_backend.sources import Reading
from bimtwin_backend.tags import PointSpec, Thresholds


def make_tag(
    tag_id="1F-FAN-001-PT",
    kind="pressure",
    consequence="service",
    thresholds=Thresholds(lo=140, lo_lo=80),
    asset_uid="u1",
    component=1,
    system="EA",
    role="fan",
    nominal=250.0,
):
    spec = PointSpec(
        suffix=tag_id.rsplit("-", 1)[-1],
        label="덕트정압",
        unit="Pa",
        kind=kind,
        nominal=nominal,
        span=(0, 500),
        thresholds=thresholds,
        consequence=consequence,
    )
    return Tag(
        id=tag_id, spec=spec, asset_uid=asset_uid, asset_tag=tag_id.rsplit("-", 1)[0],
        element_id=1000, role=role, system=system, system_label=system, level="1F",
        component=component, has_geometry=True, family="fam", type_name="t",
        rated_kw=None, rated_flow=None,
    )


def make_model(tags) -> TwinModel:
    by_tag = {t.id: t for t in tags}
    tags_by_asset: dict[str, list[str]] = {}
    for t in tags:
        tags_by_asset.setdefault(t.asset_uid, []).append(t.id)
    return TwinModel(
        path=None, raw={}, assets_by_uid={t.asset_uid: {"uid": t.asset_uid} for t in tags},
        assets_by_tag={}, assets_by_element={}, tags=by_tag, tags_by_asset=tags_by_asset,
    )


def feed(engine, readings: dict[str, float], ticks=DEBOUNCE_TICKS, start=100.0, quality="good"):
    """Push the same values for `ticks` ticks, as the runtime does."""
    changed = []
    for i in range(ticks):
        batch = {
            tag_id: Reading(tag_id, value, quality, start + i)
            for tag_id, value in readings.items()
        }
        changed = engine.evaluate(batch, start + i)
    return changed


# --- debounce -------------------------------------------------------------


def test_single_tick_excursion_does_not_alarm():
    tag = make_tag()
    engine = AlarmEngine(model=make_model([tag]))
    feed(engine, {tag.id: 50.0}, ticks=DEBOUNCE_TICKS - 1)
    assert engine.active() == []


def test_sustained_excursion_alarms():
    tag = make_tag()
    engine = AlarmEngine(model=make_model([tag]))
    feed(engine, {tag.id: 50.0})
    active = engine.active()
    assert len(active) == 1
    assert active[0].condition == "lo_lo"


def test_returning_to_normal_clears():
    tag = make_tag()
    engine = AlarmEngine(model=make_model([tag]))
    feed(engine, {tag.id: 50.0})
    assert len(engine.active()) == 1
    feed(engine, {tag.id: 250.0}, start=200.0)
    assert engine.active() == []


def test_escalation_replaces_the_lower_alarm():
    tag = make_tag()
    engine = AlarmEngine(model=make_model([tag]))
    feed(engine, {tag.id: 130.0})          # lo
    assert engine.active()[0].condition == "lo"
    feed(engine, {tag.id: 50.0}, start=200.0)  # lo_lo
    active = engine.active()
    assert len(active) == 1
    assert active[0].condition == "lo_lo"


# --- deadband -------------------------------------------------------------
#
# DEADBAND existed as a constant for a long time without being read by anything,
# while FRD FR-7.4 ("알람이 깜빡이지 않는다") claimed it was what implemented
# anti-chatter. These pin the behaviour so the claim and the code agree.


def test_an_alarm_holds_until_the_value_clears_the_limit_by_the_deadband():
    """A value resting on a limit must not chatter.

    span is (0, 500) and DEADBAND is 2%, so the value has to climb 10 Pa back
    over the `lo` limit of 140 before the alarm is allowed to clear.
    """
    tag = make_tag()
    engine = AlarmEngine(model=make_model([tag]))

    feed(engine, {tag.id: 130.0})
    assert engine.active()[0].condition == "lo"

    # Back over the limit, but only just - still inside the deadband.
    feed(engine, {tag.id: 145.0}, start=200.0)
    assert [a.condition for a in engine.active()] == ["lo"], "cleared too eagerly"

    # Clear of the limit by more than the deadband.
    feed(engine, {tag.id: 155.0}, start=300.0)
    assert engine.active() == []


def test_the_deadband_never_delays_raising():
    """Hysteresis holds an alarm up; it must not hold one down."""
    tag = make_tag()
    engine = AlarmEngine(model=make_model([tag]))
    # 139 is one unit past the limit, far inside the 10-unit deadband.
    feed(engine, {tag.id: 139.0})
    assert engine.active()[0].condition == "lo"


def test_an_escalation_is_reported_immediately():
    """hi -> hi_hi must not wait for any deadband."""
    tag = make_tag()
    engine = AlarmEngine(model=make_model([tag]))

    feed(engine, {tag.id: 130.0})
    assert engine.active()[0].condition == "lo"

    feed(engine, {tag.id: 70.0}, start=200.0)
    assert engine.active()[0].condition == "lo_lo"


# --- priority -------------------------------------------------------------


@pytest.mark.parametrize(
    "consequence,condition_value,expected",
    [
        # `safety` is now spent only where people are actually at risk - the
        # fire main. It is still P1 on the low side, which is the direction that
        # means loss of protection.
        ("safety", 50.0, "P1"),
        ("service", 50.0, "P1"),   # lo_lo: the building stopped delivering
        ("service", 130.0, "P2"),  # lo: degraded, still delivering
        ("advisory", 50.0, "P3"),
    ],
)
def test_priority_follows_consequence_not_magnitude(consequence, condition_value, expected):
    tag = make_tag(consequence=consequence)
    engine = AlarmEngine(model=make_model([tag]))
    feed(engine, {tag.id: condition_value})
    assert engine.active()[0].priority == expected


def test_trip_on_a_safety_point_is_p1():
    tag = make_tag(tag_id="1F-FAN-001-XS", kind="status", consequence="safety",
                   thresholds=Thresholds())
    engine = AlarmEngine(model=make_model([tag]))
    feed(engine, {tag.id: 2.0})
    assert engine.active()[0].condition == "trip"
    assert engine.active()[0].priority == "P1"


def test_bad_quality_is_not_a_process_excursion():
    # A dead sensor means you cannot see, not that the process is out of limits.
    tag = make_tag(consequence="process")
    engine = AlarmEngine(model=make_model([tag]))
    feed(engine, {tag.id: 250.0}, quality="bad")
    alarm = engine.active()[0]
    assert alarm.condition == "bad_quality"
    assert alarm.priority != "P1"


def test_bad_quality_outranks_a_limit_check():
    # Never alarm on the value of a sensor known to be broken.
    tag = make_tag()
    engine = AlarmEngine(model=make_model([tag]))
    feed(engine, {tag.id: 10.0}, quality="bad")
    assert engine.active()[0].condition == "bad_quality"


def test_a_stopped_fire_pump_is_not_an_alarm():
    # Fire pumps rest until called; "stopped" is their normal state.
    tag = make_tag(tag_id="1F-PF-001-XS", kind="status", role="fire_pump",
                   thresholds=Thresholds())
    engine = AlarmEngine(model=make_model([tag]))
    feed(engine, {tag.id: 0.0})
    assert engine.active() == []


# --- flood suppression ----------------------------------------------------


def test_correlated_alarms_group_under_the_equipment_state():
    status = make_tag(tag_id="1F-FAN-001-XS", kind="status", thresholds=Thresholds())
    pressure = make_tag(tag_id="1F-FAN-001-PT")
    flow = make_tag(tag_id="1F-FAN-001-FT", kind="flow",
                    thresholds=Thresholds(lo=165, lo_lo=90))
    engine = AlarmEngine(model=make_model([status, pressure, flow]))

    feed(engine, {status.id: 0.0, pressure.id: 0.0, flow.id: 0.0})

    active = engine.active()
    roots = [a for a in active if a.root_cause_id is None]
    derived = [a for a in active if a.root_cause_id is not None]
    assert len(roots) == 1
    assert roots[0].condition == "stopped"       # the cause, not an effect
    assert len(derived) == 2
    assert roots[0].derived_count == 2
    assert all(d.root_cause_id == roots[0].id for d in derived)


def test_alarms_in_different_systems_are_not_grouped():
    a = make_tag(tag_id="1F-FAN-001-PT", system="EA", component=1, asset_uid="u1")
    b = make_tag(tag_id="1F-FAN-002-PT", system="SA", component=2, asset_uid="u2")
    engine = AlarmEngine(model=make_model([a, b]))
    feed(engine, {a.id: 10.0, b.id: 10.0})
    assert all(alarm.root_cause_id is None for alarm in engine.active())


def test_a_lone_alarm_is_never_marked_derived():
    tag = make_tag()
    engine = AlarmEngine(model=make_model([tag]))
    feed(engine, {tag.id: 50.0})
    assert engine.active()[0].root_cause_id is None


# --- redundancy -----------------------------------------------------------


def _pool_model(count: int, required: int) -> TwinModel:
    tags = [
        make_tag(tag_id=f"CH-{i:03d}-XS", kind="status", asset_uid=f"u{i}",
                 thresholds=Thresholds(), role="heat_source", system="HYD")
        for i in range(count)
    ]
    model = make_model(tags)
    model.groups["heat_source:HYD"] = RedundancyGroup(
        id="heat_source:HYD", label="열원 풀", role="heat_source", system="HYD",
        members=[t.asset_uid for t in tags], required=required,
    )
    return model


def test_losing_a_spare_does_not_raise_a_redundancy_alarm():
    model = _pool_model(count=4, required=3)
    engine = AlarmEngine(model=model)
    tags = list(model.tags)
    feed(engine, {tags[0]: 2.0, **{t: 1.0 for t in tags[1:]}})
    assert not any(a.condition == "redundancy" for a in engine.active())


def test_losing_more_than_the_spare_raises_it():
    model = _pool_model(count=4, required=3)
    engine = AlarmEngine(model=model)
    tags = list(model.tags)
    feed(engine, {tags[0]: 2.0, tags[1]: 2.0, **{t: 1.0 for t in tags[2:]}})
    redundancy = [a for a in engine.active() if a.condition == "redundancy"]
    assert len(redundancy) == 1
    assert redundancy[0].priority == "P2"
    assert "가용 2대" in redundancy[0].message


def test_redundancy_alarm_clears_when_units_return():
    model = _pool_model(count=4, required=3)
    engine = AlarmEngine(model=model)
    tags = list(model.tags)
    feed(engine, {tags[0]: 2.0, tags[1]: 2.0, **{t: 1.0 for t in tags[2:]}})
    assert any(a.condition == "redundancy" for a in engine.active())
    feed(engine, {t: 1.0 for t in tags}, start=500.0)
    assert not any(a.condition == "redundancy" for a in engine.active())


# --- acknowledge ----------------------------------------------------------


def test_acknowledge_once_only():
    tag = make_tag()
    engine = AlarmEngine(model=make_model([tag]))
    feed(engine, {tag.id: 50.0})
    alarm_id = engine.active()[0].id
    assert engine.acknowledge(alarm_id, "jjy", 300.0) is not None
    assert engine.acknowledge(alarm_id, "jjy", 301.0) is None


def test_acknowledged_alarm_stays_active():
    # Acknowledging says "I have seen it", not "it went away".
    tag = make_tag()
    engine = AlarmEngine(model=make_model([tag]))
    feed(engine, {tag.id: 50.0})
    engine.acknowledge(engine.active()[0].id, "jjy", 300.0)
    assert len(engine.active()) == 1
    assert engine.counts()["acked"] == 1


def test_active_list_is_ordered_by_priority():
    high = make_tag(tag_id="A-PT", consequence="safety", asset_uid="u1", component=1)
    low = make_tag(tag_id="B-PT", consequence="advisory", asset_uid="u2", component=2)
    engine = AlarmEngine(model=make_model([high, low]))
    feed(engine, {high.id: 50.0, low.id: 50.0})
    assert [a.priority for a in engine.active()] == ["P1", "P3"]
