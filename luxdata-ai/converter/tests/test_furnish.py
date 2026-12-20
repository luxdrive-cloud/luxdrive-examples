"""Furniture put in at random: never in a wall, never across a way, never near a door, and the same for the same seed."""
import json
import math

import numpy
import pytest

from luxdata import cli, furnish
from luxdata.cli import main
from luxdata.episodes import ROBOT, World
from luxdata.furnish import KINDS, PREFIX, boxes_of, keep_clear, meshes_of, scatter
from luxdata.scene import SceneError, find_blender
from tests_shapes import mesh

FLOOR = ((0, 0, -0.2), (8, 4, 0))
OUTER = (((-0.2, -0.2, 0), (8.2, 0, 2.5)), ((-0.2, 4, 0), (8.2, 4.2, 2.5)),
         ((-0.2, 0, 0), (0, 4, 2.5)), ((8, 0, 0), (8.2, 4, 2.5)))


def room(*boxes, classes=None):
    verts, faces = mesh(FLOOR, *OUTER, *boxes)
    count = 1 + len(OUTER) + len(boxes)
    world = World(verts[faces], numpy.repeat(numpy.arange(count), 12), 0.0, dict(ROBOT))
    return world, numpy.array(classes or ["Slab"] + ["Wall"] * (count - 1))


def footprint(piece):
    points, _ = meshes_of(piece)
    return points[:, :2] + piece["origin"][:2]


def test_the_same_seed_puts_the_same_pieces_in_the_same_places():
    world, classes = room()
    first, _ = scatter(world, classes, 0.13, seed=3)
    again, _ = scatter(world, classes, 0.13, seed=3)
    other, _ = scatter(world, classes, 0.13, seed=4)
    assert first == again and first != other


def test_pieces_cover_about_the_share_asked_and_stay_inside_the_walls():
    world, classes = room()
    pieces, summary = scatter(world, classes, 0.13, seed=0)
    assert 0.13 <= summary["covered_share"] < 0.2 and summary["pieces"] == len(pieces) > 3
    for piece in pieces:
        corners = footprint(piece)
        assert (corners >= -1e-9).all() and (corners <= (8, 4)).all(), piece
        assert piece["entity_id"].startswith(PREFIX) and piece["kind"] in KINDS


def test_a_piece_against_a_wall_stands_close_to_it():
    world, classes = room()
    pieces, _ = scatter(world, classes, 0.2, seed=1)
    against = [p for p in pieces if KINDS[p["kind"]]["against_wall"]]
    assert against
    for piece in against:
        corners = footprint(piece)
        to_wall = min(corners[:, 0].min(), corners[:, 1].min(), 8 - corners[:, 0].max(), 4 - corners[:, 1].max())
        assert to_wall < 0.2, piece


def test_no_piece_cuts_the_room_in_two_or_closes_off_a_corner():
    """A wall with a gap a piece would fit in. Judged again from the pieces' own triangles, not from the grid they were placed on."""
    gap_wall = (((3.9, 0, 0), (4.1, 1.5, 2.5)), ((3.9, 2.5, 0), (4.1, 4, 2.5)))
    world, classes = room(*gap_wall)
    assert len(numpy.unique(world.area[world.free])) == 1
    for seed in range(5):
        pieces, _ = scatter(world, classes, 0.25, seed=seed)
        verts, faces = mesh(FLOOR, *OUTER, *gap_wall)
        triangles = [verts[faces]] + [(lambda p, f: (p + piece["origin"])[f])(*meshes_of(piece)) for piece in pieces]
        triangles = numpy.concatenate(triangles)
        furnished = World(triangles, numpy.zeros(len(triangles), dtype=int), 0.0, dict(ROBOT))
        assert len(numpy.unique(furnished.area[furnished.free])) == 1, seed
        assert furnished.free.sum() > 0.1 * world.free.sum()  # a quarter of a small room taken leaves little room for a robot


def test_nothing_is_put_near_a_door():
    world, classes = room(((3.9, 1.6, 0), (4.1, 2.4, 2.1)), classes=["Slab"] + ["Wall"] * 4 + ["Door"])
    near = keep_clear(world, classes)
    assert near.any()
    for seed in range(3):
        pieces, _ = scatter(world, classes, 0.2, seed=seed)
        for piece in pieces:
            corners = footprint(piece)
            assert numpy.hypot(*(corners.mean(axis=0) - (4, 2))) > 1.0 - 0.1, piece


def test_a_full_room_stops_without_reaching_the_share():
    world, classes = room()
    pieces, summary = scatter(world, classes, 0.59, seed=0, tries=300)
    assert summary["covered_share"] < 0.59 and summary["draws_without_room"] == 300


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_every_kind_is_inside_its_size(kind):
    random = numpy.random.default_rng(0)
    width, depth, height = (span[1] for span in KINDS[kind]["size"])
    boxes = numpy.array(boxes_of(kind, width, depth, height, random))
    assert (boxes[:, 0, :2] >= (-width / 2 - 1e-9, -1e-9)).all() and (boxes[:, 1, :2] <= (width / 2 + 1e-9, depth + 1e-9)).all()
    assert boxes[:, 1, 2].max() <= height * (3 if kind == "box" else 1) + 1e-9 and boxes[:, 0, 2].min() >= 0


def test_the_cli_and_the_module_agree_on_the_prefix():
    assert cli.FURNITURE == furnish.PREFIX


def test_a_furnished_scene_is_rendered_run_through_and_labelled(tmp_path, capsys):
    try:
        find_blender()
    except SceneError as problem:
        pytest.skip(str(problem))
    from test_scene import make_storey

    source, folder, scene, furnished = tmp_path / "arc.ifc", tmp_path / "set", tmp_path / "ground.usdc", tmp_path / "f.usda"
    make_storey(source, rooms=True)
    assert main(["convert-ifc", str(source), "-o", str(folder)]) == 0
    assert main(["export-scene", str(folder), "Ground", str(source), "-o", str(scene)]) == 0
    assert main(["furnish", str(folder), "Ground", str(scene), "-o", str(furnished), "--seed", "2", "--share", "0.1"]) == 0, capsys.readouterr()
    report = json.loads(furnished.with_suffix(".report.json").read_text(encoding="utf-8"))
    assert report["pieces"] and report["scene"]["objects_missing"] == [] and report["scene"]["validation"]["problems"] == 0
    text = furnished.read_text(encoding="utf-8")
    assert 'luxdata:valueSource = "assumed"' in text and text.count("luxdata:kind") == len(report["pieces"])
    assert main(["furnish", str(folder), "Ground", str(furnished), "-o", str(tmp_path / "twice.usdc")]) == 2

    assert main(["run-episodes", str(folder), "Ground", str(furnished), "--episodes", "4", "-o", str(tmp_path / "runs")]) == 0
    runs = json.loads((tmp_path / "runs" / "report.json").read_text(encoding="utf-8"))
    assert runs["results"]["collision"] == 0 and runs["results"]["timed_out"] == 0
    assert main(["render-views", str(folder), "Ground", str(furnished), "--views", "2", "--samples", "4", "--size", "64x48",
                 "--no-lidar", "-o", str(tmp_path / "views")]) in (0, 1), capsys.readouterr()
    labels = json.loads((tmp_path / "views" / "labels.json").read_text(encoding="utf-8"))["openlabel"]["objects"]
    added = [o for o in labels.values() if o["name"].startswith(PREFIX)]
    assert all(o["type"] in KINDS for o in added)
    assert math.isfinite(report["floor_m"])
