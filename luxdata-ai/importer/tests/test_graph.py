"""Tests for the traversal primitives behind S2 (impact) and S3 (isolation).

Hand-built graphs with known answers, because on an 88 MB Revit model you
cannot tell a correct result from a plausible one.
"""

from __future__ import annotations

import pytest

from bimtwin_importer.graph import Graph, UnionFind


def make(edges, systems=None):
    uids = sorted({u for e in edges for u in (e[0], e[1])})
    edge_dicts = [{"from": a, "to": b, "medium": None} for a, b in edges]
    return Graph.build(uids, edge_dicts, systems or {})


# --- union-find -----------------------------------------------------------


def test_union_find_groups():
    uf = UnionFind()
    for node in "abcdef":
        uf.add(node)
    uf.union("a", "b")
    uf.union("b", "c")
    uf.union("e", "f")
    groups = uf.groups()
    assert [len(g) for g in groups] == [3, 2, 1]
    assert sorted(groups[0]) == ["a", "b", "c"]


# --- components -----------------------------------------------------------


def test_components_separates_islands():
    g = make([("a", "b"), ("b", "c"), ("x", "y")])
    sizes = [len(c) for c in g.components()]
    assert sizes == [3, 2]


def test_singleton_is_its_own_component():
    g = Graph.build(["lonely"], [])
    assert g.components() == [["lonely"]]


def test_edges_to_unknown_nodes_are_ignored():
    # The importer drops dangling edges, but the graph must not trust that.
    g = Graph.build(["a", "b"], [{"from": "a", "to": "ghost"}, {"from": "a", "to": "b"}])
    assert g.degree("a") == 1
    assert g.adjacency["a"] == {"b"}


# --- reachability ---------------------------------------------------------


def test_reachable_spans_the_component():
    g = make([("a", "b"), ("b", "c"), ("c", "d")])
    assert g.reachable("a") == {"a", "b", "c", "d"}


def test_blocked_node_stops_traversal_but_is_included():
    # A closed valve must appear in the result: the operator needs to see which
    # device stopped the propagation.
    g = make([("a", "v"), ("v", "b"), ("b", "c")])
    result = g.reachable("a", blocked={"v"})
    assert result == {"a", "v"}
    assert "c" not in result


def test_blocking_the_start_does_not_stop_the_start():
    g = make([("v", "a"), ("a", "b")])
    assert g.reachable("v", blocked={"v"}) == {"v", "a", "b"}


# --- system confinement ---------------------------------------------------
# The behaviour that cut a measured impact result from 1001 assets to 82.


def test_confinement_stops_at_a_system_boundary():
    g = make(
        [("pump", "pipe1"), ("pipe1", "drain1"), ("drain1", "drain2")],
        systems={"pump": "PCW", "pipe1": "PCW", "drain1": "WWT", "drain2": "WWT"},
    )
    assert g.reachable("pump", confine_to_system=True) == {"pump", "pipe1"}
    assert g.reachable("pump", confine_to_system=False) == {
        "pump", "pipe1", "drain1", "drain2",
    }


def test_nodes_without_a_system_are_transparent():
    # Bare pipes and fittings carry whatever they are attached to; treating
    # them as a boundary would sever almost every real network.
    g = make(
        [("pump", "fitting"), ("fitting", "terminal")],
        systems={"pump": "PCW", "fitting": None, "terminal": "PCW"},
    )
    assert g.reachable("pump", confine_to_system=True) == {"pump", "fitting", "terminal"}


def test_confinement_is_inert_when_the_start_has_no_system():
    g = make([("a", "b")], systems={"a": None, "b": "PCW"})
    assert g.reachable("a", confine_to_system=True) == {"a", "b"}


# --- isolation ------------------------------------------------------------


def test_pump_between_two_valves_needs_both():
    # The canonical case, and the one the sample model reproduced exactly:
    # a pump isolated by its suction and discharge valves.
    g = make([("v1", "pump"), ("pump", "v2"), ("v1", "header"), ("v2", "header")])
    devices = {"v1", "v2"}
    assert g.isolating_set("pump", devices) == {"v1", "v2"}


def test_collateral_excludes_the_target_and_the_devices():
    g = make([("v1", "pump"), ("pump", "v2"), ("pump", "spur")])
    isolation = {"v1", "v2"}
    collateral = g.collateral("pump", isolation)
    assert collateral == {"spur"}


def test_asset_with_no_devices_cannot_be_isolated():
    g = make([("a", "b"), ("b", "c")])
    assert g.isolating_set("a", set()) == set()


def test_unknown_target_returns_nothing():
    g = make([("a", "b")])
    assert g.isolating_set("ghost", {"a"}) == set()


def test_traversal_stops_at_the_first_device_not_beyond():
    # Walking past a closed device would over-report the isolation set.
    g = make([("t", "v1"), ("v1", "mid"), ("mid", "v2")])
    assert g.isolating_set("t", {"v1", "v2"}) == {"v1"}


def test_isolation_respects_system_confinement():
    g = make(
        [("pump", "v1"), ("pump", "drainpipe"), ("drainpipe", "v2")],
        systems={"pump": "PCW", "v1": "PCW", "drainpipe": "WWT", "v2": "WWT"},
    )
    assert g.isolating_set("pump", {"v1", "v2"}, confine_to_system=True) == {"v1"}
    assert g.isolating_set("pump", {"v1", "v2"}, confine_to_system=False) == {"v1", "v2"}


def test_boundary_walk_over_isolates_on_a_riser():
    """Documents a real limitation rather than asserting correctness.

    A device sitting on a trunk has every branch device as its boundary, so the
    walk returns all of them. Measured on the sample model: isolating one UPW
    riser valve reported 11 valves to close. Fixing this needs a supply-source
    designation so the cut can be computed directionally; the undirected
    connector graph alone cannot express "upstream".
    """
    riser = [("trunk", f"branch{i}") for i in range(4)]
    riser += [(f"branch{i}", f"v{i}") for i in range(4)]
    g = make(riser)
    devices = {f"v{i}" for i in range(4)}
    assert g.isolating_set("trunk", devices) == devices  # all four, not one


# --- degree ---------------------------------------------------------------


def test_degree_counts_distinct_neighbours():
    g = Graph.build(
        ["a", "b"],
        [{"from": "a", "to": "b"}, {"from": "b", "to": "a"}],  # duplicate pair
    )
    assert g.degree("a") == 1


def test_degree_of_unknown_node_is_zero():
    g = make([("a", "b")])
    assert g.degree("nope") == 0
