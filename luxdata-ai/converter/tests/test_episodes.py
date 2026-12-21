"""Runs between rooms: what the robot sees and fits through, how a run ends, and that a seed repeats it."""
import json
import math

import numpy
import pytest

from luxdata import episodes
from luxdata.cli import main
from luxdata.episodes import BEAMS, ROBOT, SCAN_M, World, drive, floor_level, plan, run, shared_zones
from luxdata.scene import SceneError, find_blender
from tests_shapes import mesh

FLOOR = ((0, 0, -0.2), (8, 4, 0))


def world_of(*boxes, **robot):
    verts, faces = mesh(FLOOR, *boxes)
    return World(verts[faces], numpy.repeat(numpy.arange(len(boxes) + 1), 12), 0.0, {**ROBOT, **robot})


def wall_with_gap(width):
    """A wall across the middle of the floor, with an opening of this width."""
    return ((3.9, -0.1, 0), (4.1, 2 - width / 2, 2.5)), ((3.9, 2 + width / 2, 0), (4.1, 4.1, 2.5))


def still():
    return numpy.random.default_rng(0)


def test_only_what_stands_in_the_robots_height_is_in_its_way():
    lintel, sill, post = ((2, 0, 2), (2.1, 4, 2.5)), ((3, 0, 0), (3.1, 4, 0.04)), ((5, 1, 0), (5.2, 1.2, 3))
    assert set(world_of(lintel, sill, post).owner) == {3}
    assert set(world_of(lintel, sill, post, height_m=2.2).owner) == {1, 3}


@pytest.mark.parametrize("width, fits", [(0.60, False), (0.90, True)])
def test_whether_it_fits_is_decided_by_the_opening(width, fits):
    way = plan(world_of(*wall_with_gap(width)), (1, 2), (7, 2))
    assert (way is not None) == fits


def test_there_is_no_way_over_a_void():
    verts, faces = mesh(((0, 0, -0.2), (3, 4, 0)), ((5, 0, -0.2), (8, 4, 0)))
    world = World(verts[faces], numpy.zeros(len(faces), dtype=int), 0.0, ROBOT)
    assert plan(world, (1, 2), (7, 2)) is None and plan(world, (1, 1), (2, 3)) is not None


def test_a_planned_run_arrives_without_touching_anything():
    world = world_of(*wall_with_gap(0.9))
    done = drive(world, plan(world, (1.05, 0.65), (7.05, 3.35)), math.pi, still())
    assert done["result"] == "arrived" and done["touched"] is None
    assert done["closest_m"] >= ROBOT["radius_m"]
    assert math.dist(done["state"][-1][:2], (7.05, 3.35)) <= episodes.NEAR_GOAL_M
    assert done["state"].shape == (len(done["action"]), 5) and done["scan"].shape == (len(done["action"]), BEAMS)
    assert abs(done["state"][:, 3]).max() <= ROBOT["speed_m_s"] + 1e-6
    steps = numpy.hypot(*numpy.diff(done["state"][:, :2], axis=0).T)
    assert numpy.allclose(steps, done["state"][1:, 3] * episodes.DT_S, atol=1e-5)  # it moves as fast as it says


def test_a_run_into_a_wall_is_a_collision_whatever_was_planned():
    world = world_of(((3.9, -0.1, 0), (4.1, 4.1, 2.5)))
    done = drive(world, numpy.array([[1.0, 2.0], [7.0, 2.0]]), 0.0, still())
    assert (done["result"], done["touched"]) == ("collision", 1)
    assert 3.9 - ROBOT["radius_m"] < done["state"][-1][0] < 3.9 - ROBOT["radius_m"] + 0.07  # one step past the touch


def test_a_run_over_the_edge_of_the_floor_is_a_collision():
    assert drive(world_of(), numpy.array([[7.0, 2.0], [12.0, 2.0]]), 0.0, still())["result"] == "collision"


def test_a_robot_that_hardly_moves_runs_out_of_time():
    world = world_of(accel_m_s2=1e-6)
    assert drive(world, numpy.array([[1.0, 2.0], [2.0, 2.0]]), 0.0, still())["result"] == "timed_out"


def test_the_scan_starts_ahead_and_goes_on_to_the_left():
    a, b = numpy.array([[2.0, -1], [-9, 3.0]]), numpy.array([[2.0, 1], [9, 3.0]])  # 2 m to the east, 3 m to the north
    ahead_east = episodes._scan(numpy.zeros(2), 0.0, a, b)
    assert ahead_east[0] == pytest.approx(2) and ahead_east[BEAMS // 4] == pytest.approx(3)
    assert ahead_east[BEAMS // 2] == SCAN_M and ahead_east[3 * BEAMS // 4] == SCAN_M
    ahead_north = episodes._scan(numpy.zeros(2), math.pi / 2, a, b)
    assert ahead_north[0] == pytest.approx(3) and ahead_north[3 * BEAMS // 4] == pytest.approx(2)


def test_the_scan_agrees_with_every_beam_tried_on_every_edge():
    random = numpy.random.default_rng(5)
    for _ in range(50):
        a = random.uniform(-6, 6, (40, 2))
        b, yaw = a + random.uniform(-2, 2, (40, 2)), random.uniform(-4, 4)
        slow = numpy.full(BEAMS, SCAN_M)
        for k in range(BEAMS):
            ray = numpy.array([math.cos(yaw + k * 2 * math.pi / BEAMS), math.sin(yaw + k * 2 * math.pi / BEAMS)])
            for p, q in zip(a, b):
                matrix = numpy.array([ray, p - q]).T
                if abs(numpy.linalg.det(matrix)) > 1e-12:
                    distance, share = numpy.linalg.solve(matrix, p)
                    if distance >= 0 and 0 <= share <= 1:
                        slow[k] = min(slow[k], distance)
        assert numpy.allclose(episodes._scan(numpy.zeros(2), yaw, a, b), slow, atol=1e-6)


def room(name, x0, x1, z=0.0):
    return {"space_id": name, "footprint": {"z_m": z, "loops_m": [[[x0, 0], [x1, 0], [x1, 4], [x0, 4]]]}}


def test_the_floor_is_the_scenes_own_and_not_the_level_a_room_states():
    verts, faces = mesh(((0, 0, -0.2), (8, 4, 0.15)))
    assert floor_level(verts[faces], {"a": room("a", 0, 4), "b": room("b", 4, 8, 0.15)}) == 0.15


def test_a_seed_repeats_its_runs_and_more_runs_keep_the_first(tmp_path):
    world, rooms = world_of(*wall_with_gap(0.9)), {"a": room("a", 0, 3.9), "b": room("b", 4.1, 8), "tiny": room("tiny", 9, 9.1)}
    names = ["floor", "left", "right"]
    first, without = run(world, rooms, names, 3, 7, 0.1, tmp_path / "one")
    again, _ = run(world, rooms, names, 5, 7, 0.1, tmp_path / "two")
    assert without == ["tiny"] and first == again[:3]
    assert first != run(world, rooms, names, 3, 8, 0.1, tmp_path / "three")[0]
    for record in first:
        a, b = (numpy.load(tmp_path / f / record["file"]) for f in ("one", "two"))
        assert all(numpy.array_equal(a[k], b[k]) for k in a.files)
        assert record["result"] != "arrived" or [record["rooms"][0], record["rooms"][-1]] == [record["start_room"], record["goal_room"]]


def test_a_storey_in_two_splits_is_found(tmp_path, capsys):
    for name, zone, split in (("a", "x/1", "train"), ("b", "x/1", "train"), ("c", "x/2", "eval"), ("d", "x/1", "eval")):
        (tmp_path / name).mkdir()
        (tmp_path / name / "report.json").write_text(json.dumps({"zone": zone, "split": split}), encoding="utf-8")
        (tmp_path / name / "episodes.jsonl").write_text("", encoding="utf-8")
    folders = [tmp_path / n for n in "abcd"]
    assert shared_zones(folders[:3]) == [] and shared_zones(folders) == ["x/1"]
    assert main(["check-splits", *map(str, folders[:3])]) == 0 and main(["check-splits", *map(str, folders)]) == 1


def test_runs_through_a_real_scene(tmp_path, capsys):
    try:
        find_blender()
    except SceneError as problem:
        pytest.skip(str(problem))
    from test_scene import make_storey

    source, folder, scene = tmp_path / "arc.ifc", tmp_path / "set", tmp_path / "ground.usdc"
    make_storey(source, rooms=True)
    assert main(["convert-ifc", str(source), "-o", str(folder)]) == 0
    assert main(["export-scene", str(folder), "Ground", str(source), "-o", str(scene)]) == 0
    asked = ["run-episodes", str(folder), "Ground", str(scene), "--episodes", "4", "-o"]
    assert main([*asked, str(tmp_path / "runs")]) == 0, capsys.readouterr()
    report = json.loads((tmp_path / "runs" / "report.json").read_text(encoding="utf-8"))
    assert report["results"]["arrived"] == 4 and report["floor_m"] == 3.0 and report["split"] == "train"
    assert main([*asked, str(tmp_path / "runs")]) == 2  # never into a folder that holds something


def test_steering_turns_on_the_spot_when_the_way_lies_to_the_side_and_slows_near_the_goal():
    way = numpy.array([[0.0, 0.0], [2.0, 0.0], [4.0, 0.0]])
    at, v, w = episodes.steer(way, 0, (0.0, 0.0), math.pi / 2, ROBOT)
    assert at == 1 and v == 0.0 and w == -ROBOT["turn_rad_s"]
    _, ahead, straight = episodes.steer(way, 0, (0.0, 0.0), 0.0, ROBOT)
    assert ahead == ROBOT["speed_m_s"] and straight == 0.0
    _, near, _ = episodes.steer(way, 2, (3.9, 0.0), 0.0, ROBOT)
    assert 0 < near < 0.3
    # The point it heads for never moves back along the way.
    assert episodes.steer(way, 2, (0.0, 0.0), 0.0, ROBOT)[0] == 2
