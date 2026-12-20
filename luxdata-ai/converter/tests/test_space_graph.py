"""The space graph on shapes small enough to check by hand: boxes for rooms, slabs for doors."""
import numpy
import pytest

from luxdata import space_graph as g
from luxdata.reference import compare


def box(x0, y0, z0, x1, y1, z1):
    """A closed box as (vertices, triangles) with outward-facing triangles."""
    v = numpy.array([
        [x0, y0, z0], [x1, y0, z0], [x1, y1, z0], [x0, y1, z0],
        [x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1],
    ], dtype=float)
    f = numpy.array([
        [0, 2, 1], [0, 3, 2],  # bottom, facing down
        [4, 5, 6], [4, 6, 7],  # top
        [0, 1, 5], [0, 5, 4], [1, 2, 6], [1, 6, 5], [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7],
    ])
    return v, f


@pytest.fixture
def rooms():
    # Two rooms side by side with a 0.2 m wall between them (x 4.0 to 4.2), and a corridor below both.
    return [
        g.footprint_of("ds:a", *box(0, 1.2, 0, 4, 5, 3)),
        g.footprint_of("ds:b", *box(4.2, 1.2, 0, 8, 5, 3)),
        g.footprint_of("ds:corridor", *box(0, 0, 0, 8, 1, 3)),
    ]


def test_a_rooms_floor_is_its_outline(rooms):
    a = rooms[0]
    assert len(a.loops) == 1
    assert sorted(a.loops[0]) == [[0.0, 1.2], [0.0, 5.0], [4.0, 1.2], [4.0, 5.0]]
    assert a.contains(2, 3, 1.0)
    assert not a.contains(4.1, 3, 1.0)       # in the wall
    assert not a.contains(2, 3, 4.0)         # above the room


def test_a_door_joins_the_room_on_either_side(rooms):
    door_in_wall = box(4.0, 2.0, 0, 4.2, 2.9, 2.1)[0]          # in the wall between a and b
    door_to_corridor = box(1.0, 1.0, 0, 1.9, 1.2, 2.1)[0]      # in the wall between a and the corridor
    relations, joined = g.connect_doors({"ds:d1": door_in_wall, "ds:d2": door_to_corridor}, rooms)

    pairs = {(r["source"], r["target"]) for r in relations}
    assert pairs == {("ds:d1", "ds:a"), ("ds:d1", "ds:b"), ("ds:d2", "ds:a"), ("ds:d2", "ds:corridor")}
    assert joined == {"ds:d1": 2, "ds:d2": 2}
    assert all(r["type"] == "connects" and r["value_source"] == "inferred" for r in relations)
    assert all(r["detail"]["probe_m"] == 0.15 for r in relations)


def test_an_outside_door_joins_one_room_and_a_stray_one_none(rooms):
    outside = box(-0.2, 2.0, 0, 0.0, 2.9, 2.1)[0]               # in the outer wall of a
    stray = box(20, 20, 0, 20.9, 20.2, 2.1)[0]
    relations, joined = g.connect_doors({"ds:out": outside, "ds:stray": stray}, rooms)
    assert joined == {"ds:out": 1, "ds:stray": 0}
    assert [(r["source"], r["target"]) for r in relations] == [("ds:out", "ds:a")]


def test_a_door_on_another_storey_does_not_join_this_ones_rooms(rooms):
    upstairs = box(4.0, 2.0, 3.5, 4.2, 2.9, 5.6)[0]
    relations, joined = g.connect_doors({"ds:up": upstairs}, rooms)
    assert relations == [] and joined == {"ds:up": 0}


def test_a_rotated_door_is_probed_across_its_own_plane():
    # A wall running at 45 degrees: rooms on either side of the line y = x.
    def turned(vf):
        v, f = vf
        angle = numpy.pi / 4
        turn = numpy.array([[numpy.cos(angle), -numpy.sin(angle), 0], [numpy.sin(angle), numpy.cos(angle), 0], [0, 0, 1]])
        return v @ turn.T, f

    rooms = [g.footprint_of("ds:left", *turned(box(-4, 0.1, 0, 4, 4, 3))), g.footprint_of("ds:right", *turned(box(-4, -4, 0, 4, -0.1, 3)))]
    door = turned(box(-0.45, -0.1, 0, 0.45, 0.1, 2.1))[0]
    relations, joined = g.connect_doors({"ds:d": door}, rooms)
    assert joined == {"ds:d": 2}
    assert {r["target"] for r in relations} == {"ds:left", "ds:right"}


def test_a_stair_joins_the_rooms_it_passes_through():
    stairwells = [g.footprint_of("ds:lower", *box(0, 0, 0, 3, 6, 3)), g.footprint_of("ds:upper", *box(0, 0, 3.5, 3, 6, 6.5))]
    elsewhere = g.footprint_of("ds:office", *box(10, 0, 0, 14, 6, 3))
    stair = box(0.5, 0.5, 0, 2.5, 5.5, 3.5)[0]
    relations = g.connect_vertical({"ds:stair": stair}, [*stairwells, elsewhere])
    assert {r["target"] for r in relations} == {"ds:lower", "ds:upper"}


def test_rooms_sharing_an_unwalled_edge_are_open_to_each_other():
    lounge = g.footprint_of("ds:lounge", *box(0, 1, 0, 6, 5, 3))
    corridor = g.footprint_of("ds:corridor", *box(0, 0, 0, 12, 1, 3))
    office = g.footprint_of("ds:office", *box(6.2, 1.2, 0, 12, 5, 3))     # behind walls: a gap on both sides
    relations = g.open_passages([lounge, corridor, office], blockers=[])
    assert [(r["source"], r["target"], r["detail"]) for r in relations] == [
        ("ds:corridor", "ds:lounge", {"clear_width_m": 6.0})
    ]
    assert relations[0]["value_source"] == "inferred"


def test_a_partition_on_the_shared_edge_closes_it_unless_a_gap_is_left():
    lounge = g.footprint_of("ds:lounge", *box(0, 1, 0, 6, 5, 3))
    corridor = g.footprint_of("ds:corridor", *box(0, 0, 0, 12, 1, 3))
    glass = ([0.0, 0.95, 0.0], [6.0, 1.05, 2.5])                           # a full-length glass partition
    assert g.open_passages([lounge, corridor], blockers=[glass]) == []
    with_gap = ([0.0, 0.95, 0.0], [4.5, 1.05, 2.5])                         # leaves 1.5 m clear
    relations = g.open_passages([lounge, corridor], blockers=[with_gap])
    assert relations[0]["detail"]["clear_width_m"] == pytest.approx(1.5, abs=0.11)
    low_kerb = ([0.0, 0.95, 0.0], [6.0, 1.05, 0.1])                         # below the lowest check height
    assert len(g.open_passages([lounge, corridor], blockers=[low_kerb])) == 1


def dataset_of(rooms, relations, entities=()):
    return {
        "spaces": [{"space_id": r, "kind": "room", "name": r.split(":")[1], "geometry": None} for r in rooms],
        "entities": [{"entity_id": e, "geometry": None, "semantic": {"class": "Door"}} for e in entities],
        "relations": relations,
    }


def test_the_route_names_the_doors_and_open_passages_it_takes():
    relations = [
        {"type": "connects", "source": "ds:d1", "target": "ds:a"}, {"type": "connects", "source": "ds:d1", "target": "ds:hall"},
        {"type": "open_to", "source": "ds:hall", "target": "ds:lounge"},
        {"type": "connects", "source": "ds:out", "target": "ds:hall"},     # an outside door joins nothing to nothing
    ]
    dataset = dataset_of(["ds:a", "ds:hall", "ds:lounge", "ds:island"], relations, ["ds:d1", "ds:out"])
    assert g.route(dataset, "ds:a", "ds:lounge") == [
        {"room": "ds:a", "via": None}, {"room": "ds:hall", "via": "ds:d1"}, {"room": "ds:lounge", "via": None},
    ]
    assert g.route(dataset, "ds:a", "ds:island") is None
    assert [len(group) for group in g.components(g.graph_of(dataset))] == [3, 1]


def test_comparing_with_a_reference_counts_door_room_pairs():
    relations = [
        {"type": "connects", "source": "ds:d1", "target": "ds:a"}, {"type": "connects", "source": "ds:d1", "target": "ds:hall"},
        {"type": "connects", "source": "ds:d2", "target": "ds:hall"},
        {"type": "connects", "source": "ds:d3", "target": "ds:a"},          # not in the reference: ignored
    ]
    dataset = dataset_of(["ds:a", "ds:b", "ds:hall"], relations, ["ds:d1", "ds:d2", "ds:d3"])
    result = compare(dataset, {"doors": {"ds:d1": ["a", "hall"], "ds:d2": ["b", "hall"]}})
    assert (result["pairs_in_reference"], result["pairs_in_dataset"], result["correct"]) == (4, 3, 3)
    assert result["precision"] == 1.0 and result["recall"] == 0.75
    assert result["missing"] == ["ds:d2 -> b"] and result["unexpected"] == []
