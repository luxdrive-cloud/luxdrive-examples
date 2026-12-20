"""Where a door is hinged. The doors here are boxes: a leaf, and a handle on one side of it."""
import math

import numpy
import pytest

from luxdata.openings import ASSUMED_OPEN_RAD, opening_of
from tests_shapes import HANDLE_HIGH, HANDLE_LOW, HINGES_LOW, LEAF, mesh, placed

def opening(operation, boxes, matrix=None):
    matrix = placed() if matrix is None else matrix
    verts, faces = mesh(*boxes)
    return opening_of(operation, "IfcDoor.OperationType", verts @ matrix[:3, :3].T + matrix[:3, 3], faces, matrix)


def swung(point, joint):
    """Where a point of the leaf is once the door stands open."""
    axis, pivot, angle = (numpy.array(joint[k]["value"]) for k in ("axis", "pivot_m", "upper_rad"))
    v = numpy.array(point) - pivot
    return pivot + v * math.cos(angle) + numpy.cross(axis, v) * math.sin(angle) + axis * axis.dot(v) * (1 - math.cos(angle))


@pytest.mark.parametrize("operation, handle, hinge_x, free_x", [
    ("SINGLE_SWING_LEFT", HANDLE_HIGH, 0.0, 0.9),
    ("SINGLE_SWING_RIGHT", HANDLE_LOW, 0.9, 0.0),
])
def test_a_leaf_turns_about_the_side_away_from_the_handle_and_towards_plus_y(operation, handle, hinge_x, free_x):
    result = opening(operation, [LEAF, handle])
    assert result["handle_check"] == "agrees"
    (joint,) = result["joints"]
    assert joint["pivot_m"]["value"] == [hinge_x, 0.15, 0.0]
    assert swung((free_x, 0.15, 1.0), joint) == pytest.approx([hinge_x, 1.05, 1.0], abs=1e-3)
    assert joint["upper_rad"] == {"value": ASSUMED_OPEN_RAD, "value_source": "assumed", "basis": "a quarter turn"}


def test_a_placed_door_opens_the_way_its_placement_faces():
    (joint,) = opening("SINGLE_SWING_LEFT", [LEAF, HANDLE_HIGH], placed(90, (10, 20, 3)))["joints"]
    assert joint["pivot_m"]["value"] == pytest.approx([9.85, 20.0, 3.0])
    # The door's own +Y is the building's -X here.
    assert swung((9.85, 20.9, 4.0), joint) == pytest.approx([8.95, 20.0, 4.0], abs=1e-3)


def test_a_door_whose_handle_is_on_its_hinge_side_gets_no_joint():
    result = opening("SINGLE_SWING_LEFT", [LEAF, HANDLE_LOW])
    assert result["handle_check"] == "disagrees"
    assert result["joints"] == []
    assert result["operation"]["value"] == "SINGLE_SWING_LEFT"


def test_hinges_at_hand_height_are_not_taken_for_a_handle():
    assert opening("SINGLE_SWING_LEFT", [LEAF, HINGES_LOW])["handle_check"] == "no_handle_found"
    assert opening("SINGLE_SWING_LEFT", [LEAF, HINGES_LOW, HANDLE_HIGH])["handle_check"] == "agrees"


def test_a_double_door_has_a_joint_at_either_end():
    joints = opening("DOUBLE_DOOR_SINGLE_SWING", [LEAF])["joints"]
    assert [j["pivot_m"]["value"][0] for j in joints] == [0.0, 0.9]
    assert [j["axis"]["value"][2] for j in joints] == [1.0, -1.0]


@pytest.mark.parametrize("operation", [None, "SLIDING_TO_LEFT"])
def test_a_door_that_is_not_said_to_be_hinged_has_no_joint(operation):
    result = opening(operation, [LEAF, HANDLE_HIGH])
    assert result["joints"] == [] and result["handle_check"] == "not_checked"
    assert (result["operation"]["value_source"] == "unknown") == (operation is None)
