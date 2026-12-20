"""D-4 — equipment capacities and the constants ride-through needs.

Open decision D-4 asked the user for nameplate capacities and manufacturer
performance curves. Those are not available for this model, so the values below
are **assumed**, and every one of them carries the reasoning that produced it.

That is the whole design of this file. A ride-through figure is a number an
operator may act on under time pressure, so the difference between "measured"
and "a reasonable engineering assumption" has to survive all the way to the
screen. Each entry is emitted through the API with its `basis`, the UI labels
the result as assumption-derived, and replacing this file with real plant data
is the only change needed to make the output authoritative.

What is NOT assumed, because the model measures it:

  * the cooling duty a source is delivering (nameplate capacity x load%)
  * the temperature limit that ends the ride-through (the terminal unit's own
    `hi` threshold)
  * the current temperature, and therefore the margin actually left
  * how many spares a redundancy group has

So the assumptions are confined to the thermal mass of the served space and to
restart times. Everything else is live data.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Assumption:
    key: str
    value: float
    unit: str
    label: str
    basis: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "value": self.value,
            "unit": self.unit,
            "label": self.label,
            "basis": self.basis,
            "assumed": True,
        }


ASSUMPTIONS: dict[str, Assumption] = {
    a.key: a
    for a in [
        Assumption(
            key="cooling_density_kw_m2",
            value=0.10,
            unit="kW/m²",
            label="설계 냉방밀도",
            basis=(
                "VRF 사무소 설계 관행 100 W/m². 공급원 명판 용량을 담당 면적으로 "
                "환산하는 데만 씁니다 (45 kW 실외기 ≈ 450 m²). 이 건물의 용도에 "
                "맞는 값이며, 데이터센터나 클린룸이라면 한 자릿수 배 높아 "
                "ride-through가 그만큼 짧아집니다."
            ),
        ),
        Assumption(
            key="zone_capacitance_kj_m2k",
            value=150.0,
            unit="kJ/(m²·K)",
            label="구역 유효 열용량",
            basis=(
                "구조체·내장재·가구가 수십 분 규모에서 실제로 참여하는 유효 열용량. "
                "경량 사무소 내장 기준입니다. 콘크리트 노출이나 중량 내장이면 "
                "200~300까지 올라가며 ride-through가 그만큼 길어집니다."
            ),
        ),
        Assumption(
            key="source_restart_sec",
            value=180.0,
            unit="s",
            label="공급원 재기동 소요",
            basis=(
                "VRF 실외기 재기동 — 안티쇼트사이클 타이머와 유압 확보 포함 3분. "
                "예비기가 있는 그룹에서는 ride-through가 이 값을 넘기기만 하면 "
                "온도는 한계에 닿지 않습니다 (터보냉동기라면 8분대까지 길어지지만 이 건물은 VRF입니다)."
            ),
        ),
        Assumption(
            key="min_trend_r2",
            value=0.5,
            unit="",
            label="추세 신뢰 하한",
            basis=(
                "1차 외삽의 결정계수 하한. 이보다 낮으면 잡음에서 시한을 뽑는 "
                "것이므로 도달 시각을 보고하지 않습니다."
            ),
        ),
    ]
}


def value(key: str) -> float:
    return ASSUMPTIONS[key].value


def manifest() -> list[dict[str, Any]]:
    """Every assumption, for the API to ship alongside any number derived from it."""
    return [a.to_dict() for a in ASSUMPTIONS.values()]


def served_area_m2(rated_kw: float) -> float:
    """Floor area a source of this capacity is taken to serve."""
    density = value("cooling_density_kw_m2")
    return rated_kw / density if density else 0.0


def zone_capacitance_kj_k(rated_kw: float) -> float:
    """Thermal capacitance of the space a source of this capacity serves, kJ/K."""
    return served_area_m2(rated_kw) * value("zone_capacitance_kj_m2k")
