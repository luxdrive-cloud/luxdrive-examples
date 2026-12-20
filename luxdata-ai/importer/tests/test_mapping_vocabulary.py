"""The mapping's vocabulary, pinned.

Why this file exists: before it, *nothing* asserted what the mapping actually
produces. No test checked that a Revit classification resolves to a given system
code, that an equipment match yields a given role, that `SYSTEM_PRIORITY` picks
the primary, or that tags are minted as `LEVEL-CODE-NNN`. The other importer
tests use system codes only as opaque fixture strings.

The consequence was that the mapping could be replaced wholesale, every output
field on all 4,424 assets could change, and the suite would still pass. It was
written to catch exactly that, and it did: when the FAB surrogate mapping was
retargeted to the office vocabulary, every expectation here failed loudly.

**It is expected to fail again whenever the mapping is retargeted.** That is its
job - it turns a silent change into a visible one. On failure, read each one,
confirm the new value is what was intended, and update the expectation. A green
run after a mapping swap means this file is not doing its job.

Counts in the tables are measured in `data/extract/mep_all_v5.json`, so a
reviewer can see which rules actually carry weight.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path

import pytest

from bimtwin_importer import mapping as mapping_mod

MAPPING_PATH = Path(__file__).resolve().parents[1] / "mapping" / "office_mapping.toml"


@pytest.fixture(scope="module")
def mapping():
    return mapping_mod.load(MAPPING_PATH)


# --- systems ---------------------------------------------------------------

#: Revit classification -> (system code, label, medium, assets in the model).
#: These are the strings the designer declared in Revit, not an interpretation.
SYSTEM_EXPECTATIONS = [
    ("공급 공기",            "SA",   "급기",      "SA",    1132),
    ("위생",                 "SAN",  "오배수",     "DRAIN",  974),
    ("순환수 공급",          "HYD",  "냉온수",     "HYD",    742),
    ("배기",                 "EA",   "배기",      "EA",     499),
    ("주택용 냉수",          "DCW",  "급수",      "DCW",    364),
    ("통기",                 "VENT", "통기",      "VENT",   126),
    ("습식 화재 방지",        "FP",   "소방",      "FP",      71),
    ("순환 공기",            "RA",   "환기",      "RA",      70),
    # Two classifications, one code, and deliberately one label - the legend can
    # only show one name per code. What distinguishes them is `medium`.
    ("케이블 트레이 전선관",   "PWR",  "전력",      "TRAY",    35),
    ("전력",                 "PWR",  "전력",      "PWR",   None),
]


@pytest.mark.parametrize("classification,code,label,medium,_count", SYSTEM_EXPECTATIONS)
def test_classification_resolves_to_system(mapping, classification, code, label, medium, _count):
    rules = mapping.system_for(classification)
    assert len(rules) == 1, f"{classification!r} should match exactly one rule"
    assert (rules[0].code, rules[0].label, rules[0].medium) == (code, label, medium)


def test_every_classification_the_model_declares_is_mapped(mapping):
    """No silent gaps: each classification in the extract has a rule."""
    for classification, *_ in SYSTEM_EXPECTATIONS:
        assert mapping.system_for(classification), f"{classification!r} resolves to nothing"


def test_drainage_and_vent_are_separate_systems(mapping):
    """The surrogate mapping folded both onto one code, and the legend lost one.

    `위생` and `통기` are different systems doing different jobs - one carries
    waste, the other protects the trap seals that keep sewer gas out. Collapsing
    them meant the viewer could only ever show one label for both.
    """
    san = mapping.system_for("위생")[0]
    vent = mapping.system_for("통기")[0]
    assert san.code != vent.code


def test_a_comma_joined_classification_yields_every_system(mapping):
    # Revit joins these when one element belongs to several systems at once.
    # Measured: 68 assets carry exactly this string.
    rules = mapping.system_for("위생,순환수 공급,주택용 냉수,전력")
    assert [r.code for r in rules] == ["SAN", "HYD", "DCW", "PWR"]


def test_an_unknown_or_empty_classification_yields_nothing(mapping):
    assert mapping.system_for("정의되지 않음") == []
    assert mapping.system_for(None) == []
    assert mapping.system_for("") == []


def test_system_priority_puts_the_thermal_loop_first(mapping):
    """Which system the UI shows when an element belongs to several."""
    rules = mapping.system_for("위생,순환수 공급,주택용 냉수,전력")
    assert mapping.primary_system(rules).code == "HYD"

    # Power loses to every mechanical and plumbing medium.
    assert mapping.primary_system(mapping.system_for("배기,전력")).code == "EA"
    assert mapping.primary_system(mapping.system_for("공급 공기,전력")).code == "SA"
    assert mapping.primary_system(mapping.system_for("전력,주택용 냉수,위생")).code == "DCW"


def test_a_heat_recovery_ventilator_lands_in_exhaust_not_supply(mapping):
    """The priority entry that is easy to get wrong, and expensive when you do.

    An ERV carries both `공급 공기` and `배기` - it supplies and exhausts by
    definition - so whichever ranks higher decides its system. The 40 of them in
    this model are the designated driver of the exhaust network, so they must
    land in EA. Ranking SA first silently matched the
    `EA/heat_recovery_ventilator` source rule to nothing, dropping 40 supply
    sources and raising unattributed assets from 1,251 to 1,465.

    This is the exact string 38 assets in the model carry.
    """
    rules = mapping.system_for("공급 공기,순환 공기,배기,공급 공기,전력")
    assert mapping.primary_system(rules).code == "EA"


def test_the_priority_list_covers_every_system_the_mapping_mints(mapping):
    """A code missing from SYSTEM_PRIORITY sorts last silently - catch that."""
    minted = {r.code for r in mapping.systems}
    assert minted <= set(mapping_mod.SYSTEM_PRIORITY), (
        f"not in SYSTEM_PRIORITY: {minted - set(mapping_mod.SYSTEM_PRIORITY)}"
    )


def test_no_system_claims_to_be_something_it_is_not(mapping):
    """Guards the retarget itself.

    These codes named semiconductor-fab utilities on a building that has none:
    domestic cold water was called ultrapure water, the hydronic loop was called
    process cooling water, and supply air was called make-up air. If any comes
    back, the mapping has regressed to describing a different building.
    """
    minted = {r.code for r in mapping.systems}
    assert minted.isdisjoint({"UPW", "PCW", "MAU", "EXH", "WWT", "POWER"})


# --- equipment -------------------------------------------------------------

#: Japanese family fragment -> (role, label, code, is isolation device).
EQUIPMENT_EXPECTATIONS = [
    ("GV_仕切弁",             "isolation_valve",          "게이트밸브",    "V",   True),
    ("VD_風量調整ダンパー",    "isolation_damper",         "풍량조정댐퍼",  "VD",  True),
    ("FD_防火ダンパー",        "fire_damper",              "방화댐퍼",     "FD",  False),
    ("ビルマルチ室外機",       "heat_source",              "VRF 실외기",   "ODU", False),
    ("室内機",                "terminal_unit",            "VRF 실내기",   "IDU", False),
    ("全熱交換器",            "heat_recovery_ventilator", "전열교환기",   "HRV", False),
    ("消音ボックス付送風機",   "fan",                      "소음함 송풍기", "FAN", False),
    ("天井扇",                "fan",                      "천장 환기팬",   "FAN", False),
    ("増圧給水ポンプユニット",  "pump",                     "증압 급수펌프", "P",   False),
    ("消火ポンプユニット",     "fire_pump",                "소화펌프",     "PF",  False),
    ("屋内消火栓",            "fire_hydrant",             "옥내소화전",   "FH",  False),
    ("分電盤",                "distribution_panel",       "분전반",       "PNL", True),
    ("雑排水桝",              "drain_pit",                "잡배수받이",    "PIT", False),
    ("吹出口",                "air_terminal_supply",      "급기 취출구",   "AT",  False),
    ("吸込口",                "air_terminal_return",      "환기 흡입구",   "AT",  False),
]


@pytest.mark.parametrize("fragment,role,label,code,isolation", EQUIPMENT_EXPECTATIONS)
def test_family_fragment_resolves_to_equipment(mapping, fragment, role, label, code, isolation):
    rule = mapping.equipment_for(fragment)
    assert rule is not None, f"{fragment!r} matches no equipment rule"
    assert (rule.role, rule.role_label, rule.equipment_code) == (role, label, code)
    assert bool(rule.isolation) is isolation


def test_no_role_label_claims_to_be_a_stand_in(mapping):
    """The surrogate mapping shipped labels like `열원설비 (냉동기 대리)`.

    Those parentheticals were the most visible lie in the product: a VRF outdoor
    unit was labelled as standing in for a chiller, on a building whose plant is
    the VRF outdoor unit.
    """
    for rule in mapping.equipment:
        assert "대리" not in rule.role_label, f"{rule.role_label!r} still claims to be a stand-in"


def test_the_indoor_fire_hydrant_is_mapped(mapping):
    """Was an unmapped gap: 4 hydrants reached the twin with no role at all.

    `05020_屋内消火栓` is an indoor fire hydrant. It matched no rule, so it got
    no role, no equipment code, and a generic `EQ` tag.
    """
    rule = mapping.equipment_for("05020_屋内消火栓")
    assert rule is not None
    assert rule.role == "fire_hydrant"


def test_equipment_matching_is_first_wins_and_order_matters(mapping):
    """`室内機` is a substring of several family names; order decides."""
    full = "07062_ACP-CID_室内機_天井埋込両ダクト形 9.0kW"
    assert mapping.equipment_for(full).role == "terminal_unit"


def test_an_unmatched_family_yields_no_equipment(mapping):
    assert mapping.equipment_for("まったく知らない機器") is None
    assert mapping.equipment_for(None) is None


# --- the mapping is no longer a surrogate ----------------------------------


def test_the_mapping_no_longer_claims_to_be_a_surrogate(mapping):
    assert mapping.meta["source_kind"] == "office building, VRF HVAC"
    assert "surrogate" not in mapping.meta, (
        "the surrogate apparatus was removed - every asset in this model is genuine"
    )


def test_the_rule_dataclasses_have_no_surrogate_field():
    """Pinned so the flag cannot quietly return through the TOML."""
    assert not hasattr(mapping_mod.SystemRule, "surrogate")
    assert not hasattr(mapping_mod.EquipmentRule, "surrogate")


# --- sources ---------------------------------------------------------------


def test_declared_supply_sources(mapping):
    assert mapping.source_roles() == {
        "HYD": {"heat_source"},
        "EA": {"fan", "heat_recovery_ventilator"},
        "SA": {"fan"},
        "PWR": {"distribution_panel"},
    }
    assert mapping.is_source("HYD", "heat_source") is True
    assert mapping.is_source("SAN", "drain_pit") is False


def test_a_source_rule_names_a_role_the_equipment_table_mints(mapping):
    roles = {r.role for r in mapping.equipment}
    for rule in mapping.sources:
        assert rule.role in roles, f"source rule names unknown role {rule.role!r}"


def test_a_source_rule_names_a_system_the_mapping_mints(mapping):
    codes = {r.code for r in mapping.systems}
    for rule in mapping.sources:
        assert rule.system in codes, f"source rule names unknown system {rule.system!r}"


# --- exclusions and disciplines --------------------------------------------


def test_sleeves_and_annotation_are_excluded_from_the_registry(mapping):
    # 152 sleeves - the single largest '기계 장비' population in the model.
    assert mapping.exclusion_for("スリーブ") is not None
    assert mapping.exclusion_for("制気口矢印") is not None
    assert mapping.exclusion_for("GV_仕切弁") is None


@pytest.mark.parametrize("category,discipline", [
    ("배관", "piping"),
    ("배관 밸브류", "piping"),
    ("덕트", "mechanical"),
    ("기계 장비", "mechanical"),
    ("전기 장비", "electrical"),
    ("케이블 트레이", "electrical"),
    ("특수 시설물", "other"),
    ("존재하지 않는 카테고리", "other"),
])
def test_category_maps_to_discipline(mapping, category, discipline):
    assert mapping.discipline_for_category(category) == discipline


# --- tag minting -----------------------------------------------------------


def mint_tags(assets: list[dict]) -> list[str]:
    """`build.py`'s tag loop, reproduced so the format is pinned independently."""
    seq: Counter[str] = Counter()
    out = []
    for asset in assets:
        code = asset["equipmentCode"] or ("PIPE" if asset["isCurve"] else "EQ")
        level = asset["level"] or "XX"
        key = f"{level}-{code}"
        seq[key] += 1
        out.append(f"{key}-{seq[key]:03d}")
    return out


def test_tags_are_level_code_sequence():
    assets = [
        {"equipmentCode": "ODU", "level": "1F", "isCurve": False},
        {"equipmentCode": "ODU", "level": "1F", "isCurve": False},
        {"equipmentCode": "ODU", "level": "2F", "isCurve": False},
        {"equipmentCode": "V", "level": "1F", "isCurve": False},
    ]
    assert mint_tags(assets) == ["1F-ODU-001", "1F-ODU-002", "2F-ODU-001", "1F-V-001"]


def test_tag_fallbacks_for_unmapped_elements():
    """Pipework and unmapped equipment still get a tag, from a generic code."""
    assets = [
        {"equipmentCode": None, "level": "1F", "isCurve": True},    # pipe/duct
        {"equipmentCode": None, "level": "1F", "isCurve": False},   # unmapped equipment
        {"equipmentCode": None, "level": None, "isCurve": False},   # no level either
    ]
    assert mint_tags(assets) == ["1F-PIPE-001", "1F-EQ-001", "XX-EQ-001"]


# --- the pieces build.py hardcodes -----------------------------------------


def test_load_roles_are_the_impact_terminus():
    """Which roles count as a load a source `serves`.

    Hardcoded in build.py rather than the mapping, so a retarget that renames a
    role must update it there too or `serves` silently empties. In this building
    the terminus is the VRF indoor units and the air terminals they feed.
    """
    from bimtwin_importer.build import LOAD_ROLES
    assert LOAD_ROLES == {"terminal_unit", "air_terminal_supply", "air_terminal_return"}


def test_load_roles_exist_in_the_mapping(mapping):
    """The constant above names real roles, not stale ones."""
    roles = {r.role for r in mapping.equipment}
    from bimtwin_importer.build import LOAD_ROLES
    assert LOAD_ROLES <= roles, f"LOAD_ROLES names roles the mapping never mints: {LOAD_ROLES - roles}"
