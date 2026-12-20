"""Real Blender, real jobs. Run with: pytest -m integration

Deselect with: pytest -m "not integration"
"""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from blender_worker.api import create_app
from blender_worker.config import Settings

pytestmark = pytest.mark.integration

TERMINAL = {"succeeded", "failed", "cancelled", "timeout", "interrupted"}


@pytest.fixture
def client(tmp_path, real_blender):
    cfg = Settings(
        data_dir=tmp_path / "data",
        blender_exe=real_blender,
        auth_disabled=True,
        concurrency=2,
        default_timeout_sec=300,
    ).resolve()
    with TestClient(create_app(cfg)) as c:
        yield c


def run(client, payload, timeout=300.0):
    r = client.post("/jobs", json=payload)
    assert r.status_code == 202, r.text
    job_id = r.json()["id"]
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = client.get(f"/jobs/{job_id}").json()
        if job["status"] in TERMINAL:
            return job
        time.sleep(0.4)
    raise AssertionError(f"{job_id} never settled")


def test_capabilities_reports_what_blender_really_has(client):
    caps = client.get("/capabilities").json()
    assert caps["blender_version"]
    # Resolved by probing, not assumed: these have moved between releases.
    assert caps["formats"]["fbx"]["can_export"] is True
    assert caps["formats"]["gltf"]["can_import"] is True
    assert "blend" in caps["importable"]
    assert caps["render_engines"]


def test_script_job_runs_and_returns_its_result(client, tmp_path):
    blend = tmp_path / "out.blend"
    job = run(
        client,
        {
            "type": "script",
            "label": "three cubes",
            "params": {
                "args": {"count": 3},
                "save_as": str(blend),
                "code": (
                    "import os, bpy\n"
                    "n = int(ARGS['count'])\n"
                    "bpy.ops.wm.read_homefile(use_empty=True)\n"
                    "for i in range(n):\n"
                    "    progress((i + 1) / n, f'cube {i}')\n"
                    "    bpy.ops.mesh.primitive_cube_add(location=(i * 3, 0, 0))\n"
                    "bpy.ops.export_scene.gltf(\n"
                    "    filepath=os.path.join(OUT_DIR, 'cubes.glb'), export_format='GLB')\n"
                    "RESULT = {'objects': len(bpy.data.objects)}\n"
                ),
            },
        },
    )
    assert job["status"] == "succeeded", job["error"]
    assert job["result"]["result"]["objects"] == 3
    assert blend.is_file() and blend.stat().st_size > 0
    assert any(a["path"] == "cubes.glb" for a in job["artifacts"])

    download = client.get(f"/jobs/{job['id']}/artifacts/cubes.glb")
    assert download.status_code == 200
    assert len(download.content) > 100


def test_a_failing_script_reports_the_exception(client):
    job = run(client, {"type": "script", "params": {"code": "raise RuntimeError('nope')"}})
    assert job["status"] == "failed"
    assert "nope" in job["error"]


def test_convert_resolves_operators_at_runtime(client, tmp_path):
    glb = tmp_path / "src.glb"
    built = run(
        client,
        {
            "type": "script",
            "params": {
                "code": (
                    "import bpy\n"
                    "bpy.ops.wm.read_homefile(use_empty=True)\n"
                    "bpy.ops.mesh.primitive_monkey_add()\n"
                    f"bpy.ops.export_scene.gltf(filepath=r'{glb}', export_format='GLB')\n"
                )
            },
        },
    )
    assert built["status"] == "succeeded", built["error"]

    fbx = tmp_path / "out.fbx"
    job = run(
        client,
        {
            "type": "convert",
            "params": {"source": str(glb), "target": str(fbx), "scale": 2.0, "center_origin": True},
        },
    )
    assert job["status"] == "succeeded", job["error"]
    assert fbx.is_file() and fbx.stat().st_size > 0
    assert job["result"]["export"]["exporter"] == "export_scene.fbx"
    assert job["result"]["import"]["loader"] == "import_scene.gltf"
    assert job["result"]["transforms"]["scale"]["scale"] == 2.0
    assert job["result"]["scene"]["world_bounding_box"] is not None


def test_convert_to_an_unavailable_format_names_the_format(client, tmp_path):
    blend = tmp_path / "s.blend"
    run(client, {"type": "script", "params": {"code": f"import bpy\nbpy.ops.wm.save_as_mainfile(filepath=r'{blend}')"}})
    job = run(client, {"type": "convert", "params": {"source": str(blend), "target": str(tmp_path / "x.dae")}})
    assert job["status"] == "failed"
    assert "dae" in job["error"].lower()


def test_inspect_finds_real_problems(client, tmp_path):
    blend = tmp_path / "broken.blend"
    built = run(
        client,
        {
            "type": "script",
            "params": {
                "code": (
                    "import bpy\n"
                    "bpy.ops.wm.read_homefile(use_empty=True)\n"
                    # A cube with a duplicated, unwelded vertex set and a loose vert.
                    "bpy.ops.mesh.primitive_cube_add()\n"
                    "cube = bpy.context.active_object\n"
                    "cube.scale = (1.0, 2.0, 0.5)\n"   # non-uniform scale
                    "mesh = cube.data\n"
                    "mesh.vertices.add(1)\n"           # loose vertex
                    f"bpy.ops.wm.save_as_mainfile(filepath=r'{blend}')\n"
                )
            },
        },
    )
    assert built["status"] == "succeeded", built["error"]

    job = run(client, {"type": "inspect", "params": {"source": str(blend), "checks": ["all"]}})
    assert job["status"] == "succeeded", job["error"]
    res = job["result"]
    checks = {i["check"] for i in res["issues"]}
    assert "transforms" in checks, res["issues"]
    assert res["summary"]["verdict"] in ("warn", "fail")
    assert res["summary"]["mesh_objects"] == 1
    assert res["summary"]["triangles"] == 12


def test_inspect_selects_only_requested_checks(client, tmp_path):
    blend = tmp_path / "s.blend"
    run(client, {"type": "script", "params": {"code": f"import bpy\nbpy.ops.wm.save_as_mainfile(filepath=r'{blend}')"}})
    job = run(client, {"type": "inspect", "params": {"source": str(blend), "checks": ["stats"]}})
    assert job["status"] == "succeeded", job["error"]
    assert job["result"]["checks_run"] == ["stats"]
    assert "materials" not in job["result"]


def test_timeout_kills_a_runaway_job(client):
    job = run(
        client,
        {"type": "script", "params": {"code": "import time\nwhile True:\n    time.sleep(1)"}, "timeout_sec": 10},
        timeout=180,
    )
    assert job["status"] == "timeout"
    assert "10s" in job["error"]


def test_cancel_kills_a_running_job(client):
    r = client.post(
        "/jobs",
        json={"type": "script", "params": {"code": "import time\nwhile True:\n    time.sleep(1)"}, "timeout_sec": 600},
    )
    job_id = r.json()["id"]
    for _ in range(120):
        if client.get(f"/jobs/{job_id}").json()["pid"]:
            break
        time.sleep(0.5)
    assert client.post(f"/jobs/{job_id}/cancel").json()["outcome"] in ("killed", "cancelling")

    deadline = time.time() + 120
    while time.time() < deadline:
        job = client.get(f"/jobs/{job_id}").json()
        if job["status"] in TERMINAL:
            break
        time.sleep(0.4)
    assert job["status"] == "cancelled"


def test_cancel_right_after_submit_still_settles(client):
    """The window between claiming a job and having a pid used to lose cancels."""
    r = client.post(
        "/jobs",
        json={"type": "script", "params": {"code": "import time\nwhile True:\n    time.sleep(1)"}, "timeout_sec": 600},
    )
    job_id = r.json()["id"]
    client.post(f"/jobs/{job_id}/cancel")

    deadline = time.time() + 120
    while time.time() < deadline:
        job = client.get(f"/jobs/{job_id}").json()
        if job["status"] in TERMINAL:
            break
        time.sleep(0.3)
    assert job["status"] == "cancelled"


def test_concurrent_script_jobs_all_start(client):
    """Under load, a job claimed before its script hit disk used to fail instantly."""
    ids = [
        client.post(
            "/jobs",
            json={"type": "script", "params": {"code": "import time\ntime.sleep(15)"}, "timeout_sec": 120},
        ).json()["id"]
        for _ in range(2)
    ]
    peak = 0
    for _ in range(80):
        peak = max(peak, client.get("/healthz").json()["running"])
        if peak >= 2:
            break
        time.sleep(0.5)
    assert peak == 2

    for job_id in ids:
        assert client.get(f"/jobs/{job_id}").json()["status"] != "failed"
        client.post(f"/jobs/{job_id}/cancel")
    for job_id in ids:
        deadline = time.time() + 120
        while time.time() < deadline:
            if client.get(f"/jobs/{job_id}").json()["status"] in TERMINAL:
                break
            time.sleep(0.3)
