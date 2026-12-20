"""The glazing rule, and the two ways a simpler one gets it wrong.

Every number here is measured on 2_サンプル意匠 (2026-11-23 export, 152
materials, materialLookupFailed 0).
"""

from bimtwin_importer import glazing

GLASS = {"id": 56027256, "name": "# # ガラス", "transparency": 18,
         "color": {"r": 210, "g": 220, "b": 225}}
HANGING_GLASS = {"id": 56108286, "name": "垂壁ガラス", "transparency": 100,
                 "color": {"r": 210, "g": 220, "b": 225}}
LUMINAIRE = {"id": 56027328, "name": "# 照明器具", "transparency": 80,
             "color": {"r": 255, "g": 255, "b": 255}}
ALUMINIUM = {"id": 1, "name": "アルミ", "transparency": 0, "color": None}
CONCRETE = {"id": 2, "name": "PCa", "transparency": 0, "color": None}

TABLE = [GLASS, HANGING_GLASS, LUMINAIRE, ALUMINIUM, CONCRETE]


def asset(element_id, category, material_ids):
    return {
        "elementId": element_id,
        "builtInCategory": category,
        "materialIds": list(material_ids),
    }


def test_glazed_panel_is_found():
    out = glazing.find(
        [asset(1, "OST_CurtainWallPanels", [GLASS["id"]])], TABLE)
    assert out["elementIds"] == [1]
    assert out["count"] == 1
    assert out["source"] == "material"


def test_lighting_fixtures_are_not_glazing():
    """The trap. 1,040 of them, each ONE material at transparency 80.

    A bare `transparency > 0` makes every ceiling light window glass, and
    counting materials does not save you - they really do have exactly one.
    Only the category separates them.
    """
    fixtures = [asset(100 + i, "OST_LightingFixtures", [LUMINAIRE["id"]])
                for i in range(5)]
    out = glazing.find(fixtures, TABLE)
    assert out["elementIds"] == []
    assert out["count"] == 0


def test_frame_plus_glass_assembly_counts_as_glass():
    """41 of the 260 carry an opaque material AND a transparent one.

    An "all materials transparent" rule drops every one of them.
    """
    out = glazing.find(
        [asset(7, "OST_Windows", [ALUMINIUM["id"], GLASS["id"]])], TABLE)
    assert out["elementIds"] == [7]
    assert out["transparency"]["max"] == 18


def test_opaque_panel_is_not_glazing():
    out = glazing.find(
        [asset(9, "OST_CurtainWallPanels", [CONCRETE["id"]])], TABLE)
    assert out["elementIds"] == []


def test_the_most_transparent_material_wins():
    out = glazing.find(
        [asset(1, "OST_CurtainWallPanels", [GLASS["id"]]),
         asset(2, "OST_Windows", [HANGING_GLASS["id"]])], TABLE)
    assert out["transparency"] == {"min": 18, "max": 100}


def test_dominant_colour_is_reported():
    out = glazing.find(
        [asset(1, "OST_Windows", [GLASS["id"]]),
         asset(2, "OST_Windows", [GLASS["id"]]),
         asset(3, "OST_Windows", [HANGING_GLASS["id"]])], TABLE)
    assert out["color"] == {"r": 210, "g": 220, "b": 225}


def test_no_material_table_returns_none_not_empty():
    """`None` means "not asked"; `[]` means "asked, found none".

    An older extract, or one taken with includeMaterials:false, must not be
    read as "this building has no glass".
    """
    assets = [asset(1, "OST_Windows", [])]
    assert glazing.find(assets, None) is None
    assert glazing.find(assets, []) is None


def test_table_present_but_nothing_glazed_is_an_empty_list():
    out = glazing.find(
        [asset(1, "OST_Walls", [CONCRETE["id"]])], TABLE)
    assert out is not None
    assert out["elementIds"] == []


def test_element_without_material_ids_is_skipped():
    out = glazing.find([asset(1, "OST_Windows", [])], TABLE)
    assert out["elementIds"] == []


def test_unknown_material_id_does_not_glaze():
    out = glazing.find([asset(1, "OST_Windows", [999999])], TABLE)
    assert out["elementIds"] == []


def test_ids_are_sorted_so_the_bundle_is_stable():
    out = glazing.find(
        [asset(30, "OST_Windows", [GLASS["id"]]),
         asset(10, "OST_Windows", [GLASS["id"]]),
         asset(20, "OST_Windows", [GLASS["id"]])], TABLE)
    assert out["elementIds"] == [10, 20, 30]


def test_mullions_are_not_glazing():
    """A mullion holds glass; it is drawn as the frame it is."""
    out = glazing.find(
        [asset(1, "OST_CurtainWallMullions", [GLASS["id"]])], TABLE)
    assert out["elementIds"] == []
