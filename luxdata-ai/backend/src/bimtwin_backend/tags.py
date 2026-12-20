"""Measurement points, derived from what the model actually contains.

A tag is bound to an asset by its ROLE, not invented per asset: a pump gets a
status, a speed, a discharge pressure and a power draw because that is what a
pump has. Ratings come out of the Revit type name where the model states them
(`45.0kW`, `#1 1/4_650m3/h`), so the simulator runs on this building's real
equipment sizes instead of round numbers someone made up.

Tag format follows PRD section 5.3:  {level}-{code}-{seq}-{point}
e.g. PHF-CH-002-JT  (level PHF, heat source 2, power)

Standard library only.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal

Kind = Literal[
    "status", "power", "temperature", "pressure", "flow",
    "speed", "position", "level", "load", "efficiency", "voltage", "current",
]


@dataclass(frozen=True)
class Thresholds:
    """Alarm limits. None means that direction is not supervised."""

    lo_lo: float | None = None
    lo: float | None = None
    hi: float | None = None
    hi_hi: float | None = None


@dataclass(frozen=True)
class PointSpec:
    suffix: str          # ISA-style instrument letters, see PRD 5.3
    label: str
    unit: str
    kind: Kind
    nominal: float
    span: tuple[float, float]
    thresholds: Thresholds = field(default_factory=Thresholds)
    #: Why a deviation matters. Drives alarm priority; see alarms.py.
    #:
    #: `safety`    people are hurt - fire protection, smoke control.
    #: `service`   the building stops delivering what it exists to deliver:
    #:             comfort, water, drainage, power. Was `process`, which named a
    #:             semiconductor process this building does not have.
    #: `redundancy` margin is gone but service continues.
    #: `advisory`  worth knowing, nothing is failing.
    consequence: Literal["service", "safety", "redundancy", "advisory"] = "advisory"
    #: Points that follow equipment state rather than drifting on their own.
    driven_by_status: bool = True


# --------------------------------------------------------------------------- #
# Rating parsers - the model states these, so read them instead of guessing.
# --------------------------------------------------------------------------- #

#: Rated coefficient of performance for the VRF outdoor units standing in for
#: chillers. Used to turn a nameplate COOLING capacity into an electrical input.
#: A real plant would read this off the manufacturer's curve (open decision
#: D-4); 3.6 is a representative rated EER for this class of machine.
RATED_COP = 3.6

_KW = re.compile(r"(\d+(?:\.\d+)?)\s*kW", re.IGNORECASE)
_M3H = re.compile(r"(\d+(?:\.\d+)?)\s*m3/h", re.IGNORECASE)
_PHI = re.compile(r"(\d+(?:\.\d+)?)\s*(?:φ|Φ|phi)", re.IGNORECASE)


def rated_kw(type_name: str | None, fallback: float) -> float:
    if type_name:
        match = _KW.search(type_name)
        if match:
            return float(match.group(1))
    return fallback


def rated_flow_m3h(type_name: str | None, fallback: float) -> float:
    if type_name:
        match = _M3H.search(type_name)
        if match:
            return float(match.group(1))
    return fallback


def rated_diameter_mm(type_name: str | None, fallback: float) -> float:
    if type_name:
        match = _PHI.search(type_name)
        if match:
            return float(match.group(1))
    return fallback


# --------------------------------------------------------------------------- #
# Role -> points
#
# Values are anchored to the PRD section 2.3-2.6 operating tables where the model has
# an equivalent, and to the equipment's own rating where it states one.
# --------------------------------------------------------------------------- #


def points_for(role: str | None, type_name: str | None) -> list[PointSpec]:
    if role == "heat_source":
        # The VRF outdoor unit - this building's heat source, all 14 of them on
        # the penthouse floor. Capacity is in the type name
        # (22.4 / 45.0 / 50.0 / 67.0 / 73.0 kW).
        #
        # That number is COOLING CAPACITY - thermal duty - not electrical
        # input. Treating it as the power draw makes the machine report a COP
        # of 1.0, i.e. a resistance heater, which is what S4 caught when it
        # first computed efficiency on this tag set. Electrical input is the
        # duty divided by the coefficient of performance.
        capacity = rated_kw(type_name, 45.0)
        electrical = capacity / RATED_COP
        return [
            PointSpec("XS", "운전상태", "", "status", 1, (0, 2), consequence="service"),
            PointSpec("YQ", "부하율", "%", "load", 65, (0, 110),
                      Thresholds(hi=98, hi_hi=105), consequence="redundancy"),
            PointSpec("JT", "소비전력", "kW", "power", electrical * 0.65,
                      (0, electrical * 1.6),
                      Thresholds(hi=electrical * 1.05, hi_hi=electrical * 1.2),
                      consequence="advisory"),
            # Condensing temperature is the "heat cannot get out" failure for
            # an air-cooled unit: blocked coil, fouled fins, recirculation on a
            # crowded roof. PRD 2.3 operating table.
            PointSpec("TE", "응축온도", "°C", "temperature", 45, (20, 75),
                      Thresholds(hi=58, hi_hi=63), consequence="service"),
        ]

    if role == "pump":
        diameter = rated_diameter_mm(type_name, 40)
        return [
            PointSpec("XS", "운전상태", "", "status", 1, (0, 2), consequence="service"),
            PointSpec("SI", "운전주파수", "Hz", "speed", 45, (0, 60)),
            # Loss of discharge pressure is what the downstream actually feels.
            PointSpec("PT", "토출압력", "kPa", "pressure", 350, (0, 600),
                      Thresholds(lo=240, lo_lo=160), consequence="service"),
            PointSpec("FT", "유량", "m³/h", "flow", diameter * 0.9, (0, diameter * 2.0),
                      Thresholds(lo=diameter * 0.45), consequence="service"),
            PointSpec("JT", "소비전력", "kW", "power", 3.7, (0, 8)),
        ]

    if role == "fire_pump":
        return [
            PointSpec("XS", "운전상태", "", "status", 0, (0, 2), consequence="safety"),
            # A fire main is pressurised at rest; losing that is the alarm.
            PointSpec("PT", "배관압력", "kPa", "pressure", 700, (0, 1100),
                      Thresholds(lo=550, lo_lo=450), consequence="safety",
                      driven_by_status=False),
        ]

    if role == "fan":
        flow = rated_flow_m3h(type_name, 650)
        # These were `safety`, which in an office is wrong in a way that costs
        # real operability. `safety` is P1 for a stop AND unshelvable, so all 33
        # fans - toilet extracts and inline ventilation fans - raised P1 alarms
        # nobody could silence during a filter change. In a fab, loss of exhaust
        # is a personnel event; here it is a ventilation outage.
        #
        # A smoke-control or stair-pressurisation fan WOULD be `safety`, and a
        # car-park CO extract close to it. This model contains neither: the two
        # families present are 消音ボックス付送風機 and 天井扇.
        return [
            PointSpec("XS", "운전상태", "", "status", 1, (0, 2), consequence="service"),
            PointSpec("SI", "운전주파수", "Hz", "speed", 45, (0, 60)),
            PointSpec("FT", "풍량", "m³/h", "flow", flow * 0.9, (0, flow * 1.25),
                      Thresholds(lo=flow * 0.55, lo_lo=flow * 0.3), consequence="service"),
            # Duct static is the first thing to collapse when a fan stops.
            PointSpec("PT", "덕트정압", "Pa", "pressure", 250, (0, 500),
                      Thresholds(lo=140, lo_lo=80), consequence="service"),
            PointSpec("JT", "소비전력", "kW", "power", max(flow / 900.0, 0.2), (0, 6)),
        ]

    if role == "heat_recovery_ventilator":
        flow = rated_flow_m3h(type_name, 500)
        return [
            PointSpec("XS", "운전상태", "", "status", 1, (0, 2)),
            PointSpec("TE", "급기온도", "°C", "temperature", 23.0, (10, 40),
                      Thresholds(lo=20.5, hi=25.5), consequence="service"),
            PointSpec("FT", "풍량", "m³/h", "flow", flow * 0.85, (0, flow * 1.2),
                      Thresholds(lo=flow * 0.5), consequence="advisory"),
            PointSpec("YQ", "열회수효율", "%", "efficiency", 68, (0, 95),
                      Thresholds(lo=52), consequence="advisory"),
        ]

    if role == "terminal_unit":
        # The VRF indoor unit - the load end, and the only thermal measurement
        # anywhere near an occupied space. There is no room sensor in this model
        # (see UNSUPPORTED), so this supply-air temperature is what stands in for
        # "is the floor comfortable", and `forecast.ride_through` reads its `hi`
        # as the deadline.
        #
        # The old band was +/-0.8 K around 20 C, derived from a cleanroom's
        # +/-0.5 C process requirement. An office does not hold that and does not
        # need to: it is comfortable across a few degrees, so the band widens to
        # roughly 20-24 C with alarm limits outside it. The direct consequence is
        # that every ride-through figure gets longer, which is the honest answer
        # - this building really can coast further than a fab.
        return [
            PointSpec("XS", "운전상태", "", "status", 1, (0, 2)),
            PointSpec("TE", "급기온도", "°C", "temperature", 22.0, (10, 35),
                      Thresholds(lo=20.0, lo_lo=18.0, hi=24.0, hi_hi=26.0),
                      consequence="service"),
            PointSpec("SP", "설정온도", "°C", "temperature", 22.0, (16, 28),
                      driven_by_status=False),
        ]

    if role in ("air_terminal_supply", "air_terminal_return"):
        return [
            PointSpec("FT", "풍량", "m³/h", "flow", 420, (0, 900),
                      Thresholds(lo=220), consequence="advisory"),
        ]

    if role == "distribution_panel":
        return [
            PointSpec("EV", "모선전압", "V", "voltage", 220, (0, 260),
                      Thresholds(lo=198, lo_lo=176, hi=242), consequence="service",
                      driven_by_status=False),
            PointSpec("EI", "부하전류", "A", "current", 62, (0, 160),
                      Thresholds(hi=120, hi_hi=145), consequence="service"),
            PointSpec("JT", "유효전력", "kW", "power", 21, (0, 60)),
        ]

    if role in ("isolation_valve", "isolation_damper"):
        return [
            # Position is how S3 isolation planning becomes observable: the plan
            # says close these, this says whether they actually closed.
            PointSpec("ZS", "개도", "%", "position", 100, (0, 100),
                      driven_by_status=False),
        ]

    if role == "drain_pit":
        return [
            PointSpec("LT", "수위", "%", "level", 35, (0, 100),
                      Thresholds(hi=80, hi_hi=92), consequence="service",
                      driven_by_status=False),
        ]

    return []


#: Measurements an operator would reasonably expect that this twin cannot
#: produce, with the reason.
#:
#: Shipped through `GET /meta` and rendered, rather than silently skipped. A
#: dashboard that quietly omits zone temperature reads as "the zones are fine".
#:
#: The previous version of this list named UPW resistivity, scrubber pH,
#: cleanroom differential pressure, chiller kW/RT and bulk gas purity. All true,
#: all irrelevant: this is an office, and none of that plant was ever going to
#: be here. The gaps below are the ones that actually limit what the twin can
#: say about THIS building.
UNSUPPORTED: list[dict[str, str]] = [
    {
        "measurement": "실별 온도 · 재실",
        "reason": "구역에 온도 센서도 재실 감지도 없습니다. VRF 실내기의 급기온도가 "
                  "쾌적 지표를 대신하고 있으며, 그것은 토출 공기이지 사람이 있는 "
                  "자리의 온도가 아닙니다. 시한 산출(ride-through)이 이 대리값 위에 "
                  "서 있다는 뜻이기도 합니다.",
    },
    {
        "measurement": "외기 온습도",
        "reason": "기상 계측점이 모델에 없습니다. 냉난방 부하의 가장 큰 동인이 "
                  "빠져 있어, 에너지 비교는 같은 날씨를 가정한 상대 비교로만 "
                  "유효합니다.",
    },
    {
        "measurement": "구역 CO₂ · 환기량 적정성",
        "reason": "CO₂ 센서가 없습니다. 전열교환기 풍량은 모사하지만 그 환기량이 "
                  "재실 인원에 충분한지는 판단할 수 없습니다.",
    },
    {
        "measurement": "급탕 (온수 공급)",
        "reason": "모델의 수계통은 급수·오배수·통기뿐입니다. 급탕 배관과 열원이 "
                  "없어 온수 공급은 트윈의 범위 밖입니다.",
    },
    {
        "measurement": "조명 · 콘센트 회로별 계량",
        "reason": "조명기구 461대가 추출 카테고리에 포함되지 않았고, 회로 구성도 "
                  "BIM에 없습니다. 건물 전력에서 공조가 아닌 부분을 분리할 수 "
                  "없습니다.",
    },
    {
        "measurement": "수전 역률 · 변압기 권선온도 · UPS · 비상발전기",
        "reason": "전기 회로 1개, 전력 시스템 1개뿐입니다. 분전반 11대의 전압·전류·"
                  "전력만 모사하며, 수전 상위 설비와 급전 위상이 BIM에 없습니다. "
                  "분전반이 전부 결선 없음이라 격리 계획의 전기 차단 단계도 "
                  "발동하지 않습니다.",
    },
    {
        "measurement": "승강기 운행 상태",
        "reason": "승강기가 MEP 추출 카테고리에 없습니다. 사무소 운영에서 "
                  "민원이 가장 먼저 발생하는 설비지만 이 트윈은 알지 못합니다.",
    },
]
