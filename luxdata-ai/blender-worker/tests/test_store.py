from __future__ import annotations

import sqlite3

import pytest

from blender_worker.models import JobStatus, JobType
from blender_worker.store import JobStore


@pytest.fixture
def store(tmp_path):
    return JobStore(tmp_path / "jobs.db")


def test_create_and_get(store):
    job = store.create(JobType.script, {"params": {"code": "pass"}}, label="hello")
    assert job.status is JobStatus.queued
    assert job.label == "hello"
    assert store.get(job.id).id == job.id
    assert store.get_spec(job.id)["params"]["code"] == "pass"


def test_create_accepts_a_supplied_id(store):
    job = store.create(JobType.inspect, {}, job_id="j_supplied")
    assert job.id == "j_supplied"


def test_claim_next_respects_priority_then_age(store):
    low = store.create(JobType.inspect, {}, label="low", priority=0)
    high = store.create(JobType.inspect, {}, label="high", priority=10)
    assert store.claim_next().id == high.id
    assert store.claim_next().id == low.id
    assert store.claim_next() is None


def test_claim_next_marks_running_and_stamps_start(store):
    store.create(JobType.inspect, {})
    claimed = store.claim_next()
    assert claimed.status is JobStatus.running
    assert claimed.started_at is not None


def test_cancel_if_queued_only_touches_queued_jobs(store):
    job = store.create(JobType.inspect, {})
    assert store.cancel_if_queued(job.id) is True
    assert store.get(job.id).status is JobStatus.cancelled

    other = store.create(JobType.inspect, {})
    store.claim_next()
    assert store.cancel_if_queued(other.id) is False
    assert store.get(other.id).status is JobStatus.running


def test_recover_orphans(store):
    store.create(JobType.inspect, {})
    claimed = store.claim_next()
    store.update(claimed.id, pid=4321)

    recovered = store.recover_orphans()
    assert recovered == [{"id": claimed.id, "pid": 4321}]

    job = store.get(claimed.id)
    assert job.status is JobStatus.interrupted
    assert "worker stopped" in job.error
    # Cleared so a later restart does not try to kill the same pid twice.
    assert job.pid is None


def test_recover_orphans_handles_a_job_with_no_pid(store):
    store.create(JobType.inspect, {})
    claimed = store.claim_next()
    assert store.recover_orphans() == [{"id": claimed.id, "pid": None}]


def test_recover_orphans_ignores_settled_jobs(store):
    job = store.create(JobType.inspect, {})
    store.update(job.id, status=JobStatus.succeeded)
    assert store.recover_orphans() == []


def test_idempotency_key_is_unique(store):
    store.create(JobType.inspect, {}, idempotency_key="k")
    with pytest.raises(sqlite3.IntegrityError):
        store.create(JobType.inspect, {}, idempotency_key="k")


def test_idempotency_key_none_is_not_unique(store):
    store.create(JobType.inspect, {}, idempotency_key=None)
    store.create(JobType.inspect, {}, idempotency_key=None)
    assert store.status_counts()[JobStatus.queued.value] == 2


def test_update_round_trips_json_columns(store):
    job = store.create(JobType.inspect, {})
    store.update(
        job.id,
        status=JobStatus.succeeded,
        result={"nested": {"ok": True}},
        artifacts=[{"path": "a.glb", "bytes": 12}],
        progress={"fraction": 1.0, "message": "done", "stage": "end"},
    )
    fresh = store.get(job.id)
    assert fresh.status is JobStatus.succeeded
    assert fresh.result == {"nested": {"ok": True}}
    assert fresh.artifacts[0]["path"] == "a.glb"
    assert fresh.progress.fraction == 1.0
    assert fresh.progress.stage == "end"


def test_list_filters_and_counts(store):
    store.create(JobType.script, {"params": {}})
    store.create(JobType.inspect, {})
    store.create(JobType.inspect, {})

    jobs, total = store.list(job_type=JobType.inspect)
    assert total == 2
    assert {j.type for j in jobs} == {JobType.inspect}

    jobs, total = store.list(limit=1)
    assert total == 3
    assert len(jobs) == 1

    assert store.status_counts() == {JobStatus.queued.value: 3}


def test_delete(store):
    job = store.create(JobType.inspect, {})
    assert store.delete(job.id) is True
    assert store.get(job.id) is None
    assert store.delete(job.id) is False
