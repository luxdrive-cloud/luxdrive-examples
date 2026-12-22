"""From a storey to a scene: which part of a door moves, what it runs into, and the OpenUSD file itself."""
import json

import ifcopenshell
import ifcopenshell.api
import numpy
import pytest

from luxdata.cli import main
from luxdata.dataset import read
from luxdata.openings import leaves_of, opening_of
from luxdata.scene import SceneError, find_blender, split_door, swing, touches_box, with_gap
from tests_shapes import HANDLE_HIGH, mesh, placed

# A door 0.9 m wide: two jambs and a head as one hollow solid, a leaf flush with the +Y face, and its handle.
JAMBS = [((0.0, 0.0, 0.0), (0.05, 0.15, 2.1)), ((0.85, 0.0, 0.0), (0.9, 0.15, 2.1)), ((0.05, 0.0, 2.05), (0.85, 0.15, 2.1))]
LEAF = ((0.05, 0.10, 0.0), (0.85, 0.15, 2.05))


def door_mesh():
    verts, faces = mesh(*JAMBS, LEAF, HANDLE_HIGH)
    return verts, faces, numpy.repeat([7, 8, 9], [36, 12, 12])


def door_entity(opening):
    return {"entity_id": "ifc:door", "name": "Door", "semantic": {"class": "Door"}, "opening": opening}


def test_the_leaf_is_told_from_its_hollow_frame_and_takes_its_handle_along():
    verts, faces, items = door_mesh()
    (leaf,) = leaves_of(verts, faces, items, 1)
    assert (leaf.low.tolist(), leaf.high.tolist()) == ([0.05, 0.10, 0.0], [0.85, 0.15, 2.05])
    assert set(items[leaf.faces]) == {8, 9}


def test_the_hinge_is_at_the_edge_of_the_leaf_when_there_is_one():
    (joint,) = opening_of("SINGLE_SWING_LEFT", "x", *door_mesh()[:2], placed(), door_mesh()[2])["joints"]
    assert joint["pivot_m"]["value"] == [0.05, 0.15, 0.0]
    assert joint["pivot_m"]["basis"] == "edge of the leaf on the hinge side"


def test_a_door_without_a_recognisable_leaf_stays_whole():
    verts, faces = mesh(*JAMBS)
    items = numpy.full(len(faces), 7)
    assert leaves_of(verts, faces, items, 1) is None
    record, moving = split_door(door_entity(opening_of("SINGLE_SWING_LEFT", "x", verts, faces, placed(), items)),
                                verts, faces, items, placed())
    assert (record["result"], moving) == ("fixed_no_leaf_recognised", [])


def test_a_disputed_door_stays_whole():
    verts, faces, items = door_mesh()
    disputed = opening_of("SINGLE_SWING_RIGHT", "x", verts, faces, placed(), items)
    assert split_door(door_entity(disputed), verts, faces, items, placed())[0]["result"] == "fixed_opening_disputed"


@pytest.mark.parametrize("angle", [0, 35])
def test_a_leaf_gets_a_gap_at_its_edges_and_keeps_its_thickness(angle):
    matrix = placed(angle, (3, 4, 5))
    verts, faces = mesh(LEAF, ((2, 0, 0), (3, 1, 1)))
    inset = with_gap(verts @ matrix[:3, :3].T + matrix[:3, 3], faces[:12], matrix[:3, :3])
    local = (inset - matrix[:3, 3]) @ matrix[:3, :3]
    assert numpy.allclose(local[:8].min(0), [0.055, 0.10, 0.005]) and numpy.allclose(local[:8].max(0), [0.845, 0.15, 2.045])
    assert numpy.allclose(local[8:], verts[8:])  # nothing but the leaf


def test_touching_is_not_overlapping():
    verts, faces = mesh(((0, 0, 0), (1, 1, 1)))
    half = numpy.array([0.5, 0.5, 0.5])
    assert touches_box(verts[faces] - 0.5 - [0.9, 0, 0], half)
    assert not touches_box(verts[faces] - 0.5 - [1.0, 0, 0], half)
    # One triangle whose box covers the cube, but which passes its corner.
    assert not touches_box(numpy.array([[[2.0, 0, 0], [0, 2.0, 0], [2.0, 2.0, 0]]]), half)


@pytest.mark.parametrize("angle", [0, 35, 180])
@pytest.mark.parametrize("box, clear_to", [
    (((0.0, 0.16, 0.0), (0.04, 1.2, 2.1)), 90.0),  # beside the hinge, where the open leaf does not reach
    (((0.0, 0.60, 0.0), (0.9, 0.70, 2.1)), 30.0),  # a wall 0.45 m in front: asin(0.45 / 0.8) = 34 degrees
])
def test_a_leaf_stops_at_what_stands_in_its_way(angle, box, clear_to):
    matrix = placed(angle, (3, 4, 5))
    verts, faces, items = door_mesh()
    verts = verts @ matrix[:3, :3].T + matrix[:3, 3]
    door = door_entity(opening_of("SINGLE_SWING_LEFT", "x", verts, faces, matrix, items))
    record, (leaf,) = split_door(door, verts, faces, items, matrix)
    other, other_faces = mesh(box)
    parts = [
        {"entity_id": "ifc:other", "class": "Wall", "origin": numpy.zeros(3),
         "points": other @ matrix[:3, :3].T + matrix[:3, 3], "faces": other_faces},
        {"entity_id": "ifc:door", "class": "Door", "origin": leaf["pivot"], "leaf": 0, "joint": leaf["joint"],
         "box": leaf["box"], "axes": leaf["axes"]},
    ]
    swing(parts, {"ifc:door": record})
    (result,) = record["leaves"]
    assert result["clear_to_deg"] == clear_to
    assert [b["entity_id"] for b in result["blocked_by"]] == ([] if clear_to == 90.0 else ["ifc:other"])


# ---- the whole way, with a real Blender ------------------------------------------------------


def make_storey(path, rooms=False):
    """A floor, a wall and the door above, as an IFC file in millimetres; with `rooms`, one on either side of the door."""
    run = ifcopenshell.api.run
    ifc = run("project.create_file", version="IFC4")
    project = run("root.create_entity", ifc, ifc_class="IfcProject", name="Test")
    run("unit.assign_unit", ifc, units=[run("unit.add_si_unit", ifc, unit_type="LENGTHUNIT", prefix="MILLI")])
    model = run("context.add_context", ifc, context_type="Model")
    body = run("context.add_context", ifc, context_type="Model", context_identifier="Body", target_view="MODEL_VIEW", parent=model)
    building = run("root.create_entity", ifc, ifc_class="IfcBuilding", name="Building")
    storey = run("root.create_entity", ifc, ifc_class="IfcBuildingStorey", name="Ground")
    run("aggregate.assign_object", ifc, products=[building], relating_object=project)
    run("aggregate.assign_object", ifc, products=[storey], relating_object=building)

    def add(ifc_class, name, solids, matrix):
        product = run("root.create_entity", ifc, ifc_class=ifc_class, name=name)
        # One at a time: the helper takes several solids only when they have equally many points.
        shapes = [
            run("geometry.add_mesh_representation", ifc, context=body, vertices=[verts.tolist()], faces=[faces.tolist()])
            for verts, faces in (mesh(*boxes) for boxes in solids)
        ]
        shape = shapes[0]
        shape.Items = [item for one in shapes for item in one.Items]
        run("geometry.assign_representation", ifc, product=product, representation=shape)
        run("geometry.edit_object_placement", ifc, product=product, matrix=matrix, is_si=True)
        if ifc_class == "IfcSpace":
            run("aggregate.assign_object", ifc, products=[product], relating_object=storey)
        else:
            run("spatial.assign_container", ifc, products=[product], relating_structure=storey)
        return product

    add("IfcSlab", "Floor", [[((-5, -5, -0.2), (5, 5, 0))]], placed(0, (10, 20, 3)))
    add("IfcWall", "Wall", [[((-2, 0, 0), (0, 0.15, 2.5))]], placed(30, (10, 20, 3)))
    door = add("IfcDoor", "Door", [JAMBS, [LEAF], [HANDLE_HIGH]], placed(30, (10, 20, 3)))
    door.OperationType = "SINGLE_SWING_LEFT"
    if rooms:
        add("IfcSpace", "Front", [[((-2, 0.15, 0), (2, 3, 2.5))]], placed(30, (10, 20, 3)))
        add("IfcSpace", "Back", [[((-2, -3, 0), (2, 0, 2.5))]], placed(30, (10, 20, 3)))
    ifc.write(str(path))


def test_a_storey_becomes_a_scene(tmp_path, capsys):
    try:
        find_blender()
    except SceneError as problem:
        pytest.skip(str(problem))
    source, folder, output = tmp_path / "arc.ifc", tmp_path / "set", tmp_path / "ground.usda"
    make_storey(source)
    assert main(["convert-ifc", str(source), "-o", str(folder)]) == 0
    assert main(["export-scene", str(folder), "Ground", str(source), "-o", str(output)]) == 0, capsys.readouterr()

    report = json.loads((tmp_path / "ground.report.json").read_text(encoding="utf-8"))
    assert report["objects_by_class"] == {"Door": 1, "Slab": 1, "Wall": 1}
    assert report["doors_by_result"] == {"hinged": 1}
    assert report["doors"][0]["leaves"][0]["blocked_by"] == []
    assert report["assumed"]["leaves_with_assumed_mass"] == 1
    scene = report["scene"]
    assert (scene["objects"], scene["joints"], scene["objects_missing"], scene["joint_problems"]) == (3, 1, [], [])
    assert scene["validation"]["validators"] > 0 and scene["validation"]["problems"] == 0
    assert numpy.allclose(scene["bounds_m"], [[5, 15, 2.8], [15, 25, 5.5]])

    text = output.read_text(encoding="utf-8")
    for entity in read(folder)["entities"]:
        assert f'luxdata:entityId = "{entity["entity_id"]}"' in text
    assert 'upAxis = "Z"' in text and "metersPerUnit = 1" in text
    # The building's own tree, and the way back from each prim to the dataset.
    paths = {(row["entity_id"], row["part_key"]): row["prim_path"] for row in scene["mapping"]}
    assert len(paths) == len(scene["mapping"]) == 4
    assert {entity for entity, _ in paths} == {entity["entity_id"] for entity in read(folder)["entities"]}
    door, leaf = next((entity, part) for entity, part in paths if part)
    assert paths[door, None].startswith("/World/Site/Building/Storeys/Ground/Elements/Door/Door_")
    assert leaf.startswith("Leaf") and paths[door, leaf] == paths[door, None] + "/" + leaf
    assert 'luxdata:spaceId = "' in text
    assert text.count("normal3f[] normals = ") == 3 + 1 + 1 and text.count("interpolation = \"uniform\"") >= 4  # a normal a face
    # Something to stand on outside the building: not from the model, so marked and left out of the mapping.
    assert scene["ground"]["value_source"] == "assumed" and scene["ground"]["z_m"] == scene["ground"]["floor_m"] - 0.02
    assert 'def Xform "Ground"' in text and "custom bool luxdata:synthetic = 1" in text
    assert not any(row["prim_path"].startswith("/World/Ground") for row in scene["mapping"])
    assert text.count("rel physics:filteredPairs = ") == 1  # the leaf against its own frame (and its host wall)
    assert "physics:upperLimit = 90" in text and 'luxdata:upperLimitSource = "assumed"' in text
    assert "double luxdata:assumedGap = 0.005" in text and report["assumed"]["leaf_gap_m"] == 0.005
    assert str(tmp_path) not in text


def test_another_file_than_the_dataset_was_made_from_is_refused(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("BW_BLENDER_EXE", __file__)  # never started: the files are looked at first
    source, folder = tmp_path / "arc.ifc", tmp_path / "set"
    make_storey(source)
    assert main(["convert-ifc", str(source), "-o", str(folder)]) == 0
    with source.open("a", encoding="utf-8") as handle:
        handle.write("\n")
    assert main(["export-scene", str(folder), "Ground", str(source), "-o", str(tmp_path / "s.usdc")]) == 2
    assert "as the dataset was made from it" in capsys.readouterr().err
    assert not (tmp_path / "s.usdc").exists()
