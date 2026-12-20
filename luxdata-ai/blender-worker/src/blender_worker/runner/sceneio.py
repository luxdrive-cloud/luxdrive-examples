"""Loading sources and the scene-level transforms `convert` offers.

Standard library + bpy only.
"""

from __future__ import annotations

import os

import bpy
import mathutils

from . import bridge, formats


def reset_scene():
    bpy.ops.wm.read_homefile(use_empty=True)


def mesh_objects():
    return [o for o in bpy.data.objects if o.type == "MESH"]


def root_objects():
    return [o for o in bpy.data.objects if o.parent is None]


def load_source(path, fmt, import_options=None, axis_opts=None):
    """Open a .blend or import any supported file into an empty scene.

    Returns a dict describing what was done, including any options that this
    Blender build does not understand.
    """
    path = os.path.abspath(path)
    if not os.path.exists(path):
        raise FileNotFoundError(f"source not found: {path}")

    report = {"source": path, "format": fmt.name}

    if fmt.name == "blend":
        bpy.ops.wm.open_mainfile(filepath=path)
        report["loader"] = "wm.open_mainfile"
        report["objects"] = len(bpy.data.objects)
        return report

    if not fmt.import_ops:
        raise RuntimeError(f"format '{fmt.name}' cannot be imported ({fmt.note or 'no importer'})")

    reset_scene()
    op_path, op = bridge.resolve_op(fmt.import_ops)
    if op is None:
        raise RuntimeError(
            f"no importer for '{fmt.name}' in this Blender build "
            f"(tried {', '.join(fmt.import_ops)})"
        )

    candidate = dict(formats.import_kwargs(fmt.name, axis_opts or {}))
    candidate.update(import_options or {})
    candidate["filepath"] = path

    accepted, dropped, retyped = bridge.prepare_kwargs(op, candidate)
    bridge.call_op(op, accepted)

    report.update(
        loader=op_path,
        options_used=sorted(k for k in accepted if k != "filepath"),
        options_dropped=sorted(dropped),
        options_rejected=retyped,
        objects=len(bpy.data.objects),
    )
    if dropped:
        bridge.warn(f"importer {op_path} ignored unknown options: {', '.join(sorted(dropped))}")
    for key, detail in retyped.items():
        bridge.warn(
            f"importer {op_path}: '{key}={detail['requested']}' is not valid here; "
            f"left at default. Valid: {', '.join(detail['available'])}"
        )
    return report


def apply_scale(factor):
    """Scale the whole scene by multiplying root object scales.

    Done in-scene rather than through each exporter's own scale option, so every
    format behaves identically (FBX's global_scale interacts with unit scale in
    ways the other exporters do not reproduce).
    """
    if factor == 1.0:
        return {"scale": 1.0}
    roots = root_objects()
    for obj in roots:
        obj.scale = tuple(c * factor for c in obj.scale)
    return {"scale": factor, "scaled_objects": len(roots), "applied": "root object scale"}


def world_bounds():
    """Combined world-space bounding box of all mesh objects, or None."""
    objs = mesh_objects()
    if not objs:
        return None
    lo = [float("inf")] * 3
    hi = [float("-inf")] * 3
    for obj in objs:
        for corner in obj.bound_box:
            world = obj.matrix_world @ mathutils.Vector(corner)
            for i in range(3):
                lo[i] = min(lo[i], world[i])
                hi[i] = max(hi[i], world[i])
    if lo[0] == float("inf"):
        return None
    return {"min": lo, "max": hi, "size": [hi[i] - lo[i] for i in range(3)],
            "center": [(hi[i] + lo[i]) / 2 for i in range(3)]}


def center_origin():
    """Shift root objects so the mesh bounding-box centre sits at the origin."""
    bounds = world_bounds()
    if bounds is None:
        return {"centered": False, "reason": "no mesh objects"}
    cx, cy, cz = bounds["center"]
    for obj in root_objects():
        obj.location = (obj.location[0] - cx, obj.location[1] - cy, obj.location[2] - cz)
    return {"centered": True, "offset": [-cx, -cy, -cz]}


def join_meshes():
    """Join every mesh into one object. Reports rather than raises on failure."""
    objs = mesh_objects()
    if len(objs) < 2:
        return {"joined": False, "reason": f"{len(objs)} mesh object(s), nothing to join"}

    view_layer = bpy.context.view_layer
    for obj in objs:
        obj.hide_set(False)
        obj.select_set(True)
    target = objs[0]
    view_layer.objects.active = target

    try:
        with bpy.context.temp_override(
            active_object=target, object=target, selected_editable_objects=objs
        ):
            bpy.ops.object.join()
    except Exception as exc:
        bridge.warn(f"join_meshes failed: {exc}")
        return {"joined": False, "reason": str(exc)}
    return {"joined": True, "into": target.name, "from_count": len(objs)}


def select_for_export(selected_only):
    """Make the selection match what the caller asked for."""
    if selected_only:
        return
    for obj in bpy.data.objects:
        try:
            obj.select_set(True)
        except RuntimeError:
            # Object is not in the active view layer; exporters skip it anyway.
            pass


def export_scene(fmt, target, opts, export_options=None):
    """Write the current scene to `target` in `fmt`."""
    target = os.path.abspath(target)
    os.makedirs(os.path.dirname(target) or ".", exist_ok=True)

    if fmt.name == "blend":
        bpy.ops.wm.save_as_mainfile(filepath=target, copy=True)
        return {"exporter": "wm.save_as_mainfile", "target": target}

    if not fmt.export_ops:
        raise RuntimeError(f"format '{fmt.name}' cannot be exported ({fmt.note or 'no exporter'})")

    op_path, op = bridge.resolve_op(fmt.export_ops)
    if op is None:
        raise RuntimeError(
            f"no exporter for '{fmt.name}' in this Blender build "
            f"(tried {', '.join(fmt.export_ops)})"
        )

    candidate = dict(formats.export_kwargs(fmt.name, target, opts))
    candidate.update(export_options or {})
    candidate["filepath"] = target

    accepted, dropped, retyped = bridge.prepare_kwargs(op, candidate)
    bridge.call_op(op, accepted)

    if dropped:
        bridge.warn(f"exporter {op_path} ignored unknown options: {', '.join(sorted(dropped))}")
    for key, detail in retyped.items():
        bridge.warn(
            f"exporter {op_path}: '{key}={detail['requested']}' is not valid here; "
            f"left at default. Valid: {', '.join(detail['available'])}"
        )

    if not os.path.exists(target):
        raise RuntimeError(f"{op_path} reported success but {target} was not written")

    return {
        "exporter": op_path,
        "target": target,
        "bytes": os.path.getsize(target),
        "options_used": sorted(k for k in accepted if k != "filepath"),
        "options_dropped": sorted(dropped),
        "options_rejected": retyped,
    }
