"""Tests for flow direction: preservation, propagation and directed traversal.

Hand-built graphs with known answers. The real model cannot tell a correct
directed trace from a plausible one, and a directed trace that is quietly wrong
is worse than an undirected one that is honest about it.
"""

from __future__ import annotations

from bimtwin_importer.graph import Graph, propagate_flow


def edge(a: str, b: str, flow_from: str | None = None, inferred: bool = False) -> dict:
    """An edge as build.py emits it: `from`/`to` sorted, direction held separately."""
    lo, hi = (a, b) if a < b else (b, a)
    return {"from": lo, "to": hi, "medium": None, "flowFrom": flow_from, "flowInferred": inferred}


def make(edges, systems=None) -> Graph:
    uids = sorted({u for e in edges for u in (e["from"], e["to"])})
    return Graph.build(uids, edges, systems or {})


# --- direction is held independently of from/to ---------------------------


def test_sorted_endpoints_do_not_imply_direction():
    # "z" sorts after "a", so a direction of z->a cannot be expressed by field
    # order alone. This is exactly the case the sorted dedup key would destroy.
    g = make([edge("a", "z", flow_from="z")])
    assert g.flow_allows("z", "a", "downstream") is True
    assert g.flow_allows("a", "z", "downstream") is False
    assert g.flow_allows("a", "z", "upstream") is True


def test_edge_without_direction_reports_unknown_not_false():
    g = make([edge("a", "b")])
    assert g.flow_allows("a", "b", "downstream") is None
    assert g.flow_allows("b", "a", "downstream") is None


# --- propagation along linear runs ----------------------------------------


def test_direction_propagates_through_a_pass_through_element():
    #  a -> b    b—c unknown    => b—c becomes b -> c
    edges = [edge("a", "b", flow_from="a"), edge("b", "c")]
    stats = propagate_flow(edges)
    assert stats["inferred"] == 1
    assert edges[1]["flowFrom"] == "b"
    assert edges[1]["flowInferred"] is True


def test_propagation_runs_the_whole_chain():
    edges = [
        edge("a", "b", flow_from="a"),
        edge("b", "c"),
        edge("c", "d"),
        edge("d", "e"),
    ]
    stats = propagate_flow(edges)
    assert stats["inferred"] == 3
    assert [e["flowFrom"] for e in edges] == ["a", "b", "c", "d"]


def test_propagation_also_runs_upstream():
    # Direction known on the far end must fill the segment feeding it.
    edges = [edge("a", "b"), edge("b", "c", flow_from="b")]
    propagate_flow(edges)
    assert edges[0]["flowFrom"] == "a"


def test_propagation_stops_at_a_junction():
    # b is a tee: which branch the flow takes is a hydraulic question the
    # connector data cannot answer, so neither branch may be inferred.
    edges = [
        edge("a", "b", flow_from="a"),
        edge("b", "c"),
        edge("b", "d"),
    ]
    stats = propagate_flow(edges)
    assert stats["inferred"] == 0
    assert edges[1]["flowFrom"] is None
    assert edges[2]["flowFrom"] is None


def test_declared_direction_is_never_overwritten():
    edges = [edge("a", "b", flow_from="a"), edge("b", "c", flow_from="c")]
    propagate_flow(edges)
    assert edges[1]["flowFrom"] == "c"          # left as the model declared it
    assert edges[1]["flowInferred"] is False


def test_source_with_two_outflows_is_counted_not_propagated():
    # A return-air grille discharging into two branches: both edges flow away
    # from it. Not a contradiction, just not a conduit.
    edges = [edge("t", "a", flow_from="t"), edge("t", "b", flow_from="t")]
    stats = propagate_flow(edges)
    assert stats["nonConduits"] == 1
    assert stats["inferred"] == 0


def test_non_conduits_are_counted_once_not_once_per_pass():
    # The fixpoint loop runs several passes; counting inside it inflated this
    # sixfold on the real model (43 nodes reported as 258).
    edges = [
        edge("t", "a", flow_from="t"),
        edge("t", "b", flow_from="t"),
        # a long chain so the loop needs several passes to settle
        edge("c", "d", flow_from="c"), edge("d", "e"), edge("e", "f"), edge("f", "g"),
    ]
    stats = propagate_flow(edges)
    assert stats["nonConduits"] == 1
    assert stats["passes"] > 1


# --- directed traversal ---------------------------------------------------


def test_downstream_does_not_walk_against_known_flow():
    #   a -> b -> c   and   d -> b
    # From b, downstream is c only; a and d are upstream.
    edges = [
        edge("a", "b", flow_from="a"),
        edge("b", "c", flow_from="b"),
        edge("d", "b", flow_from="d"),
    ]
    g = make(edges)
    assert g.trace("b", direction="downstream").nodes == {"b", "c"}
    assert g.trace("b", direction="upstream").nodes == {"b", "a", "d"}
    # Undirected remains the default and is unchanged.
    assert g.reachable("b") == {"a", "b", "c", "d"}


def test_unknown_edges_are_still_crossed_by_a_directed_walk():
    # Refusing undirected edges would return almost nothing on the water
    # systems, where the model declares no direction at all.
    edges = [edge("a", "b", flow_from="a"), edge("b", "c")]
    g = make(edges)
    assert g.trace("a", direction="downstream").nodes == {"a", "b", "c"}


def test_trace_reports_how_much_direction_governed():
    edges = [edge("a", "b", flow_from="a"), edge("b", "c")]
    t = make(edges).trace("a", direction="downstream")
    assert t.directed_steps == 1
    assert t.undirected_steps == 1
    assert t.confidence == 0.5


def test_fully_undirected_trace_reports_zero_confidence():
    # This is the circulating-water case: asking for downstream returns the
    # connected region, and confidence says so rather than implying otherwise.
    edges = [edge("a", "b"), edge("b", "c")]
    t = make(edges).trace("a", direction="downstream")
    assert t.nodes == {"a", "b", "c"}
    assert t.confidence == 0.0
    assert t.directed_steps == 0


def test_pruned_neighbours_are_counted():
    edges = [edge("a", "b", flow_from="a"), edge("b", "c", flow_from="c")]
    t = make(edges).trace("b", direction="downstream")
    assert t.nodes == {"b"}
    assert t.pruned == 2


def test_each_edge_is_tallied_once_not_once_per_direction():
    # An undirected edge is examined from both ends. Counting examinations made
    # confidence read 0.33 where the region is genuinely half directed.
    edges = [edge("a", "b", flow_from="a"), edge("b", "c")]
    t = make(edges).trace("a", direction="downstream")
    assert (t.directed_steps, t.undirected_steps) == (1, 1)


def test_direction_and_system_confinement_compose():
    edges = [edge("a", "b", flow_from="a"), edge("b", "c", flow_from="b")]
    g = make(edges, {"a": "PCW", "b": "PCW", "c": "WWT"})
    assert g.trace("a", direction="downstream", confine_to_system=True).nodes == {"a", "b"}


def test_blocked_devices_still_stop_a_directed_walk():
    edges = [
        edge("a", "b", flow_from="a"),
        edge("b", "c", flow_from="b"),
        edge("c", "d", flow_from="c"),
    ]
    g = make(edges)
    assert g.trace("a", blocked={"c"}, direction="downstream").nodes == {"a", "b", "c"}
