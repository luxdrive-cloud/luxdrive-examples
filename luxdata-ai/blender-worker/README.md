# blender-worker

An HTTP service that runs batch jobs in headless Blender. Submit a job, poll or
stream it, collect the artifacts. Each job gets its own `blender -b` process, so
a script that crashes, hangs or eats all the memory takes down only itself.

Built against the self-built **Blender 5.2.1 LTS** on this machine
(`<path to blender.exe>`),
but nothing is hardcoded to it — point `BW_BLENDER_EXE` anywhere.

```
client ──HTTP──> worker ──spawn──> blender.exe -b -P entry.py -- --job job.json
                   │                    │
                   │   stdout (@@BW@@ progress lines + Blender's own log)
                   │ <──────────────────┘
                   └── SQLite queue, per-job directory, artifacts
```

---

## ⚠ Security

**A `script` job runs arbitrary Python inside Blender, with your user's
privileges and no sandbox.** That is the point of the feature, but it means
anyone who can reach this port and present the token can read, write and delete
anything you can.

The defaults are deliberately narrow:

- binds `127.0.0.1` only;
- requires a bearer token, generated and printed at startup if you do not set one.

Before changing either:

- Keep `BW_HOST=127.0.0.1` and reach the worker through an SSH tunnel or a
  reverse proxy that terminates TLS. There is no TLS here and no rate limiting.
- Set `BW_ALLOWED_ROOTS` to the directories jobs may read and write. Paths in
  `source`, `target`, `blend`, `save_as` and `script_path` are then rejected
  unless they sit inside one. Note this bounds the *declared* paths, not what a
  `script` job can reach once it is running — only the process boundary does
  that, and it is not a security boundary.
- `BW_AUTH_DISABLED=true` exists for a trusted single-user machine. On anything
  else it is a remote code execution hole.

If you only need format conversion and QA, do not expose `script` at all: run
the worker with `BW_ALLOWED_ROOTS` set and submit only `convert` and `inspect`.

---

## Quick start

```powershell
# First run creates .venv and installs dependencies.
.\start-worker.ps1

# Or with overrides:
.\start-worker.ps1 -Port 9000 -Concurrency 4 -Token my-secret
```

Startup prints the token. Then:

```powershell
$env:BW_TOKEN = '<the token it printed>'
.\examples\submit.ps1 -JobFile .\examples\script_job.json
```

Interactive API docs live at `http://127.0.0.1:8777/docs`.

---

## Configuration

Environment variables, or a `.env` file next to `pyproject.toml`. See
`.env.example`.

| Variable | Default | Meaning |
| --- | --- | --- |
| `BW_BLENDER_EXE` | the 5.2.1 build above | Blender used for every job |
| `BW_DATA_DIR` | `./data` | Queue database, job directories, artifacts |
| `BW_HOST` / `BW_PORT` | `127.0.0.1` / `8777` | Bind address |
| `BW_CONCURRENCY` | `2` | Blender processes at once |
| `BW_DEFAULT_TIMEOUT_SEC` | `900` | Per-job wall clock, overridable per job |
| `BW_TOKEN` | generated | Bearer token |
| `BW_AUTH_DISABLED` | `false` | Turn authentication off — read the warning |
| `BW_ALLOWED_ROOTS` | empty (unrestricted) | `;`-separated path allow-list |
| `BW_FACTORY_STARTUP` | `true` | Launch with `--factory-startup` |

`--factory-startup` is the default because batch runs should not depend on which
addons you happened to have enabled, and because it keeps the interactive
MCP addon (`blender_mcp`) out of every job — otherwise each one would try to bind
port 9876. Blender's bundled IO addons still load, so FBX and glTF work. Set
`factory_startup: false` on a job that genuinely needs your preferences.

---

## Job types

Every job is `POST /jobs` with `{"type": ..., "params": {...}}` plus optional
`label`, `priority`, `timeout_sec`, `addons`, `blender_args`,
`factory_startup` and `idempotency_key`.

### `script` — arbitrary Python

```jsonc
{
  "type": "script",
  "params": {
    "code": "import bpy\nbpy.ops.mesh.primitive_cube_add()\nRESULT = {'objects': len(bpy.data.objects)}",
    "args": { "anything": "json-serialisable" },
    "blend": "D:/in/scene.blend",     // optional: open this first
    "save_as": "D:/out/scene.blend"   // optional: save when done
  }
}
```

Use `script_path` instead of `code` to run a file. Either way the code is copied
into the job directory at submit time, so editing the source afterwards does not
change a job that is already queued.

The script runs with these globals:

| Name | What it is |
| --- | --- |
| `ARGS` | your `params.args` dict |
| `OUT_DIR` | write files here and they are collected as artifacts |
| `JOB_DIR` | the job's directory |
| `RESULT` | assign or mutate a dict; it comes back in the job's `result` |
| `progress(fraction, message, stage)` | reported live over SSE and on the job row |
| `info(msg)` / `warn(msg)` | structured log lines |
| `bpy` | already imported |

### `convert` — format conversion

```jsonc
{
  "type": "convert",
  "params": {
    "source": "D:/in/character.fbx",
    "target": "D:/out/character.glb",
    "scale": 0.5,
    "forward_axis": "-Z",
    "up_axis": "Y",
    "apply_modifiers": true,
    "selected_only": false,
    "export_materials": true,
    "embed_textures": true,
    "join_meshes": false,
    "center_origin": false,
    "import_options": {},
    "export_options": {}
  }
}
```

Formats are taken from the file extensions; override with `source_format` /
`target_format`. `import_options` and `export_options` are passed straight to
the underlying operator — keys this Blender build does not have are dropped and
listed in the result as `options_dropped` rather than failing the job, and an
enum value it does not accept is reported with the list of values it does.

`scale` is applied to the scene rather than through each exporter's own scale
option, so all formats behave the same way. FBX's `global_scale` interacts with
unit scale in ways the other exporters do not reproduce.

### `inspect` — QA report

```jsonc
{
  "type": "inspect",
  "params": {
    "source": "D:/in/character.fbx",
    "checks": ["all"],
    "include_per_object": true,
    "max_objects": 500
  }
}
```

Checks: `stats`, `topology`, `uv`, `materials`, `transforms`, `armature`,
`images`, `naming` — or `all`.

Findings arrive as a flat `issues` list with a `severity` of `error` or
`warning`, plus `summary.verdict` (`pass` / `warn` / `fail`) so a pipeline can
gate on one field:

```jsonc
{
  "summary": { "mesh_objects": 12, "triangles": 48210,
               "issue_counts": { "error": 1, "warning": 4 }, "verdict": "fail" },
  "issues": [
    { "severity": "error", "check": "topology", "object": "Body",
      "message": "non-manifold edges", "count": 6 },
    { "severity": "warning", "check": "uv", "object": "Body",
      "message": "UV coordinates outside the 0-1 range (fine for tiling, a problem for atlases)",
      "count": 318 }
  ],
  "objects": { "Body": { "topology": { "...": "..." }, "uv": { "...": "..." } } }
}
```

What it looks for: non-manifold and boundary edges, zero-area faces, loose
vertices and edges, duplicate vertex positions, n-gons, high-valence poles,
missing or out-of-range UVs, zero-area UV faces, objects without materials,
empty material slots, unused materials, missing texture files, negative and
non-uniform scale, objects far from the origin, zero-length bones, deform bones
with no matching vertex group, vertices no deform bone can move, and objects
still carrying Blender's default names.

### `capabilities` — what this build supports

`GET /capabilities` (cached; `?refresh=true` to re-probe) runs this and reports
the Blender version, which formats can actually be imported and exported, the
accepted render engines and the available image formats.

Everything is probed, not assumed, because operator names move between releases.
On this Blender 5.2.1 build, for example, FBX **import** is the new C++
`wm.fbx_import` while FBX **export** is still the Python addon's
`export_scene.fbx`, and Collada is gone entirely. Each format lists candidate
operators and the first one that exists wins — which is also why a format that
disappears produces a clear error naming the format instead of an
`AttributeError`.

> Probing operator availability has exactly one reliable method: call `poll()`
> and catch `AttributeError`. `hasattr(bpy.ops.wm, "anything")` is always `True`,
> and `"fbx" in dir(bpy.ops.export_scene)` is `False` even when the operator
> exists. Both of those will mislead you.

---

## API

| Method | Path | Notes |
| --- | --- | --- |
| `GET` | `/healthz` | No token needed. Liveness, queue depth, whether Blender was found |
| `GET` | `/capabilities` | What Blender supports. `?refresh=true` re-probes |
| `POST` | `/jobs` | Submit. `202` with the job row |
| `GET` | `/jobs` | List. `?status=`, `?type=`, `?limit=`, `?offset=` |
| `GET` | `/jobs/{id}` | One job, including `progress` |
| `GET` | `/jobs/{id}/result` | Result only. `409` while the job is still going |
| `GET` | `/jobs/{id}/log` | Blender's output. `?tail=<bytes>`, default 256 KB |
| `GET` | `/jobs/{id}/events` | SSE: status, progress, log, then `end`. `?replay=true` also sends what was written before you connected |
| `GET` | `/jobs/{id}/artifacts` | What the job wrote to `out/` |
| `GET` | `/jobs/{id}/artifacts/{path}` | Download one |
| `POST` | `/jobs/{id}/cancel` | Kills the process, or drops it from the queue |
| `DELETE` | `/jobs/{id}` | Forget the job and delete its directory |

Authenticate with `Authorization: Bearer <token>` or `X-API-Key: <token>`.

Statuses: `queued` → `running` → `succeeded` | `failed` | `cancelled` |
`timeout`, plus `interrupted` for a job that was mid-flight when the worker
itself stopped.

### Example

```powershell
$H = @{ Authorization = "Bearer $env:BW_TOKEN" }
$body = @{
  type   = 'convert'
  params = @{ source = 'D:\in\a.fbx'; target = 'D:\out\a.glb'; scale = 0.01 }
} | ConvertTo-Json -Depth 5

$job = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8777/jobs `
                         -Headers $H -ContentType 'application/json' -Body $body
Invoke-RestMethod -Uri "http://127.0.0.1:8777/jobs/$($job.id)" -Headers $H
```

---

## On disk

```
data/
  worker.db                  SQLite queue; survives restarts
  jobs/<job id>/
    job.json                 what the runner was told to do
    command.json             the exact Blender command line, for reproducing by hand
    script.py                script jobs only: the frozen code
    stdout.log               everything Blender printed
    result.json              the authoritative outcome
    out/                     artifacts, served by the artifacts endpoints
```

`command.json` is there so a failing job can be re-run outside the service:

```powershell
$cmd = Get-Content .\data\jobs\j_abc123\command.json | ConvertFrom-Json
& $cmd[0] $cmd[1..($cmd.Count - 1)]
```

A restart marks any job that was `running` as `interrupted` — there is no way to
tell how far it got. Queued jobs are picked up where they left off.

A clean shutdown cancels its own running jobs. A hard kill (`Stop-Process
-Force`, or a crash) cannot, and leaves Blender children alive — a job that was
waiting on input or spinning would otherwise burn CPU forever. So on startup the
worker also kills the Blender process recorded against each interrupted job,
after checking the image name is really Blender: pids get recycled, and killing
a stranger that inherited the number would be worse than leaving one stale
process behind.

---

## Tests

```powershell
# Fast, no Blender needed (66 tests, ~2s)
.\.venv\Scripts\python.exe -m pytest -m "not integration"

# Real Blender, real jobs (11 tests, ~25s)
.\.venv\Scripts\python.exe -m pytest -m integration
```

The unit suite points `BW_BLENDER_EXE` at a path that does not exist, so jobs
fail fast instead of launching anything — which also makes "Blender is missing"
a tested path rather than a surprise.

The integration tests skip themselves if `BW_BLENDER_EXE` does not exist. They
cover the three job types against real Blender plus timeout, cancel, the
cancel-during-spawn race and concurrent starts.

---

## Layout

```
src/blender_worker/
  __main__.py      entry point; sets the Proactor loop Windows subprocesses need
  api.py           FastAPI routes, auth, SSE
  config.py        settings and the path allow-list
  models.py        job envelope and per-type parameter schemas
  store.py         SQLite queue
  executor.py      slot pool, process spawn, output pump, timeout, cancel
  logbus.py        per-job fan-out for SSE
  runner/          runs INSIDE Blender - standard library and bpy only
    entry.py       what `blender -P` executes
    bridge.py      the @@BW@@ protocol, operator probing, kwarg filtering
    formats.py     format table with candidate operators per release
    sceneio.py     loading, scaling, joining, centring, exporting
    protocol.py    the sentinel, shared with the worker side
    tasks/         script, convert, inspect_scene, capabilities
```

Nothing under `runner/` may import pydantic or anything else from the worker's
virtualenv: it executes in Blender's bundled Python (3.13 for Blender 5.2),
which cannot see it.

---

## Adding a job type

1. Write `runner/tasks/<name>.py` with `run(params: dict, ctx) -> dict`. Use
   `bridge.progress()` for progress and raise on failure.
2. Register it in `runner/tasks/__init__.py`'s `HANDLERS`.
3. Add a parameter model to `models.py` and list it in `PARAM_MODELS`, and add
   the name to `JobType`.

Rendering is a deliberate omission — it was not needed. It would be a fourth
handler following the same shape, reading `scene.render` and reporting progress
per frame.
