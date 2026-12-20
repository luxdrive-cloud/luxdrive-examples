"""Derive a bill of materials from a merged mesh, and split it so a BOM row
points at geometry.

Runs inside Blender, either as a blender-worker `script` job or standalone:

    blender -b --factory-startup --python bom_from_mesh.py -- args.json

Why this exists
---------------
Some models arrive with no object structure at all. One membrane warehouse we
measured is a Revit 가져오기 기호 (import symbol): one ImportInstance, one node, one
2.1-million-face mesh, no materials, no element records. None of the BimTwin
pipeline applies, because that pipeline joins geometry to a Revit asset extract
on ElementId and here there is exactly one ElementId for the whole building.

But the geometry itself still carries the information: a prefabricated structure
is built from a small number of repeated members, and those members are
*disconnected shells*. So the members can be recovered without any BIM data:

  1. connected components over the edge graph  -> one component per member
     (a file that stores hard edges as duplicate vertices, as glTF does, is
     stitched back together first - see `stitch_split_edges`)
  2. a shape signature per component           -> identical members group
  3. aspect ratio                              -> linear / planar / block

That yields counts, lengths and areas - a quantity takeoff - plus a geometry
grouping the viewer can highlight.

What this is NOT
----------------
Geometric inference, not BIM data. It can say "64 linear members, 5.70 m long,
0.10 x 0.10 section"; it cannot say they are SHS 100x100x3.2 purlins, because
nothing in the file says so. Section profiles, materials, grades and part
numbers have to come from the fabricator's own schedule. Treat the output as a
measured inventory to check a schedule against, not as the schedule.

Mirror-image members are a known wrinkle: a left-hand and right-hand version of
the same part measure e.g. 5.62 x 2.20 and 5.62 x 2.19, so `tolerance` exists to
fold them into one type. It is a tolerance, not a profile match - two different
parts that happen to share a bounding box will also fold together.

Args (worker `params.args`, or a JSON file / literal after `--`)
---------------------------------------------------------------
    source        GLB or FBX to read.
    outGlb        GLB to write, one node per BOM type.
    outBom        JSON to write (the BOM).
    tolerance     Dimension grid for grouping, metres (default 0.05).
    fittingMax    Parts whose longest dimension is below this are lumped into a
                  single "fittings" type, metres (default 0.05). On that
                  warehouse model that is 40% of the parts and 0.1% of the surface area.
    linearRatio   mid/long at or below this reads as a linear member (0.25).
    planarRatio   short/mid at or below this reads as a panel (0.25).
    name          Model name recorded in the BOM.
"""

import json
import os
import sys
from collections import defaultdict

import bpy
import numpy as np

if "progress" not in globals():
    def progress(fraction, message, stage=None):  # noqa: D103
        print(f"[{fraction:5.0%}] {message}")
        sys.stdout.flush()

if "info" not in globals():
    def info(message):  # noqa: D103
        print(f"       {message}")
        sys.stdout.flush()


def _args():
    supplied = globals().get("ARGS")
    if supplied:
        return supplied
    if "--" in sys.argv:
        token = sys.argv[sys.argv.index("--") + 1]
        if os.path.exists(token):
            with open(token, encoding="utf-8") as fh:
                return json.load(fh)
        return json.loads(token)
    raise SystemExit("no ARGS: pass a JSON file path (or object) after --")


ARGS = _args()
SOURCE = ARGS["source"]
OUT_GLB = ARGS["outGlb"]
OUT_BOM = ARGS["outBom"]
TOLERANCE = float(ARGS.get("tolerance", 0.05))
FITTING_MAX = float(ARGS.get("fittingMax", 0.05))
LINEAR_RATIO = float(ARGS.get("linearRatio", 0.25))
PLANAR_RATIO = float(ARGS.get("planarRatio", 0.25))
MODEL_NAME = ARGS.get("name", os.path.splitext(os.path.basename(SOURCE))[0])

FITTING_TYPE = "FIT"


# --- load ---------------------------------------------------------------------
progress(0.02, "importing the source model", stage="import")
bpy.ops.wm.read_homefile(use_empty=True)
lowered = SOURCE.lower()
if lowered.endswith((".glb", ".gltf")):
    bpy.ops.import_scene.gltf(filepath=SOURCE)
elif lowered.endswith(".fbx"):
    try:
        bpy.ops.wm.fbx_import(filepath=SOURCE)
    except AttributeError:
        bpy.ops.import_scene.fbx(filepath=SOURCE)
else:
    raise SystemExit(f"unsupported source: {SOURCE}")

# Anything without faces (level datums, cameras, empties) is annotation.
for obj in list(bpy.data.objects):
    if obj.type != "MESH" or not obj.data.polygons:
        bpy.data.objects.remove(obj, do_unlink=True)

meshes = [o for o in bpy.data.objects if o.type == "MESH"]
if not meshes:
    raise SystemExit(f"no mesh with faces in {SOURCE}")
if len(meshes) > 1:
    bpy.ops.object.select_all(action="DESELECT")
    for obj in meshes:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = meshes[0]
    bpy.ops.object.join()

obj = bpy.context.view_layer.objects.active or bpy.data.objects[0]
bpy.ops.object.select_all(action="DESELECT")
obj.select_set(True)
bpy.context.view_layer.objects.active = obj
# Bake the transform so `foreach_get` coordinates are world coordinates: a glTF
# import leaves its Y-up correction (and Revit's foot->metre scale) on the object.
bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)

mesh = obj.data
nv, ne, nf = len(mesh.vertices), len(mesh.edges), len(mesh.polygons)
info(f"{nv:,} verts, {ne:,} edges, {nf:,} faces")

co = np.empty(nv * 3, dtype=np.float64)
mesh.vertices.foreach_get("co", co)
co = co.reshape(nv, 3)


# --- 1. connected components --------------------------------------------------
progress(0.15, "finding members (connected components)", stage="parts")
edges = np.empty(ne * 2, dtype=np.int32)
mesh.edges.foreach_get("vertices", edges)
edges = edges.reshape(ne, 2)

parent = np.arange(nv, dtype=np.int64)


def find(x):
    root = x
    while parent[root] != root:
        root = parent[root]
    while parent[x] != root:
        parent[x], x = root, parent[x]
    return root


for a, b in edges:
    ra, rb = find(int(a)), find(int(b))
    if ra != rb:
        parent[rb] = ra



def stitch_split_edges():
    """Join the faces of one member that the file stores with vertices of their own.

    glTF has one normal per vertex, so a hard edge is written as two edges in the same
    place and a box arrives as six loose faces. Only an edge with ONE face is a candidate,
    and only when exactly two of them coincide: those are the two sides of one hard edge.
    More than two is where members touch, and the file does not say which belong together.
    They are counted, not joined. Coinciding points alone never join anything, because
    members that meet at a corner share those too.

    The limit: open-ended members (tubes without end faces) that meet end to end look the
    same as one hard edge, and are joined into one.

    Returns (edges joined, places left alone).
    """
    loop_edge = np.empty(len(mesh.loops), dtype=np.int32)
    mesh.loops.foreach_get("edge_index", loop_edge)
    open_edges = edges[np.bincount(loop_edge, minlength=ne) == 1]
    if not len(open_edges):
        return 0, 0
    _, point = np.unique(np.round(co / 1e-5).astype(np.int64), axis=0, return_inverse=True)
    ends = np.sort(point.reshape(-1)[open_edges], axis=1)
    place = ends[:, 0] * (int(point.max()) + 1) + ends[:, 1]
    order = np.argsort(place, kind="stable")
    _, start, count = np.unique(place[order], return_index=True, return_counts=True)
    for at in start[count == 2]:
        ra, rb = find(int(open_edges[order[at]][0])), find(int(open_edges[order[at + 1]][0]))
        if ra != rb:
            parent[rb] = ra
    return int((count == 2).sum()), int((count > 2).sum())


stitched, ambiguous = stitch_split_edges()
info(f"{stitched:,} hard edges stitched, {ambiguous:,} places where more than two faces meet left alone")

labels = np.fromiter((find(i) for i in range(nv)), dtype=np.int64, count=nv)
_roots, part_of_vert = np.unique(labels, return_inverse=True)
n_parts = int(part_of_vert.max()) + 1 if nv else 0
info(f"{n_parts:,} members")


# --- 2. per-member metrics ----------------------------------------------------
progress(0.3, "measuring members", stage="parts")
lo = np.full((n_parts, 3), np.inf)
hi = np.full((n_parts, 3), -np.inf)
np.minimum.at(lo, part_of_vert, co)
np.maximum.at(hi, part_of_vert, co)

loop_start = np.empty(nf, dtype=np.int32)
mesh.polygons.foreach_get("loop_start", loop_start)
loops = np.empty(len(mesh.loops), dtype=np.int32)
mesh.loops.foreach_get("vertex_index", loops)
part_of_face = part_of_vert[loops[loop_start]]

face_area = np.empty(nf, dtype=np.float64)
mesh.polygons.foreach_get("area", face_area)
faces_per_part = np.bincount(part_of_face, minlength=n_parts)
area_per_part = np.bincount(part_of_face, weights=face_area, minlength=n_parts)

size = hi - lo
dims = np.sort(size, axis=1)[:, ::-1]  # longest, mid, shortest


def classify(long_m, mid_m, short_m):
    if long_m < FITTING_MAX:
        return "fitting"
    if mid_m <= long_m * LINEAR_RATIO:
        return "linear"
    if short_m <= mid_m * PLANAR_RATIO:
        return "planar"
    return "block"


# --- 3. group identical members into types ------------------------------------
progress(0.45, "grouping identical members into types", stage="types")
groups = defaultdict(list)
for i in range(n_parts):
    long_m, mid_m, short_m = dims[i]
    kind = classify(long_m, mid_m, short_m)
    if kind == "fitting":
        groups[(FITTING_TYPE, kind)].append(i)
        continue
    key = tuple(round(float(d) / TOLERANCE) for d in dims[i])
    groups[(key, kind)].append(i)

# Biggest contribution first: a BOM is read from the top.
def weight(entry):
    members = entry[1]
    return float(area_per_part[members].sum())


ordered = sorted(groups.items(), key=weight, reverse=True)

types = []
type_of_part = np.zeros(n_parts, dtype=np.int32)
for index, ((key, kind), members) in enumerate(ordered):
    idx = np.array(members, dtype=np.int64)
    type_of_part[idx] = index
    mean_dims = dims[idx].mean(axis=0)
    type_id = FITTING_TYPE if key == FITTING_TYPE else f"T{index + 1:03d}"
    entry = {
        "id": type_id,
        "class": kind,
        "count": int(len(members)),
        # Mean of the measured bounding boxes, in metres. The spread is reported
        # too: a wide spread means `tolerance` folded genuinely different parts.
        "dims_m": [round(float(v), 3) for v in mean_dims],
        "dims_spread_m": [round(float(v), 3) for v in (dims[idx].max(axis=0) - dims[idx].min(axis=0))],
        "faces": int(faces_per_part[idx].sum()),
        "area_m2": round(float(area_per_part[idx].sum()), 3),
        "bbox": {
            "min": [round(float(v), 3) for v in lo[idx].min(axis=0)],
            "max": [round(float(v), 3) for v in hi[idx].max(axis=0)],
        },
    }
    if kind == "linear":
        entry["unitLength_m"] = round(float(mean_dims[0]), 3)
        entry["totalLength_m"] = round(float(dims[idx][:, 0].sum()), 2)
        entry["section_m"] = [round(float(mean_dims[1]), 3), round(float(mean_dims[2]), 3)]
    elif kind == "planar":
        entry["unitArea_m2"] = round(float(area_per_part[idx].mean()), 3)
        entry["thickness_m"] = round(float(mean_dims[2]), 3)
    types.append(entry)

info(f"{len(types)} types")


# --- 4. one GLB node per type, via material-index separation -------------------
# `separate(type='MATERIAL')` does the whole split in one operation. Separating
# by loose parts first would materialise 23,639 Blender objects before anything
# could be grouped.
progress(0.6, "splitting the mesh by type", stage="split")
mesh.materials.clear()
for entry in types:
    mesh.materials.append(bpy.data.materials.new(name=entry["id"]))

material_index = type_of_part[part_of_face].astype(np.int32)
mesh.polygons.foreach_set("material_index", material_index)
mesh.update()

bpy.ops.object.select_all(action="DESELECT")
obj.select_set(True)
bpy.context.view_layer.objects.active = obj
bpy.ops.object.mode_set(mode="EDIT")
bpy.ops.mesh.select_all(action="SELECT")
bpy.ops.mesh.separate(type="MATERIAL")
bpy.ops.object.mode_set(mode="OBJECT")

# Name each resulting object after the type it holds, so the GLB node name is
# the key the BOM table joins on.
by_type = {}
for candidate in list(bpy.data.objects):
    if candidate.type != "MESH" or not candidate.data.polygons:
        bpy.data.objects.remove(candidate, do_unlink=True)
        continue
    slot = candidate.data.polygons[0].material_index
    if slot >= len(candidate.data.materials) or candidate.data.materials[slot] is None:
        info(f"! {candidate.name}: no material in slot {slot}, left unnamed")
        continue
    type_id = candidate.data.materials[slot].name
    candidate.name = type_id
    candidate.data.name = type_id
    by_type[type_id] = candidate

missing = [e["id"] for e in types if e["id"] not in by_type]
if missing:
    info(f"! {len(missing)} type(s) produced no object: {missing[:5]}")

# Materials were only a vehicle for the split; the viewer colours by type.
for candidate in by_type.values():
    candidate.data.materials.clear()

progress(0.85, "exporting the GLB", stage="export")
os.makedirs(os.path.dirname(os.path.abspath(OUT_GLB)) or ".", exist_ok=True)
bpy.ops.object.select_all(action="DESELECT")
for candidate in by_type.values():
    candidate.select_set(True)
bpy.ops.export_scene.gltf(
    filepath=OUT_GLB,
    export_format="GLB",
    use_selection=True,
    export_apply=True,
    export_materials="NONE",
    export_yup=True,
)
glb_bytes = os.path.getsize(OUT_GLB)


# --- 5. the BOM ---------------------------------------------------------------
progress(0.95, "writing the BOM", stage="bom")
totals = {
    "members": int(n_parts),
    "types": len(types),
    # Not zero: members touch along an edge there, and some may be counted in pieces.
    "ambiguousEdges": ambiguous,
    "faces": int(nf),
    "area_m2": round(float(area_per_part.sum()), 2),
    "linearLength_m": round(sum(t.get("totalLength_m", 0.0) for t in types), 2),
    "planarArea_m2": round(sum(t["area_m2"] for t in types if t["class"] == "planar"), 2),
    "byClass": {
        kind: {
            "types": sum(1 for t in types if t["class"] == kind),
            "count": sum(t["count"] for t in types if t["class"] == kind),
        }
        for kind in ("linear", "planar", "block", "fitting")
    },
}

bom = {
    "schemaVersion": "0.1.0",
    "model": MODEL_NAME,
    "source": os.path.basename(SOURCE),
    "geometry": {"file": os.path.basename(OUT_GLB), "bytes": glb_bytes},
    "note": (
        "Derived from geometry alone: members are connected components, types are "
        "members whose bounding boxes agree within the tolerance, and the class is "
        "read off the aspect ratio. There is no BIM data behind it - no section "
        "profiles, materials or part numbers - so this is an inventory to check a "
        "fabricator's schedule against, not a schedule."
    ),
    "parameters": {
        "tolerance_m": TOLERANCE,
        "fittingMax_m": FITTING_MAX,
        "linearRatio": LINEAR_RATIO,
        "planarRatio": PLANAR_RATIO,
    },
    "bbox": {
        "min": [round(float(v), 3) for v in co.min(axis=0)],
        "max": [round(float(v), 3) for v in co.max(axis=0)],
        "size": [round(float(v), 3) for v in (co.max(axis=0) - co.min(axis=0))],
    },
    "totals": totals,
    "types": types,
}

os.makedirs(os.path.dirname(os.path.abspath(OUT_BOM)) or ".", exist_ok=True)
with open(OUT_BOM, "w", encoding="utf-8") as fh:
    json.dump(bom, fh, ensure_ascii=False, indent=1)

progress(1.0, "done", stage="bom")
print("=== BOM_RESULT_BEGIN ===")
print(
    json.dumps(
        {
            "bom": OUT_BOM,
            "glb": OUT_GLB,
            "glb_mb": round(glb_bytes / 1048576, 1),
            "totals": totals,
            "top_types": types[:12],
        },
        ensure_ascii=False,
        indent=2,
    )
)
print("=== BOM_RESULT_END ===")
sys.stdout.flush()
