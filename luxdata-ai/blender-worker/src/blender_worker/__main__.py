"""`python -m blender_worker` / `blender-worker` - start the service."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import uvicorn

from .api import create_app
from .config import get_settings


def main() -> int:
    # Without this, the banner and the executor's notices vanish into a buffer
    # when stdout is redirected to a file - which is exactly how the worker runs
    # in the background.
    try:
        sys.stdout.reconfigure(line_buffering=True)
    except (AttributeError, OSError):
        pass

    if sys.platform == "win32":
        # Subprocesses need the Proactor loop; make it explicit rather than
        # relying on whatever policy happens to be installed.
        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

    settings = get_settings()
    app = create_app(settings)

    print(f"[blender-worker] blender   : {settings.blender_exe}")
    if not Path(settings.blender_exe).exists():
        print("[blender-worker] WARNING   : that executable does not exist; "
              "every job will fail until BW_BLENDER_EXE is corrected")
    print(f"[blender-worker] data dir  : {settings.data_dir}")
    print(f"[blender-worker] listening : http://{settings.host}:{settings.port}")
    print(f"[blender-worker] slots     : {settings.concurrency}")
    print(f"[blender-worker] startup   : "
          f"{'--factory-startup' if settings.factory_startup else 'user preferences'}")

    if settings.auth_disabled:
        print("[blender-worker] auth      : DISABLED - anyone who can reach this port "
              "can run arbitrary code")
    else:
        label = "generated for this run" if settings.token_was_generated else "from configuration"
        print(f"[blender-worker] token     : {settings.token}   ({label})")

    if settings.host not in ("127.0.0.1", "localhost", "::1"):
        print(f"[blender-worker] WARNING   : bound to {settings.host}, not loopback. "
              "`script` jobs execute arbitrary Python - read the README first.")

    uvicorn.run(
        app,
        host=settings.host,
        port=settings.port,
        log_level="info",
        access_log=False,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
