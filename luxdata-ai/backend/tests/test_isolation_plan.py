"""The plan around the cut: what it costs, and whether it may be executed.

The cut itself is tested in test_isolation.py. What matters here is the layer an
operator actually reads. Two failure modes it has to avoid:

  * An empty device list that reads as "ready to work". It arises four different
    ways and only one of them means "nothing to close".
  * A check that silently did not run. "Redundancy is fine" and "we never looked
    at redundancy" must not render the same.

Built on hand-made models rather than the real twin, so the assertions stay
about the logic instead of about this building's valve count.
"""

from __future__ import annotations

from bimtwin_backend import isolation
from bimtwin_backend.model import RedundancyGroup, Tag, TwinModel
from bimtwin_backend.sources import Reading
from bimtwin_backend.tags import PointSpec


def status_tag(tag_id: str, uid: str) -> Tag:
    return Tag(
        id=tag_id,
        spec=PointSpec("XS", "운전상태", "", "status", 1, (0, 2)),
        asset_uid=uid,
        asset_tag=tag_id.rsplit("-", 1)[0],
        element_id=None,
        role="pump",
        system="HYD",
        system_label="냉각수",
        level="1F",
        component=1,
        has_geometry=True,
        family=None,
        type_name=None,
        rated_kw=None,
        rated_flow=None,
    )


def twin_from(
    assets: dict[str, dict],
    edges: list[tuple[str, str]],
    tags: list[Tag] | None = None,
    groups: list[RedundancyGroup] | None = None,
) -> TwinModel:
    """`assets` maps uid -> the handful of fields the planner reads."""
    filled = {}
    for index, (uid, spec) in enumerate(assets.items(), start=1):
        filled[uid] = {
            "uid": uid,
            "tag": spec.get("tag", uid),
            "elementId": spec.get("elementId", 1000 + index),
            "role": spec.get("role"),
            "roleLabel": spec.get("roleLabel", spec.get("role")),
            "system": spec.get("system", "HYD"),
            "systemLabel": "냉각수",
            "level": "1F",
            "isolation": spec.get("isolation", False),
            "isSource": spec.get("source", False),
            "normallyOpen": spec.get("normallyOpen"),
        }

    tags_by_asset: dict[str, list[str]] = {}
    for tag in tags or []:
        tags_by_asset.setdefault(tag.asset_uid, []).append(tag.id)

    model = TwinModel(
        path=None,
        raw={"edges": [{"from": a, "to": b} for a, b in edges]},
        assets_by_uid=filled,
        assets_by_tag={a["tag"]: a for a in filled.values()},
        assets_by_element={a["elementId"]: a for a in filled.values()},
        tags={t.id: t for t in (tags or [])},
        tags_by_asset=tags_by_asset,
        groups={g.id: g for g in (groups or [])},
    )
    return model


def check(plan: dict, check_id: str) -> dict:
    return next(c for c in plan["permissibility"]["checks"] if c["id"] == check_id)


class FakeOrder:
    def __init__(self, uid, title="점검", order_id="WO-0001", element_id=None):
        self.asset_uid = uid
        self.title = title
        self.id = order_id
        self.element_id = element_id


# --- the four shapes of an empty device list ------------------------------


def test_a_cut_is_reported_as_a_cut():
    twin = twin_from(
        {
            "SRC": {"role": "heat_source", "source": True},
            "v1": {"role": "isolation_valve", "isolation": True},
            "TGT": {"role": "pump"},
        },
        [("SRC", "v1"), ("v1", "TGT")],
    )
    plan = isolation.plan(twin, "TGT", latest={})
    assert plan["situation"] == "cut"
    assert plan["method"] == "min_cut"
    assert [d["uid"] for d in plan["devices"]] == ["v1"]
    assert check(plan, "feasible")["severity"] == "clear"


def test_hard_piped_to_a_source_is_blocked_not_empty():
    """The dangerous one. On the real model this is 15 targets where the old
    boundary walk returned a damper to close and the target stayed connected to
    a supply source afterwards."""
    twin = twin_from(
        {
            "SRC": {"role": "heat_source", "source": True},
            "TGT": {"role": "terminal_unit"},
            "v1": {"role": "isolation_valve", "isolation": True},
        },
        [("SRC", "TGT"), ("TGT", "v1")],
    )
    plan = isolation.plan(twin, "TGT", latest={})
    assert plan["situation"] == "no_device"
    assert plan["feasible"] is False
    assert plan["devices"] == []
    assert plan["permissibility"]["verdict"] == "blocked"
    # The valve hanging off the other side is NOT offered as a plan.
    assert check(plan, "feasible")["elementIds"] == []


def test_an_unconnected_element_says_unknown_not_nothing():
    # 145 assets on the real model, mostly electrical: Revit exports no
    # electrical connectors, so panels and fire pumps have no edges at all.
    twin = twin_from(
        {"TGT": {"role": "distribution_panel"}, "other": {"role": "pump"}},
        [],
    )
    plan = isolation.plan(twin, "TGT", latest={})
    assert plan["situation"] == "disconnected"
    assert plan["method"] == "none"
    assert plan["permissibility"]["verdict"] == "blocked"
    assert "알 수 없" in check(plan, "feasible")["detail"]


def test_a_circuit_with_no_device_at_all_is_blocked():
    twin = twin_from(
        {"TGT": {"role": "pump"}, "pipe": {"role": None}},
        [("TGT", "pipe")],
    )
    plan = isolation.plan(twin, "TGT", latest={})
    assert plan["situation"] == "no_boundary"
    assert plan["permissibility"]["verdict"] == "blocked"


def test_a_source_on_its_own_circuit_falls_back_and_says_so():
    # A VRF outdoor unit: it IS the supply, so there is nothing upstream of it
    # to cut from, but the damper bounding the work area is still worth listing.
    twin = twin_from(
        {
            "TGT": {"role": "heat_source", "source": True},
            "v1": {"role": "isolation_valve", "isolation": True},
            "unit": {"role": "terminal_unit"},
        },
        [("TGT", "v1"), ("v1", "unit")],
    )
    plan = isolation.plan(twin, "TGT", latest={})
    assert plan["situation"] == "no_source_on_circuit"
    assert [d["uid"] for d in plan["devices"]] == ["v1"]
    assert check(plan, "feasible")["severity"] == "caution"
    # It must not claim the asset is isolated.
    assert "최소 차단 집합은 계산되지 않았" in check(plan, "feasible")["detail"]


def test_a_system_with_no_designated_source_uses_the_boundary_walk():
    twin = twin_from(
        {
            "TGT": {"role": "fire_pump", "system": "FP"},
            "v1": {"role": "isolation_valve", "isolation": True, "system": "FP"},
            "rest": {"role": "sprinkler", "system": "FP"},
        },
        [("TGT", "v1"), ("v1", "rest")],
    )
    plan = isolation.plan(twin, "TGT", latest={})
    assert plan["situation"] == "boundary"
    assert plan["method"] == "boundary_walk"
    assert "최소 집합이라는 보장은 없습니다" in check(plan, "feasible")["detail"]


# --- confinement -----------------------------------------------------------


def test_the_cut_does_not_run_through_another_system():
    """Cooling water and sanitary drainage are joined on this model by the VRF
    condensate. A cut allowed to cross would reach a chiller through the
    building's drains."""
    twin = twin_from(
        {
            "SRC": {"role": "heat_source", "source": True, "system": "HYD"},
            "v1": {"role": "isolation_valve", "isolation": True, "system": "HYD"},
            "TGT": {"role": "terminal_unit", "system": "HYD"},
            "drain": {"role": "drain_pit", "system": "WWT"},
            "vd": {"role": "isolation_valve", "isolation": True, "system": "WWT"},
        },
        [("SRC", "v1"), ("v1", "TGT"), ("TGT", "drain"), ("drain", "vd")],
    )
    plan = isolation.plan(twin, "TGT", latest={})
    assert [d["uid"] for d in plan["devices"]] == ["v1"]
    assert plan["collateral"]["count"] == 0  # the drain is out of scope


# --- redundancy (FR-9.9) ---------------------------------------------------


def test_dropping_a_pool_below_its_required_count_blocks():
    group = RedundancyGroup(
        id="fan:EXH", label="송풍기 풀", role="fan", system="EXH",
        members=["f1", "f2"], required=2,
    )
    twin = twin_from(
        {
            "SRC": {"role": "heat_source", "source": True},
            "v1": {"role": "isolation_valve", "isolation": True},
            "f1": {"role": "fan"},
            "f2": {"role": "fan"},
        },
        [("SRC", "v1"), ("v1", "f1")],
        groups=[group],
    )
    plan = isolation.plan(twin, "f1", latest={})
    redundancy = check(plan, "redundancy")
    assert redundancy["severity"] == "blocked"
    assert "필요 대수 미달" in redundancy["detail"]
    assert plan["permissibility"]["verdict"] == "blocked"


def test_spending_the_last_spare_is_a_caution_not_a_block():
    group = RedundancyGroup(
        id="fan:EXH", label="송풍기 풀", role="fan", system="EXH",
        members=["f1", "f2", "f3"], required=2,
    )
    twin = twin_from(
        {
            "SRC": {"role": "heat_source", "source": True},
            "v1": {"role": "isolation_valve", "isolation": True},
            "f1": {"role": "fan"}, "f2": {"role": "fan"}, "f3": {"role": "fan"},
        },
        [("SRC", "v1"), ("v1", "f1")],
        groups=[group],
    )
    plan = isolation.plan(twin, "f1", latest={})
    redundancy = check(plan, "redundancy")
    assert redundancy["severity"] == "caution"
    assert "예비 0대" in redundancy["detail"]


def test_a_member_already_stopped_counts_against_the_pool():
    """Isolating the last healthy fan of three, with one already tripped, is a
    different answer from isolating one of three healthy fans."""
    group = RedundancyGroup(
        id="fan:EXH", label="송풍기 풀", role="fan", system="EXH",
        members=["f1", "f2", "f3"], required=2,
    )
    tags = [status_tag("F2-XS", "f2")]
    twin = twin_from(
        {
            "SRC": {"role": "heat_source", "source": True},
            "v1": {"role": "isolation_valve", "isolation": True},
            "f1": {"role": "fan"}, "f2": {"role": "fan"}, "f3": {"role": "fan"},
        },
        [("SRC", "v1"), ("v1", "f1")],
        tags=tags,
        groups=[group],
    )
    tripped = {"F2-XS": Reading("F2-XS", 2.0, "good", 100.0)}
    plan = isolation.plan(twin, "f1", latest=tripped)
    assert check(plan, "redundancy")["severity"] == "blocked"

    running = {"F2-XS": Reading("F2-XS", 1.0, "good", 100.0)}
    plan = isolation.plan(twin, "f1", latest=running)
    assert check(plan, "redundancy")["severity"] == "caution"


def test_a_pool_counted_on_a_dead_sensor_is_not_reported_as_clear():
    """The optimistic reading has to be visible. A member whose status signal is
    bad was counted as available, which is the direction that overstates the
    margin, so it cannot be left implicit."""
    group = RedundancyGroup(
        id="fan:EXH", label="송풍기 풀", role="fan", system="EXH",
        members=["f1", "f2", "f3"], required=1,
    )
    twin = twin_from(
        {
            "SRC": {"role": "heat_source", "source": True},
            "v1": {"role": "isolation_valve", "isolation": True},
            "f1": {"role": "fan"}, "f2": {"role": "fan"}, "f3": {"role": "fan"},
        },
        [("SRC", "v1"), ("v1", "f1")],
        tags=[status_tag("F2-XS", "f2")],
        groups=[group],
    )
    latest = {"F2-XS": Reading("F2-XS", 0.0, "bad", 100.0)}
    redundancy = check(isolation.plan(twin, "f1", latest=latest), "redundancy")
    assert redundancy["severity"] == "caution"
    assert "불량 계측" in redundancy["detail"]


def test_a_pool_nobody_touched_reports_clear_rather_than_nothing():
    group = RedundancyGroup(
        id="fan:EXH", label="송풍기 풀", role="fan", system="EXH",
        members=["f1", "f2"], required=1,
    )
    twin = twin_from(
        {
            "SRC": {"role": "heat_source", "source": True},
            "v1": {"role": "isolation_valve", "isolation": True},
            "TGT": {"role": "pump"},
            "f1": {"role": "fan"}, "f2": {"role": "fan"},
        },
        [("SRC", "v1"), ("v1", "TGT")],
        groups=[group],
    )
    plan = isolation.plan(twin, "TGT", latest={})
    # The check still appears. A missing check and a passing check must not
    # render the same on screen.
    assert check(plan, "redundancy")["severity"] == "clear"


# --- running equipment ------------------------------------------------------


def test_a_running_machine_inside_the_region_is_a_caution():
    tags = [status_tag("TGT-XS", "TGT")]
    twin = twin_from(
        {
            "SRC": {"role": "heat_source", "source": True},
            "v1": {"role": "isolation_valve", "isolation": True},
            "TGT": {"role": "pump", "tag": "1F-P-001"},
        },
        [("SRC", "v1"), ("v1", "TGT")],
        tags=tags,
    )
    latest = {"TGT-XS": Reading("TGT-XS", 1.0, "good", 100.0)}
    running = check(isolation.plan(twin, "TGT", latest=latest), "running")
    assert running["severity"] == "caution"
    assert "1F-P-001" in running["detail"]

    latest = {"TGT-XS": Reading("TGT-XS", 0.0, "good", 100.0)}
    assert check(isolation.plan(twin, "TGT", latest=latest), "running")["severity"] == "clear"


def test_a_bad_quality_status_is_not_read_as_stopped():
    tags = [status_tag("TGT-XS", "TGT")]
    twin = twin_from(
        {
            "SRC": {"role": "heat_source", "source": True},
            "v1": {"role": "isolation_valve", "isolation": True},
            "TGT": {"role": "pump"},
        },
        [("SRC", "v1"), ("v1", "TGT")],
        tags=tags,
    )
    latest = {"TGT-XS": Reading("TGT-XS", 0.0, "bad", 100.0)}
    # A failed sensor reading 0 must not clear the check: unknown, not stopped.
    assert check(isolation.plan(twin, "TGT", latest=latest), "running")["severity"] != "clear"


def test_an_uninstrumented_region_says_it_cannot_tell():
    twin = twin_from(
        {
            "SRC": {"role": "heat_source", "source": True},
            "v1": {"role": "isolation_valve", "isolation": True},
            "TGT": {"role": "air_terminal_supply"},
        },
        [("SRC", "v1"), ("v1", "TGT")],
    )
    running = check(isolation.plan(twin, "TGT", latest={}), "running")
    assert running["severity"] == "caution"
    assert "확인 불가" in running["title"]


# --- work orders ------------------------------------------------------------


def test_open_work_on_a_device_we_must_close_blocks():
    twin = twin_from(
        {
            "SRC": {"role": "heat_source", "source": True},
            "v1": {"role": "isolation_valve", "isolation": True},
            "TGT": {"role": "pump"},
        },
        [("SRC", "v1"), ("v1", "TGT")],
    )
    plan = isolation.plan(
        twin, "TGT", latest={}, open_work_orders=[FakeOrder("v1", "밸브 패킹 교체")]
    )
    work = check(plan, "work_orders")
    assert work["severity"] == "blocked"
    assert "신뢰할 수 없" in work["detail"]


def test_open_work_elsewhere_in_the_region_is_a_caution():
    twin = twin_from(
        {
            "SRC": {"role": "heat_source", "source": True},
            "v1": {"role": "isolation_valve", "isolation": True},
            "TGT": {"role": "pump"},
            "other": {"role": "terminal_unit"},
        },
        [("SRC", "v1"), ("v1", "TGT"), ("TGT", "other")],
    )
    plan = isolation.plan(
        twin, "TGT", latest={}, open_work_orders=[FakeOrder("other", "코일 세정")]
    )
    assert check(plan, "work_orders")["severity"] == "caution"


def test_work_outside_the_region_does_not_collide():
    twin = twin_from(
        {
            "SRC": {"role": "heat_source", "source": True},
            "v1": {"role": "isolation_valve", "isolation": True},
            "TGT": {"role": "pump"},
        },
        [("SRC", "v1"), ("v1", "TGT")],
    )
    plan = isolation.plan(
        twin, "TGT", latest={}, open_work_orders=[FakeOrder("SRC", "실외기 점검")]
    )
    assert check(plan, "work_orders")["severity"] == "clear"


# --- the shape of the answer ------------------------------------------------


def test_recovery_is_the_steps_backwards():
    twin = twin_from(
        {
            "SRC": {"role": "heat_source", "source": True},
            "cb": {"role": "breaker", "isolation": True, "tag": "CB-1"},
            "v1": {"role": "isolation_valve", "isolation": True, "tag": "V-1"},
            "TGT": {"role": "pump"},
        },
        [("SRC", "cb"), ("cb", "TGT"), ("SRC", "v1"), ("v1", "TGT")],
    )
    plan = isolation.plan(twin, "TGT", latest={})
    forward = [d["tag"] for s in plan["stages"] for d in s["devices"]]
    assert forward == ["CB-1", "V-1"]            # energy before fluid
    assert [d["tag"] for d in plan["recovery"]] == ["V-1", "CB-1"]
    assert [d["step"] for d in plan["recovery"]] == [1, 2]


def test_collateral_excludes_the_target_and_the_devices():
    twin = twin_from(
        {
            "SRC": {"role": "heat_source", "source": True},
            "v1": {"role": "isolation_valve", "isolation": True},
            "TGT": {"role": "pump"},
            "a": {"role": "terminal_unit"},
            "b": {"role": "terminal_unit"},
        },
        [("SRC", "v1"), ("v1", "TGT"), ("TGT", "a"), ("a", "b")],
    )
    plan = isolation.plan(twin, "TGT", latest={})
    assert plan["collateral"]["count"] == 2
    ids = plan["collateral"]["elementIds"]
    assert twin.assets_by_uid["TGT"]["elementId"] not in ids
    assert twin.assets_by_uid["v1"]["elementId"] not in ids


def test_every_check_is_always_present():
    """A check that did not run must not be indistinguishable from one that
    passed, so the set of ids is fixed regardless of the situation."""
    twin = twin_from({"TGT": {"role": "pump"}}, [])
    plan = isolation.plan(twin, "TGT", latest={})
    ids = {c["id"] for c in plan["permissibility"]["checks"]}
    assert ids == {"feasible", "redundancy", "running", "work_orders"}


def test_an_unknown_uid_raises_rather_than_returning_an_empty_plan():
    twin = twin_from({"TGT": {"role": "pump"}}, [])
    try:
        isolation.plan(twin, "nope", latest={})
    except KeyError:
        pass
    else:
        raise AssertionError("an unknown asset must not produce a plan")
