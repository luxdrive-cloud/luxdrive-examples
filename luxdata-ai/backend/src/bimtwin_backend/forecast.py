"""S2 timing — ride-through (FR-8.7) and time to threshold (FR-8.8).

PRD S2's whole point is that an impact analysis must end in **an action and a
deadline**: "이 실외기를 11분 안에 복구하지 못하면 3층 동측이 쾌적 범위를 벗어난다".
Everything up to here answered "what"; this answers "by when".

Two different calculations, with very different standing:

  * **Time to threshold** extrapolates the measured trend. No invented
    constants - it is the observed rate of change and the tag's own limit, so
    it is as good as the trend is steady, and it refuses to answer when the
    trend is noise (R² below the floor).

  * **Ride-through** is a first-order heat balance, and it needs the thermal
    mass of the served space, which this model does not contain. That comes
    from `capacities.py` as a declared assumption, and every answer carries
    the fact. PRD §3 S2 already requires the UI to say these are "운영 판단용
    근사치"; this keeps that promise in the data rather than only in a caption.

Standard library only.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from . import capacities

#: Samples used to fit a trend. At one tick a second this is a two-minute
#: window - long enough to average out sensor noise, short enough that a fault
#: that started a minute ago dominates the fit.
TREND_WINDOW = 120
#: Minimum samples before a forecast is attempted at all.
#:
#: Not just "enough to fit a line" - enough to tell a ramp from a cycle. A sump
#: fills over a couple of minutes, so a short history shows one clean rising
#: edge and nothing to contradict it. Measured on a fresh start: 43 spurious
#: projections at 150 samples, 0 once the buffer covered several cycles. The
#: cost is no forecast for the first few minutes after a restart, which alarms
#: cover; the alternative is confident nonsense exactly when an operator is
#: least able to check it.
TREND_MIN_SAMPLES = 300
#: Do not report an ETA further out than this. Beyond an hour a linear
#: extrapolation of a building's temperature is numerology.
MAX_ETA_SEC = 3600.0
#: Chunks the long window is split into when testing for cyclic behaviour.
CYCLE_CHUNKS = 10
#: Direction changes across those chunks that mark a signal as cycling rather
#: than trending. Three, not two: equipment overshoots and settles, which is
#: one up-down-up excursion and must still be forecast. A sawtooth produces
#: far more.
CYCLE_REVERSALS = 3


def _is_cyclic(points: list[tuple[float, float]]) -> bool:
    """Whether the series oscillates instead of heading somewhere.

    A sump fills and is pumped down, over and over. Any single rising edge
    extrapolates cleanly to the high-level limit - R² of 1.0 - and the forecast
    is literally true and operationally worthless, because the pump will empty
    it first. Measured on this model, sump levels produced most of the
    projections and none of them meant anything.

    Chunk means rather than raw samples, so sensor noise does not read as a
    cycle and a genuine ramp with jitter survives.
    """
    if len(points) < CYCLE_CHUNKS * 3:
        return False
    size = len(points) // CYCLE_CHUNKS
    means = [
        sum(v for _, v in points[i * size:(i + 1) * size]) / size
        for i in range(CYCLE_CHUNKS)
    ]
    reversals = 0
    previous = 0
    for earlier, later in zip(means, means[1:]):
        direction = (later > earlier) - (later < earlier)
        if direction and previous and direction != previous:
            reversals += 1
        if direction:
            previous = direction
    return reversals >= CYCLE_REVERSALS


def _slope(points: list[tuple[float, float]]) -> tuple[float, float]:
    """Least-squares slope (per second) and R² over (timestamp, value) points."""
    n = len(points)
    if n < 2:
        return 0.0, 0.0
    t0 = points[0][0]
    xs = [p[0] - t0 for p in points]
    ys = [p[1] for p in points]
    mean_x = sum(xs) / n
    mean_y = sum(ys) / n
    sxx = sum((x - mean_x) ** 2 for x in xs)
    if sxx == 0:
        return 0.0, 0.0
    sxy = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    slope = sxy / sxx
    syy = sum((y - mean_y) ** 2 for y in ys)
    r2 = (sxy * sxy) / (sxx * syy) if syy > 0 else 0.0
    return slope, r2


@dataclass
class Projection:
    tag_id: str
    asset_tag: str
    element_id: int | None
    system_label: str | None
    label: str
    unit: str
    value: float
    rate_per_min: float
    limit: float
    limit_kind: str
    eta_sec: float
    r2: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "tagId": self.tag_id,
            "assetTag": self.asset_tag,
            "elementId": self.element_id,
            "systemLabel": self.system_label,
            "label": self.label,
            "unit": self.unit,
            "value": round(self.value, 3),
            "ratePerMin": round(self.rate_per_min, 4),
            "limit": self.limit,
            "limitKind": self.limit_kind,
            "etaSec": round(self.eta_sec),
            "r2": round(self.r2, 3),
            "basis": "measured",
        }


def projections(model, history: dict, latest: dict) -> list[dict[str, Any]]:
    """Tags trending toward a limit, with the time left at the current rate.

    Linear, deliberately. A first-order extrapolation is what PRD S2 asks for
    ("간단한 1차 열·물질 수지"), it is explainable to the person acting on it,
    and a higher-order fit on this data would be false precision.
    """
    out: list[Projection] = []
    floor = capacities.value("min_trend_r2")

    for tag_id, tag in model.tags.items():
        reading = latest.get(tag_id)
        if reading is None or reading.quality == "bad":
            continue
        buffer = history.get(tag_id)
        if not buffer or len(buffer) < TREND_MIN_SAMPLES:
            continue

        full = list(buffer)
        # Cycling is judged on everything available, not the fit window: one
        # rising edge of a sawtooth looks like a perfect ramp from close up.
        if _is_cyclic(full):
            continue

        points = full[-TREND_WINDOW:]
        slope, r2 = _slope(points)
        if slope == 0.0 or r2 < floor:
            continue

        thresholds = tag.spec.thresholds
        # Only the limit the value is actually moving toward.
        if slope > 0:
            candidates = [("hi", thresholds.hi), ("hi_hi", thresholds.hi_hi)]
        else:
            candidates = [("lo", thresholds.lo), ("lo_lo", thresholds.lo_lo)]

        for kind, limit in candidates:
            if limit is None:
                continue
            remaining = limit - reading.value
            # Already past it: that is an alarm's job, not a forecast's.
            if (slope > 0 and remaining <= 0) or (slope < 0 and remaining >= 0):
                continue
            eta = remaining / slope
            if eta <= 0 or eta > MAX_ETA_SEC:
                continue
            out.append(
                Projection(
                    tag_id=tag_id,
                    asset_tag=tag.asset_tag,
                    element_id=tag.element_id,
                    system_label=tag.system_label,
                    label=tag.spec.label,
                    unit=tag.spec.unit,
                    value=reading.value,
                    rate_per_min=slope * 60.0,
                    limit=limit,
                    limit_kind=kind,
                    eta_sec=eta,
                    r2=r2,
                )
            )
            break  # the nearer limit is the one that matters

    out.sort(key=lambda p: p.eta_sec)
    return [p.to_dict() for p in out]


def ride_through(model, latest: dict, groups: list) -> list[dict[str, Any]]:
    """How long each supply source could be lost before its loads cross a limit.

    First-order heat balance: the space absorbs the duty that is no longer being
    removed, and its temperature rises until it hits the limit the terminal
    units already alarm on.

        t = C x (limit - current) / Q

    Q and the limit are measured. C is the assumption (`capacities.py`), and the
    answer says so.

    Redundancy is applied on top: a source with a spare only has to be covered
    for as long as the spare takes to start, so the deadline is the shorter of
    "temperature reaches the limit" and "a spare is running".
    """
    restart = capacities.value("source_restart_sec")
    spare_by_uid: dict[str, int] = {}
    for group in groups:
        for uid in group.members:
            spare_by_uid[uid] = max(spare_by_uid.get(uid, 0), group.spare_count)

    out: list[dict[str, Any]] = []
    for uid, asset in model.assets_by_uid.items():
        if not asset.get("isSource") or asset.get("role") != "heat_source":
            continue
        rated = _rated_from_tags(model, uid)
        if not rated:
            continue

        load = _point(model, latest, uid, "YQ")
        status = _point(model, latest, uid, "XS")
        if load is None or not status:
            continue
        duty_kw = rated * load / 100.0
        if duty_kw <= 0.1:
            continue

        margin_k, limit_tag, limit_value, current = _tightest_margin(model, latest, asset)
        capacitance = capacities.zone_capacitance_kj_k(rated)
        hold_sec = (capacitance * margin_k / duty_kw) if margin_k is not None and duty_kw else None

        spares = spare_by_uid.get(uid, 0)
        out.append({
            "assetUid": uid,
            "assetTag": asset.get("tag"),
            "elementId": asset.get("elementId"),
            "system": asset.get("system"),
            "systemLabel": asset.get("systemLabel"),
            "ratedKw": rated,
            "dutyKw": round(duty_kw, 2),
            "servedAreaM2": round(capacities.served_area_m2(rated)),
            "capacitanceKjK": round(capacitance),
            "marginK": round(margin_k, 2) if margin_k is not None else None,
            "limitTag": limit_tag,
            "limitValue": limit_value,
            "currentValue": round(current, 2) if current is not None else None,
            "holdSec": round(hold_sec) if hold_sec is not None else None,
            "spares": spares,
            "restartSec": restart,
            # The operator-facing conclusion, which is not simply holdSec: with a
            # spare available the question is whether the hold covers the restart.
            "verdict": _verdict(hold_sec, spares, restart),
            "loadsServed": len(asset.get("serves") or []),
            "basis": "assumed",
        })

    out.sort(key=lambda r: (r["holdSec"] is None, r["holdSec"] or 0))
    return out


def _verdict(hold_sec: float | None, spares: int, restart: float) -> dict[str, Any]:
    if hold_sec is None:
        return {
            "code": "unknown",
            "text": "담당 부하에 온도 계측이 없어 시한을 산출할 수 없습니다.",
        }
    if spares <= 0:
        return {
            "code": "no_spare",
            "text": f"예비기가 없습니다. {_mins(hold_sec)} 안에 복구하지 못하면 한계 초과.",
        }
    if hold_sec >= restart:
        return {
            "code": "covered",
            "text": (
                f"예비기 {spares}대 기동({_mins(restart)})이 "
                f"여유 {_mins(hold_sec)} 안에 들어갑니다."
            ),
        }
    return {
        "code": "tight",
        "text": (
            f"여유 {_mins(hold_sec)}가 예비기 기동 {_mins(restart)}보다 짧습니다. "
            f"즉시 기동해도 한계를 넘깁니다."
        ),
    }


def _mins(seconds: float) -> str:
    if seconds < 90:
        return f"{round(seconds)}초"
    return f"{seconds / 60:.1f}분"


def _rated_from_tags(model, uid: str) -> float | None:
    for tag_id in model.tags_by_asset.get(uid, ()):
        rated = model.tags[tag_id].rated_kw
        if rated:
            return rated
    return None


def _point(model, latest: dict, uid: str, suffix: str) -> float | None:
    for tag_id in model.tags_by_asset.get(uid, ()):
        tag = model.tags[tag_id]
        if tag.spec.suffix != suffix:
            continue
        reading = latest.get(tag_id)
        if reading is None or reading.quality == "bad":
            return None
        return reading.value
    return None


def _tightest_margin(model, latest: dict, asset) -> tuple[float | None, str | None, float | None, float | None]:
    """Smallest temperature headroom among the loads this source serves.

    The ride-through ends at whichever load runs out of margin first, not at an
    average - and a source whose loads are already warm has less time than its
    capacity suggests, which is exactly when the number matters.
    """
    best: tuple[float, str, float, float] | None = None
    for load_uid in asset.get("serves") or ():
        for tag_id in model.tags_by_asset.get(load_uid, ()):
            tag = model.tags[tag_id]
            if tag.spec.kind != "temperature" or tag.spec.thresholds.hi is None:
                continue
            reading = latest.get(tag_id)
            if reading is None or reading.quality == "bad":
                continue
            margin = tag.spec.thresholds.hi - reading.value
            if margin <= 0:
                margin = 0.0
            if best is None or margin < best[0]:
                best = (margin, tag_id, tag.spec.thresholds.hi, reading.value)
    if best is None:
        return None, None, None, None
    return best
