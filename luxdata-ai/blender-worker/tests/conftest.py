from __future__ import annotations

import os
from pathlib import Path

import pytest

from blender_worker.config import DEFAULT_BLENDER_EXE, Settings


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    """A worker configured against a Blender that does not exist.

    Enough for everything except actually running a task, and it keeps the
    non-integration suite fast and hermetic.
    """
    return Settings(
        data_dir=tmp_path / "data",
        blender_exe=tmp_path / "no-such-blender.exe",
        auth_disabled=False,
        token="test-token",
        concurrency=2,
        default_timeout_sec=30,
    ).resolve()


@pytest.fixture
def auth_headers(settings: Settings) -> dict[str, str]:
    return {"Authorization": f"Bearer {settings.token}"}


def blender_path() -> Path:
    return Path(os.environ.get("BW_BLENDER_EXE", DEFAULT_BLENDER_EXE))


@pytest.fixture
def real_blender() -> Path:
    path = blender_path()
    if not path.exists():
        pytest.skip(f"Blender not found at {path}; set BW_BLENDER_EXE to run these")
    return path
