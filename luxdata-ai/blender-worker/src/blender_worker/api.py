"""HTTP surface.

Clients submit a job, poll or stream it, then collect artifacts:

    POST   /jobs                        submit, returns 202 + the job row
    GET    /jobs                        list, filterable by status and type
    GET    /jobs/{id}                   one job
    GET    /jobs/{id}/result            just the result payload
    GET    /jobs/{id}/log               the Blender log (tail by default)
    GET    /jobs/{id}/events            Server-Sent Events: progress + log, live
    GET    /jobs/{id}/artifacts         what the job wrote to its out/ dir
    GET    /jobs/{id}/artifacts/{path}  download one of them
    POST   /jobs/{id}/cancel            kill it, or drop it from the queue
    DELETE /jobs/{id}                   forget it and delete its directory
    GET    /capabilities                what this Blender build can import/export
    GET    /healthz                     liveness + queue depth
"""

from __future__ import annotations

import asyncio
import json
import secrets
import shutil
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, status
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, ValidationError

from .config import Settings, get_settings
from .executor import Executor
from .logbus import LogBus
from .models import Job, JobList, JobStatus, JobSubmit, JobType, TERMINAL_STATUSES
from .store import JobStore, new_job_id

# Parameter fields whose values are filesystem paths, checked against the
# allow-list before a job is accepted.
PATH_FIELDS = ("source", "target", "blend", "save_as", "script_path")

CAPABILITIES_TIMEOUT = 180.0


class CancelResponse(BaseModel):
    id: str
    outcome: str
    detail: str


class Health(BaseModel):
    status: str
    blender_exe: str
    blender_exe_found: bool
    concurrency: int
    running: int
    queued: int
    counts: dict[str, int]
    version: str


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        store = JobStore(settings.db_path)
        logbus = LogBus()
        executor = Executor(settings, store, logbus)

        app.state.settings = settings
        app.state.store = store
        app.state.logbus = logbus
        app.state.executor = executor
        app.state.capabilities_cache = None

        orphans = await executor.start()
        if orphans:
            print(
                f"[blender-worker] marked {len(orphans)} interrupted job(s) from a "
                f"previous run: {', '.join(orphans)}"
            )
        try:
            yield
        finally:
            await executor.stop()

    app = FastAPI(
        title="blender-worker",
        version="0.1.0",
        description="Batch jobs executed in headless Blender, one process per job.",
        lifespan=lifespan,
    )

    # --- auth --------------------------------------------------------------

    async def require_auth(request: Request) -> None:
        cfg: Settings = request.app.state.settings
        if cfg.auth_disabled:
            return
        header = request.headers.get("authorization", "")
        presented = ""
        if header.lower().startswith("bearer "):
            presented = header[7:].strip()
        elif request.headers.get("x-api-key"):
            presented = request.headers["x-api-key"].strip()
        if not presented or not secrets.compare_digest(presented, cfg.token):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="send the worker token as 'Authorization: Bearer <token>' "
                "or 'X-API-Key: <token>'",
                headers={"WWW-Authenticate": "Bearer"},
            )

    auth = [Depends(require_auth)]

    def get_store(request: Request) -> JobStore:
        return request.app.state.store

    def get_executor(request: Request) -> Executor:
        return request.app.state.executor

    def get_bus(request: Request) -> LogBus:
        return request.app.state.logbus

    def load_job(store: JobStore, job_id: str) -> Job:
        job = store.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail=f"no such job: {job_id}")
        return job

    # --- health & capabilities --------------------------------------------

    @app.get("/healthz", response_model=Health)
    async def healthz(request: Request) -> Health:
        cfg: Settings = request.app.state.settings
        store: JobStore = request.app.state.store
        executor: Executor = request.app.state.executor
        counts = await asyncio.to_thread(store.status_counts)
        return Health(
            status="ok",
            blender_exe=str(cfg.blender_exe),
            blender_exe_found=Path(cfg.blender_exe).exists(),
            concurrency=cfg.concurrency,
            running=len(executor.running_ids),
            queued=counts.get(JobStatus.queued.value, 0),
            counts=counts,
            version=app.version,
        )

    @app.get("/capabilities", dependencies=auth)
    async def capabilities(
        request: Request, refresh: bool = Query(default=False)
    ) -> dict[str, Any]:
        """Ask Blender itself what it supports. Cached after the first call."""
        cached = request.app.state.capabilities_cache
        if cached is not None and not refresh:
            return {"cached": True, **cached}

        store: JobStore = request.app.state.store
        executor: Executor = request.app.state.executor
        job = await asyncio.to_thread(
            store.create,
            JobType.capabilities,
            {"params": {}, "timeout_sec": 180},
            "capabilities probe",
            100,  # ahead of ordinary work: it is short and callers wait on it
            None,
        )
        executor.notify_submitted()

        finished = await _await_job(store, job.id, CAPABILITIES_TIMEOUT)
        if finished is None:
            raise HTTPException(
                status_code=504, detail="the capabilities probe did not finish in time"
            )
        if finished.status is not JobStatus.succeeded:
            raise HTTPException(
                status_code=502,
                detail=f"the capabilities probe failed: {finished.error}. "
                f"See GET /jobs/{job.id}/log",
            )
        request.app.state.capabilities_cache = finished.result
        return {"cached": False, **(finished.result or {})}

    # --- jobs --------------------------------------------------------------

    @app.post("/jobs", response_model=Job, status_code=202, dependencies=auth)
    async def submit(request: Request, body: JobSubmit) -> Job:
        cfg: Settings = request.app.state.settings
        store: JobStore = request.app.state.store
        executor: Executor = request.app.state.executor

        try:
            params = body.validated_params()
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=json.loads(exc.json())) from None

        param_dict = params.model_dump()
        _check_paths(cfg, param_dict)

        if body.idempotency_key:
            existing = await asyncio.to_thread(
                store.find_by_idempotency_key, body.idempotency_key
            )
            if existing is not None:
                return existing

        spec: dict[str, Any] = {
            "params": param_dict,
            "addons": body.addons,
            "blender_args": body.blender_args,
            "factory_startup": body.factory_startup,
            "timeout_sec": body.timeout_sec,
        }

        # The id is minted here, not by the store, because everything the job
        # needs on disk has to exist before the row is inserted: a queued job is
        # claimable immediately, and the dispatcher would otherwise read a spec
        # with no script in it.
        job_id = new_job_id()

        # Freezing the script on disk also means editing the source file after
        # submission cannot change what a queued job runs.
        if body.type is JobType.script:
            try:
                spec["script_file"] = str(_materialise_script(cfg, job_id, param_dict))
            except OSError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from None

        try:
            job = await asyncio.to_thread(
                store.create,
                body.type,
                spec,
                body.label,
                body.priority,
                body.idempotency_key,
                job_id,
            )
        except sqlite3.IntegrityError:
            # Two submissions with the same idempotency key raced; whoever lost
            # gets the winner's job.
            if body.idempotency_key:
                existing = await asyncio.to_thread(
                    store.find_by_idempotency_key, body.idempotency_key
                )
                if existing is not None:
                    return existing
            raise

        executor.notify_submitted()
        return job

    @app.get("/jobs", response_model=JobList, dependencies=auth)
    async def list_jobs(
        request: Request,
        job_status: JobStatus | None = Query(default=None, alias="status"),
        job_type: JobType | None = Query(default=None, alias="type"),
        limit: int = Query(default=50, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
    ) -> JobList:
        store: JobStore = request.app.state.store
        jobs, total = await asyncio.to_thread(store.list, job_status, job_type, limit, offset)
        counts = await asyncio.to_thread(store.status_counts)
        return JobList(jobs=jobs, total=total, counts=counts)

    @app.get("/jobs/{job_id}", response_model=Job, dependencies=auth)
    async def get_job(job_id: str, store: JobStore = Depends(get_store)) -> Job:
        return load_job(store, job_id)

    @app.get("/jobs/{job_id}/result", dependencies=auth)
    async def get_result(job_id: str, store: JobStore = Depends(get_store)) -> dict[str, Any]:
        job = load_job(store, job_id)
        if job.status not in TERMINAL_STATUSES:
            raise HTTPException(
                status_code=409,
                detail=f"job is {job.status.value}; no result yet",
            )
        return {
            "id": job.id,
            "status": job.status.value,
            "error": job.error,
            "result": job.result,
            "artifacts": job.artifacts,
            "duration_sec": job.duration_sec,
        }

    @app.post("/jobs/{job_id}/cancel", response_model=CancelResponse, dependencies=auth)
    async def cancel_job(
        job_id: str,
        store: JobStore = Depends(get_store),
        executor: Executor = Depends(get_executor),
    ) -> CancelResponse:
        load_job(store, job_id)
        outcome = await executor.cancel(job_id)
        detail = {
            "killed": "the Blender process was killed",
            "dequeued": "removed from the queue before it started",
            "cancelling": "marked for cancellation; Blender was still starting and "
            "will be killed as soon as it has a process id",
            "already-finished": "the job had already finished; nothing to cancel",
            "not-found": "no such job",
        }.get(outcome, outcome)
        if outcome == "not-found":
            raise HTTPException(status_code=404, detail=detail)
        return CancelResponse(id=job_id, outcome=outcome, detail=detail)

    @app.delete("/jobs/{job_id}", dependencies=auth)
    async def delete_job(
        job_id: str,
        request: Request,
        store: JobStore = Depends(get_store),
        executor: Executor = Depends(get_executor),
    ) -> dict[str, Any]:
        job = load_job(store, job_id)
        if job.status is JobStatus.running:
            raise HTTPException(
                status_code=409, detail="cancel the job before deleting it"
            )
        cfg: Settings = request.app.state.settings
        await asyncio.to_thread(store.delete, job_id)
        job_dir = cfg.job_dir(job_id)
        removed = False
        if job_dir.is_dir():
            await asyncio.to_thread(shutil.rmtree, job_dir, True)
            removed = True
        return {"id": job_id, "deleted": True, "directory_removed": removed}

    @app.get("/jobs/{job_id}/log", dependencies=auth)
    async def get_log(
        request: Request,
        job_id: str,
        tail: int | None = Query(default=None, ge=0, description="Bytes from the end."),
        store: JobStore = Depends(get_store),
    ) -> Response:
        load_job(store, job_id)
        cfg: Settings = request.app.state.settings
        path = cfg.job_dir(job_id) / "stdout.log"
        if not path.exists():
            return Response(content="", media_type="text/plain; charset=utf-8")
        limit = cfg.log_tail_bytes if tail is None else tail
        data = await asyncio.to_thread(_read_tail, path, limit)
        return Response(
            content=data.decode("utf-8", errors="replace"),
            media_type="text/plain; charset=utf-8",
            headers={"X-Log-Total-Bytes": str(path.stat().st_size)},
        )

    @app.get("/jobs/{job_id}/events", dependencies=auth)
    async def stream_events(
        request: Request,
        job_id: str,
        replay: bool = Query(
            default=False,
            description="Also send the log written before you connected. For a job "
            "that is still running a handful of lines may arrive twice.",
        ),
        store: JobStore = Depends(get_store),
    ) -> StreamingResponse:
        job = load_job(store, job_id)
        bus: LogBus = request.app.state.logbus
        cfg: Settings = request.app.state.settings

        async def generate() -> AsyncIterator[bytes]:
            terminal = job.status in TERMINAL_STATUSES
            queue = None if terminal else bus.subscribe(job_id)
            try:
                yield _sse({"type": "status", "status": job.status.value})

                if replay or terminal:
                    log_path = cfg.job_dir(job_id) / "stdout.log"
                    if log_path.exists():
                        data = await asyncio.to_thread(
                            _read_tail, log_path, cfg.log_tail_bytes
                        )
                        for line in data.decode("utf-8", errors="replace").splitlines():
                            yield _sse({"type": "log", "message": line, "replayed": True})

                if queue is None:
                    yield _sse({"type": "end", "status": job.status.value})
                    return

                while True:
                    if await request.is_disconnected():
                        return
                    try:
                        event = await asyncio.wait_for(queue.get(), timeout=15.0)
                    except asyncio.TimeoutError:
                        yield b": keep-alive\n\n"
                        continue
                    yield _sse(event)
                    if event.get("type") == "end":
                        return
            finally:
                if queue is not None:
                    bus.unsubscribe(job_id, queue)

        return StreamingResponse(
            generate(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.get("/jobs/{job_id}/artifacts", dependencies=auth)
    async def list_artifacts(
        request: Request, job_id: str, store: JobStore = Depends(get_store)
    ) -> dict[str, Any]:
        job = load_job(store, job_id)
        cfg: Settings = request.app.state.settings
        return {
            "id": job.id,
            "out_dir": str(cfg.job_dir(job_id) / "out"),
            "artifacts": job.artifacts,
        }

    @app.get("/jobs/{job_id}/artifacts/{artifact_path:path}", dependencies=auth)
    async def download_artifact(
        request: Request,
        job_id: str,
        artifact_path: str,
        store: JobStore = Depends(get_store),
    ) -> FileResponse:
        load_job(store, job_id)
        cfg: Settings = request.app.state.settings
        out_dir = (cfg.job_dir(job_id) / "out").resolve()
        try:
            target = (out_dir / artifact_path).resolve()
            target.relative_to(out_dir)
        except (ValueError, OSError):
            raise HTTPException(status_code=400, detail="path escapes the job directory") from None
        if not target.is_file():
            raise HTTPException(status_code=404, detail=f"no such artifact: {artifact_path}")
        return FileResponse(target, filename=target.name)

    return app


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #


def _sse(payload: dict[str, Any]) -> bytes:
    return f"data: {json.dumps(payload, default=str)}\n\n".encode("utf-8")


def _read_tail(path: Path, limit: int) -> bytes:
    size = path.stat().st_size
    with open(path, "rb") as fh:
        if limit and size > limit:
            fh.seek(size - limit)
            fh.readline()  # drop the partial first line
        return fh.read()


def _check_paths(cfg: Settings, params: dict[str, Any]) -> None:
    if not cfg.allowed_roots:
        return
    for field in PATH_FIELDS:
        value = params.get(field)
        if not value:
            continue
        if not cfg.path_allowed(Path(str(value))):
            raise HTTPException(
                status_code=403,
                detail=f"params.{field} is outside BW_ALLOWED_ROOTS: {value}",
            )


def _materialise_script(cfg: Settings, job_id: str, params: dict[str, Any]) -> Path:
    job_dir = cfg.job_dir(job_id)
    job_dir.mkdir(parents=True, exist_ok=True)
    target = job_dir / "script.py"
    if params.get("code"):
        target.write_text(params["code"], encoding="utf-8")
    else:
        source = Path(str(params["script_path"])).expanduser()
        if not source.is_file():
            raise OSError(f"script_path is not a file: {source}")
        target.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
    return target


async def _await_job(store: JobStore, job_id: str, timeout: float) -> Job | None:
    """Poll until the job reaches a terminal state, or give up."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    delay = 0.1
    while loop.time() < deadline:
        job = await asyncio.to_thread(store.get, job_id)
        if job is not None and job.status in TERMINAL_STATUSES:
            return job
        await asyncio.sleep(delay)
        delay = min(delay * 1.4, 1.5)
    return None
