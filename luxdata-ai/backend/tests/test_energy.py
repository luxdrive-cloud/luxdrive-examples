"""Tests for S4 energy accounting and efficiency drift.

Hand-built models with known answers. The arithmetic matters: a dashboard that
reports kWh is believed, so an integration bug here is invisible and expensive.
"""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from bimtwin_backend.energy import (
    BASELINE_WARMUP,
    DRIFT_PCT,
    EnergyLedger,
)
from bimtwin_backend.tags import PointSpec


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
    element_id: int | None
    role: str
    system: str | None
    system_label: str | None
    level: str | None
    rated_kw: float | None


class FakeModel:
    def __init__(self, assets):
        """assets: {uid: (tag, role, rated_kw, system, [point ids])}"""
        self.tags = {}
        self.tags_by_asset = {}
        for uid, (asset_tag, role, rated_kw, system, points) in assets.items():
            ids = []
            for point in points:
                tag_id = f"{asset_tag}-{point}"
                self.tags[tag_id] = FakeTag(
                    id=tag_id,
                    spec=PointSpec(point, point, "", "power", 0, (0, 100)),
                    asset_uid=uid,
                    asset_tag=asset_tag,
                    element_id=1,
                    role=role,
                    system=system,
                    system_label=system,
                    level="1F",
                    rated_kw=rated_kw,
                )
                ids.append(tag_id)
            self.tags_by_asset[uid] = ids


def ledger(assets, floor_area_m2=None, rooms_counted=None):
    model = FakeModel(assets)
    # Gross floor area arrives with the architectural model. None reproduces
    # every build before three documents existed.
    model.floor_area_m2 = floor_area_m2
    model.rooms = (
        {"counts": {"placed": rooms_counted}} if rooms_counted is not None else None
    )
    return EnergyLedger(model)


CHILLER = {"u1": ("1F-CH-001", "heat_source", 100.0, "HYD", ["XS", "YQ", "JT"])}
FAN = {"u1": ("1F-FAN-001", "fan", None, "EA", ["XS", "FT", "JT"])}


def readings(**kv):
    return {k: FakeReading(v) for k, v in kv.items()}


# --- accounting -----------------------------------------------------------


def test_kwh_integrates_power_over_time():
    led = ledger(CHILLER)
    # 60 kW held for one hour, fed as 60 ticks of one minute.
    for _ in range(60):
        led.observe(
            readings(**{"1F-CH-001-XS": 1, "1F-CH-001-YQ": 60, "1F-CH-001-JT": 60.0}),
            dt=60.0,
        )
    assert led.assets["u1"].kwh == pytest.approx(60.0, rel=1e-6)
    assert led.elapsed_sec == pytest.approx(3600.0)


def test_zero_dt_is_ignored():
    led = ledger(CHILLER)
    led.observe(readings(**{"1F-CH-001-JT": 60.0}), dt=0.0)
    assert led.assets["u1"].kwh == 0.0


def test_a_stopped_asset_still_accounts_its_standby_draw():
    led = ledger(CHILLER)
    led.observe(readings(**{"1F-CH-001-XS": 0, "1F-CH-001-JT": 0.4}), dt=3600.0)
    assert led.assets["u1"].kwh == pytest.approx(0.4)
    assert led.assets["u1"].running is False


def test_missing_power_point_does_not_crash_or_accumulate():
    led = ledger({"u1": ("1F-HRV-001", "heat_recovery_ventilator", None, "EA", ["XS", "YQ"])})
    led.observe(readings(**{"1F-HRV-001-XS": 1, "1F-HRV-001-YQ": 70}), dt=60.0)
    assert led.assets["u1"].kwh == 0.0


# --- coefficient of performance -------------------------------------------


def test_cop_is_thermal_duty_over_electrical_input():
    led = ledger(CHILLER)
    # 100 kW nameplate at 50% load = 50 kW thermal, drawing 12.5 kW => COP 4.
    led.observe(
        readings(**{"1F-CH-001-XS": 1, "1F-CH-001-YQ": 50, "1F-CH-001-JT": 12.5}),
        dt=1.0,
    )
    cop = led.assets["u1"].metrics["cop"]
    assert cop.value == pytest.approx(4.0)


def test_efficiency_is_not_computed_below_minimum_load():
    # A chiller at 3% load has an awful COP for reasons that are not wear.
    led = ledger(CHILLER)
    led.observe(
        readings(**{"1F-CH-001-XS": 1, "1F-CH-001-YQ": 3, "1F-CH-001-JT": 12.5}),
        dt=1.0,
    )
    assert "cop" not in led.assets["u1"].metrics


def test_efficiency_is_not_computed_while_stopped():
    led = ledger(CHILLER)
    led.observe(
        readings(**{"1F-CH-001-XS": 0, "1F-CH-001-YQ": 60, "1F-CH-001-JT": 0.2}),
        dt=1.0,
    )
    assert led.assets["u1"].metrics == {}


def test_a_bad_sensor_never_feeds_a_metric():
    # Otherwise a failed transmitter quietly redefines "normal".
    led = ledger(CHILLER)
    latest = readings(**{"1F-CH-001-XS": 1, "1F-CH-001-JT": 12.5})
    latest["1F-CH-001-YQ"] = FakeReading(50, quality="bad")
    led.observe(latest, dt=1.0)
    assert "cop" not in led.assets["u1"].metrics


# --- specific fan power ---------------------------------------------------


def test_specific_fan_power_is_kw_per_cubic_metre_per_second():
    led = ledger(FAN)
    # 3600 m3/h = 1 m3/s, drawing 1.5 kW => SFP 1.5
    led.observe(
        readings(**{"1F-FAN-001-XS": 1, "1F-FAN-001-FT": 3600.0, "1F-FAN-001-JT": 1.5}),
        dt=1.0,
    )
    assert led.assets["u1"].metrics["sfp"].value == pytest.approx(1.5)


def test_sfp_is_skipped_when_the_fan_moves_no_air():
    led = ledger(FAN)
    led.observe(
        readings(**{"1F-FAN-001-XS": 1, "1F-FAN-001-FT": 0.0, "1F-FAN-001-JT": 1.5}),
        dt=1.0,
    )
    assert "sfp" not in led.assets["u1"].metrics


# --- drift ----------------------------------------------------------------


def steady(led, tag, cop_power, ticks):
    for _ in range(ticks):
        led.observe(
            readings(**{f"{tag}-XS": 1, f"{tag}-YQ": 50, f"{tag}-JT": cop_power}),
            dt=1.0,
        )


def test_no_deviation_is_reported_before_the_baseline_warms_up():
    led = ledger(CHILLER)
    steady(led, "1F-CH-001", 12.5, BASELINE_WARMUP - 1)
    assert led.assets["u1"].metrics["cop"].deviation_pct is None


def test_a_steady_machine_reports_no_drift():
    led = ledger(CHILLER)
    steady(led, "1F-CH-001", 12.5, BASELINE_WARMUP + 50)
    cop = led.assets["u1"].metrics["cop"]
    assert cop.deviation_pct == pytest.approx(0.0, abs=0.5)
    assert cop.degraded is False


def test_a_falling_cop_is_flagged_as_degraded():
    led = ledger(CHILLER)
    steady(led, "1F-CH-001", 12.5, BASELINE_WARMUP + 200)   # COP 4.0 baseline
    # Same duty now needs 25% more power: COP drops to 3.2, well past the limit.
    led.observe(
        readings(**{"1F-CH-001-XS": 1, "1F-CH-001-YQ": 50, "1F-CH-001-JT": 15.6}),
        dt=1.0,
    )
    cop = led.assets["u1"].metrics["cop"]
    assert cop.deviation_pct < -DRIFT_PCT
    assert cop.degraded is True


def test_direction_matters_for_what_counts_as_worse():
    # COP is higher-is-better, so the same extra power draw shows up as a
    # NEGATIVE deviation. A metric that only knew magnitude would call a 20%
    # drop in efficiency an improvement.
    led = ledger(CHILLER)
    steady(led, "1F-CH-001", 12.5, BASELINE_WARMUP + 200)
    led.observe(
        readings(**{"1F-CH-001-XS": 1, "1F-CH-001-YQ": 50, "1F-CH-001-JT": 15.6}),
        dt=1.0,
    )
    entry = led.assets["u1"]
    assert entry.metrics["cop"].deviation_pct < -DRIFT_PCT
    assert entry.metrics["cop"].degraded is True
    assert entry.to_dict()["degraded"] is True


def test_an_improving_machine_is_not_flagged():
    led = ledger(CHILLER)
    steady(led, "1F-CH-001", 12.5, BASELINE_WARMUP + 200)
    led.observe(
        readings(**{"1F-CH-001-XS": 1, "1F-CH-001-YQ": 50, "1F-CH-001-JT": 10.0}),
        dt=1.0,
    )
    assert led.assets["u1"].metrics["cop"].degraded is False


def test_the_baseline_does_not_drift_toward_a_sustained_fault():
    """Normalisation of deviance, guarded.

    A plain exponential baseline left running during a fault slides toward it.
    Measured on the condenser-block scenario before this guard: the baseline
    fell 3.54 -> 3.14 in five minutes, and a long enough fault would have been
    absorbed as the new normal and stopped being reported.
    """
    led = ledger(CHILLER)
    steady(led, "1F-CH-001", 12.5, BASELINE_WARMUP + 200)
    baseline_before = led.assets["u1"].metrics["cop"].baseline

    # Hold the degraded state far longer than the baseline's own time constant.
    steady(led, "1F-CH-001", 17.0, 2000)

    cop = led.assets["u1"].metrics["cop"]
    assert cop.baseline == pytest.approx(baseline_before, rel=1e-6)
    assert cop.degraded is True


def test_a_recovering_machine_still_updates_the_baseline():
    # The guard must not freeze the baseline permanently: improvement and
    # normal variation have to keep tracking, or seasonal drift reads as a fault.
    led = ledger(CHILLER)
    steady(led, "1F-CH-001", 12.5, BASELINE_WARMUP + 200)
    before = led.assets["u1"].metrics["cop"].baseline
    steady(led, "1F-CH-001", 11.5, 400)          # genuinely better
    after = led.assets["u1"].metrics["cop"].baseline
    assert after > before


def test_a_new_duty_point_reports_no_deviation_until_it_has_a_baseline():
    """One baseline cannot serve every load, so each band earns its own.

    Efficiency moves with load by itself. A single baseline flagged every load
    change as degradation (measured: all 33 fans at once), and guarding it with
    a tolerance band went silent exactly when a fault shifted the duty point.
    """
    led = ledger(CHILLER)
    steady(led, "1F-CH-001", 12.5, BASELINE_WARMUP + 50)      # band around 50% load
    assert led.assets["u1"].metrics["cop"].deviation_pct is not None

    # Same efficiency, different load: a band with no history yet.
    led.observe(
        readings(**{"1F-CH-001-XS": 1, "1F-CH-001-YQ": 80, "1F-CH-001-JT": 20.0}),
        dt=1.0,
    )
    cop = led.assets["u1"].metrics["cop"]
    assert cop.deviation_pct is None
    assert cop.degraded is False
    assert cop.bands and len(cop.bands) > 1


def test_each_duty_point_keeps_its_own_baseline():
    # A machine that is simply less efficient at part load must not read as
    # degraded when it moves there.
    led = ledger(CHILLER)
    steady(led, "1F-CH-001", 12.5, BASELINE_WARMUP + 50)       # 50% load, COP 4.0
    for _ in range(BASELINE_WARMUP + 50):                      # 80% load, COP 3.2
        led.observe(
            readings(**{"1F-CH-001-XS": 1, "1F-CH-001-YQ": 80, "1F-CH-001-JT": 25.0}),
            dt=1.0,
        )
    cop = led.assets["u1"].metrics["cop"]
    assert cop.degraded is False
    assert cop.deviation_pct == pytest.approx(0.0, abs=1.0)


def test_degradation_is_caught_even_when_the_fault_moves_the_duty_point():
    """The case that made the single-baseline guard fail.

    A condenser blockage pushes load up AND efficiency down. If the new load
    band has history, the drop is still caught there.
    """
    led = ledger(CHILLER)
    # Establish both load bands healthy: COP 4.0 at 50%, 3.5 at 80%.
    steady(led, "1F-CH-001", 12.5, BASELINE_WARMUP + 50)
    for _ in range(BASELINE_WARMUP + 50):
        led.observe(
            readings(**{"1F-CH-001-XS": 1, "1F-CH-001-YQ": 80, "1F-CH-001-JT": 22.9}),
            dt=1.0,
        )
    # Now the fault: still at 80% load, but drawing far more for the same duty.
    led.observe(
        readings(**{"1F-CH-001-XS": 1, "1F-CH-001-YQ": 80, "1F-CH-001-JT": 32.0}),
        dt=1.0,
    )
    cop = led.assets["u1"].metrics["cop"]
    assert cop.deviation_pct is not None
    assert cop.degraded is True


def test_one_excursion_barely_moves_the_baseline():
    # The baseline must not chase the fault, or drift can never be detected.
    led = ledger(CHILLER)
    steady(led, "1F-CH-001", 12.5, BASELINE_WARMUP + 200)
    before = led.assets["u1"].metrics["cop"].baseline
    led.observe(
        readings(**{"1F-CH-001-XS": 1, "1F-CH-001-YQ": 50, "1F-CH-001-JT": 25.0}),
        dt=1.0,
    )
    after = led.assets["u1"].metrics["cop"].baseline
    assert abs(after - before) / before < 0.01


# --- rollup ---------------------------------------------------------------


def test_snapshot_rolls_up_by_system_and_lists_degraded():
    led = ledger({
        "u1": ("1F-CH-001", "heat_source", 100.0, "HYD", ["XS", "YQ", "JT"]),
        "u2": ("1F-FAN-001", "fan", None, "EA", ["XS", "FT", "JT"]),
    })
    for _ in range(10):
        led.observe(
            readings(**{
                "1F-CH-001-XS": 1, "1F-CH-001-YQ": 50, "1F-CH-001-JT": 12.5,
                "1F-FAN-001-XS": 1, "1F-FAN-001-FT": 3600.0, "1F-FAN-001-JT": 1.5,
            }),
            dt=360.0,
        )
    snap = led.snapshot()
    assert snap["bySystem"]["HYD"]["kwh"] == pytest.approx(12.5, rel=1e-3)
    assert snap["bySystem"]["EA"]["kwh"] == pytest.approx(1.5, rel=1e-3)
    assert snap["totalKwh"] == pytest.approx(14.0, rel=1e-3)
    assert snap["meteredAssets"] == 2
    assert snap["degraded"] == []


def test_unsupported_items_are_shipped_with_the_snapshot():
    # A dashboard that silently omits pump efficiency looks complete.
    snap = ledger(CHILLER).snapshot()
    items = {u["item"] for u in snap["unsupported"]}
    assert any("펌프 효율" in i for i in items)
    # Floor area exists now, so the gap moved rather than closing: a MEASURED
    # annual EUI still needs a year of metered consumption.
    assert any("EUI" in i for i in items)
    assert all(u["reason"] for u in snap["unsupported"])


# --- intensity (D-6) --------------------------------------------------------

def test_without_an_architectural_model_there_is_no_intensity():
    """Which is every build before three documents existed."""
    assert ledger(CHILLER).snapshot()["intensity"] is None


def test_power_density_is_watts_over_the_floor_area():
    led = ledger(FAN, floor_area_m2=1000.0, rooms_counted=113)
    led.observe(readings(**{"1F-FAN-001-JT": 50.0}), dt=3600.0)
    intensity = led.snapshot()["intensity"]
    # 50 kW over 1,000 m2 is 50 W/m2.
    assert intensity["powerDensityWm2"] == 50.0
    assert intensity["floorAreaM2"] == 1000.0
    assert intensity["roomsCounted"] == 113


def test_the_annual_figure_is_labelled_a_projection_not_a_measurement():
    """The whole point of D-6's resolution being partial.

    Holding the current load for 8,760 hours is an upper bound, not an EUI.
    Shipping the number without `measured: False` and the basis text is how a
    projection ends up quoted as a measurement.
    """
    led = ledger(FAN, floor_area_m2=1000.0)
    led.observe(readings(**{"1F-FAN-001-JT": 50.0}), dt=3600.0)
    intensity = led.snapshot()["intensity"]
    assert intensity["projectedEuiKwhM2Year"] == 438.0   # 50 kW * 8760 / 1000
    assert intensity["measured"] is False
    assert "상한값" in intensity["basis"]


def test_equipment_list_is_ranked_by_consumption():
    led = ledger({
        "u1": ("A", "fan", None, "EA", ["JT"]),
        "u2": ("B", "fan", None, "EA", ["JT"]),
    })
    led.observe(readings(**{"A-JT": 1.0, "B-JT": 9.0}), dt=3600.0)
    tags = [e["assetTag"] for e in led.snapshot()["equipment"]]
    assert tags == ["B", "A"]
