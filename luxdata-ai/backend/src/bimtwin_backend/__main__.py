"""`python -m bimtwin_backend` — start the telemetry and alarm service."""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

import uvicorn

from .api import create_app

DEFAULT_TWIN = Path(__file__).resolve().parents[3] / "data" / "twin" / "twin_model.json"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bimtwin_backend")
    parser.add_argument("--twin", type=Path, default=DEFAULT_TWIN,
                        help="twin_model.json produced by the importer")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8800)
    parser.add_argument("--interval", type=float, default=1.0,
                        help="seconds between simulator ticks")
    parser.add_argument("--speedup", type=float, default=1.0,
                        help="simulated-time multiplier; >1 makes faults develop faster")
    args = parser.parse_args(argv)

    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

    if not args.twin.is_file():
        print(f"[bimtwin] twin model not found: {args.twin}", file=sys.stderr)
        print("[bimtwin] build it first:", file=sys.stderr)
        print("    python -m bimtwin_importer build <export.json> "
              "-g <geometry_ids.json> -o data/twin/twin_model.json", file=sys.stderr)
        return 2

    print(f"[bimtwin] twin      : {args.twin}")
    print(f"[bimtwin] listening : http://{args.host}:{args.port}")
    print(f"[bimtwin] tick      : {args.interval}s (speedup x{args.speedup})")
    print("[bimtwin] read-only : this service never writes to a control system")

    uvicorn.run(
        create_app(args.twin, interval=args.interval, speedup=args.speedup),
        host=args.host,
        port=args.port,
        log_level="warning",
        access_log=False,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
