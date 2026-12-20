"""Run caller-supplied Python inside headless Blender.

The code is executed with no sandbox - see the security section of the README.
It receives these module globals:

    ARGS      dict, the job's params.args
    JOB_DIR   str, this job's directory on the worker
    OUT_DIR   str, where artifacts should be written to be collected
    RESULT    dict, mutate it (or rebind it) to shape the job's result payload
    progress  callable(fraction=None, message=None, stage=None)
    info/warn callable(message)
    bpy       convenience re-export
"""

from __future__ import annotations

import os

import bpy

from .. import bridge, formats, sceneio


def run(params, ctx):
    report = {}

    blend = params.get("blend")
    if blend:
        fmt = formats.BY_NAME["blend"]
        if not str(blend).lower().endswith(".blend"):
            raise RuntimeError("params.blend must be a .blend file")
        report["opened"] = sceneio.load_source(blend, fmt)
        bridge.progress(0.1, f"opened {os.path.basename(blend)}", stage="load")

    script_file = ctx.script_file
    if not script_file or not os.path.exists(script_file):
        raise RuntimeError("no script was materialised for this job")

    namespace = {
        "__name__": "__blender_worker_job__",
        "__file__": script_file,
        "ARGS": dict(params.get("args") or {}),
        "JOB_DIR": str(ctx.job_dir),
        "OUT_DIR": str(ctx.out_dir),
        "RESULT": {},
        "progress": bridge.progress,
        "info": bridge.info,
        "warn": bridge.warn,
        "bpy": bpy,
    }

    bridge.progress(0.2, "running script", stage="script")
    with open(script_file, "r", encoding="utf-8") as fh:
        source = fh.read()
    code = compile(source, script_file, "exec")
    exec(code, namespace)  # noqa: S102 - running user code is this task's purpose
    bridge.progress(0.85, "script finished", stage="script")

    produced = namespace.get("RESULT")
    if isinstance(produced, dict):
        report["result"] = produced
    elif produced is not None:
        report["result"] = {"value": produced}

    save_as = params.get("save_as")
    if save_as:
        target = os.path.abspath(save_as)
        os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
        bpy.ops.wm.save_as_mainfile(filepath=target, copy=True)
        report["saved"] = {"path": target, "bytes": os.path.getsize(target)}
        bridge.progress(0.95, f"saved {os.path.basename(target)}", stage="save")

    report["scene"] = {
        "objects": len(bpy.data.objects),
        "meshes": len(bpy.data.meshes),
        "materials": len(bpy.data.materials),
    }
    return report
