"""Import one file (or open a .blend) and write it out in another format."""

from __future__ import annotations

import os

import bpy

from .. import bridge, formats, sceneio


def run(params, ctx):
    source = params["source"]
    target = params["target"]

    src_fmt = formats.detect(source, params.get("source_format"))
    if src_fmt is None:
        raise RuntimeError(
            f"cannot tell the format of source {source!r}; set params.source_format "
            f"to one of: {', '.join(sorted(formats.BY_NAME))}"
        )
    dst_fmt = formats.detect(target, params.get("target_format"))
    if dst_fmt is None:
        raise RuntimeError(
            f"cannot tell the format of target {target!r}; set params.target_format "
            f"to one of: {', '.join(sorted(formats.BY_NAME))}"
        )

    axis_opts = {
        "forward_axis": params.get("forward_axis", "-Z"),
        "up_axis": params.get("up_axis", "Y"),
    }

    bridge.progress(0.05, f"loading {os.path.basename(str(source))}", stage="import")
    report = {"import": sceneio.load_source(
        source, src_fmt, params.get("import_options"), axis_opts
    )}

    if not bpy.data.objects:
        bridge.warn("nothing was loaded from the source; the export will be empty")

    bridge.progress(0.4, "preparing scene", stage="prepare")
    transforms = {}
    scale = float(params.get("scale", 1.0) or 1.0)
    if scale != 1.0:
        transforms["scale"] = sceneio.apply_scale(scale)
    if params.get("join_meshes"):
        transforms["join"] = sceneio.join_meshes()
    if params.get("center_origin"):
        transforms["center"] = sceneio.center_origin()
    if transforms:
        report["transforms"] = transforms

    sceneio.select_for_export(bool(params.get("selected_only")))

    bridge.progress(0.6, f"exporting {dst_fmt.name}", stage="export")
    opts = {
        "selected_only": params.get("selected_only", False),
        "apply_modifiers": params.get("apply_modifiers", True),
        "export_materials": params.get("export_materials", True),
        "embed_textures": params.get("embed_textures", False),
        "ascii": params.get("ascii", False),
        **axis_opts,
    }
    report["export"] = sceneio.export_scene(
        dst_fmt, target, opts, params.get("export_options")
    )

    bounds = sceneio.world_bounds()
    report["scene"] = {
        "objects": len(bpy.data.objects),
        "meshes": len(sceneio.mesh_objects()),
        "triangles": sum(tri_count(o.data) for o in sceneio.mesh_objects()),
        "world_bounding_box": bounds,
    }
    bridge.progress(1.0, "done", stage="export")
    return report


def tri_count(mesh):
    """Triangles a fan-triangulation of this mesh would produce.

    Derived from polygon sizes rather than `loop_triangles`, which needs an
    explicit (and version-dependent) recalculation call to be populated.
    """
    return sum(max(len(p.vertices) - 2, 0) for p in mesh.polygons)
