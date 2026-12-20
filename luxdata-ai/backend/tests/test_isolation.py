"""S3 isolation planning: the cut, and the cases where there isn't one.

An isolation plan is read by somebody about to open a pipe. The failure that
matters is not a crash - it is a plan that looks complete and leaves a path to
a source open, which is indistinguishable from a correct plan until the line is
cracked. So most of this file is about the shapes where the naive answer is
wrong: trunks, parallel paths, and targets that cannot be isolated at all.
"""

from __future__ import annotations

import pytest

from bimtwin_backend.isolation import (
    STAGE_ORDER,
    boundary_devices,
    minimum_device_cut,
    reachable_without,
    sequence,
    stage_for,
)


def graph(*edges: tuple[str, str]) -> dict[str, set[str]]:
    adjacency: dict[str, set[str]] = {}
    for a, b in edges:
        adjacency.setdefault(a, set()).add(b)
        adjacency.setdefault(b, set()).add(a)
    return adjacency


# --- the minimum cut ------------------------------------------------------


def test_a_single_valve_between_source_and_target_is_the_cut():
    #  SRC - v1 - TGT
    adjacency = graph(("SRC", "v1"), ("v1", "TGT"))
    cut, feasible = minimum_device_cut("TGT", {"SRC"}, adjacency, {"v1"})
    assert feasible
    assert cut == {"v1"}


def test_both_valves_round_a_pump_must_close():
    #  SRC - v1 - PUMP - v2 - RETURN - SRC   (a loop through the pump)
    adjacency = graph(
        ("SRC", "v1"), ("v1", "PUMP"), ("PUMP", "v2"), ("v2", "ret"), ("ret", "SRC")
    )
    cut, feasible = minimum_device_cut("PUMP", {"SRC"}, adjacency, {"v1", "v2"})
    assert feasible
    assert cut == {"v1", "v2"}


def test_a_trunk_valve_that_does_not_separate_is_left_out():
    """The case the boundary walk gets wrong.

    SRC - v1 - TGT, with v2 hanging off a branch that goes nowhere near the
    source. Walking outward from TGT finds both valves; only v1 separates it.
    """
    adjacency = graph(("SRC", "v1"), ("v1", "TGT"), ("TGT", "v2"), ("v2", "spur"))
    cut, feasible = minimum_device_cut("TGT", {"SRC"}, adjacency, {"v1", "v2"})
    assert cut == {"v1"}

    # The boundary walk, for contrast, closes one more than it needs to.
    assert boundary_devices("TGT", adjacency, {"v1", "v2"}) == {"v1", "v2"}


def test_a_parallel_feed_needs_both_paths_cut():
    #  SRC - v1 - TGT  and  SRC - v2 - TGT. Closing one leaves the other feeding.
    adjacency = graph(("SRC", "v1"), ("v1", "TGT"), ("SRC", "v2"), ("v2", "TGT"))
    cut, feasible = minimum_device_cut("TGT", {"SRC"}, adjacency, {"v1", "v2"})
    assert feasible
    assert cut == {"v1", "v2"}


def test_one_valve_can_cover_several_sources_through_a_header():
    #  SRC1, SRC2 - header - v1 - TGT
    adjacency = graph(
        ("SRC1", "hdr"), ("SRC2", "hdr"), ("hdr", "v1"), ("v1", "TGT")
    )
    cut, feasible = minimum_device_cut("TGT", {"SRC1", "SRC2"}, adjacency, {"v1"})
    assert cut == {"v1"}


def test_the_smaller_of_two_possible_cuts_wins():
    # Two valves near the target, one further upstream that covers both paths.
    adjacency = graph(
        ("SRC", "up"), ("up", "a"), ("up", "b"), ("a", "TGT"), ("b", "TGT")
    )
    cut, feasible = minimum_device_cut("TGT", {"SRC"}, adjacency, {"up", "a", "b"})
    assert feasible
    assert cut == {"up"}


def test_an_already_disconnected_target_needs_no_valves():
    adjacency = graph(("SRC", "v1"), ("TGT", "spur"))
    cut, feasible = minimum_device_cut("TGT", {"SRC"}, adjacency, {"v1"})
    assert feasible
    assert cut == set()


def test_a_target_wired_straight_to_a_source_cannot_be_isolated():
    # No valve anywhere between them. "Close nothing" would be a lie; the
    # honest answer is that this cannot be isolated with what is installed.
    adjacency = graph(("SRC", "TGT"))
    cut, feasible = minimum_device_cut("TGT", {"SRC"}, adjacency, set())
    assert feasible is False
    assert cut == set()


def test_a_source_cannot_be_isolated_from_itself():
    adjacency = graph(("SRC", "v1"), ("v1", "TGT"))
    cut, feasible = minimum_device_cut("SRC", {"SRC"}, adjacency, {"v1"})
    assert feasible is False


def test_a_valve_is_not_used_to_isolate_itself():
    # Closing the valve you are about to remove does not isolate it.
    adjacency = graph(("SRC", "v1"), ("v1", "TGT"))
    cut, feasible = minimum_device_cut("v1", {"SRC"}, adjacency, {"v1"})
    assert feasible is False


# --- what the cut costs ---------------------------------------------------


def test_collateral_is_what_the_closed_valves_strand():
    adjacency = graph(
        ("SRC", "v1"), ("v1", "TGT"), ("TGT", "other"), ("other", "further")
    )
    region = reachable_without("TGT", adjacency, {"v1"})
    # The closed valve is in the region on purpose - the operator has to see
    # which device did the stopping - but nothing beyond it is.
    assert region == {"TGT", "other", "further", "v1"}
    assert "SRC" not in region

    # Collateral is the region minus the target and the devices themselves.
    collateral = region - {"TGT"} - {"v1"}
    assert collateral == {"other", "further"}


def test_closing_nothing_leaves_everything_connected():
    adjacency = graph(("SRC", "TGT"))
    assert reachable_without("TGT", adjacency, set()) == {"TGT", "SRC"}


# --- sequencing -----------------------------------------------------------


def test_electrical_is_isolated_before_fluid():
    # Pulling a valve before the pump feeding it is stopped is how somebody
    # gets hurt, so the order is part of the answer, not a presentation detail.
    devices = [
        {"tag": "V-1", "stage": "fluid"},
        {"tag": "CB-1", "stage": "electrical"},
        {"tag": "V-2", "stage": "fluid"},
    ]
    stages = sequence(devices)
    assert [s["stage"] for s in stages] == ["electrical", "fluid"]
    assert stages[0]["devices"][0]["tag"] == "CB-1"


def test_steps_are_numbered_continuously_across_stages():
    devices = [
        {"tag": "V-1", "stage": "fluid"},
        {"tag": "CB-1", "stage": "electrical"},
        {"tag": "V-2", "stage": "fluid"},
    ]
    steps = [d["step"] for s in sequence(devices) for d in s["devices"]]
    assert steps == [1, 2, 3]


def test_an_empty_stage_is_omitted_rather_than_shown_as_done():
    # This model has no drain or vent valves. Printing "잔압 해소 (0건)" would
    # read as a step that was considered and found unnecessary.
    stages = sequence([{"tag": "V-1", "stage": "fluid"}])
    assert [s["stage"] for s in stages] == ["fluid"]
    assert "residual" in STAGE_ORDER


def test_nothing_to_close_produces_no_stages():
    assert sequence([]) == []


def test_electrical_devices_are_recognised_by_role_or_system():
    assert stage_for("distribution_panel", "POWER") == "electrical"
    assert stage_for("isolation_valve", "HYD") == "fluid"
    # An electrical device on an unmapped system is still electrical.
    assert stage_for("breaker", None) == "electrical"
    # Anything on the power system is treated as electrical even if its role
    # did not map - erring toward isolating energy first.
    assert stage_for("conduit", "POWER") == "electrical"
