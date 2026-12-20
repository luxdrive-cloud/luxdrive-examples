"""Task handlers. Each exposes ``run(params: dict, ctx) -> dict``."""

from __future__ import annotations

from . import capabilities, convert, inspect_scene, script

HANDLERS = {
    "script": script.run,
    "convert": convert.run,
    "inspect": inspect_scene.run,
    "capabilities": capabilities.run,
}


def get(job_type):
    try:
        return HANDLERS[job_type]
    except KeyError:
        raise RuntimeError(
            f"unknown job type {job_type!r}; known: {', '.join(sorted(HANDLERS))}"
        ) from None
