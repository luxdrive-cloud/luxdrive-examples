from __future__ import annotations

import pytest
from pydantic import ValidationError

from blender_worker.models import ConvertParams, JobSubmit, JobType, ScriptParams


def test_script_needs_exactly_one_source():
    with pytest.raises(ValidationError):
        ScriptParams()
    with pytest.raises(ValidationError):
        ScriptParams(code="x", script_path="y")
    assert ScriptParams(code="x").code == "x"
    assert ScriptParams(script_path="y").script_path == "y"


def test_unknown_param_is_rejected():
    with pytest.raises(ValidationError):
        ScriptParams(code="x", typo=True)


def test_convert_requires_source_and_target():
    with pytest.raises(ValidationError):
        ConvertParams(source="a.fbx")
    params = ConvertParams(source="a.fbx", target="b.glb")
    assert params.scale == 1.0
    assert params.apply_modifiers is True
    assert params.forward_axis == "-Z"


def test_convert_rejects_a_bad_axis():
    with pytest.raises(ValidationError):
        ConvertParams(source="a.fbx", target="b.glb", up_axis="W")


def test_blender_args_cannot_hijack_the_script():
    for bad in ("-P", "--python", "--python-expr", "-b"):
        with pytest.raises(ValidationError):
            JobSubmit(type=JobType.script, params={"code": "x"}, blender_args=[bad, "evil.py"])


def test_blender_args_allows_ordinary_flags():
    job = JobSubmit(type=JobType.script, params={"code": "x"}, blender_args=["--threads", "4"])
    assert job.blender_args == ["--threads", "4"]


def test_validated_params_dispatches_on_type():
    job = JobSubmit(type=JobType.convert, params={"source": "a.fbx", "target": "b.glb"})
    assert isinstance(job.validated_params(), ConvertParams)


def test_validated_params_surfaces_param_errors():
    job = JobSubmit(type=JobType.convert, params={"source": "a.fbx"})
    with pytest.raises(ValidationError):
        job.validated_params()


def test_timeout_bounds():
    with pytest.raises(ValidationError):
        JobSubmit(type=JobType.inspect, params={"source": "a.blend"}, timeout_sec=0)
    with pytest.raises(ValidationError):
        JobSubmit(type=JobType.inspect, params={"source": "a.blend"}, timeout_sec=100_000)
