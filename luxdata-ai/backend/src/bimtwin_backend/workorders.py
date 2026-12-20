"""FR-7.13 — work orders raised from an alarm or an asset.

Creation only. PRD §4.2 scopes CMMS integration out of v1 and stops at "작업지시
생성까지만", so this is a record of what an operator decided needs doing, not a
maintenance system.

**Persisted, unlike everything else in this backend.** Alarms, energy totals and
forecasts are all in memory on purpose: they are derived from live telemetry and
rebuild themselves within a tick of a restart. A work order is not derived from
anything - it is a human deciding that somebody must go and look at a machine -
and losing that on a restart would be losing the only copy. Append-only JSONL,
so a half-written record cannot corrupt the ones before it and the file stays
readable with `cat`.

Standard library only.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

Status = Literal["open", "closed"]
#: Mirrors alarm priorities so the two lists can be read together.
Priority = Literal["P1", "P2", "P3"]

MAX_TITLE = 200
MAX_NOTE = 2000


@dataclass
class WorkOrder:
    id: str
    title: str
    asset_uid: str | None
    asset_tag: str | None
    element_id: int | None
    system: str | None
    system_label: str | None
    level: str | None
    priority: Priority
    status: Status
    created_at: float
    created_by: str
    #: The alarm that prompted it, when there was one. Keeps the trail from
    #: "something happened" to "somebody was sent".
    source_alarm_id: str | None = None
    note: str = ""
    closed_at: float | None = None
    closed_by: str | None = None
    closing_note: str = ""

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        return {
            "id": data["id"],
            "title": data["title"],
            "assetUid": data["asset_uid"],
            "assetTag": data["asset_tag"],
            "elementId": data["element_id"],
            "system": data["system"],
            "systemLabel": data["system_label"],
            "level": data["level"],
            "priority": data["priority"],
            "status": data["status"],
            "createdAt": data["created_at"],
            "createdBy": data["created_by"],
            "sourceAlarmId": data["source_alarm_id"],
            "note": data["note"],
            "closedAt": data["closed_at"],
            "closedBy": data["closed_by"],
            "closingNote": data["closing_note"],
        }


@dataclass
class WorkOrderBook:
    """In-memory index over an append-only log."""

    path: Path
    orders: dict[str, WorkOrder] = field(default_factory=dict)
    _next: int = 1

    @classmethod
    def load(cls, path: Path) -> "WorkOrderBook":
        book = cls(path=path)
        if not path.exists():
            return book
        # Replay the log. Later records for the same id win, which is how a
        # close is recorded without rewriting the file.
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                raw = json.loads(line)
            except json.JSONDecodeError:
                # A torn final line from a kill mid-write. Skip it rather than
                # refusing to start: the records before it are still good.
                continue
            order = WorkOrder(**raw)
            book.orders[order.id] = order
        for order in book.orders.values():
            number = int(order.id.split("-")[-1]) if "-" in order.id else 0
            book._next = max(book._next, number + 1)
        return book

    # --- commands ---------------------------------------------------------

    def create(
        self,
        *,
        title: str,
        created_by: str,
        asset: dict | None,
        priority: Priority = "P3",
        note: str = "",
        source_alarm_id: str | None = None,
        now: float | None = None,
    ) -> tuple[WorkOrder | None, str | None]:
        """Raise a work order. Returns (order, refusal reason)."""
        title = (title or "").strip()
        if not title:
            return None, "a title is required"
        if len(title) > MAX_TITLE:
            return None, f"title exceeds {MAX_TITLE} characters"
        if len(note or "") > MAX_NOTE:
            return None, f"note exceeds {MAX_NOTE} characters"
        if priority not in ("P1", "P2", "P3"):
            return None, "priority must be P1, P2 or P3"

        asset = asset or {}
        order = WorkOrder(
            id=f"WO-{self._next:05d}",
            title=title,
            asset_uid=asset.get("uid"),
            asset_tag=asset.get("tag"),
            element_id=asset.get("elementId"),
            system=asset.get("system"),
            system_label=asset.get("systemLabel"),
            level=asset.get("level"),
            priority=priority,
            status="open",
            created_at=now if now is not None else time.time(),
            created_by=created_by or "viewer",
            source_alarm_id=source_alarm_id,
            note=(note or "").strip(),
        )
        self._next += 1
        self.orders[order.id] = order
        self._append(order)
        return order, None

    def close(
        self, order_id: str, who: str, closing_note: str = "", now: float | None = None
    ) -> tuple[WorkOrder | None, str | None]:
        order = self.orders.get(order_id)
        if order is None:
            return None, "no such work order"
        if order.status == "closed":
            return None, "already closed"
        order.status = "closed"
        order.closed_at = now if now is not None else time.time()
        order.closed_by = who or "viewer"
        order.closing_note = (closing_note or "").strip()
        self._append(order)
        return order, None

    # --- views ------------------------------------------------------------

    def list(self, status: Status | None = None) -> list[WorkOrder]:
        rows = [o for o in self.orders.values() if status is None or o.status == status]
        return sorted(rows, key=lambda o: (-o.created_at,))

    def open_element_ids(self) -> set[int]:
        """Elements with work outstanding, for the maintenance treatment in 3D."""
        return {
            o.element_id
            for o in self.orders.values()
            if o.status == "open" and o.element_id is not None
        }

    # --- storage ----------------------------------------------------------

    def _append(self, order: WorkOrder) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(asdict(order), ensure_ascii=False)
        # Append and flush to the OS on every write. A work order that exists on
        # screen but not on disk is the failure this file exists to prevent.
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
            handle.flush()
            os.fsync(handle.fileno())


def default_path(twin_path: Path | None = None) -> Path:
    """Beside the twin model, so a project's work travels with its data."""
    base = twin_path.parent if twin_path else Path("data") / "twin"
    return base / "workorders.jsonl"


def _atomic_write(path: Path, text: str) -> None:
    """Used only by maintenance tooling; the hot path is append-only."""
    handle = tempfile.NamedTemporaryFile(
        "w", delete=False, dir=str(path.parent), encoding="utf-8"
    )
    try:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
        handle.close()
        os.replace(handle.name, path)
    finally:
        if os.path.exists(handle.name):
            os.unlink(handle.name)
