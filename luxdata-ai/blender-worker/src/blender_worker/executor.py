"""Runs jobs by spawning one headless Blender process each.

One process per job is what makes the service survivable: a script that
segfaults Blender, leaks memory or wedges itself takes down only its own job,
and `concurrency` of them can run at once without sharing a `bpy` state.
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from .config import Settings
from .logbus import LogBus
from .models import Job, JobStatus, TERMINAL_STATUSES
from .runner.protocol import SENTINEL
from .store import JobStore, utcnow

ENTRY_SCRIPT = Path(__file__).parent / "runner" / "entry.py"
SRC_ROOT = Path(__file__).parent.parent

# Blender's own exit code when a -P script raises; distinct from the runner's.
PYTHON_EXIT_CODE = 42

MAX_LINE_BYTES = 64 * 1024
PROGRESS_WRITE_INTERVAL = 0.3


class Executor:
    def __init__(self, settings: Settings, store: JobStore, logbus: LogBus):
        self.settings = settings
        self.store = store
        self.logbus = logbus

        self._slots = asyncio.Semaphore(settings.concurrency)
        self._wake = asyncio.Event()
        self._running: dict[str, asyncio.subprocess.Process] = {}
        self._cancelled: set[str] = set()
        self._tasks: set[asyncio.Task] = set()
        self._dispatcher: asyncio.Task | None = None
        self._stopping = False

    # --- lifecycle ---------------------------------------------------------

    async def start(self) -> list[str]:
        orphans = await asyncio.to_thread(self.store.recover_orphans)
        for orphan in orphans:
            await self._reap_stale_process(orphan["pid"], orphan["id"])
        self._dispatcher = asyncio.create_task(self._dispatch_loop())
        return [o["id"] for o in orphans]

    async def _reap_stale_process(self, pid: int | None, job_id: str) -> None:
        """Kill a Blender left behind by a previous worker that was killed hard.

        A clean shutdown cancels its own jobs, but `Stop-Process -Force` (or a
        crash) does not take the children with it, leaving Blender burning CPU
        with nobody waiting on it.

        The image name is checked first: pids are recycled, and killing a
        stranger because it inherited the number would be far worse than
        leaving a stale process running.
        """
        if not pid:
            return
        if not await _is_blender_process(pid):
            return
        print(f"[blender-worker] killing stale Blender pid {pid} from job {job_id}")
        if sys.platform == "win32":
            args = ["taskkill", "/PID", str(pid), "/T", "/F"]
        else:
            args = ["kill", "-9", str(pid)]
        try:
            proc = await asyncio.create_subprocess_exec(
                *args,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await asyncio.wait_for(proc.wait(), timeout=15.0)
        except (OSError, asyncio.TimeoutError):
            pass

    async def stop(self, kill_running: bool = True) -> None:
        self._stopping = True
        self._wake.set()
        if self._dispatcher:
            self._dispatcher.cancel()
            try:
                await self._dispatcher
            except asyncio.CancelledError:
                pass
        if kill_running:
            for job_id in list(self._running):
                await self.cancel(job_id)
        for task in list(self._tasks):
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)

    def notify_submitted(self) -> None:
        self._wake.set()

    # --- dispatch ----------------------------------------------------------

    async def _dispatch_loop(self) -> None:
        while not self._stopping:
            await self._slots.acquire()
            job = await asyncio.to_thread(self.store.claim_next)
            if job is None:
                self._slots.release()
                self._wake.clear()
                try:
                    # The 1s ceiling is a safety net; submissions wake us at once.
                    await asyncio.wait_for(self._wake.wait(), timeout=1.0)
                except asyncio.TimeoutError:
                    pass
                continue

            task = asyncio.create_task(self._run_and_release(job))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

    async def _run_and_release(self, job: Job) -> None:
        try:
            await self._run_job(job)
        except Exception as exc:  # noqa: BLE001 - a crashed runner must still settle the job
            await asyncio.to_thread(
                self.store.update,
                job.id,
                status=JobStatus.failed,
                finished_at=utcnow(),
                error=f"worker error: {type(exc).__name__}: {exc}",
            )
            self.logbus.publish(job.id, {"type": "error", "message": str(exc)})
            self.logbus.close(job.id)
        finally:
            self._slots.release()
            self._wake.set()

    # --- one job -----------------------------------------------------------

    async def _run_job(self, job: Job) -> None:
        spec = await asyncio.to_thread(self.store.get_spec, job.id) or {}
        job_dir = self.settings.job_dir(job.id)
        out_dir = job_dir / "out"
        out_dir.mkdir(parents=True, exist_ok=True)

        job_file = job_dir / "job.json"
        payload = {
            "id": job.id,
            "type": job.type.value,
            "params": spec.get("params", {}),
            "addons": spec.get("addons", []),
            "script_file": spec.get("script_file"),
        }
        job_file.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")

        result_file = job_dir / "result.json"
        if result_file.exists():
            result_file.unlink()

        cmd = build_command(self.settings, spec, job_file)
        (job_dir / "command.json").write_text(
            json.dumps(cmd, indent=2), encoding="utf-8"
        )

        timeout = spec.get("timeout_sec") or self.settings.default_timeout_sec
        log_path = job_dir / "stdout.log"
        started = time.monotonic()

        self.logbus.publish(
            job.id, {"type": "status", "status": JobStatus.running.value, "pid": None}
        )

        if job.id in self._cancelled:
            # Cancelled after being claimed but before Blender started: there is
            # nothing to kill, so just settle it.
            self._cancelled.discard(job.id)
            await self._settle(
                job, JobStatus.cancelled, error="cancelled before Blender started", duration=0.0
            )
            return

        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                cwd=str(job_dir),
                env=self._build_env(),
                **_platform_spawn_flags(),
            )
        except FileNotFoundError:
            await self._settle(
                job,
                JobStatus.failed,
                error=f"Blender executable not found: {self.settings.blender_exe}",
                duration=0.0,
            )
            return

        self._running[job.id] = proc
        await asyncio.to_thread(self.store.update, job.id, pid=proc.pid)
        self.logbus.publish(job.id, {"type": "status", "status": "running", "pid": proc.pid})

        if job.id in self._cancelled:
            # Cancel arrived while the process was being spawned, so cancel()
            # found no pid to kill. Kill it here instead.
            await self._kill_tree(proc)

        pump = asyncio.create_task(self._pump_output(job.id, proc, log_path))
        timed_out = False
        try:
            await asyncio.wait_for(proc.wait(), timeout=timeout)
        except asyncio.TimeoutError:
            timed_out = True
            self.logbus.publish(
                job.id, {"type": "warn", "message": f"timeout after {timeout}s, killing Blender"}
            )
            await self._kill_tree(proc)
            await proc.wait()
        finally:
            try:
                await asyncio.wait_for(pump, timeout=10.0)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                pump.cancel()
            self._running.pop(job.id, None)

        duration = round(time.monotonic() - started, 3)
        exit_code = proc.returncode
        was_cancelled = job.id in self._cancelled
        self._cancelled.discard(job.id)

        outcome = self._read_result(result_file)

        if was_cancelled:
            status, error = JobStatus.cancelled, "cancelled by request"
        elif timed_out:
            status, error = JobStatus.timeout, f"exceeded the {timeout}s limit"
        elif outcome is None:
            status = JobStatus.failed
            error = (
                f"Blender exited with code {exit_code} without writing result.json "
                "- see the job log"
            )
        elif outcome.get("ok"):
            status, error = JobStatus.succeeded, None
        else:
            status = JobStatus.failed
            error = outcome.get("error") or f"task failed (exit code {exit_code})"

        await self._settle(
            job,
            status,
            error=error,
            duration=duration,
            exit_code=exit_code,
            result=(outcome or {}).get("result"),
            artifacts=(outcome or {}).get("artifacts") or _scan_artifacts(out_dir),
        )

    async def _settle(
        self,
        job: Job,
        status: JobStatus,
        error: str | None,
        duration: float,
        exit_code: int | None = None,
        result: dict[str, Any] | None = None,
        artifacts: list[dict[str, Any]] | None = None,
    ) -> None:
        await asyncio.to_thread(
            self.store.update,
            job.id,
            status=status,
            finished_at=utcnow(),
            duration_sec=duration,
            exit_code=exit_code,
            error=error,
            result=result,
            artifacts=artifacts or [],
            pid=None,
        )
        self.logbus.publish(
            job.id,
            {"type": "status", "status": status.value, "error": error, "duration_sec": duration},
        )
        self.logbus.close(job.id)

    # --- command & environment --------------------------------------------

    def _build_env(self) -> dict[str, str]:
        env = dict(os.environ)
        # Blender's bundled Python should not pick up the host user's packages.
        env["PYTHONNOUSERSITE"] = "1"
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env.setdefault("PYTHONUTF8", "1")
        return env

    # --- output pump -------------------------------------------------------

    async def _pump_output(
        self, job_id: str, proc: asyncio.subprocess.Process, log_path: Path
    ) -> None:
        """Stream Blender's output to disk, to subscribers, and to the job row.

        Reads fixed chunks instead of `readline()` so a single enormous line
        from a job's script cannot raise LimitOverrunError and lose the rest of
        the log.
        """
        assert proc.stdout is not None
        last_write = 0.0
        pending_progress: dict[str, Any] | None = None
        buffer = b""

        with open(log_path, "ab", buffering=0) as log:
            while True:
                chunk = await proc.stdout.read(16384)
                if not chunk:
                    break
                log.write(chunk)
                buffer += chunk
                while b"\n" in buffer:
                    raw, buffer = buffer.split(b"\n", 1)
                    line = raw.decode("utf-8", errors="replace").rstrip("\r")
                    event = self._classify(line)
                    self.logbus.publish(job_id, event)
                    if event["type"] == "progress":
                        pending_progress = {
                            "fraction": event.get("fraction"),
                            "message": event.get("message"),
                            "stage": event.get("stage"),
                        }
                        now = time.monotonic()
                        if now - last_write >= PROGRESS_WRITE_INTERVAL:
                            last_write = now
                            await asyncio.to_thread(
                                self.store.update, job_id, progress=pending_progress
                            )
                            pending_progress = None
                if len(buffer) > MAX_LINE_BYTES:
                    line = buffer.decode("utf-8", errors="replace")
                    self.logbus.publish(job_id, {"type": "log", "message": line})
                    buffer = b""

            if buffer:
                log.write(b"\n")
                self.logbus.publish(
                    job_id,
                    {"type": "log", "message": buffer.decode("utf-8", errors="replace")},
                )

        if pending_progress is not None:
            await asyncio.to_thread(self.store.update, job_id, progress=pending_progress)

    @staticmethod
    def _classify(line: str) -> dict[str, Any]:
        if line.startswith(SENTINEL):
            try:
                payload = json.loads(line[len(SENTINEL) :])
            except json.JSONDecodeError:
                return {"type": "log", "message": line}
            kind = payload.pop("k", "log")
            return {"type": kind, **payload}
        return {"type": "log", "message": line}

    @staticmethod
    def _read_result(path: Path) -> dict[str, Any] | None:
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return None

    # --- cancellation ------------------------------------------------------

    async def cancel(self, job_id: str) -> str:
        """Returns 'killed', 'dequeued', 'cancelling', 'already-finished' or 'not-found'.

        A job is marked `running` by `claim_next` before its Blender process
        exists, so a cancel can land in that gap. The `_cancelled` marker is
        what closes it: `_run_job` checks the marker around the spawn and kills
        (or never starts) the process itself.
        """
        job = await asyncio.to_thread(self.store.get, job_id)
        if job is None:
            return "not-found"
        if job.status in TERMINAL_STATUSES:
            return "already-finished"

        self._cancelled.add(job_id)

        if job.status is JobStatus.queued:
            if await asyncio.to_thread(self.store.cancel_if_queued, job_id):
                self._cancelled.discard(job_id)
                self.logbus.close(job_id)
                return "dequeued"
            # It was claimed between the read and the write; fall through.

        proc = self._running.get(job_id)
        if proc is not None:
            await self._kill_tree(proc)
            return "killed"
        return "cancelling"

    async def _kill_tree(self, proc: asyncio.subprocess.Process) -> None:
        """Kill Blender and anything it spawned.

        Blender can leave child processes behind, so the whole tree goes: on
        Windows via `taskkill /T`, elsewhere via the process group.
        """
        if proc.returncode is not None:
            return
        if sys.platform == "win32":
            try:
                killer = await asyncio.create_subprocess_exec(
                    "taskkill", "/PID", str(proc.pid), "/T", "/F",
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                await asyncio.wait_for(killer.wait(), timeout=15.0)
            except (OSError, asyncio.TimeoutError):
                pass
        else:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except (ProcessLookupError, PermissionError, OSError):
                pass

        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass

    # --- introspection -----------------------------------------------------

    @property
    def running_ids(self) -> list[str]:
        return list(self._running)

    @property
    def free_slots(self) -> int:
        return self.settings.concurrency - len(self._running)


def build_command(settings: Settings, spec: dict[str, Any], job_file: Path) -> list[str]:
    """The exact Blender command line for a job.

    A pure function of settings + spec, which is also what makes it worth
    writing to `command.json`: the job can be reproduced by hand from it.
    """
    factory = spec.get("factory_startup")
    if factory is None:
        factory = settings.factory_startup

    cmd = [str(settings.blender_exe), "-b", "-noaudio"]
    if factory:
        # Keeps batch runs reproducible and stops the interactive MCP addon from
        # loading (and racing for port 9876) in every job.
        cmd.append("--factory-startup")
    cmd += [str(a) for a in spec.get("blender_args") or []]
    cmd += [
        "--python-exit-code",
        str(PYTHON_EXIT_CODE),
        "-P",
        str(ENTRY_SCRIPT),
        "--",
        "--job",
        str(job_file),
        "--src-root",
        str(SRC_ROOT),
    ]
    return cmd


async def _is_blender_process(pid: int) -> bool:
    """True only if `pid` is alive AND is a Blender process."""
    if sys.platform == "win32":
        args = ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"]
    else:
        args = ["ps", "-p", str(pid), "-o", "comm="]
    try:
        proc = await asyncio.create_subprocess_exec(
            *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=15.0)
    except (OSError, asyncio.TimeoutError):
        return False
    return "blender" in stdout.decode("utf-8", errors="replace").lower()


def _platform_spawn_flags() -> dict[str, Any]:
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def _scan_artifacts(out_dir: Path) -> list[dict[str, Any]]:
    """Fallback artifact listing for a job that died before writing result.json."""
    if not out_dir.is_dir():
        return []
    found = []
    for path in sorted(out_dir.rglob("*")):
        if path.is_file():
            found.append(
                {
                    "path": path.relative_to(out_dir).as_posix(),
                    "bytes": path.stat().st_size,
                }
            )
    return found
