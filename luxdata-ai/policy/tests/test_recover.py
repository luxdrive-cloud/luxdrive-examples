"""recover.py: when it takes over, that it backs out first, and the way it finds round an open leaf."""
import math
import sys
from pathlib import Path

import numpy

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import recover as R  # noqa: E402

E = R.E
ROBOT = {**E.ROBOT}


def world(*lines):
    """A 6 x 4 m floor with lines standing on it."""
    corners = numpy.array([[0, 0, 0], [6, 0, 0], [6, 4, 0], [0, 4, 0]], dtype=float)
    faces = [corners[[0, 1, 2]], corners[[0, 2, 3]]]
    for (ax, ay), (bx, by) in lines:
        p = numpy.array([[ax, ay, 0], [bx, by, 0], [bx, by, 2], [ax, ay, 2]], dtype=float)
        faces += [p[[0, 1, 2]], p[[0, 2, 3]]]
    return E.World(numpy.array(faces), numpy.zeros(len(faces), dtype=int), 0.0, ROBOT)


def test_it_takes_over_only_after_standing_still_and_first_backs_away_from_the_wall():
    w = world(((3.0, 0.0), (3.0, 3.0)))
    recovery = R.Recovery(w, numpy.array([5.0, 1.0]))
    here = numpy.array([2.72, 1.0])  # 3 cm off the wall it has to go round
    waited = 0
    while (taken := recovery.wants(here, 0.0, ROBOT)) is None:
        waited += 1
        assert waited < 100
    assert waited * E.DT_S >= R.STUCK_S
    assert taken[2][0] < 0  # the first point lies behind it
    moving = R.Recovery(w, numpy.array([5.0, 1.0]))
    assert all(moving.wants(numpy.array([0.5 + 0.02 * k, 1.0]), 0.0, ROBOT) is None for k in range(100))


def test_it_hands_back_after_a_metre():
    recovery = R.Recovery(world(), numpy.array([5.0, 2.0]))
    here, yaw, driven = numpy.array([1.0, 2.0]), 0.0, 0.0
    while recovery.wants(here, yaw, ROBOT) is None:
        pass
    while (taken := recovery.wants(here, yaw, ROBOT)) is not None:
        yaw += taken[1] * E.DT_S
        step = taken[0] * E.DT_S * numpy.array([math.cos(yaw), math.sin(yaw)])
        here, driven = here + step, driven + float(numpy.hypot(*step))
        assert driven < 1.5
    assert driven >= R.AGAIN_M - 0.05


def test_the_way_round_a_leaf_keeps_clear_of_the_leaf_and_the_furniture():
    # A wall across y = 1 with a doorway from x = 2 to 2.9; the leaf stands open towards the robot; a cabinet beyond it.
    still = [((0.0, 1.0), (2.0, 1.0)), ((2.9, 1.0), (6.0, 1.0)), ((1.0, 2.8), (4.0, 2.8))]
    w = world(*still)
    a, b = numpy.array([p for p, _ in still]), numpy.array([q for _, q in still])
    hinge, edge = numpy.array([2.0, 1.0]), numpy.array([2.0, 1.86])
    way = R.round_a_leaf(w, a, b, hinge, edge, numpy.array([1.6, 1.6]), numpy.array([2.5, 0.4]))
    assert way is not None
    gaps = E._distances
    for p in way[:-1]:
        assert gaps(p, numpy.vstack([a, [hinge]]), numpy.vstack([b, [edge]])).min() >= ROBOT["radius_m"] + R.TIGHT_M - 1e-6
    shut = [((0.0, 1.0), (6.0, 1.0))]
    assert R.round_a_leaf(world(*shut), numpy.array([shut[0][0]]), numpy.array([shut[0][1]]), hinge, edge,
                          numpy.array([1.6, 1.6]), numpy.array([2.5, 0.4])) is None
