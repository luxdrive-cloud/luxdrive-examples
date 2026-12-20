"""API behaviour that does not need a real Blender.

`settings` points at a non-existent executable, so submitted jobs fail fast
with a clear message - which is itself worth asserting.
"""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from blender_worker.api import create_app
from blender_worker.config import Settings

TERMINAL = {"succeeded", "failed", "cancelled", "timeout", "interrupted"}


@pytest.fixture
def client(settings: Settings):
    with TestClient(create_app(settings)) as c:
        yield c


def wait_for(client, job_id, headers, timeout=20.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = client.get(f"/jobs/{job_id}", headers=headers).json()
        if job["status"] in TERMINAL:
            return job
        time.sleep(0.1)
    raise AssertionError(f"{job_id} never settled: {job}")


# --- auth -----------------------------------------------------------------


def test_healthz_needs_no_token(client):
    body = client.get("/healthz").json()
    assert body["status"] == "ok"
    assert body["blender_exe_found"] is False
    assert body["concurrency"] == 2


def test_endpoints_require_a_token(client):
    assert client.get("/jobs").status_code == 401
    assert client.post("/jobs", json={"type": "inspect", "params": {"source": "a.blend"}}).status_code == 401


def test_wrong_token_is_rejected(client):
    assert client.get("/jobs", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_x_api_key_is_accepted(client, settings):
    assert client.get("/jobs", headers={"X-API-Key": settings.token}).status_code == 200


def test_auth_can_be_disabled(tmp_path):
    cfg = Settings(data_dir=tmp_path / "d", blender_exe=tmp_path / "x.exe", auth_disabled=True).resolve()
    with TestClient(create_app(cfg)) as c:
        assert c.get("/jobs").status_code == 200


# --- validation -----------------------------------------------------------


def test_unknown_job_type(client, auth_headers):
    r = client.post("/jobs", json={"type": "render", "params": {}}, headers=auth_headers)
    assert r.status_code == 422


def test_script_param_errors_are_detailed(client, auth_headers):
    r = client.post("/jobs", json={"type": "script", "params": {}}, headers=auth_headers)
    assert r.status_code == 422
    assert "exactly one of" in r.text


def test_missing_script_file_is_a_400_and_creates_no_job(client, auth_headers):
    before = client.get("/jobs", headers=auth_headers).json()["total"]
    r = client.post(
        "/jobs",
        json={"type": "script", "params": {"script_path": "Z:/definitely/not/here.py"}},
        headers=auth_headers,
    )
    assert r.status_code == 400
    assert "not a file" in r.text
    assert client.get("/jobs", headers=auth_headers).json()["total"] == before


def test_allowed_roots_block_outside_paths(tmp_path):
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    cfg = Settings(
        data_dir=tmp_path / "d",
        blender_exe=tmp_path / "x.exe",
        auth_disabled=True,
        allowed_roots=[allowed],
    ).resolve()
    with TestClient(create_app(cfg)) as c:
        r = c.post("/jobs", json={"type": "inspect", "params": {"source": "C:/elsewhere/a.blend"}})
        assert r.status_code == 403
        assert "BW_ALLOWED_ROOTS" in r.text

        ok = c.post("/jobs", json={"type": "inspect", "params": {"source": str(allowed / "a.blend")}})
        assert ok.status_code == 202


# --- lifecycle ------------------------------------------------------------


def test_missing_blender_fails_the_job_with_a_clear_error(client, auth_headers):
    r = client.post(
        "/jobs",
        json={"type": "inspect", "params": {"source": "a.blend"}},
        headers=auth_headers,
    )
    assert r.status_code == 202
    job = wait_for(client, r.json()["id"], auth_headers)
    assert job["status"] == "failed"
    assert "not found" in job["error"]


def test_script_is_frozen_at_submit_time(client, auth_headers, settings, tmp_path):
    source = tmp_path / "job.py"
    source.write_text("RESULT = {'v': 1}", encoding="utf-8")
    r = client.post(
        "/jobs",
        json={"type": "script", "params": {"script_path": str(source)}},
        headers=auth_headers,
    )
    job_id = r.json()["id"]
    source.write_text("RESULT = {'v': 2}", encoding="utf-8")
    frozen = (settings.job_dir(job_id) / "script.py").read_text(encoding="utf-8")
    assert frozen == "RESULT = {'v': 1}"


def test_404_for_unknown_job(client, auth_headers):
    assert client.get("/jobs/j_nope", headers=auth_headers).status_code == 404
    assert client.post("/jobs/j_nope/cancel", headers=auth_headers).status_code == 404
    assert client.delete("/jobs/j_nope", headers=auth_headers).status_code == 404


def test_idempotency_key_returns_the_same_job(client, auth_headers):
    payload = {"type": "inspect", "params": {"source": "a.blend"}, "idempotency_key": "key-1"}
    first = client.post("/jobs", json=payload, headers=auth_headers).json()
    second = client.post("/jobs", json=payload, headers=auth_headers).json()
    assert first["id"] == second["id"]


def test_result_is_409_until_the_job_settles(client, auth_headers, settings):
    """A job inserted as `running` is never claimed by the dispatcher.

    Submitting and racing the dispatcher would be flaky - with no Blender to
    launch, a real job settles in milliseconds.
    """
    from blender_worker.models import JobStatus, JobType
    from blender_worker.store import JobStore

    store = JobStore(settings.db_path)
    job = store.create(JobType.inspect, {"params": {"source": "a.blend"}}, job_id="j_stuck")
    store.update(job.id, status=JobStatus.running)

    r = client.get(f"/jobs/{job.id}/result", headers=auth_headers)
    assert r.status_code == 409
    assert "running" in r.text

    assert client.get(f"/jobs/{job.id}", headers=auth_headers).json()["status"] == "running"


def test_result_is_available_once_the_job_settles(client, auth_headers):
    job_id = client.post(
        "/jobs", json={"type": "inspect", "params": {"source": "a.blend"}}, headers=auth_headers
    ).json()["id"]
    wait_for(client, job_id, auth_headers)
    body = client.get(f"/jobs/{job_id}/result", headers=auth_headers).json()
    assert body["status"] == "failed"
    assert body["id"] == job_id
    assert "error" in body


def test_cancel_a_queued_job(client, auth_headers):
    job_id = client.post(
        "/jobs",
        json={"type": "inspect", "params": {"source": "a.blend"}, "priority": -5},
        headers=auth_headers,
    ).json()["id"]
    outcome = client.post(f"/jobs/{job_id}/cancel", headers=auth_headers).json()["outcome"]
    assert outcome in ("dequeued", "cancelling", "killed", "already-finished")
    job = wait_for(client, job_id, auth_headers)
    assert job["status"] in ("cancelled", "failed")


def test_delete_removes_the_job_directory(client, auth_headers, settings):
    job_id = client.post(
        "/jobs", json={"type": "inspect", "params": {"source": "a.blend"}}, headers=auth_headers
    ).json()["id"]
    wait_for(client, job_id, auth_headers)
    r = client.delete(f"/jobs/{job_id}", headers=auth_headers)
    assert r.json()["deleted"] is True
    assert not settings.job_dir(job_id).exists()
    assert client.get(f"/jobs/{job_id}", headers=auth_headers).status_code == 404


def test_list_filters(client, auth_headers):
    for _ in range(3):
        client.post(
            "/jobs", json={"type": "inspect", "params": {"source": "a.blend"}}, headers=auth_headers
        )
    body = client.get("/jobs", params={"type": "inspect", "limit": 2}, headers=auth_headers).json()
    assert len(body["jobs"]) == 2
    assert body["total"] >= 3
    assert all(j["type"] == "inspect" for j in body["jobs"])


def test_artifact_traversal_is_blocked(client, auth_headers):
    job_id = client.post(
        "/jobs", json={"type": "inspect", "params": {"source": "a.blend"}}, headers=auth_headers
    ).json()["id"]
    wait_for(client, job_id, auth_headers)
    r = client.get(f"/jobs/{job_id}/artifacts/../../worker.db", headers=auth_headers)
    assert r.status_code in (400, 404)


def test_log_endpoint_tolerates_a_job_with_no_log(client, auth_headers):
    job_id = client.post(
        "/jobs", json={"type": "inspect", "params": {"source": "a.blend"}}, headers=auth_headers
    ).json()["id"]
    r = client.get(f"/jobs/{job_id}/log", headers=auth_headers)
    assert r.status_code == 200


def test_interrupted_jobs_are_recovered_on_restart(settings):
    from blender_worker.models import JobType
    from blender_worker.store import JobStore

    store = JobStore(settings.db_path)
    store.create(JobType.inspect, {"params": {"source": "a.blend"}})
    store.claim_next()  # leaves it 'running' with no process, as a crash would

    with TestClient(create_app(settings)) as c:
        jobs = c.get("/jobs", headers={"Authorization": f"Bearer {settings.token}"}).json()["jobs"]
        assert any(j["status"] == "interrupted" for j in jobs)
