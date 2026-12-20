from __future__ import annotations

import os

from blender_worker.config import Settings
from blender_worker.executor import _is_blender_process, build_command


async def test_our_own_pid_is_not_mistaken_for_blender():
    """Guards the stale-process reaper: pids get recycled.

    If this ever returned True, a restart could kill an unrelated process that
    happened to inherit a dead job's pid.
    """
    assert await _is_blender_process(os.getpid()) is False


async def test_a_nonexistent_pid_is_not_killable():
    assert await _is_blender_process(999_999_999) is False


def test_command_includes_factory_startup_by_default(tmp_path):
    cfg = Settings(data_dir=tmp_path / "d", blender_exe=tmp_path / "b.exe").resolve()
    cmd = build_command(cfg, {}, tmp_path / "job.json")
    assert "--factory-startup" in cmd
    assert cmd[0] == str(cfg.blender_exe)
    assert "-b" in cmd
    assert cmd[-4:-2] == ["--job", str(tmp_path / "job.json")]


def test_job_can_opt_out_of_factory_startup(tmp_path):
    cfg = Settings(data_dir=tmp_path / "d", blender_exe=tmp_path / "b.exe").resolve()
    cmd = build_command(cfg, {"factory_startup": False}, tmp_path / "job.json")
    assert "--factory-startup" not in cmd


def test_service_default_can_be_off(tmp_path):
    cfg = Settings(
        data_dir=tmp_path / "d", blender_exe=tmp_path / "b.exe", factory_startup=False
    ).resolve()
    assert "--factory-startup" not in build_command(cfg, {}, tmp_path / "job.json")
    # An explicit true on the job still wins.
    assert "--factory-startup" in build_command(
        cfg, {"factory_startup": True}, tmp_path / "job.json"
    )


def test_extra_blender_args_land_before_the_script(tmp_path):
    cfg = Settings(data_dir=tmp_path / "d", blender_exe=tmp_path / "b.exe").resolve()
    cmd = build_command(cfg, {"blender_args": ["--threads", "4"]}, tmp_path / "job.json")
    assert cmd.index("--threads") < cmd.index("-P")
