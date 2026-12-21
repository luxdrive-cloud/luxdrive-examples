"""from-ifc: the pieces that decide where an element lands and how it is identified.

The full conversion needs IfcOpenShell and the sample files (samples/fetch.py digital_hub) and takes minutes, so
these tests check the parts that do not: the storey bands, the GLB writer (axes, identity in `extras`, a file a
glTF reader accepts), and the Digital Hub mapping. When a converted sample is present in data/digital-hub, its
counts are checked as well.
"""

from __future__ import annotations

import json
import struct
from pathlib import Path

import pytest

from bimtwin_importer import ifc_extract as X
from bimtwin_importer import mapping as mapping_mod

ROOT = Path(__file__).resolve().parents[2]
SAMPLE_OUT = ROOT / "data" / "digital-hub"
MAPPING = ROOT / "importer" / "mapping" / "digital_hub_mapping.toml"


# --- storey bands ------------------------------------------------------------

STOREYS = [("E00", 0.0), ("B01", -3500.0), ("E01", 4000.0)]


def test_bands_are_sorted_and_cover_everything():
    table = X.bands(STOREYS)
    assert [b["key"] for b in table] == ["B01", "E00", "E01"]
    assert table[0]["edge_lo_mm"] is None and table[-1]["edge_hi_mm"] is None
    for lower, upper in zip(table, table[1:]):
        assert lower["edge_hi_mm"] == upper["edge_lo_mm"]


def test_what_hangs_under_a_floor_belongs_to_the_storey_below():
    table = X.bands(STOREYS)
    # A duct a metre under the first floor's level hangs in the ground floor's ceiling.
    assert X.band_of(4000.0 - 1000.0, table) == "E00"
    # The first floor's slab, within the allowance under its level, goes with the first floor.
    assert X.band_of(4000.0 - X.SLAB_ALLOWANCE_MM / 2, table) == "E01"
    assert X.band_of(-10_000.0, table) == "B01"
    assert X.band_of(99_000.0, table) == "E01"


def test_element_ids_of_two_documents_never_overlap():
    # STEP ids restart in every file; the stride keeps the documents apart however large a file is in practice.
    assert X.ID_STRIDE >= 10_000_000


# --- GLB writer --------------------------------------------------------------

def _read_glb(path: Path) -> tuple[dict, bytes]:
    data = path.read_bytes()
    magic, version, length = struct.unpack_from("<III", data, 0)
    assert (magic, version, length) == (0x46546C67, 2, len(data))
    json_len, json_type = struct.unpack_from("<II", data, 12)
    assert json_type == 0x4E4F534A
    gltf = json.loads(data[20:20 + json_len])
    bin_len, bin_type = struct.unpack_from("<II", data, 20 + json_len)
    assert bin_type == 0x004E4942
    return gltf, data[28 + json_len:28 + json_len + bin_len]


def test_glb_carries_identity_and_turns_model_axes_into_y_up(tmp_path):
    numpy = pytest.importorskip("numpy")
    verts = numpy.array([[1.0, 2.0, 3.0], [4.0, 2.0, 3.0], [1.0, 5.0, 3.0]])
    faces = numpy.array([[0, 1, 2]])
    extras = {"name": "Valve", "elementId": 20_000_123, "uniqueId": "3vB2YO$MX4xv5uCqZZG05x"}
    stamp = {"stampVersion": 1, "data": {"versionGuid": "abc"}}
    info = X.write_glb(tmp_path / "x.glb", [(extras, verts, faces)], stamp)
    assert info == {"bytes": (tmp_path / "x.glb").stat().st_size, "triangles": 1, "nodes": 1}

    gltf, blob = _read_glb(tmp_path / "x.glb")
    node = gltf["nodes"][0]
    assert node["name"] == "Valve [20000123]"
    assert node["extras"] == {"elementId": 20_000_123, "uniqueId": "3vB2YO$MX4xv5uCqZZG05x"}
    assert gltf["asset"]["extras"]["bimtwin"] == stamp

    position = gltf["accessors"][gltf["meshes"][0]["primitives"][0]["attributes"]["POSITION"]]
    view = gltf["bufferViews"][position["bufferView"]]
    out = numpy.frombuffer(blob, dtype=numpy.float32, count=position["count"] * 3, offset=view["byteOffset"])
    # glTF (x, y, z) = model (x, z, -y): up is model z.
    assert out.reshape(-1, 3)[0].tolist() == [1.0, 3.0, -2.0]
    assert position["min"] == [1.0, 3.0, -5.0] and position["max"] == [4.0, 3.0, -2.0]
    for view in gltf["bufferViews"]:
        assert view["byteOffset"] % 4 == 0


# --- the Digital Hub mapping -------------------------------------------------

@pytest.fixture(scope="module")
def mapping():
    return mapping_mod.load(MAPPING)


@pytest.mark.parametrize("classification,code", [
    ("Zuluft", "SA"), ("Abluft", "RA"), ("Fortluft", "EA"), ("Vorlauf", "HYD"), ("Rücklauf", "HYD"),
    ("Kaltwasser", "DCW"), ("Warmwasser", "DHW"), ("Abwasser", "SAN"),
])
def test_declared_classifications_map_to_systems(mapping, classification, code):
    assert mapping.primary_system(mapping.system_for(classification)).code == code


def test_an_element_in_several_systems_gets_the_priority_one(mapping):
    # The heat-recovery unit is classified "Abluft,Fortluft,Zuluft"; exhaust air ranks first.
    for classification, code in (("Abluft,Fortluft,Zuluft", "EA"), ("Rücklauf,Vorlauf", "HYD")):
        assert mapping.primary_system(mapping.system_for(classification)).code == code


def test_electrical_connectors_are_not_systems(mapping):
    assert mapping.system_for("Energie") == []


@pytest.mark.parametrize("family,role,isolation", [
    ("IfcValve.ISOLATING", "isolation_valve", True),
    ("IfcValve.STOPCOCK", "isolation_valve", True),
    ("IfcValve.CHECK", "check_valve", False),
    # A valve whose type the model does not declare is never counted as one that shuts.
    ("IfcValve", "valve", False),
    ("IfcDamper.FIREDAMPER", "fire_damper", False),
    ("IfcAirToAirHeatRecovery.ROTARYWHEEL", "heat_recovery_ventilator", False),
    ("IfcSpaceHeater.RADIATOR", "terminal_unit", False),
])
def test_equipment_is_matched_on_the_ifc_class(mapping, family, role, isolation):
    rule = mapping.equipment_for(family)
    assert rule.role == role
    assert bool(rule.isolation) is isolation


# --- a converted sample, when one is present ---------------------------------

needs_sample = pytest.mark.skipif(not (SAMPLE_OUT / "twin" / "viewer_model.json").exists(),
                                  reason="run from-ifc, build and viewer on samples/digital_hub first")


@needs_sample
def test_converted_sample_has_its_storeys_rooms_and_systems():
    viewer = json.loads((SAMPLE_OUT / "twin" / "viewer_model.json").read_text(encoding="utf-8"))
    rooms = json.loads((SAMPLE_OUT / "twin" / "rooms_model.json").read_text(encoding="utf-8"))
    bands = json.loads((SAMPLE_OUT / "geometry" / "_bands.json").read_text(encoding="utf-8"))
    assert [b["key"] for b in bands["bands"]] == ["B01_OKRD", "E00_OKRD", "E01_OKRD"]
    assert len(rooms["rooms"]) == 64
    # The site round the building (parking, planting, topography) is left out by --exclude-category, and counted.
    assert sum(json.loads((SAMPLE_OUT / "extract" / "arc.json").read_text(encoding="utf-8"))["quality"]["excludedByCategory"].values()) > 0
    assert {s["id"] for s in viewer["systems"]} == {"HYD", "SA", "RA", "EA", "DCW", "DHW", "SAN"}
    arc = json.loads((SAMPLE_OUT / "extract" / "arc.json").read_text(encoding="utf-8"))
    assert sum(1 for a in arc["assets"] if a["category"] == "Door") == 64


@needs_sample
def test_every_glb_node_is_stamped_and_ids_do_not_collide():
    seen: dict[int, str] = {}
    for glb in sorted((SAMPLE_OUT / "geometry").glob("*.glb")):
        gltf, _ = _read_glb(glb)
        for node in gltf["nodes"]:
            extras = node["extras"]
            assert isinstance(extras["elementId"], int) and extras["uniqueId"]
            assert seen.setdefault(extras["elementId"], extras["uniqueId"]) == extras["uniqueId"]


def test_source_category_is_read_from_the_authoring_tools_property():
    assert X.source_category({"Sonstige.Kategorie": "Parkplatz", "IfcGUID": "x"}) == "Parkplatz"
    assert X.source_category({"Other.Category": "Planting"}) == "Planting"
    assert X.source_category({"Pset_X.Reference": "Kategorie"}) is None


def test_ifc_windows_doors_and_panels_can_be_glazing():
    from bimtwin_importer import glazing
    assets = [{"elementId": 1, "builtInCategory": "IfcWindow", "materialIds": [10, 11]},
              {"elementId": 2, "builtInCategory": "IfcWall", "materialIds": [11]},
              {"elementId": 3, "builtInCategory": "IfcPlate", "materialIds": [11]}]
    table = [{"id": 10, "color": {"r": 244, "g": 244, "b": 244}, "transparency": 0},
             {"id": 11, "color": {"r": 218, "g": 227, "b": 224}, "transparency": 85}]
    # A wall wearing a transparent material is still a wall; the category gates, the material answers.
    assert glazing.find(assets, table)["elementIds"] == [1, 3]


@needs_sample
def test_walls_are_drawn_with_their_own_storey():
    # A wall's vertices lie on its bottom and top edges; banding by their median put every wall one storey up,
    # and the viewer showed rooms without walls. Each storey's file must hold most of its own storey's walls.
    arc = json.loads((SAMPLE_OUT / "extract" / "arc.json").read_text(encoding="utf-8"))
    for band in ("B01_OKRD", "E00_OKRD", "E01_OKRD"):
        gltf, _ = _read_glb(SAMPLE_OUT / "geometry" / f"arc{band.lower()}.glb")
        drawn = {n["extras"]["elementId"] for n in gltf["nodes"] if n["extras"].get("IfcClass") == "IfcWall"}
        own = {a["elementId"] for a in arc["assets"] if a["category"] == "Wall" and a["level"] == band}
        assert len(drawn & own) >= 0.75 * len(own), band


@needs_sample
def test_sample_carries_materials_for_colour_and_glass():
    viewer = json.loads((SAMPLE_OUT / "twin" / "viewer_model.json").read_text(encoding="utf-8"))
    arc = viewer["models"]["context"]["ARC"]
    assert arc["materials"]["elementsColoured"] > 400
    assert arc["glazing"]["count"] > 40


def test_doors_are_listed_by_category_whatever_they_are_made_of():
    from bimtwin_importer import glazing
    assets = [{"elementId": 5, "builtInCategory": "IfcDoor"}, {"elementId": 2, "builtInCategory": "OST_Doors"},
              {"elementId": 3, "builtInCategory": "IfcWindow"}]
    assert glazing.doors(assets) == {"elementIds": [2, 5], "count": 2}
