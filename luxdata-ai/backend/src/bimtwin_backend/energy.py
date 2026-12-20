"""S4 — energy accounting and efficiency drift.

Scope is set by what this model can actually support, not by the PRD wish list.
Measured on the running tag set: 56 assets carry a power point (33 fans, 14 heat
sources, 8 distribution panels, 1 pump), 14 heat sources carry load% and a
nameplate capacity, and 40 HRVs report recovery efficiency directly. That is
enough for consumption, for a real coefficient of performance, and for drift
against each machine's own history.

It is NOT enough for three things the PRD asks for, and they are reported as
explicitly unsupported rather than approximated into something plausible:

  * pump efficiency - needs differential head. The one pump here reports
    discharge pressure only, so the pressure *rise* across it is unknown.
  * cooling tower approach - no cooling towers in a VRF building, and no
    outdoor wet-bulb measurement anywhere in the model.
  * a MEASURED annual EUI - the floor area now exists (it came with the
    architectural model), but a year of metered consumption does not. What is
    reported instead is current power density and an explicitly-labelled
    annualised upper bound.

Design-curve comparison (PRD S4 "설계 성능곡선 대비") also needs manufacturer
curves, which is open decision D-4. Until those exist, drift is measured against
the machine's own established baseline, which answers "is this getting worse"
without pretending to answer "is this worse than it should be".

Standard library only.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

#: Ticks of steady running before a baseline is trusted enough to compare to.
BASELINE_WARMUP = 120
#: Weight of each new sample in the baseline. ~1/600, so the baseline tracks
#: real seasonal movement over tens of minutes but a single excursion barely
#: moves it - otherwise the baseline chases the fault and drift never shows.
BASELINE_ALPHA = 0.0017
#: Load below which efficiency is not meaningful: a chiller at 3% load has a
#: terrible COP for reasons that are not degradation.
MIN_LOAD_PCT = 15.0
#: Relative drift that counts as a finding.
DRIFT_PCT = 8.0
#: Width of one baseline band, as a fraction of the first condition observed.
#: Narrow enough that efficiency is roughly flat inside a band, wide enough that
#: a machine fills its working range in minutes rather than hours.
BAND_FRACTION = 0.10


@dataclass
class Band:
    """A baseline for one duty point."""

    baseline: float
    samples: int = 1


@dataclass
class Metric:
    """One efficiency figure, with a baseline per operating point.

    PRD S4.5 asks for deviation "동일 부하·외기 조건 대비" - at matched conditions -
    and a single baseline cannot deliver that. Efficiency moves with load on its
    own, so one baseline either flags every load change as degradation (measured:
    all 33 fans at once) or, if guarded by a tolerance band, goes silent exactly
    when a fault shifts the duty point (measured: a condenser blockage pushed
    load 63.6% -> 75.0% and the real -36% COP drop was suppressed).

    So the baseline is a curve, held as one band per ~10% slice of the operating
    range. A reading is compared to the band it was taken in. A duty point the
    machine has not established yet reports no deviation rather than a wrong one.
    """

    key: str
    label: str
    unit: str
    value: float
    higher_is_better: bool
    #: operating point this metric was last read at (load %, speed Hz, ...)
    condition: float | None = None
    #: first condition seen, which sets the band width
    reference: float | None = None
    bands: dict[int, Band] = field(default_factory=dict)
    samples: int = 0

    def band_key(self, condition: float | None) -> int:
        if condition is None or not self.reference:
            return 0
        width = abs(self.reference) * BAND_FRACTION
        return int(condition / width) if width else 0

    @property
    def band(self) -> Band | None:
        return self.bands.get(self.band_key(self.condition))

    @property
    def baseline(self) -> float | None:
        band = self.band
        return band.baseline if band else None

    @property
    def band_samples(self) -> int:
        band = self.band
        return band.samples if band else 0

    @property
    def deviation_pct(self) -> float | None:
        baseline = self.baseline
        if baseline is None or not baseline or self.band_samples < BASELINE_WARMUP:
            return None
        return round(100.0 * (self.value - baseline) / abs(baseline), 1)

    @property
    def degraded(self) -> bool:
        deviation = self.deviation_pct
        if deviation is None:
            return False
        return (deviation < -DRIFT_PCT) if self.higher_is_better else (deviation > DRIFT_PCT)

    def to_dict(self) -> dict[str, Any]:
        baseline = self.baseline
        return {
            "key": self.key,
            "label": self.label,
            "unit": self.unit,
            "value": round(self.value, 3),
            "baseline": round(baseline, 3) if baseline is not None else None,
            "deviationPct": self.deviation_pct,
            "higherIsBetter": self.higher_is_better,
            "degraded": self.degraded,
            "samples": self.samples,
            "condition": round(self.condition, 2) if self.condition is not None else None,
            #: samples backing the band this reading falls in, not the total
            "bandSamples": self.band_samples,
            "bands": len(self.bands),
        }


@dataclass
class AssetEnergy:
    asset_uid: str
    asset_tag: str
    element_id: int | None
    role: str
    system: str | None
    system_label: str | None
    level: str | None
    rated_kw: float | None
    kw: float = 0.0
    kwh: float = 0.0
    running: bool = False
    metrics: dict[str, Metric] = field(default_factory=dict)

    def observe_metric(
        self,
        key: str,
        label: str,
        unit: str,
        value: float,
        higher_is_better: bool,
        condition: float | None = None,
    ) -> None:
        metric = self.metrics.get(key)
        if metric is None:
            metric = self.metrics[key] = Metric(
                key, label, unit, value, higher_is_better,
                condition=condition, reference=condition,
            )
            metric.bands[metric.band_key(condition)] = Band(baseline=value)
            metric.samples = 1
            return

        metric.value = value
        metric.condition = condition
        metric.samples += 1
        if metric.reference is None and condition is not None:
            metric.reference = condition

        key_now = metric.band_key(condition)
        band = metric.bands.get(key_now)
        if band is None:
            # First time at this duty point. Seed it and wait for the warmup
            # before comparing against it.
            metric.bands[key_now] = Band(baseline=value)
            return

        # Do not learn from a degraded state. An exponential baseline left to
        # run during a fault slides toward it - measured on the condenser-block
        # scenario, the baseline fell 3.54 -> 3.14 in five minutes - and a long
        # enough fault would be absorbed as the new normal and stop being
        # reported. This is normalisation of deviance, in code.
        drifted = 100.0 * (value - band.baseline) / abs(band.baseline) if band.baseline else 0.0
        worse = (drifted < -DRIFT_PCT) if metric.higher_is_better else (drifted > DRIFT_PCT)
        band.samples += 1
        if worse and band.samples > BASELINE_WARMUP:
            return

        # Exponential baseline. Deliberately not a plain mean: a machine that
        # ran badly for an hour yesterday should not permanently excuse itself.
        band.baseline = band.baseline * (1 - BASELINE_ALPHA) + value * BASELINE_ALPHA

    def to_dict(self) -> dict[str, Any]:
        return {
            "assetUid": self.asset_uid,
            "assetTag": self.asset_tag,
            "elementId": self.element_id,
            "role": self.role,
            "system": self.system,
            "systemLabel": self.system_label,
            "level": self.level,
            "ratedKw": self.rated_kw,
            "kw": round(self.kw, 3),
            "kwh": round(self.kwh, 4),
            "running": self.running,
            "loadFactorPct": (
                round(100.0 * self.kw / self.rated_kw, 1)
                if self.rated_kw else None
            ),
            "metrics": [m.to_dict() for m in self.metrics.values()],
            "degraded": any(m.degraded for m in self.metrics.values()),
        }


class EnergyLedger:
    """Accumulates consumption and tracks efficiency drift, one tick at a time.

    In memory only. A restart loses the running totals, which is correct for a
    simulator and would not be for a real meter - persistence belongs with the
    historian, not here, and claiming a lifetime total this cannot back up would
    be worse than reporting the window honestly.
    """

    def __init__(self, model) -> None:
        self.model = model
        self.assets: dict[str, AssetEnergy] = {}
        self.elapsed_sec = 0.0
        self._by_asset_point: dict[str, dict[str, str]] = {}

        # Read once. None until an architectural model is part of the build,
        # which is what made every intensity figure unobtainable (D-6).
        self.floor_area_m2 = getattr(model, "floor_area_m2", None)
        rooms = getattr(model, "rooms", None) or {}
        self.rooms_counted = (rooms.get("counts") or {}).get("placed")

        for uid, tag_ids in model.tags_by_asset.items():
            points: dict[str, str] = {}
            for tag_id in tag_ids:
                points[model.tags[tag_id].spec.suffix] = tag_id
            if "JT" not in points and "YQ" not in points:
                continue  # nothing to account for
            self._by_asset_point[uid] = points
            sample = model.tags[tag_ids[0]]
            self.assets[uid] = AssetEnergy(
                asset_uid=uid,
                asset_tag=sample.asset_tag,
                element_id=sample.element_id,
                role=sample.role,
                system=sample.system,
                system_label=sample.system_label,
                level=sample.level,
                rated_kw=sample.rated_kw,
            )

    # --- per tick ---------------------------------------------------------

    def observe(self, latest: dict, dt: float) -> None:
        if dt <= 0:
            return
        self.elapsed_sec += dt
        hours = dt / 3600.0

        for uid, points in self._by_asset_point.items():
            entry = self.assets[uid]
            value = self._value(latest, points, "JT")
            entry.kw = value if value is not None else 0.0
            entry.kwh += entry.kw * hours

            status = self._value(latest, points, "XS")
            entry.running = (status is None and entry.kw > 0.05) or bool(status)
            self._efficiency(entry, latest, points)

    def _value(self, latest: dict, points: dict[str, str], point: str) -> float | None:
        tag_id = points.get(point)
        if tag_id is None:
            return None
        reading = latest.get(tag_id)
        # A bad sensor must not feed a baseline; it would quietly redefine
        # "normal" as whatever the broken transmitter says.
        if reading is None or reading.quality == "bad":
            return None
        return reading.value

    def _efficiency(self, entry: AssetEnergy, latest: dict, points: dict[str, str]) -> None:
        if not entry.running:
            return

        if entry.role == "heat_source":
            load = self._value(latest, points, "YQ")
            if load is None or load < MIN_LOAD_PCT or not entry.rated_kw or entry.kw <= 0.1:
                return
            # Thermal duty from nameplate capacity and load; electrical input
            # from the power point. The ratio is the coefficient of performance.
            thermal_kw = entry.rated_kw * load / 100.0
            cop = thermal_kw / entry.kw
            # Load is the duty point: a chiller's COP falls at part load for
            # reasons that are not wear, so comparisons are made load-for-load.
            entry.observe_metric(
                "cop", "성적계수 COP", "", cop, higher_is_better=True, condition=load
            )
            return

        if entry.role == "fan":
            flow = self._value(latest, points, "FT")
            if flow is None or flow <= 1.0 or entry.kw <= 0.01:
                return
            # Specific fan power: kW per m3/s moved. The standard way to compare
            # fans of different sizes, and it rises as filters load up.
            #
            # Speed is the duty point. Power goes with the cube of speed and
            # flow with speed, so SFP goes with the square - a fan that merely
            # sped up is not a fan that got worse.
            speed = self._value(latest, points, "SI")
            entry.observe_metric(
                "sfp", "비송풍동력 SFP", "kW/(m³/s)",
                entry.kw / (flow / 3600.0), higher_is_better=False,
                condition=speed,
            )
            return

        if entry.role == "heat_recovery_ventilator":
            recovery = self._value(latest, points, "YQ")
            if recovery is None or recovery <= 0:
                return
            flow = self._value(latest, points, "FT")
            entry.observe_metric(
                "recovery", "열회수효율", "%", recovery, higher_is_better=True,
                condition=flow,
            )

    # --- reporting --------------------------------------------------------

    #: Hours in a year, for annualising an instantaneous load.
    HOURS_PER_YEAR = 8760

    def _intensity(self, total_kw: float) -> dict[str, Any] | None:
        """Energy per square metre, and what part of that is honest.

        Gross floor area arrived with the architectural model (D-6), so the
        denominator exists for the first time. The numerator is the problem.

        `powerDensityWm2` is a real measurement: this many watts, right now,
        over this many square metres. It is the number an engineer compares
        against a design figure.

        `projectedEuiKwhM2Year` is NOT a measured EUI and is not labelled as
        one. Annual EUI needs a year of metered consumption; this process
        accumulates kWh since it started and persists nothing. Holding the
        current instantaneous load for 8,760 hours is an **upper bound** - no
        office runs its plant at one level through nights, weekends and
        shoulder seasons - so a building's real EUI lands well below it. Said
        plainly here rather than by shipping a plausible number with no
        qualifier, which is how a projection becomes a measurement in
        somebody's report.
        """
        area = self.floor_area_m2
        if not area:
            return None
        return {
            "floorAreaM2": area,
            "roomsCounted": self.rooms_counted,
            "powerDensityWm2": round(total_kw * 1000 / area, 2),
            "projectedEuiKwhM2Year": round(total_kw * self.HOURS_PER_YEAR / area, 1),
            "measured": False,
            "basis": (
                "연면적은 건축 모델의 배치된 실 면적 합입니다. "
                "W/m²는 현재 실측이고, kWh/m²·년은 '지금 부하가 1년 내내 "
                "이어진다면'의 상한값입니다 — 야간·주말·간절기를 반영하지 "
                "않으므로 실제 EUI는 이보다 낮습니다. 측정된 연간 EUI는 "
                "1년치 계량 데이터가 쌓여야 나옵니다."
            ),
        }

    def snapshot(self, limit: int = 0) -> dict[str, Any]:
        entries = [e for e in self.assets.values() if e.kwh > 0 or e.metrics]
        by_system: dict[str, dict[str, Any]] = {}
        for entry in entries:
            key = entry.system or "(unmapped)"
            # The distribution panels carry no system code (the electrical
            # topology gap), and they are the largest single block of metered
            # load here - labelling them "(unmapped)" in a Korean panel reads
            # as a bug rather than as the documented gap it is.
            label = entry.system_label or ("미매핑 (전기 계통 공백)" if not entry.system else key)
            bucket = by_system.setdefault(
                key,
                {"systemLabel": label, "kw": 0.0, "kwh": 0.0,
                 "assets": 0, "running": 0, "degraded": 0},
            )
            bucket["kw"] += entry.kw
            bucket["kwh"] += entry.kwh
            bucket["assets"] += 1
            bucket["running"] += 1 if entry.running else 0
            bucket["degraded"] += 1 if any(m.degraded for m in entry.metrics.values()) else 0
        for bucket in by_system.values():
            bucket["kw"] = round(bucket["kw"], 2)
            bucket["kwh"] = round(bucket["kwh"], 3)

        ranked = sorted(entries, key=lambda e: -e.kwh)
        degraded = [e for e in entries if any(m.degraded for m in e.metrics.values())]

        total_kw = sum(e.kw for e in entries)

        return {
            "windowSec": round(self.elapsed_sec, 1),
            "meteredAssets": len(self.assets),
            "totalKw": round(total_kw, 2),
            "totalKwh": round(sum(e.kwh for e in entries), 3),
            "intensity": self._intensity(total_kw),
            "bySystem": by_system,
            "equipment": [e.to_dict() for e in (ranked[:limit] if limit else ranked)],
            "degraded": [e.to_dict() for e in degraded],
            "baseline": {
                "warmupTicks": BASELINE_WARMUP,
                "driftPct": DRIFT_PCT,
                "note": (
                    "열화 판정은 제조사 설계곡선이 아니라 각 설비 자체의 지수 기준선 "
                    "대비입니다(설계곡선은 미결 D-4). 즉 '점점 나빠지고 있는가'에 답하며, "
                    "'원래보다 나쁜가'에는 답하지 않습니다. 고장 상태에서는 기준선 학습을 "
                    "멈춰, 오래된 고장이 새 정상으로 굳는 것을 막습니다."
                ),
            },
            "unsupported": UNSUPPORTED,
            "note": (
                "계측 태그가 있는 설비만, 이 프로세스가 시작된 뒤의 값만 집계합니다. "
                "영속화되지 않으므로 재시작하면 0부터 다시 쌓입니다."
            ),
        }


#: PRD S4 items this model cannot support, with the reason. Shipping the list is
#: the point: a dashboard that silently omits pump efficiency looks complete.
UNSUPPORTED: list[dict[str, str]] = [
    {
        "item": "펌프 효율 (유량×양정 / 축동력)",
        "reason": "펌프 토출압력만 계측되고 흡입측이 없어 양정(차압)을 알 수 없습니다. "
                  "이 모델의 펌프는 1대뿐입니다.",
    },
    {
        "item": "측정된 연간 EUI (kWh/m²·년)",
        "reason": "연면적은 건축 모델에서 확보했습니다(미결 D-6 해소). 남은 것은 "
                  "분자입니다 — 이 프로세스는 기동 이후의 kWh만 누적하고 "
                  "영속화하지 않으므로 1년치 실적이 없습니다. 현재 전력밀도"
                  "(W/m²)와 현재 부하 기준 연환산 상한값은 `intensity`로 "
                  "제공하며, 둘 다 측정된 EUI가 아닙니다.",
    },
    {
        "item": "외기 보정 비교",
        "reason": "외기 온습도 계측점이 없습니다. 기간별 소비량 비교가 "
                  "날씨 차이를 보정하지 못하므로 같은 조건을 가정한 "
                  "상대 비교로만 유효합니다.",
    },
    {
        "item": "설계 성능곡선 대비 열화 판정",
        "reason": "제조사 성능곡선이 필요합니다 (미결 D-4). 대신 각 설비 자체 기준선 "
                  "대비 추세로 판정합니다.",
    },
]
