"""SQLite-backed job store.

The queue is persistent on purpose: a restart must not lose queued work, and a
job that was mid-flight when the worker died has to be visible as
`interrupted` rather than silently stuck on `running`.

Every call opens its own connection, which keeps the store usable from the
event loop thread and from `asyncio.to_thread` workers without sharing handles.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from .models import Job, JobProgress, JobStatus, JobType, TERMINAL_STATUSES

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id              TEXT PRIMARY KEY,
    type            TEXT NOT NULL,
    status          TEXT NOT NULL,
    label           TEXT,
    priority        INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL,
    started_at      TEXT,
    finished_at     TEXT,
    progress        TEXT NOT NULL DEFAULT '{}',
    exit_code       INTEGER,
    error           TEXT,
    result          TEXT,
    artifacts       TEXT NOT NULL DEFAULT '[]',
    pid             INTEGER,
    duration_sec    REAL,
    idempotency_key TEXT,
    spec            TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS jobs_queue ON jobs (status, priority DESC, created_at);
CREATE UNIQUE INDEX IF NOT EXISTS jobs_idem ON jobs (idempotency_key)
    WHERE idempotency_key IS NOT NULL;
"""


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def new_job_id() -> str:
    return "j_" + uuid.uuid4().hex[:12]


class JobStore:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        # Serialises writes; SQLite handles concurrent readers via WAL.
        self._write_lock = threading.Lock()
        with self._conn() as conn:
            conn.executescript(SCHEMA)

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        """A connection that is always committed and always closed.

        `sqlite3.Connection.__exit__` commits but leaves the handle open, so the
        close has to be explicit. isolation_level=None keeps transactions under
        our control, which `claim_next` relies on.
        """
        conn = sqlite3.connect(self.db_path, timeout=30.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            yield conn
        finally:
            conn.close()

    # --- writes ------------------------------------------------------------

    def create(
        self,
        job_type: JobType,
        spec: dict[str, Any],
        label: str | None = None,
        priority: int = 0,
        idempotency_key: str | None = None,
        job_id: str | None = None,
    ) -> Job:
        """Insert a queued job.

        `job_id` may be supplied so the caller can finish preparing the job's
        directory *before* the row becomes claimable - the dispatcher can pick
        up a queued job the instant it exists.
        """
        job_id = job_id or new_job_id()
        now = utcnow()
        with self._write_lock, self._conn() as conn:
            conn.execute(
                "INSERT INTO jobs (id, type, status, label, priority, created_at, "
                "idempotency_key, spec) VALUES (?,?,?,?,?,?,?,?)",
                (
                    job_id,
                    job_type.value,
                    JobStatus.queued.value,
                    label,
                    priority,
                    now,
                    idempotency_key,
                    json.dumps(spec, default=str),
                ),
            )
        return self.get(job_id)  # type: ignore[return-value]

    def update(self, job_id: str, **fields: Any) -> None:
        if not fields:
            return
        encoded: dict[str, Any] = {}
        for key, value in fields.items():
            if key in ("progress", "result", "artifacts", "spec"):
                encoded[key] = json.dumps(value, default=str) if value is not None else None
            elif isinstance(value, (JobStatus, JobType)):
                encoded[key] = value.value
            else:
                encoded[key] = value
        assignments = ", ".join(f"{k} = ?" for k in encoded)
        with self._write_lock, self._conn() as conn:
            conn.execute(
                f"UPDATE jobs SET {assignments} WHERE id = ?",
                (*encoded.values(), job_id),
            )

    def claim_next(self) -> Job | None:
        """Atomically move the highest-priority queued job to `running`."""
        with self._write_lock, self._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT id FROM jobs WHERE status = ? "
                "ORDER BY priority DESC, created_at ASC LIMIT 1",
                (JobStatus.queued.value,),
            ).fetchone()
            if row is None:
                conn.execute("COMMIT")
                return None
            conn.execute(
                "UPDATE jobs SET status = ?, started_at = ? WHERE id = ?",
                (JobStatus.running.value, utcnow(), row["id"]),
            )
            conn.execute("COMMIT")
            claimed = row["id"]
        return self.get(claimed)

    def recover_orphans(self) -> list[dict[str, Any]]:
        """Mark jobs that were `running` when the worker stopped.

        The work did not finish and we cannot tell how far it got. Returns
        `{"id", "pid"}` per job: a hard kill of the worker (as opposed to a
        clean shutdown) leaves its Blender children alive, and the caller uses
        the recorded pid to clean them up.
        """
        with self._write_lock, self._conn() as conn:
            rows = conn.execute(
                "SELECT id, pid FROM jobs WHERE status = ?", (JobStatus.running.value,)
            ).fetchall()
            orphans = [{"id": r["id"], "pid": r["pid"]} for r in rows]
            if orphans:
                conn.executemany(
                    "UPDATE jobs SET status = ?, finished_at = ?, "
                    "error = ?, pid = NULL WHERE id = ?",
                    [
                        (
                            JobStatus.interrupted.value,
                            utcnow(),
                            "the worker stopped while this job was running",
                            orphan["id"],
                        )
                        for orphan in orphans
                    ],
                )
        return orphans

    def cancel_if_queued(self, job_id: str) -> bool:
        """Cancel a job only while it is still queued.

        Conditional on the status so it cannot clobber a job the dispatcher
        claimed a moment earlier.
        """
        with self._write_lock, self._conn() as conn:
            cur = conn.execute(
                "UPDATE jobs SET status = ?, finished_at = ?, error = ? "
                "WHERE id = ? AND status = ?",
                (
                    JobStatus.cancelled.value,
                    utcnow(),
                    "cancelled before it started",
                    job_id,
                    JobStatus.queued.value,
                ),
            )
            return cur.rowcount > 0

    def delete(self, job_id: str) -> bool:
        with self._write_lock, self._conn() as conn:
            cur = conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
            return cur.rowcount > 0

    # --- reads -------------------------------------------------------------

    def get(self, job_id: str) -> Job | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return self._to_job(row) if row else None

    def get_spec(self, job_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute("SELECT spec FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return json.loads(row["spec"]) if row else None

    def find_by_idempotency_key(self, key: str) -> Job | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM jobs WHERE idempotency_key = ?", (key,)
            ).fetchone()
        return self._to_job(row) if row else None

    def list(
        self,
        status: JobStatus | None = None,
        job_type: JobType | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Job], int]:
        where, params = [], []
        if status is not None:
            where.append("status = ?")
            params.append(status.value)
        if job_type is not None:
            where.append("type = ?")
            params.append(job_type.value)
        clause = ("WHERE " + " AND ".join(where)) if where else ""
        with self._conn() as conn:
            total = conn.execute(
                f"SELECT COUNT(*) AS n FROM jobs {clause}", params
            ).fetchone()["n"]
            rows = conn.execute(
                f"SELECT * FROM jobs {clause} ORDER BY created_at DESC LIMIT ? OFFSET ?",
                (*params, limit, offset),
            ).fetchall()
        return [self._to_job(r) for r in rows], total

    def status_counts(self) -> dict[str, int]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT status, COUNT(*) AS n FROM jobs GROUP BY status"
            ).fetchall()
        return {r["status"]: r["n"] for r in rows}

    def queued_count(self) -> int:
        return self.status_counts().get(JobStatus.queued.value, 0)

    # --- mapping -----------------------------------------------------------

    @staticmethod
    def _to_job(row: sqlite3.Row) -> Job:
        return Job(
            id=row["id"],
            type=JobType(row["type"]),
            status=JobStatus(row["status"]),
            label=row["label"],
            priority=row["priority"],
            created_at=row["created_at"],
            started_at=row["started_at"],
            finished_at=row["finished_at"],
            progress=JobProgress.model_validate(json.loads(row["progress"] or "{}")),
            exit_code=row["exit_code"],
            error=row["error"],
            result=json.loads(row["result"]) if row["result"] else None,
            artifacts=json.loads(row["artifacts"] or "[]"),
            pid=row["pid"],
            duration_sec=row["duration_sec"],
            idempotency_key=row["idempotency_key"],
        )


def is_terminal(status: JobStatus) -> bool:
    return status in TERMINAL_STATUSES
