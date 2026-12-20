"""Tests for S2 timing: time to threshold (FR-8.8) and ride-through (FR-8.7).

These numbers end up in front of somebody deciding whether to run. The tests
pin down both the arithmetic and, just as importantly, the refusals - when the
data cannot support a deadline, the answer must be no answer rather than a
confident one.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

import pytest

from bimtwin_backend import capacities
from bimtwin_backend.forecast import (
    MAX_ETA_SEC,
    TREND_MIN_SAMPLES,
    projections,
    ride_through,
)
from bimtwin_backend.tags import PointSpec, Thresholds


@dataclass
class FakeReading:
    value: float
    quality: str = "good"


@dataclass
class FakeTag:
    id: str
    spec: PointSpec
    asset_uid: str
    asset_tag: str
    element_id: int | None = 1
    role: str = "terminal_unit"
    system: str | None = "HYD"
    system_label: str | None = "냉온수"
    rated_kw: float | None = None


@dataclass
class FakeGroup:
    members: list[str]
    required: int

    @property
    def spare_count(self) -> int:
        return len(self.members) - self.required


@dataclass
class FakeModel:
    tags: dict = field(default_factory=dict)
    tags_by_asset: dict = field(default_factory=dict)
    assets_by_uid: dict = field(default_factory=dict)
    groups: dict = field(default_factory=dict)


def temp_tag(tag_id, uid, asset_tag, hi=20.8, hi_hi=22.0, rated=None, role="terminal_unit"):
    return FakeTag(
        id=tag_id,
        spec=PointSpec("TE", "급기온도", "°C", "temperature", 20.0, (10, 35),
                       Thresholds(hi=hi, hi_hi=hi_hi)),
        asset_uid=uid, asset_tag=asset_tag, role=role, rated_kw=rated,
    )


def trend_model(values, hi=20.8):
    """One temperature tag with `values` in its history, newest last."""
    tag = temp_tag("TU-1-TE", "u-load", "1F-TU-001", hi=hi)
    model = FakeModel(tags={"TU-1-TE": tag}, tags_by_asset={"u-load": ["TU-1-TE"]})
    history = {"TU-1-TE": deque((float(i), v) for i, v in enumerate(values))}
    latest = {"TU-1-TE": FakeReading(values[-1])}
    return model, history, latest


# --- time to threshold ----------------------------------------------------


def test_eta_is_distance_to_limit_over_the_measured_rate():
    # Ends at 20.0 rising 0.01 C/s, limit 20.8 => 80 s left from the last sample.
    # The ramp has to END below the limit: a series that already crossed `hi`
    # is correctly forecast against `hi_hi` instead.
    values = [16.01 + 0.01 * i for i in range(400)]
    model, history, latest = trend_model(values)
    out = projections(model, history, latest)
    assert len(out) == 1
    assert out[0]["limitKind"] == "hi"
    assert out[0]["etaSec"] == pytest.approx(80, abs=2)
    assert out[0]["ratePerMin"] == pytest.approx(0.6, rel=1e-3)
    assert out[0]["basis"] == "measured"


def test_a_steady_value_produces_no_forecast():
    model, history, latest = trend_model([20.0] * 200)
    assert projections(model, history, latest) == []


def test_noise_without_a_trend_is_refused():
    # Alternating values: slope near zero, R2 near zero. Extrapolating this
    # would invent a deadline out of sensor noise.
    values = [20.0 + (0.3 if i % 2 else -0.3) for i in range(400)]
    model, history, latest = trend_model(values)
    assert projections(model, history, latest) == []


def test_a_weak_trend_below_the_r2_floor_is_refused():
    # A real but tiny slope buried in large noise.
    values = [20.0 + 0.0005 * i + (0.5 if i % 2 else -0.5) for i in range(400)]
    model, history, latest = trend_model(values)
    assert projections(model, history, latest) == []


def test_a_value_moving_away_from_the_limit_is_not_reported():
    values = [25.0 - 0.01 * i for i in range(400)]
    model, history, latest = trend_model(values)
    # Falling, and there is no lo threshold on this tag.
    assert projections(model, history, latest) == []


def test_too_little_history_produces_no_forecast():
    """Short history cannot tell a ramp from one edge of a cycle.

    Measured on a fresh backend: 43 spurious projections at 150 samples, 0 once
    the buffer spanned several sump cycles.
    """
    values = [20.0 + 0.01 * i for i in range(TREND_MIN_SAMPLES - 1)]
    model, history, latest = trend_model(values)
    assert projections(model, history, latest) == []


def test_an_eta_beyond_the_horizon_is_not_reported():
    # Creeping so slowly that the limit is hours away: a linear extrapolation
    # of a building temperature that far out is numerology.
    values = [20.0 + 0.00001 * i for i in range(400)]
    model, history, latest = trend_model(values, hi=20.8)
    out = projections(model, history, latest)
    assert out == [] or out[0]["etaSec"] <= MAX_ETA_SEC


def test_a_bad_sensor_produces_no_forecast():
    values = [20.0 + 0.01 * i for i in range(400)]
    model, history, latest = trend_model(values)
    latest["TU-1-TE"] = FakeReading(values[-1], quality="bad")
    assert projections(model, history, latest) == []


def test_the_nearer_limit_wins():
    values = [16.01 + 0.01 * i for i in range(400)]
    model, history, latest = trend_model(values)
    out = projections(model, history, latest)
    assert out[0]["limitKind"] == "hi"      # not hi_hi


# --- ride-through ---------------------------------------------------------


def chiller_model(load=65.0, rated=45.0, load_temp=20.0, hi=20.8, spares=0, serves=True):
    src_uid, load_uid = "u-src", "u-load"
    tags = {
        "CH-1-XS": FakeTag("CH-1-XS", PointSpec("XS", "운전상태", "", "status", 1, (0, 2)),
                           src_uid, "PHF-CH-001", role="heat_source", rated_kw=rated),
        "CH-1-YQ": FakeTag("CH-1-YQ", PointSpec("YQ", "부하율", "%", "load", 65, (0, 110)),
                           src_uid, "PHF-CH-001", role="heat_source", rated_kw=rated),
        "TU-1-TE": temp_tag("TU-1-TE", load_uid, "1F-TU-001", hi=hi),
    }
    model = FakeModel(
        tags=tags,
        tags_by_asset={src_uid: ["CH-1-XS", "CH-1-YQ"], load_uid: ["TU-1-TE"]},
        assets_by_uid={
            src_uid: {
                "uid": src_uid, "tag": "PHF-CH-001", "elementId": 1,
                "role": "heat_source", "isSource": True,
                "system": "HYD", "systemLabel": "냉온수",
                "serves": [load_uid] if serves else [],
            },
            load_uid: {"uid": load_uid, "tag": "1F-TU-001", "role": "terminal_unit"},
        },
    )
    latest = {
        "CH-1-XS": FakeReading(1.0),
        "CH-1-YQ": FakeReading(load),
        "TU-1-TE": FakeReading(load_temp),
    }
    groups = [FakeGroup(members=[src_uid], required=1 - spares)] if spares >= 0 else []
    return model, latest, groups


def test_hold_time_is_capacitance_times_margin_over_duty():
    model, latest, groups = chiller_model(load=65.0, rated=45.0, load_temp=20.0, hi=20.8)
    row = ride_through(model, latest, groups)[0]
    duty = 45.0 * 0.65
    capacitance = capacities.zone_capacitance_kj_k(45.0)
    assert row["dutyKw"] == pytest.approx(duty, rel=1e-3)
    assert row["holdSec"] == pytest.approx(capacitance * 0.8 / duty, rel=1e-2)
    assert row["basis"] == "assumed"


def test_a_warmer_space_has_less_time():
    cold = ride_through(*chiller_model(load_temp=20.0))[0]
    warm = ride_through(*chiller_model(load_temp=20.6))[0]
    assert warm["holdSec"] < cold["holdSec"]
    assert warm["marginK"] == pytest.approx(0.2, abs=0.01)


def test_a_heavier_duty_has_less_time():
    light = ride_through(*chiller_model(load=40.0))[0]
    heavy = ride_through(*chiller_model(load=95.0))[0]
    assert heavy["holdSec"] < light["holdSec"]


def test_the_tightest_load_sets_the_deadline():
    # Two loads, one already warm. The ride-through ends when the FIRST one
    # runs out of margin, not at an average.
    model, latest, groups = chiller_model()
    model.tags["TU-2-TE"] = temp_tag("TU-2-TE", "u-load2", "1F-TU-002")
    model.tags_by_asset["u-load2"] = ["TU-2-TE"]
    model.assets_by_uid["u-src"]["serves"].append("u-load2")
    latest["TU-2-TE"] = FakeReading(20.7)          # only 0.1 K left
    row = ride_through(model, latest, groups)[0]
    assert row["marginK"] == pytest.approx(0.1, abs=0.01)
    assert row["limitTag"] == "TU-2-TE"


def test_no_instrumented_load_means_no_deadline_not_a_guess():
    model, latest, groups = chiller_model(serves=False)
    row = ride_through(model, latest, groups)[0]
    assert row["holdSec"] is None
    assert row["verdict"]["code"] == "unknown"


def test_a_stopped_source_is_not_forecast():
    model, latest, groups = chiller_model()
    latest["CH-1-XS"] = FakeReading(0.0)
    assert ride_through(model, latest, groups) == []


# --- the verdict, which is the part an operator reads ---------------------


def test_without_a_spare_the_hold_time_is_the_deadline():
    model, latest, groups = chiller_model(spares=0)
    row = ride_through(model, latest, groups)[0]
    assert row["spares"] == 0
    assert row["verdict"]["code"] == "no_spare"


def test_a_spare_that_starts_in_time_covers_the_loss():
    model, latest, groups = chiller_model(spares=1, load_temp=20.0)
    row = ride_through(model, latest, groups)[0]
    assert row["spares"] == 1
    assert row["holdSec"] > capacities.value("source_restart_sec")
    assert row["verdict"]["code"] == "covered"


def test_a_spare_that_cannot_start_in_time_is_still_a_problem():
    # Margin almost gone: the spare exists but the restart does not fit.
    model, latest, groups = chiller_model(spares=1, load_temp=20.79, load=100.0)
    row = ride_through(model, latest, groups)[0]
    assert row["holdSec"] < capacities.value("source_restart_sec")
    assert row["verdict"]["code"] == "tight"


# --- the assumptions themselves -------------------------------------------


def test_every_assumption_ships_its_basis():
    # The whole point of the D-4 file: a number acted on under time pressure
    # must be traceable to why it has that value.
    manifest = capacities.manifest()
    assert manifest
    for item in manifest:
        assert item["assumed"] is True
        assert item["basis"].strip()
        assert item["label"].strip()


def test_served_area_follows_the_declared_density():
    assert capacities.served_area_m2(45.0) == pytest.approx(
        45.0 / capacities.value("cooling_density_kw_m2")
    )


def test_a_cycling_signal_is_not_forecast():
    """A sump fills and is pumped down, forever.

    Any single rising edge extrapolates to the high-level limit with R² of 1.0,
    and the forecast is literally true and operationally worthless: the pump
    empties it first. On the live model these produced most of the projections
    and not one of them meant anything.
    """
    sawtooth = []
    for _ in range(6):
        sawtooth.extend(40.0 + 0.5 * i for i in range(50))   # fill
        sawtooth.extend([35.0] * 5)                           # pumped down
    model, history, latest = trend_model(sawtooth, hi=80.0)
    assert projections(model, history, latest) == []


def test_a_genuine_ramp_with_noise_still_forecasts():
    # The cycle filter must not eat a real trend that happens to be jittery.
    values = [16.0 + 0.01 * i + (0.02 if i % 3 else -0.02) for i in range(400)]
    model, history, latest = trend_model(values)
    out = projections(model, history, latest)
    assert len(out) == 1
    assert out[0]["limitKind"] == "hi"


def test_a_ramp_that_reverses_once_is_still_forecast():
    # One correction is not a cycle; equipment overshoots and settles.
    values = [18.0 + 0.02 * i for i in range(150)]
    values += [values[-1] - 0.01 * i for i in range(40)]
    values += [values[-1] + 0.02 * i for i in range(180)]
    model, history, latest = trend_model(values, hi=max(values) + 0.5)
    assert len(projections(model, history, latest)) == 1
