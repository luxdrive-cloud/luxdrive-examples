"""Scene QA: measure a file and report what a reviewer would flag.

Checks are independent; `params.checks` selects them. Every finding lands in a
flat `issues` list with a severity so callers can gate a pipeline on it, and the
per-object numbers stay available for drill-down.
"""

from __future__ import annotations

import math
import os

import bmesh
import bpy

from .. import bridge, formats, sceneio

ALL_CHECKS = ["stats", "topology", "uv", "materials", "transforms", "armature", "images", "naming"]

EPS_AREA = 1e-9
EPS_DUPE = 1e-5
DEFAULT_NAMES = {
    "Cube", "Sphere", "Plane", "Cylinder", "Cone", "Torus", "Circle", "Grid",
    "Icosphere", "Suzanne", "Material", "Empty", "Armature", "Text", "Curve",
}


class Report:
    def __init__(self):
        self.issues = []

    def add(self, severity, check, message, obj=None, count=None, detail=None):
        entry = {"severity": severity, "check": check, "message": message}
        if obj is not None:
            entry["object"] = obj
        if count is not None:
            entry["count"] = count
        if detail is not None:
            entry["detail"] = detail
        self.issues.append(entry)

    def counts(self):
        out = {}
        for i in self.issues:
            out[i["severity"]] = out.get(i["severity"], 0) + 1
        return out


def run(params, ctx):
    source = params["source"]
    fmt = formats.detect(source, params.get("source_format"))
    if fmt is None:
        raise RuntimeError(
            f"cannot tell the format of {source!r}; set params.source_format to one "
            f"of: {', '.join(sorted(formats.BY_NAME))}"
        )

    bridge.progress(0.05, f"loading {os.path.basename(str(source))}", stage="load")
    load = sceneio.load_source(source, fmt)

    requested = params.get("checks") or ["all"]
    checks = ALL_CHECKS if "all" in requested else [c for c in ALL_CHECKS if c in requested]
    unknown = [c for c in requested if c != "all" and c not in ALL_CHECKS]
    if unknown:
        bridge.warn(f"ignoring unknown checks: {', '.join(unknown)}; known: {', '.join(ALL_CHECKS)}")

    rep = Report()
    out = {"load": load, "checks_run": checks}
    if unknown:
        out["checks_unknown"] = unknown

    max_objects = int(params.get("max_objects", 500))
    meshes = sceneio.mesh_objects()
    truncated = len(meshes) > max_objects
    if truncated:
        bridge.warn(
            f"{len(meshes)} mesh objects exceed max_objects={max_objects}; "
            f"per-object checks cover the first {max_objects} only"
        )
        out["truncated"] = {"mesh_objects": len(meshes), "inspected": max_objects}
    inspected = meshes[:max_objects]

    if "stats" in checks:
        out["stats"] = _stats(rep)

    per_object = {}
    if "topology" in checks or "uv" in checks:
        bridge.progress(0.3, "analysing meshes", stage="topology")
        for idx, obj in enumerate(inspected):
            detail = {}
            if "topology" in checks:
                detail["topology"] = _topology(obj, rep)
            if "uv" in checks:
                detail["uv"] = _uv(obj, rep)
            per_object.setdefault(obj.name, {}).update(detail)
            if inspected and idx % 25 == 0:
                bridge.progress(
                    0.3 + 0.4 * (idx / max(len(inspected), 1)),
                    f"mesh {idx + 1}/{len(inspected)}",
                    stage="topology",
                )

    if "materials" in checks:
        bridge.progress(0.75, "materials", stage="materials")
        out["materials"] = _materials(inspected, rep)
    if "transforms" in checks:
        bridge.progress(0.8, "transforms", stage="transforms")
        for obj in bpy.data.objects:
            info = _transform(obj, rep)
            if info:
                per_object.setdefault(obj.name, {})["transform"] = info
    if "armature" in checks:
        bridge.progress(0.85, "armatures", stage="armature")
        out["armature"] = _armature(rep)
    if "images" in checks:
        bridge.progress(0.9, "images", stage="images")
        out["images"] = _images(rep)
    if "naming" in checks:
        _naming(rep)

    if params.get("include_per_object", True):
        out["objects"] = per_object

    totals = _totals(inspected)
    out["summary"] = {
        **totals,
        "issue_counts": rep.counts(),
        "verdict": "fail" if rep.counts().get("error") else (
            "warn" if rep.counts().get("warning") else "pass"
        ),
    }
    out["issues"] = rep.issues
    bridge.progress(1.0, f"{len(rep.issues)} issue(s)", stage="done")
    return out


# --------------------------------------------------------------------------- #


def _totals(meshes):
    verts = edges = faces = tris = 0
    for obj in meshes:
        mesh = obj.data
        verts += len(mesh.vertices)
        edges += len(mesh.edges)
        faces += len(mesh.polygons)
        tris += sum(max(len(p.vertices) - 2, 0) for p in mesh.polygons)
    return {
        "mesh_objects": len(meshes),
        "vertices": verts,
        "edges": edges,
        "faces": faces,
        "triangles": tris,
    }


def _stats(rep):
    by_type = {}
    for obj in bpy.data.objects:
        by_type[obj.type] = by_type.get(obj.type, 0) + 1

    scene = bpy.context.scene
    stats = {
        "objects_by_type": by_type,
        "objects": len(bpy.data.objects),
        "collections": len(bpy.data.collections),
        "materials": len(bpy.data.materials),
        "images": len(bpy.data.images),
        "armatures": len(bpy.data.armatures),
        "actions": len(bpy.data.actions),
        "scenes": len(bpy.data.scenes),
        "unit_scale": scene.unit_settings.scale_length,
        "unit_system": scene.unit_settings.system,
        "frame_range": [scene.frame_start, scene.frame_end],
        "fps": scene.render.fps,
        "render_engine": scene.render.engine,
    }
    if not bpy.data.objects:
        rep.add("error", "stats", "the file contains no objects")
    return stats


def _topology(obj, rep):
    mesh = obj.data
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)

        tris = quads = ngons = 0
        zero_area = 0
        for face in bm.faces:
            n = len(face.verts)
            if n == 3:
                tris += 1
            elif n == 4:
                quads += 1
            else:
                ngons += 1
            if face.calc_area() < EPS_AREA:
                zero_area += 1

        non_manifold = sum(1 for e in bm.edges if not e.is_manifold)
        boundary = sum(1 for e in bm.edges if e.is_boundary)
        loose_verts = sum(1 for v in bm.verts if not v.link_edges)
        loose_edges = sum(1 for e in bm.edges if not e.link_faces)
        poles = sum(1 for v in bm.verts if len(v.link_edges) > 5)

        seen = set()
        duplicates = 0
        q = 1.0 / EPS_DUPE
        for v in bm.verts:
            key = (round(v.co.x * q), round(v.co.y * q), round(v.co.z * q))
            if key in seen:
                duplicates += 1
            else:
                seen.add(key)

        info = {
            "vertices": len(bm.verts),
            "edges": len(bm.edges),
            "faces": len(bm.faces),
            "tris": tris,
            "quads": quads,
            "ngons": ngons,
            "non_manifold_edges": non_manifold,
            "boundary_edges": boundary,
            "loose_vertices": loose_verts,
            "loose_edges": loose_edges,
            "zero_area_faces": zero_area,
            "duplicate_vertices": duplicates,
            "poles_over_5": poles,
        }
    finally:
        bm.free()

    if non_manifold:
        rep.add("error", "topology", "non-manifold edges", obj.name, non_manifold)
    if zero_area:
        rep.add("error", "topology", "degenerate (zero-area) faces", obj.name, zero_area)
    if loose_verts:
        rep.add("warning", "topology", "loose vertices", obj.name, loose_verts)
    if loose_edges:
        rep.add("warning", "topology", "edges with no face", obj.name, loose_edges)
    if duplicates:
        rep.add("warning", "topology", "vertices at duplicate positions", obj.name, duplicates)
    if ngons:
        rep.add("warning", "topology", "n-gons (faces over 4 sides)", obj.name, ngons)
    if not info["faces"]:
        rep.add("warning", "topology", "mesh has no faces", obj.name)
    return info


def _uv(obj, rep):
    mesh = obj.data
    layers = [layer.name for layer in mesh.uv_layers]
    info = {"layers": layers, "count": len(layers)}
    if not layers:
        if mesh.polygons:
            rep.add("warning", "uv", "no UV layer", obj.name)
        return info

    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        uv_layer = bm.loops.layers.uv.active
        if uv_layer is None:
            return info
        outside = 0
        zero_area_uv = 0
        for face in bm.faces:
            coords = []
            for loop in face.loops:
                u, v = loop[uv_layer].uv
                coords.append((u, v))
                if u < -EPS_DUPE or u > 1 + EPS_DUPE or v < -EPS_DUPE or v > 1 + EPS_DUPE:
                    outside += 1
            area = 0.0
            for i in range(len(coords)):
                x1, y1 = coords[i]
                x2, y2 = coords[(i + 1) % len(coords)]
                area += x1 * y2 - x2 * y1
            if abs(area) / 2.0 < EPS_AREA:
                zero_area_uv += 1
        info["loops_outside_0_1"] = outside
        info["zero_area_uv_faces"] = zero_area_uv
    finally:
        bm.free()

    if info.get("zero_area_uv_faces"):
        rep.add("error", "uv", "faces with zero UV area", obj.name, info["zero_area_uv_faces"])
    if info.get("loops_outside_0_1"):
        rep.add(
            "warning", "uv", "UV coordinates outside the 0-1 range (fine for tiling, "
            "a problem for atlases)", obj.name, info["loops_outside_0_1"],
        )
    return info


def _materials(meshes, rep):
    without = [o.name for o in meshes if not o.data.materials]
    empty_slots = {}
    for obj in meshes:
        blanks = sum(1 for slot in obj.material_slots if slot.material is None)
        if blanks:
            empty_slots[obj.name] = blanks

    unused = [m.name for m in bpy.data.materials if m.users == 0]
    no_nodes = [m.name for m in bpy.data.materials if not m.use_nodes]

    for name in without:
        rep.add("warning", "materials", "no material assigned", name)
    for name, count in empty_slots.items():
        rep.add("warning", "materials", "empty material slots", name, count)
    if unused:
        rep.add("warning", "materials", "materials with no users", count=len(unused), detail=unused)

    return {
        "total": len(bpy.data.materials),
        "objects_without_material": without,
        "empty_slots": empty_slots,
        "unused": unused,
        "without_nodes": no_nodes,
    }


def _transform(obj, rep):
    sx, sy, sz = obj.scale
    non_uniform = not (
        math.isclose(sx, sy, rel_tol=1e-5) and math.isclose(sy, sz, rel_tol=1e-5)
    )
    negative = sx < 0 or sy < 0 or sz < 0
    unapplied = not all(math.isclose(c, 1.0, rel_tol=1e-5) for c in (sx, sy, sz))
    far = max(abs(c) for c in obj.location) > 1e4

    if negative:
        rep.add("error", "transforms", "negative scale (flips normals)", obj.name,
                detail=[sx, sy, sz])
    if non_uniform:
        rep.add("warning", "transforms", "non-uniform scale", obj.name, detail=[sx, sy, sz])
    if far:
        rep.add("warning", "transforms", "object is very far from the origin", obj.name,
                detail=list(obj.location))

    if not (non_uniform or negative or unapplied or far):
        return None
    return {
        "scale": [sx, sy, sz],
        "location": list(obj.location),
        "non_uniform_scale": non_uniform,
        "negative_scale": negative,
        "scale_not_applied": unapplied,
        "far_from_origin": far,
    }


def _armature(rep):
    result = {"armatures": [], "checked": 0}
    for arm_obj in [o for o in bpy.data.objects if o.type == "ARMATURE"]:
        result["checked"] += 1
        arm = arm_obj.data
        zero_length = [b.name for b in arm.bones if b.length < 1e-6]
        deform = {b.name for b in arm.bones if b.use_deform}

        children = [
            o for o in bpy.data.objects
            if o.type == "MESH" and any(
                m.type == "ARMATURE" and m.object == arm_obj for m in o.modifiers
            )
        ]
        groups_seen = set()
        unweighted_totals = {}
        for mesh_obj in children:
            groups = {g.name for g in mesh_obj.vertex_groups}
            groups_seen |= groups
            deform_indices = {
                g.index for g in mesh_obj.vertex_groups if g.name in deform
            }
            unweighted = 0
            for vert in mesh_obj.data.vertices:
                if not any(
                    g.group in deform_indices and g.weight > 0.0 for g in vert.groups
                ):
                    unweighted += 1
            if unweighted:
                unweighted_totals[mesh_obj.name] = unweighted

        missing_groups = sorted(deform - groups_seen)

        entry = {
            "name": arm_obj.name,
            "bones": len(arm.bones),
            "deform_bones": len(deform),
            "zero_length_bones": zero_length,
            "skinned_meshes": [o.name for o in children],
            "deform_bones_without_vertex_group": missing_groups,
            "vertices_with_no_deform_weight": unweighted_totals,
        }
        result["armatures"].append(entry)

        if zero_length:
            rep.add("error", "armature", "zero-length bones", arm_obj.name,
                    len(zero_length), zero_length)
        if missing_groups:
            rep.add("warning", "armature", "deform bones with no matching vertex group",
                    arm_obj.name, len(missing_groups), missing_groups)
        for mesh_name, count in unweighted_totals.items():
            rep.add("error", "armature",
                    "vertices no deform bone can move", mesh_name, count)
    return result


def _images(rep):
    missing, packed, unused = [], [], []
    for img in bpy.data.images:
        if img.packed_file is not None:
            packed.append(img.name)
            continue
        if img.source in {"FILE", "SEQUENCE", "MOVIE"}:
            path = bpy.path.abspath(img.filepath)
            if path and not os.path.exists(path):
                missing.append({"image": img.name, "path": path})
        if img.users == 0:
            unused.append(img.name)

    for entry in missing:
        rep.add("error", "images", "texture file not found", detail=entry)
    if unused:
        rep.add("warning", "images", "images with no users", count=len(unused), detail=unused)

    return {
        "total": len(bpy.data.images),
        "missing": missing,
        "packed": packed,
        "unused": unused,
    }


def _naming(rep):
    suspicious = []
    for obj in bpy.data.objects:
        base = obj.name.split(".")[0]
        if base in DEFAULT_NAMES:
            suspicious.append(obj.name)
    if suspicious:
        rep.add("warning", "naming", "objects still carrying Blender's default names",
                count=len(suspicious), detail=suspicious)
