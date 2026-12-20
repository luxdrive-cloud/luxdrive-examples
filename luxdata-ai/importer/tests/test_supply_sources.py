"""Tests for supply-source territory and the starved/held split.

Territory answers "the chiller tripped, what loses cooling" on networks where
Revit declares no flow direction. It is deliberately reachability from a source,
not a downstream walk - these graphs are looped, so an outward orientation would
run the return leg backwards. The tests below pin that choice down, including
the loop case where edge orientation would have been wrong.
"""

from __future__ import annotations

from bimtwin_importer.graph import Graph


def make(edges, systems=None) -> Graph:
    uids = sorted({u for e in edges for u in e})
    edge_dicts = [
        {"from": a, "to": b, "medium": None, "flowFrom": None, "flowInferred": False}
        for a, b in edges
    ]
    return Graph.build(uids, edge_dicts, systems or {})


SYS = {"src": "PCW", "a": "PCW", "b": "PCW", "c": "PCW", "src2": "PCW"}


# --- territory ------------------------------------------------------------


def test_single_source_covers_its_chain():
    g = make([("src", "a"), ("a", "b")], SYS)
    territory = g.source_territory({"src"})
    assert territory["a"] == {"src"}
    assert territory["b"] == {"src"}
    assert territory["src"] == {"src"}


def test_asset_reached_by_two_sources_records_both():
    g = make([("src", "a"), ("src2", "a")], SYS)
    territory = g.source_territory({"src", "src2"})
    assert territory["a"] == {"src", "src2"}


def test_territory_is_confined_to_the_source_system():
    # The VRF condensate join: cooling water and drainage are physically
    # connected, but a chiller does not supply the building's drains.
    g = make(
        [("src", "a"), ("a", "drain")],
        {"src": "PCW", "a": "PCW", "drain": "WWT"},
    )
    territory = g.source_territory({"src"})
    assert "drain" not in territory


def test_unsystemed_nodes_stay_transparent():
    # A bare pipe carries whatever it is attached to, so it must not break a
    # territory in half.
    g = make(
        [("src", "pipe"), ("pipe", "a")],
        {"src": "PCW", "pipe": None, "a": "PCW"},
    )
    assert "a" in g.source_territory({"src"})


def test_a_source_not_in_the_graph_is_skipped():
    g = make([("a", "b")], SYS)
    assert g.source_territory({"ghost"}) == {}


def test_disjoint_sources_do_not_share_territory():
    # Two VRF circuits in one component but on separate refrigerant piping.
    g = make([("src", "a"), ("src2", "b")], SYS)
    territory = g.source_territory({"src", "src2"})
    assert territory["a"] == {"src"}
    assert territory["b"] == {"src2"}


# --- the loop case, which is why edges are not oriented -------------------


def test_territory_is_complete_on_a_ring():
    # src -- a -- b -- src  (a closed loop, as the circulating-water system is).
    # Orienting edges outward from src would have to call one leg "downstream"
    # and get the return backwards; reachability just covers the ring.
    g = make([("src", "a"), ("a", "b"), ("b", "src")], SYS)
    territory = g.source_territory({"src"})
    assert set(territory) == {"src", "a", "b"}


# --- starved vs held ------------------------------------------------------


def test_single_fed_assets_starve_when_their_source_trips():
    g = make([("src", "a"), ("a", "b")], SYS)
    territory = g.source_territory({"src"})
    starved, held = g.supply_loss("src", territory)
    assert starved == {"a", "b"}
    assert held == set()


def test_dual_fed_assets_hold_when_one_source_trips():
    #   src -- a -- b -- src2
    g = make([("src", "a"), ("a", "b"), ("b", "src2")], SYS)
    territory = g.source_territory({"src", "src2"})
    starved, held = g.supply_loss("src", territory)
    assert starved == set()
    assert held == {"a", "b", "src2"}


def test_the_source_itself_is_not_counted_as_its_own_loss():
    g = make([("src", "a")], SYS)
    territory = g.source_territory({"src"})
    starved, held = g.supply_loss("src", territory)
    assert "src" not in starved and "src" not in held


def test_within_one_component_every_source_reaches_everything():
    """The limit of undirected territory, stated as a test.

    Reachability is symmetric, so two sources in the same connected sub-network
    both reach all of it: nothing there can ever be exclusive. Redundancy
    detection therefore degenerates to "does this sub-network contain more than
    one source", and exclusivity only appears across disjoint sub-networks.
    Distinguishing a true N+1 from two sources that merely touch the same header
    needs flow direction or a supply/return label, neither of which this model has.
    """
    g = make([("src", "a"), ("a", "b"), ("b", "src2"), ("src", "own")], SYS | {"own": "PCW"})
    territory = g.source_territory({"src", "src2"})
    assert all(feeders == {"src", "src2"} for feeders in territory.values())
    starved, held = g.supply_loss("src", territory)
    assert starved == set()
    assert held == {"a", "b", "own", "src2"}


def test_exclusivity_appears_across_disjoint_sub_networks():
    # Two independent VRF circuits: each outdoor unit owns its own indoor units,
    # and losing one starves exactly those. This is the real model's shape.
    g = make([("src", "a"), ("src2", "b")], SYS)
    territory = g.source_territory({"src", "src2"})
    starved, held = g.supply_loss("src", territory)
    assert starved == {"a"}
    assert held == set()


def test_supply_loss_ignores_sources_that_do_not_reach_the_node():
    g = make([("src", "a"), ("src2", "b")], SYS)
    territory = g.source_territory({"src", "src2"})
    starved, _ = g.supply_loss("src", territory)
    assert "b" not in starved
