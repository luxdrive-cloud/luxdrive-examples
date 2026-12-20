"""FR-7.13 — work orders.

The only thing in this backend that survives a restart, because it is the only
thing not derived from telemetry: a work order is a human deciding somebody must
go and look at a machine. Alarms and energy totals rebuild themselves within a
tick; this would just be gone.
"""

from __future__ import annotations

import json

import pytest

from bimtwin_backend.workorders import MAX_TITLE, WorkOrderBook


ASSET = {
    "uid": "706c1fe4-abc",
    "tag": "1F-FAN-002",
    "elementId": 17299366,
    "system": "EXH",
    "systemLabel": "배기",
    "level": "1F",
}


def book(tmp_path):
    return WorkOrderBook.load(tmp_path / "workorders.jsonl")


# --- creation -------------------------------------------------------------


def test_a_work_order_carries_the_asset_it_is_against(tmp_path):
    b = book(tmp_path)
    order, refusal = b.create(
        title="배기팬 베어링 점검", created_by="hong", asset=ASSET, priority="P2"
    )
    assert refusal is None
    assert order.id == "WO-00001"
    assert order.asset_tag == "1F-FAN-002"
    assert order.element_id == 17299366
    assert order.system_label == "배기"
    assert order.status == "open"


def test_a_title_is_required(tmp_path):
    b = book(tmp_path)
    assert b.create(title="", created_by="x", asset=ASSET)[1] is not None
    assert b.create(title="   ", created_by="x", asset=ASSET)[1] is not None


def test_an_overlong_title_is_refused(tmp_path):
    b = book(tmp_path)
    _, refusal = b.create(title="x" * (MAX_TITLE + 1), created_by="x", asset=ASSET)
    assert refusal is not None


def test_an_unknown_priority_is_refused(tmp_path):
    b = book(tmp_path)
    assert b.create(title="t", created_by="x", asset=ASSET, priority="P9")[1] is not None


def test_it_can_be_raised_without_an_asset(tmp_path):
    # Raised from a general observation rather than a specific machine.
    b = book(tmp_path)
    order, refusal = b.create(title="기계실 순회 점검", created_by="x", asset=None)
    assert refusal is None
    assert order.asset_tag is None


def test_the_alarm_that_prompted_it_is_recorded(tmp_path):
    # Keeps the trail from "something happened" to "somebody was sent".
    b = book(tmp_path)
    order, _ = b.create(
        title="t", created_by="x", asset=ASSET, source_alarm_id="A00001"
    )
    assert order.source_alarm_id == "A00001"


def test_ids_do_not_repeat(tmp_path):
    b = book(tmp_path)
    ids = {b.create(title=f"t{i}", created_by="x", asset=ASSET)[0].id for i in range(5)}
    assert len(ids) == 5


# --- closing --------------------------------------------------------------


def test_closing_records_who_and_when(tmp_path):
    b = book(tmp_path)
    order, _ = b.create(title="t", created_by="x", asset=ASSET)
    closed, refusal = b.close(order.id, who="kim", closing_note="베어링 교체 완료")
    assert refusal is None
    assert closed.status == "closed"
    assert closed.closed_by == "kim"
    assert closed.closing_note == "베어링 교체 완료"
    assert closed.closed_at is not None


def test_closing_twice_is_refused(tmp_path):
    b = book(tmp_path)
    order, _ = b.create(title="t", created_by="x", asset=ASSET)
    b.close(order.id, who="kim")
    assert b.close(order.id, who="kim")[1] == "already closed"


def test_closing_an_unknown_order_is_refused(tmp_path):
    assert book(tmp_path).close("WO-99999", who="kim")[1] is not None


# --- persistence, which is the point --------------------------------------


def test_work_orders_survive_a_restart(tmp_path):
    first = book(tmp_path)
    created, _ = first.create(title="배기팬 점검", created_by="hong", asset=ASSET)

    reloaded = book(tmp_path)
    assert created.id in reloaded.orders
    assert reloaded.orders[created.id].title == "배기팬 점검"
    assert reloaded.orders[created.id].status == "open"


def test_a_close_survives_a_restart(tmp_path):
    first = book(tmp_path)
    order, _ = first.create(title="t", created_by="x", asset=ASSET)
    first.close(order.id, who="kim", closing_note="완료")

    reloaded = book(tmp_path)
    assert reloaded.orders[order.id].status == "closed"
    assert reloaded.orders[order.id].closing_note == "완료"


def test_ids_continue_after_a_restart(tmp_path):
    # Reusing WO-00001 after a restart would silently overwrite history.
    first = book(tmp_path)
    first.create(title="a", created_by="x", asset=ASSET)
    first.create(title="b", created_by="x", asset=ASSET)

    reloaded = book(tmp_path)
    fresh, _ = reloaded.create(title="c", created_by="x", asset=ASSET)
    assert fresh.id == "WO-00003"


def test_a_torn_final_line_does_not_stop_startup(tmp_path):
    # A kill mid-write leaves half a line. The records before it are still
    # good, and refusing to start would lose all of them.
    path = tmp_path / "workorders.jsonl"
    b = WorkOrderBook.load(path)
    good, _ = b.create(title="good", created_by="x", asset=ASSET)
    with path.open("a", encoding="utf-8") as handle:
        handle.write('{"id": "WO-00002", "title": "tor')

    reloaded = WorkOrderBook.load(path)
    assert good.id in reloaded.orders
    assert len(reloaded.orders) == 1


def test_the_log_is_append_only(tmp_path):
    # Closing writes a second record rather than rewriting the first, so the
    # file is a history and not just a current state.
    path = tmp_path / "workorders.jsonl"
    b = WorkOrderBook.load(path)
    order, _ = b.create(title="t", created_by="x", asset=ASSET)
    b.close(order.id, who="kim")

    lines = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l]
    assert len(lines) == 2
    assert lines[0]["status"] == "open"
    assert lines[1]["status"] == "closed"


# --- views ----------------------------------------------------------------


def test_open_element_ids_drive_the_maintenance_treatment(tmp_path):
    b = book(tmp_path)
    open_order, _ = b.create(title="a", created_by="x", asset=ASSET)
    other, _ = b.create(
        title="b", created_by="x", asset={**ASSET, "elementId": 999, "uid": "other"}
    )
    b.close(other.id, who="kim")

    assert b.open_element_ids() == {17299366}


def test_listing_filters_by_status(tmp_path):
    b = book(tmp_path)
    a, _ = b.create(title="a", created_by="x", asset=ASSET)
    b.create(title="b", created_by="x", asset=ASSET)
    b.close(a.id, who="kim")

    assert len(b.list()) == 2
    assert [o.status for o in b.list("open")] == ["open"]
    assert [o.status for o in b.list("closed")] == ["closed"]
