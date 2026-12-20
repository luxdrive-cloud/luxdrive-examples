"""Virtual cameras: which way is right, down and forward, what an outline covers, where a camera goes, and the labels."""
import json
import math

import numpy
import pytest

from luxdata import pinhole
from luxdata.cli import main
from luxdata.scene import SceneError, find_blender
from luxdata.views import contains, middle_of, way_of
from tests_shapes import mesh

CAMERA = pinhole.intrinsics(200, 100, 90)  # fx = 100


def see(point, matrix):
    return pinhole.project((numpy.array([point], dtype=float) - matrix[:3, 3]) @ matrix[:3, :3], CAMERA)[0]


def test_a_known_point_lands_where_it_should():
    # At (1, 2, 1.5), looking along the map's +X: +Y is to the left, and up is up.
    matrix = pinhole.camera_to_map(1, 2, 1.5, 0.0)
    assert numpy.allclose(see([11, 2, 1.5], matrix), [99.5, 49.5])
    assert numpy.allclose(see([11, 3, 1.5], matrix), [89.5, 49.5])   # 1 m to the left at 10 m: 10 pixels
    assert numpy.allclose(see([11, 2, 2.5], matrix), [99.5, 39.5])   # 1 m higher: 10 rows up
    assert numpy.isclose(numpy.linalg.det(matrix[:3, :3]), 1)


def test_yaw_turns_to_y_and_pitch_looks_up():
    assert numpy.allclose(pinhole.camera_to_map(0, 0, 0, math.pi / 2)[:3, 2], [0, 1, 0])
    tilted = pinhole.camera_to_map(0, 0, 0, 0, math.radians(30))
    assert tilted[2, 2] == pytest.approx(0.5) and numpy.isclose(numpy.linalg.det(tilted[:3, :3]), 1)


def test_a_pixel_goes_back_to_its_point():
    points = numpy.array([[0.4, -0.2, 3.0], [-1, 0.5, 8]])
    pixels = pinhole.project(points, CAMERA)
    assert numpy.allclose(pinhole.unproject(pixels[:, 0], pixels[:, 1], points[:, 2], CAMERA), points)


def test_an_outline_covers_the_pixel_centres_inside_it():
    # 1 m square, 10 m away, its corner on the axis: 10 by 10 pixels, whose box is centred on it.
    square = numpy.array([[[0, 0, 10], [1, 0, 10], [1, 1, 10]], [[0, 0, 10], [1, 1, 10], [0, 1, 10]]], dtype=float)
    mask = pinhole.outline(square, CAMERA)
    assert mask.sum() == 100 and pinhole.box_of(mask) == [104.5, 54.5, 10, 10]


def test_a_floor_that_runs_under_the_camera_is_cut_at_the_near_plane():
    floor = numpy.array([[[-50, 1, -50], [50, 1, -50], [0, 1, 50]]], dtype=float)
    mask = pinhole.outline(floor, CAMERA)
    assert mask[99].all() and not mask[:50].any()
    assert not pinhole.outline(floor - [0, 0, 100], CAMERA).any()  # all behind


@pytest.mark.parametrize("turn", [0, 20, -44])
def test_a_cuboid_turns_with_the_shape(turn):
    verts, _ = mesh(((-2, -0.1, 0), (2, 0.1, 3)))
    c, s = math.cos(math.radians(turn)), math.sin(math.radians(turn))
    x, y, z, qx, qy, qz, qw, sx, sy, sz = pinhole.upright_cuboid(verts @ [[c, s, 0], [-s, c, 0], [0, 0, 1]] + [5, 6, 7])
    assert numpy.allclose([x, y, z, sx, sy, sz], [5, 6, 8.5, 4, 0.2, 3])
    assert math.degrees(2 * math.atan2(qz, qw)) == pytest.approx(turn, abs=1e-3) and qx == qy == 0


def test_views_are_shared_out_equally_and_never_twice():
    places = [{"room": "a", "n": n} for n in range(100)] + [{"room": "b", "n": n} for n in range(3)]
    chosen = pinhole.spread(places, 10)
    assert sorted(p["room"] for p in chosen) == ["a"] * 7 + ["b"] * 3
    assert len({(p["room"], p["n"]) for p in chosen}) == 10
    assert len(pinhole.spread(places, 1000)) == 103


L_SHAPE = [[[0, 0], [6, 0], [6, 1], [1, 1], [1, 6], [0, 6]]]


def test_the_middle_of_an_l_shaped_room_is_inside_it():
    x, y = middle_of(L_SHAPE)
    assert contains(L_SHAPE, x, y) and not contains(L_SHAPE, 3, 3)


def room(name, x0, x1, storey="storey"):
    loop = [[x0, 0], [x1, 0], [x1, 4], [x0, 4]]
    return {"space_id": name, "kind": "room", "name": name, "parent": storey, "footprint": {"z_m": 0.0, "loops_m": [loop]},
            "geometry": {"bbox_min_m": [x0, 0, 0], "bbox_max_m": [x1, 4, 3]}}


def test_the_way_goes_through_the_door_and_only_to_rooms_that_can_be_reached():
    door = {"entity_id": "door", "geometry": {"bbox_min_m": [4, 1, 0], "bbox_max_m": [4.2, 2, 2]}}
    dataset = {"spaces": [room("a", 0, 4), room("b", 4.2, 8), room("shaft", 9, 10)], "entities": [door],
               "relations": [{"type": "connects", "source": "door", "target": t} for t in ("a", "b")]}
    places = way_of(dataset, "storey")
    assert {p["room"] for p in places} == {"a", "b"}
    assert any(math.dist((p["x"], p["y"]), (4.1, 1.5)) < 0.3 for p in places)
    keys = [(p["x"], p["y"], p["yaw"]) for p in places]
    assert len(keys) == len(set(keys)) and way_of(dataset, "storey") == places


# ---- the whole way, with a real Blender ------------------------------------------------------


def test_views_of_a_storey_are_rendered_and_agree_with_separate_rays(tmp_path, capsys):
    try:
        find_blender()
    except SceneError as problem:
        pytest.skip(str(problem))
    from test_scene import make_storey

    source, folder, scene = tmp_path / "arc.ifc", tmp_path / "set", tmp_path / "ground.usdc"
    make_storey(source, rooms=True)
    assert main(["convert-ifc", str(source), "-o", str(folder)]) == 0
    assert main(["export-scene", str(folder), "Ground", str(source), "-o", str(scene)]) == 0
    asked = ["render-views", str(folder), "Ground", str(scene), "--size", "160x120", "--views", "6", "--samples", "2", "--device", "cpu", "-o"]
    assert main([*asked, str(tmp_path / "one")]) == 0, capsys.readouterr()

    report = json.loads((tmp_path / "one" / "report.json").read_text(encoding="utf-8"))
    assert report["views"] == 6 and report["rooms_seen_from"] == 2
    assert report["check"]["index_differs"] <= 0.01 * report["check"]["pixels_checked"]
    assert report["check"]["depth_point_to_surface_m"]["p99"] < 0.002
    labels = json.loads((tmp_path / "one" / "labels.json").read_text(encoding="utf-8"))["openlabel"]
    assert {o["type"] for o in labels["objects"].values()} == {"Door", "Slab", "Wall"}
    for frame in labels["frames"].values():
        assert (tmp_path / "one" / frame["frame_properties"]["lidar_uri"]).is_file()
        for key, thing in frame["objects"].items():
            box, = thing["object_data"]["bbox"]
            values = {n["name"]: n["val"] for n in box["attributes"]["num"]}
            assert key in labels["objects"] and 0 < values["visible_share"] <= 1
            assert values["visible_pixels"] <= box["val"][2] * box["val"][3]

    # The floor is 0.2 m thick with its top at 3 m: the scanner's lowest ring must find it 1.2 m below itself.
    scan = numpy.load(tmp_path / "one" / labels["frames"]["0"]["frame_properties"]["lidar_uri"])
    floor = int(next(k for k, o in labels["objects"].items() if o["type"] == "Slab"))
    assert numpy.allclose(scan["points"][scan["index"] == floor][:, 1], 1.2, atol=1e-3)

    assert main([*asked, str(tmp_path / "two")]) == 0
    for kind in ("depth", "index", "lidar"):
        for file in sorted((tmp_path / "one" / kind).iterdir()):
            if kind == "lidar":
                a, b = numpy.load(file), numpy.load(tmp_path / "two" / kind / file.name)
                assert all(numpy.array_equal(a[k], b[k]) for k in a.files)
            else:
                assert file.read_bytes() == (tmp_path / "two" / kind / file.name).read_bytes()
    assert main([*asked, str(tmp_path / "two")]) == 2  # never into a folder that holds something
