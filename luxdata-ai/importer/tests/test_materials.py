"""The palette, and the one place it has to admit it is guessing."""

from bimtwin_importer import materials

GLASS = {"id": 10, "name": "# # ガラス", "transparency": 18,
         "color": {"r": 210, "g": 220, "b": 225}}
CONCRETE = {"id": 11, "name": "PCa", "transparency": 0,
            "color": {"r": 160, "g": 158, "b": 150}}
PLASTER = {"id": 12, "name": "GB12.5", "transparency": 0,
           "color": {"r": 235, "g": 232, "b": 225}}
NO_COLOUR = {"id": 13, "name": "不明", "transparency": 0, "color": None}

TABLE = [GLASS, CONCRETE, PLASTER, NO_COLOUR]


def asset(element_id, material_ids, category="OST_Walls"):
    return {"elementId": element_id, "builtInCategory": category,
            "materialIds": list(material_ids)}


def test_groups_elements_by_material_not_one_entry_each():
    """8,407 context elements share 152 materials - grouping is the shape."""
    out = materials.build(
        [asset(1, [CONCRETE["id"]]), asset(2, [CONCRETE["id"]]),
         asset(3, [PLASTER["id"]])], TABLE)
    assert out["byMaterial"]["11"] == [1, 2]
    assert out["byMaterial"]["12"] == [3]
    assert out["count"] == 2


def test_palette_carries_the_colour_the_viewer_paints_with():
    out = materials.build([asset(1, [CONCRETE["id"]])], TABLE)
    assert out["palette"]["11"]["color"] == {"r": 160, "g": 158, "b": 150}
    assert out["palette"]["11"]["name"] == "PCa"


def test_multi_material_elements_are_counted_not_hidden():
    """A wall is its layers; a luminaire is housing plus lens. The GLB has no
    material indices, so picking one is a guess - and the count says how often.
    """
    out = materials.build(
        [asset(1, [CONCRETE["id"], PLASTER["id"]]),
         asset(2, [PLASTER["id"]])], TABLE)
    assert out["multiMaterial"] == 1
    # first material carrying a colour wins
    assert out["byMaterial"]["11"] == [1]


def test_a_material_without_colour_is_skipped_for_one_that_has_it():
    out = materials.build([asset(1, [NO_COLOUR["id"], PLASTER["id"]])], TABLE)
    assert out["byMaterial"] == {"12": [1]}
    assert out["elementsWithoutColour"] == 0


def test_element_whose_every_material_lacks_colour_is_reported():
    out = materials.build([asset(1, [NO_COLOUR["id"]])], TABLE)
    assert out["byMaterial"] == {}
    assert out["elementsWithoutColour"] == 1


def test_revit_default_materials_are_flagged():
    """`#`-prefixed are Revit's category defaults - flat and uninformative.
    Flagged rather than dropped, so the viewer can prefer the discipline
    colour and the reader can see how much of the building is defaulted.
    """
    out = materials.build([asset(1, [GLASS["id"]], "OST_Windows")], TABLE)
    assert out["palette"]["10"]["isDefault"] is True
    assert out["defaults"] == 1
    out2 = materials.build([asset(1, [CONCRETE["id"]])], TABLE)
    assert out2["palette"]["11"]["isDefault"] is False


def test_no_material_table_returns_none_not_empty():
    """`None` is "not asked" - structure's extract predates material export."""
    assert materials.build([asset(1, [])], None) is None
    assert materials.build([asset(1, [])], []) is None


def test_element_ids_are_sorted_so_the_bundle_is_stable():
    out = materials.build(
        [asset(30, [PLASTER["id"]]), asset(10, [PLASTER["id"]]),
         asset(20, [PLASTER["id"]])], TABLE)
    assert out["byMaterial"]["12"] == [10, 20, 30]


def test_counts_add_up():
    out = materials.build(
        [asset(1, [CONCRETE["id"]]), asset(2, [NO_COLOUR["id"]]), asset(3, [])],
        TABLE)
    assert out["elementsColoured"] == 1
    assert out["elementsWithoutColour"] == 2
