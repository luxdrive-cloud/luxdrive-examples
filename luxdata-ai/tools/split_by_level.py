"""Split the complete GLB into one unclipped set per level.

Runs inside Blender as a blender-worker `script` job.

Why this instead of re-exporting the floor views with their section boxes off:
the floor views are scoped ONLY by a spatial box - measured, not assumed (the
1F set holds 51 assets from other levels and misses 105 of its own, which a
level filter could not produce). Switching the box off makes a 3D view show the
whole model, so all nine floor views would become copies of the ALL view. The
complete geometry already exists in the ALL export, so the split belongs here.

Each element lands in exactly one set, with its full geometry. Architectural
meshes carry no asset and therefore no level, so they are placed by elevation
into the nearest level band.

Identity: this splits on the [ElementId] in the node names, which is all Revit's
FBX exporter can give us. Run `glb_stamp.py` on the OUTPUTS, not on the input -
Blender drops glTF node extras unless the exporter is explicitly told to keep
them, and the file-level stamp never survives an import/export at all.
"""

import json
import os
import re

import bpy

ARGS = globals().get("ARGS", {})
SOURCE = ARGS["source"]
MAP_FILE = ARGS["map"]
#: The shared band table. Optional: when absent the bands are read out of the
#: map file, which is where they used to live. They moved to their own file
#: because three models are now cut against ONE vertical partition, and a table
#: that lives inside one model's level map does not read as shared.
BANDS_FILE = ARGS.get("bands")
OUT_DIR = ARGS["outDir"]
PREFIX = ARGS.get("prefix", "lv")

#: "level"   - each element goes to the level Revit assigned it. Exact
#:             partition, but a riser only appears on its own floor.
#: "spatial" - each element goes to every floor band its geometry occupies, so
#:             switching on 1F shows the risers passing through it. Elements
#:             that span floors are duplicated across sets; measured at +23%
#:             total, because risers are thin pipes with few triangles.
MODE = ARGS.get("mode", "level")

ID_PATTERN = re.compile(r"\[(\d+)\]|[_\s](\d{5,})$")


def element_id(name):
    match = ID_PATTERN.search(name)
    if not match:
        return None
    return int(match.group(1) or match.group(2))


progress(0.02, "importing the complete set", stage="import")
bpy.ops.wm.read_homefile(use_empty=True)
bpy.ops.import_scene.gltf(filepath=SOURCE)

with open(MAP_FILE, encoding="utf-8") as fh:
    split = json.load(fh)
levels = split["levels"]

if BANDS_FILE:
    with open(BANDS_FILE, encoding="utf-8") as fh:
        bands_doc = json.load(fh)
    raw_bands = bands_doc["bands"]
else:
    raw_bands = split["bands"]

# Two shapes, same facts: the generated table is a list ordered by elevation,
# the original hand-made one a dict keyed by level.
if isinstance(raw_bands, list):
    bands = {b["key"]: {"median_mm": b["median_mm"], "n": b.get("n", 0)} for b in raw_bands}
else:
    bands = raw_bands

meshes = [o for o in bpy.data.objects if o.type == "MESH"]
by_id = {}
for obj in meshes:
    found = element_id(obj.name)
    if found is not None:
        by_id.setdefault(found, []).append(obj)

# Band boundaries sit midway between neighbouring level medians.
ordered = sorted(bands.items(), key=lambda kv: kv[1]["median_mm"])
centres_m = [(name, info["median_mm"] / 1000.0) for name, info in ordered]

def nearest_level(z_metres):
    best, best_gap = None, None
    for name, centre in centres_m:
        gap = abs(centre - z_metres)
        if best_gap is None or gap < best_gap:
            best, best_gap = name, gap
    return best


# Band edges sit midway between neighbouring level medians; the outermost
# bands are open so nothing above the roof or below the pit is lost.
EDGES = [float("-inf")]
EDGES += [(centres_m[i][1] + centres_m[i + 1][1]) / 2 for i in range(len(centres_m) - 1)]
EDGES.append(float("inf"))


def world_z_range(obj):
    """Actual geometry extent, not the object's origin or Revit's bounding box.

    Revit's box for a FamilyInstance covers the whole family's extents and
    routinely exceeds the visible solid - a 45 kW outdoor unit measures
    1.56 x 4.06 x 2.81 m by its box while drawing far less. The mesh itself is
    the honest answer, and it is right here.
    """
    if not obj.data.vertices:
        z = obj.matrix_world.translation.z
        return z, z
    zs = [(obj.matrix_world @ v.co).z for v in obj.data.vertices]
    return min(zs), max(zs)


def bands_touched(obj):
    lo, hi = world_z_range(obj)
    hit = []
    for index, (name, _centre) in enumerate(centres_m):
        if hi >= EDGES[index] and lo < EDGES[index + 1]:
            hit.append(name)
    return hit or [nearest_level((lo + hi) / 2)]


def check_axis_convention():
    """Verify Blender's world Z really is the building's height axis.

    glTF is Y-up and Blender is Z-up, so the importer rotates. Every band
    decision in this file reads world Z, so if that convention ever flips,
    every mesh is filed against the wrong floor - and the output still looks
    like a valid split. Nothing downstream can catch it.

    Two checks, because they fail differently:

      span  - compare the model's measured Z extent against the span the band
              table expects. A wholesale axis swap shows up here as a gross
              mismatch, because a building is far taller than it is deep is
              not true: this one is 32 m tall and 100 m wide, so swapping Z
              for Y changes the number several-fold. Works on ANY model.

      bands - for elements whose level the map declares, does the mesh's own
              vertex centre land in that band? This is the sharper test, but
              it only works when the map's ElementIds are actually in this
              GLB. They are not for a model the map was not built from, so
              this check reports `null` rather than pretending to pass.
    """
    report = {}

    centres = [c for _name, c in centres_m]
    expected_span = max(centres) - min(centres)
    zs = []
    for objects in by_id.values():
        for obj in objects:
            lo, hi = world_z_range(obj)
            zs.extend((lo, hi))
    measured_span = (max(zs) - min(zs)) if zs else 0.0

    # Generous bounds. This is looking for an axis swap - a several-fold
    # error - not for modelling differences between disciplines. An
    # architectural model legitimately extends below and above the MEP band
    # centres (foundations, parapets).
    ratio = (measured_span / expected_span) if expected_span else 0.0
    span_ok = 0.5 <= ratio <= 3.0
    report["span"] = {
        "expectedFromBands_m": round(expected_span, 2),
        "measuredInBlender_m": round(measured_span, 2),
        "ratio": round(ratio, 2),
        "ok": span_ok,
    }
    if not span_ok:
        raise SystemExit(
            "AXIS CHECK FAILED: the band table spans "
            f"{expected_span:.1f} m but this GLB measures {measured_span:.1f} m "
            f"in Blender Z (ratio {ratio:.2f}). Z is probably not the height "
            "axis here, which would file every mesh against the wrong floor. "
            "Check the glTF up-axis used when this GLB was produced."
        )

    declared = 0
    agreed = 0
    for level, ids in levels.items():
        if level.startswith("_") or level not in bands:
            continue
        for eid in ids:
            for obj in by_id.get(eid, []):
                lo, hi = world_z_range(obj)
                declared += 1
                if nearest_level((lo + hi) / 2) == level:
                    agreed += 1
                break

    if declared == 0:
        # Expected whenever this GLB comes from a different Revit document
        # than the one the band map was built from.
        report["declaredLevels"] = None
        report["note"] = (
            "the band map declares no ElementId present in this GLB, so only "
            "the span check applies"
        )
        return report

    # Measured 84% on the MEP model, and that is the healthy number, not a
    # near-miss: a riser's vertex centre legitimately lands in a different
    # band than its declared level, and 162 elements span bands outright.
    # The threshold is set well below it because the failure this guards
    # against is not marginal - a wrong height axis scatters elements across
    # bands at random, which for ten bands collapses agreement towards 10%.
    # Anything above half means the axis is right.
    floor = 0.5
    rate = agreed / declared
    report["declaredLevels"] = {
        "sampled": declared,
        "agreed": agreed,
        "agreementRate": round(rate, 4),
        "floor": floor,
        "ok": rate >= floor,
    }
    if rate < floor:
        raise SystemExit(
            f"AXIS CHECK FAILED: only {agreed}/{declared} ({rate:.1%}) of "
            "elements land in the band their level declares, against a floor "
            f"of {floor:.0%}. Z is probably not the height axis, or the band "
            "table does not describe this model."
        )
    return report


axis_check = check_axis_convention()
info(
    "axis check: span {m:.1f} m vs {e:.1f} m expected".format(
        m=axis_check["span"]["measuredInBlender_m"],
        e=axis_check["span"]["expectedFromBands_m"],
    )
    + (
        ", declared levels {a}/{s} agree".format(
            a=axis_check["declaredLevels"]["agreed"],
            s=axis_check["declaredLevels"]["sampled"],
        )
        if axis_check.get("declaredLevels")
        else ", no declared levels in this GLB (span check only)"
    )
)


progress(0.2, "placing architectural meshes by elevation", stage="context")
context_by_level = {}
for eid in levels.get("_CONTEXT", []):
    for obj in by_id.get(eid, []):
        if MODE == "spatial":
            for name in bands_touched(obj):
                context_by_level.setdefault(name, []).append(obj)
        else:
            lo, hi = world_z_range(obj)
            context_by_level.setdefault(nearest_level((lo + hi) / 2), []).append(obj)

# In spatial mode the asset membership is recomputed from geometry too, so the
# level assignment in the map is used only to enumerate the levels.
if MODE == "spatial":
    progress(0.3, "assigning assets to the bands they occupy", stage="spatial")
    spatial_levels = {name: [] for name, _ in centres_m}
    for eid, objs in by_id.items():
        if eid in set(levels.get("_CONTEXT", [])):
            continue
        touched = set()
        for obj in objs:
            touched.update(bands_touched(obj))
        for name in touched:
            spatial_levels.setdefault(name, []).append(eid)
    levels = {**{k: v for k, v in levels.items() if k.startswith("_")}, **spatial_levels}

os.makedirs(OUT_DIR, exist_ok=True)
written = []
level_names = [name for name, _ in centres_m]

for index, level in enumerate(level_names):
    progress(0.25 + 0.7 * index / max(len(level_names), 1), f"exporting {level}", stage="export")

    bpy.ops.object.select_all(action="DESELECT")
    selected = 0
    for eid in levels.get(level, []):
        for obj in by_id.get(eid, []):
            obj.select_set(True)
            selected += 1
    for obj in context_by_level.get(level, []):
        obj.select_set(True)
        selected += 1

    if selected == 0:
        warn(f"{level}: nothing to export")
        continue

    active = next((o for o in bpy.data.objects if o.select_get()), None)
    if active is not None:
        bpy.context.view_layer.objects.active = active

    target = os.path.join(OUT_DIR, f"{PREFIX}{level.lower()}.glb")
    bpy.ops.export_scene.gltf(
        filepath=target,
        export_format="GLB",
        use_selection=True,
        export_apply=False,
        export_yup=True,
        # Keep node extras through the split. The add-in now injects Revit
        # parameter values into each node alongside the ids, and without this
        # Blender silently drops all of it - the ALL set would carry 16,706
        # parameter values and the ten floor sets none. `glb_stamp.py` still
        # has to run afterwards: it MERGES into extras (so the parameters
        # survive) and writes the file-level stamp, which no exporter keeps.
        export_extras=True,
    )
    written.append({
        "level": level,
        "path": target,
        "objects": selected,
        "assets": len(levels.get(level, [])),
        "contextMeshes": len(context_by_level.get(level, [])),
        "bytes": os.path.getsize(target),
    })

spanning = 0
if MODE == "spatial":
    membership = {}
    for name in level_names:
        for eid in levels.get(name, []):
            membership[eid] = membership.get(eid, 0) + 1
    spanning = sum(1 for n in membership.values() if n > 1)

RESULT = {
    "source": SOURCE,
    "mode": MODE,
    "importedMeshes": len(meshes),
    "distinctElementIds": len(by_id),
    "axisCheck": axis_check,
    "bandEdges_m": [None if e in (float("-inf"), float("inf")) else round(e, 2) for e in EDGES],
    "elementsSpanningBands": spanning,
    "contextPlacement": {k: len(v) for k, v in sorted(context_by_level.items())},
    "written": written,
}
