from __future__ import annotations

from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator


class JobType(str, Enum):
    script = "script"
    convert = "convert"
    inspect = "inspect"
    capabilities = "capabilities"


class JobStatus(str, Enum):
    queued = "queued"
    running = "running"
    succeeded = "succeeded"
    failed = "failed"
    cancelled = "cancelled"
    timeout = "timeout"
    # The worker died while this job was running; we cannot know how far it got.
    interrupted = "interrupted"


TERMINAL_STATUSES = {
    JobStatus.succeeded,
    JobStatus.failed,
    JobStatus.cancelled,
    JobStatus.timeout,
    JobStatus.interrupted,
}


# --------------------------------------------------------------------------- #
# Per-type parameters
# --------------------------------------------------------------------------- #


class ScriptParams(BaseModel):
    """Run arbitrary Python inside headless Blender."""

    model_config = {"extra": "forbid"}

    code: str | None = None
    script_path: str | None = Field(
        default=None,
        description="Path on the worker host. Read at submit time and copied into "
        "the job directory, so later edits do not change a queued job.",
    )
    blend: str | None = Field(default=None, description="Optional .blend to open first.")
    args: dict[str, Any] = Field(
        default_factory=dict,
        description="Made available to the script as the module-global `ARGS`.",
    )
    save_as: str | None = Field(
        default=None, description="Save the .blend here when the script finishes."
    )

    @model_validator(mode="after")
    def _one_source(self) -> "ScriptParams":
        if bool(self.code) == bool(self.script_path):
            raise ValueError("provide exactly one of 'code' or 'script_path'")
        return self


AXES = Literal["X", "Y", "Z", "-X", "-Y", "-Z"]


class ConvertParams(BaseModel):
    """Import one file (or open a .blend) and export it in another format."""

    model_config = {"extra": "forbid"}

    source: str
    target: str
    source_format: str | None = Field(
        default=None, description="Override detection from the source extension."
    )
    target_format: str | None = Field(
        default=None, description="Override detection from the target extension."
    )

    scale: float = 1.0
    forward_axis: AXES = "-Z"
    up_axis: AXES = "Y"
    apply_modifiers: bool = True
    selected_only: bool = False
    export_materials: bool = True
    embed_textures: bool = False
    ascii: bool = Field(default=False, description="STL/PLY only.")

    join_meshes: bool = Field(
        default=False, description="Join every mesh into a single object before export."
    )
    center_origin: bool = Field(
        default=False, description="Move the result so its bounding box centre is at the origin."
    )

    import_options: dict[str, Any] = Field(
        default_factory=dict,
        description="Raw keyword arguments for the import operator. Unknown keys are "
        "dropped and reported in the result rather than failing the job.",
    )
    export_options: dict[str, Any] = Field(
        default_factory=dict, description="Raw keyword arguments for the export operator."
    )


class InspectParams(BaseModel):
    """Produce a QA report for a .blend or any importable file."""

    model_config = {"extra": "forbid"}

    source: str
    source_format: str | None = None
    checks: list[str] = Field(
        default_factory=lambda: ["all"],
        description="Any of: stats, topology, uv, materials, transforms, "
        "armature, images, naming. 'all' runs every check.",
    )
    max_objects: int = Field(default=500, ge=1, le=100_000)
    include_per_object: bool = True


class CapabilitiesParams(BaseModel):
    model_config = {"extra": "forbid"}


PARAM_MODELS: dict[JobType, type[BaseModel]] = {
    JobType.script: ScriptParams,
    JobType.convert: ConvertParams,
    JobType.inspect: InspectParams,
    JobType.capabilities: CapabilitiesParams,
}


# --------------------------------------------------------------------------- #
# Job envelope
# --------------------------------------------------------------------------- #


class JobSubmit(BaseModel):
    model_config = {"extra": "forbid"}

    type: JobType
    params: dict[str, Any] = Field(default_factory=dict)

    label: str | None = Field(default=None, max_length=200)
    priority: int = Field(default=0, description="Higher runs first among queued jobs.")
    timeout_sec: int | None = Field(default=None, ge=1, le=86_400)

    factory_startup: bool | None = Field(
        default=None,
        description="Override the service default. False makes the job see the user's "
        "preferences and installed addons.",
    )
    addons: list[str] = Field(
        default_factory=list, description="Addon module names to enable before the task runs."
    )
    blender_args: list[str] = Field(
        default_factory=list, description="Extra arguments inserted before '-P'."
    )
    idempotency_key: str | None = Field(default=None, max_length=200)

    @field_validator("blender_args")
    @classmethod
    def _no_script_override(cls, v: list[str]) -> list[str]:
        banned = {"-P", "--python", "--python-text", "--python-expr", "--python-console", "-b"}
        for a in v:
            if a in banned:
                raise ValueError(f"{a} is managed by the worker and cannot be passed in")
        return v

    def validated_params(self) -> BaseModel:
        return PARAM_MODELS[self.type].model_validate(self.params)


class JobProgress(BaseModel):
    fraction: float | None = None
    message: str | None = None
    stage: str | None = None


class Job(BaseModel):
    id: str
    type: JobType
    status: JobStatus
    label: str | None = None
    priority: int = 0

    created_at: str
    started_at: str | None = None
    finished_at: str | None = None

    progress: JobProgress = Field(default_factory=JobProgress)
    exit_code: int | None = None
    error: str | None = None
    result: dict[str, Any] | None = None
    # Each entry: {"path": "<relative to the job's out/ dir>", "bytes": int}
    artifacts: list[dict[str, Any]] = Field(default_factory=list)
    pid: int | None = None
    duration_sec: float | None = None
    idempotency_key: str | None = None


class JobList(BaseModel):
    jobs: list[Job]
    total: int
    counts: dict[str, int]
