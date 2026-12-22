"""Turn one storey of a dataset into a scene a simulator can open.

The dataset has no meshes, so they are read again from the IFC files it was made from; a file whose SHA-256 is not
the one the dataset records is refused. Everything else - what an object is, where a door is hinged, how far it
opens - is taken from the dataset and not worked out a second time.

Here the storey becomes a list of parts, and each door leaf is swung through its range to see what it would run
into. Writing the OpenUSD file is left to `usd_writer`, which needs only `pxr` and so can run inside Blender.
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path

import numpy

from . import __version__
from .openings import HINGED, leaves_of, to_local

SWING_STEP_DEG = 5
#: Overlaps shallower than this are contact, not collision: parts of a model are drawn touching.
CONTACT_M = 0.005
#: A simulator needs a mass and models give none. With this, a 1.0 x 2.0 m leaf 45 mm thick weighs about 45 kg.
ASSUMED_LEAF_DENSITY = 500.0
#: Models draw a leaf touching the floor and the other leaf, and a simulator then holds it shut. This is taken off each
#: edge of the leaf: as much as the sweep below overlooks, so that what it calls clear is clear in the scene too.
ASSUMED_LEAF_GAP_M = CONTACT_M


class SceneError(Exception):
    """Something the person running the command has to act on."""


def collect(dataset: dict, storey_id: str, files: list[Path]) -> tuple[list[dict], dict]:
    """The storey's parts, and a report of what was and was not put in."""
    import ifcopenshell
    import ifcopenshell.util.unit as unit_util

    from .ifc_source import placement_m, shapes_of
    from .model import sha256_of

    entities = {
        e["source"]["key"]: e for e in dataset["entities"]
        if e["storey"] == storey_id and e["semantic"]["domain"] != "system"
    }
    if not entities:
        raise SceneError("the storey has no objects")
    by_source: dict[str, list[dict]] = {}
    for entity in entities.values():
        by_source.setdefault(entity["source"]["source_id"], []).append(entity)
    manifest = {source["source_id"]: source for source in dataset["manifest"]["sources"]}
    if any(manifest[source_id]["type"] != "IFC" for source_id in by_source):
        raise SceneError("only objects read from IFC can be put in a scene: a Revit export has no meshes")
    given = {sha256_of(path): path for path in files}
    hosts: dict[str, list[str]] = {}  # the wall a door stands in: its leaf is drawn inside that wall's opening
    for relation in dataset.get("relations") or []:
        if relation["type"] == "hosted_by":
            hosts.setdefault(relation["source"], []).append(relation["target"])

    parts: list[dict] = []
    doors: list[dict] = []
    seen: dict[str, str] = {}
    for source_id, members in sorted(by_source.items()):
        path = given.get(manifest[source_id]["sha256"])
        if path is None:
            raise SceneError(f"none of the given files is {manifest[source_id]['file']} as the dataset was made from it")
        ifc = ifcopenshell.open(str(path))
        to_m = float(unit_util.calculate_unit_scale(ifc))
        products = {p.id(): p for p in (ifc.by_guid(e["source"]["key"]) for e in members) if p.Representation is not None}
        for shape in shapes_of(ifc, list(products.values())) if products else ():
            verts = numpy.array(shape.geometry.verts, dtype=float).reshape(-1, 3)
            faces = numpy.array(shape.geometry.faces, dtype=int).reshape(-1, 3)
            if not len(faces):
                continue
            product = products[shape.id]
            entity = entities[product.GlobalId]
            seen[entity["entity_id"]] = entity["semantic"]["class"]
            fixed = numpy.ones(len(faces), dtype=bool)
            moving: list[dict] = []
            if entity["semantic"]["class"] == "Door":
                items = numpy.array(shape.geometry.item_ids, dtype=int)
                door, moving = split_door(entity, verts, faces, items, placement_m(product, to_m))
                doors.append(door)
                for leaf in moving:
                    fixed &= ~leaf["mask"]
            parts.append(_part(entity, verts, faces[fixed], verts[faces[fixed]].reshape(-1, 3).min(axis=0) if fixed.any() else verts.min(axis=0)))
            for index, leaf in enumerate(moving):
                inset = with_gap(verts, faces[leaf["mask"]], leaf["axes"])
                parts.append({**_part(entity, inset, faces[leaf["mask"]], leaf["pivot"]), "leaf": index,
                              "joint": leaf["joint"], "box": leaf["box"], "axes": leaf["axes"],
                              "hosts": hosts.get(entity["entity_id"], [])})
    parts.sort(key=lambda p: (p["class"], p["entity_id"], p.get("leaf", -1)))
    _name(parts)
    swing(parts, {door["entity_id"]: door for door in doors})

    leaves = [p for p in parts if "leaf" in p]
    return parts, {
        "generator": f"luxdata {__version__}",
        "dataset_id": dataset["manifest"]["dataset_id"],
        "storey": storey_id,
        "objects": len(seen),
        "objects_by_class": dict(sorted(Counter(seen.values()).items())),
        "objects_without_shape": sorted(e["entity_id"] for e in entities.values() if e["entity_id"] not in seen),
        "doors": sorted(doors, key=lambda d: d["entity_id"]),
        "doors_by_result": dict(sorted(Counter(d["result"] for d in doors).items())),
        "assumed": {
            "leaf_density_kg_m3": ASSUMED_LEAF_DENSITY if leaves else None,
            "leaf_gap_m": ASSUMED_LEAF_GAP_M if leaves else None,
            "leaves_with_assumed_mass": len(leaves),
            "leaves_with_assumed_opening_angle": sum(
                1 for p in leaves if p["joint"]["upper_rad"]["value_source"] == "assumed"),
        },
        "not_set": ["friction", "restitution"],
    }


def _part(entity: dict, verts, faces, origin) -> dict:
    used, index = numpy.unique(faces, return_inverse=True)
    origin = numpy.asarray(origin, dtype=float)
    return {
        "entity_id": entity["entity_id"], "class": entity["semantic"]["class"], "name": entity["name"],
        "origin": origin, "points": verts[used] - origin, "faces": index.reshape(-1, 3),
    }


def split_door(entity: dict, verts, faces, items, placement) -> tuple[dict, list[dict]]:
    """What becomes of a door: hinged, with its moving leaves, or fixed as a whole with the reason why."""
    opening = entity.get("opening") or {}
    joints = opening.get("joints") or []
    record: dict = {"entity_id": entity["entity_id"], "name": entity["name"], "result": "hinged", "leaves": []}
    if not joints:
        record["result"] = "fixed_opening_disputed" if opening.get("handle_check") == "disagrees" else "fixed_no_joint"
        return record, []
    leaves = leaves_of(to_local(verts, placement), faces, items, len(HINGED[opening["operation"]["value"]]))
    if leaves is None:
        record["result"] = "fixed_no_leaf_recognised"
        return record, []
    moving = []
    for leaf, joint in zip(leaves, joints):
        pivot = numpy.array(joint["pivot_m"]["value"], dtype=float)
        at = to_local(pivot, placement)
        moving.append({"mask": leaf.faces, "joint": joint, "pivot": pivot, "axes": placement[:3, :3],
                       "box": (leaf.low - at, leaf.high - at)})
    return record, moving


def with_gap(verts, faces, axes) -> numpy.ndarray:
    """The points with those of one leaf drawn in by the gap at its sides, top and bottom; its thickness stays."""
    used = numpy.unique(faces)
    local = verts[used] @ axes
    low, high = local.min(axis=0), local.max(axis=0)
    scale = 1 - 2 * numpy.array([ASSUMED_LEAF_GAP_M, 0.0, ASSUMED_LEAF_GAP_M]) / (high - low)
    centre = (low + high) / 2
    inset = verts.copy()
    inset[used] = ((local - centre) * scale + centre) @ axes.T
    return inset


def _name(parts: list[dict]) -> None:
    """Prim names: the class and the source's key, whose `$` USD does not allow."""
    taken: Counter = Counter()
    names: dict[str, str] = {}
    for part in parts:
        if part["entity_id"] not in names:
            name = re.sub(r"[^A-Za-z0-9_]", "_", f"{part['class']}_{part['entity_id'].partition(':')[2]}")
            taken[name] += 1
            names[part["entity_id"]] = name if taken[name] == 1 else f"{name}_{taken[name]}"
        part["prim"] = names[part["entity_id"]]


# ---- swinging the leaves ------------------------------------------------------------------


def swing(parts: list[dict], doors: dict[str, dict]) -> None:
    """Open each leaf step by step and record the first thing that is in its way.

    Some doors are drawn with the closed leaf inside its own frame. That is said once and the frame then left out, or
    it would hide everything the leaf meets later. (The scene's joint keeps a leaf and its own frame from colliding.)
    """
    fixed = [(p, p["points"] + p["origin"]) for p in parts if "leaf" not in p and len(p["faces"])]
    boxes = numpy.array([[v.min(axis=0), v.max(axis=0)] for _, v in fixed]).reshape(-1, 2, 3)
    for part in parts:
        if "leaf" not in part:
            continue
        low, high = part["box"]
        reach = float(numpy.hypot(*numpy.maximum(abs(low), abs(high))[:2]))
        near_low, near_high = part["origin"] + [-reach, -reach, low[2]], part["origin"] + [reach, reach, high[2]]
        near = numpy.flatnonzero((boxes[:, 0] <= near_high).all(axis=1) & (boxes[:, 1] >= near_low).all(axis=1))
        shrink = numpy.minimum(CONTACT_M, (high - low) / 4)
        half, centre = (high - low) / 2 - shrink, (high + low) / 2
        around = [(fixed[i][0], ((fixed[i][1] - part["origin"]) @ part["axes"])[fixed[i][0]["faces"]]) for i in near]
        upper = math.degrees(part["joint"]["upper_rad"]["value"])
        turn = float(numpy.sign(numpy.dot(part["joint"]["axis"]["value"], part["axes"][:, 2])))
        result: dict = {"leaf": part["leaf"], "opens_to_deg": round(upper, 1), "clear_to_deg": round(upper, 1),
                        "drawn_into_own_frame": False, "blocked_by": []}
        for angle in [*range(0, math.ceil(upper), SWING_STEP_DEG), upper]:
            c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle)) * turn
            # The leaf stays where it is and the building turns the other way round the hinge.
            back = numpy.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]])
            hits = [p for p, triangles in around if touches_box(triangles @ back - centre, half)]
            if angle == 0 and any(p["entity_id"] == part["entity_id"] for p in hits):
                result["drawn_into_own_frame"] = True
                around = [(p, t) for p, t in around if p["entity_id"] != part["entity_id"]]
                hits = [p for p in hits if p["entity_id"] != part["entity_id"]]
            if hits:
                result["clear_to_deg"] = None if angle == 0 else round(float(angle) - SWING_STEP_DEG, 1)
                result["blocked_by"] = [
                    {"entity_id": p["entity_id"], "class": "own frame" if p["entity_id"] == part["entity_id"] else p["class"]}
                    for p in hits
                ]
                break
        doors[part["entity_id"]]["leaves"].append(result)


def touches_box(triangles: numpy.ndarray, half: numpy.ndarray) -> bool:
    """Does any triangle reach into the box of these half sizes around the origin? (separating axes)"""
    triangles = triangles[((triangles.min(axis=1) < half) & (triangles.max(axis=1) > -half)).all(axis=1)]
    if not len(triangles):
        return False
    edges = numpy.roll(triangles, -1, axis=1) - triangles
    normal = numpy.cross(edges[:, 0], edges[:, 1])
    apart = abs((normal * triangles[:, 0]).sum(axis=1)) >= (abs(normal) * half).sum(axis=1)
    for k in range(3):
        for unit in numpy.eye(3):
            axis = numpy.cross(unit, edges[:, k])
            along = (triangles * axis[:, None, :]).sum(axis=2)
            radius = (abs(axis) * half).sum(axis=1)
            apart |= (radius > 0) & ((along.min(axis=1) >= radius) | (along.max(axis=1) <= -radius))
    return bool((~apart).any())


# ---- handing over to the USD writer ---------------------------------------------------------


#: How far the ground reaches past the storey's objects, and how far below the floor it lies.
GROUND_MARGIN_M, GROUND_BELOW_M = 10.0, 0.02


def ground_of(parts: list[dict], storey: dict | None) -> dict | None:
    """Where the scene's ground goes: a storey has floors only inside the building, and a robot that leaves by an
    outside door would fall for ever. The ground is not in the model: it lies just under the floor the doors stand
    on, so indoors the floor is what a robot touches. It also closes any hole in that floor, which is said in the
    report. None when nothing says how high the floor is."""
    solid = [p for p in parts if len(p["faces"])]
    doors = [float((p["points"][:, 2] + p["origin"][2]).min()) for p in solid if p["class"] == "Door" and "leaf" not in p]
    elevation = ((storey or {}).get("elevation_m") or {}).get("value")
    if doors:
        floor, basis = float(numpy.median(doors)), "the median height the storey's doors stand on"
    elif elevation is not None:
        floor, basis = float(elevation), "the storey's elevation"
    else:
        return None
    low = numpy.min([(p["points"] + p["origin"])[:, :2].min(axis=0) for p in solid], axis=0) - GROUND_MARGIN_M
    high = numpy.max([(p["points"] + p["origin"])[:, :2].max(axis=0) for p in solid], axis=0) + GROUND_MARGIN_M
    return {"floor_m": round(floor, 4), "z_m": round(floor - GROUND_BELOW_M, 4), "basis": basis, "value_source": "assumed",
            "low_m": [round(float(v), 3) for v in low], "high_m": [round(float(v), 3) for v in high]}


def save_package(parts: list[dict], title: str, path: Path, storey: dict | None = None) -> None:
    """Everything the writer needs in one .npz: the meshes as arrays, the rest as JSON."""
    arrays, records = {}, []
    for index, part in enumerate(parts):
        arrays[f"p{index}"], arrays[f"f{index}"] = part["points"].astype("float32"), part["faces"].astype("int32")
        record = {"prim": part["prim"], "entity_id": part["entity_id"], "class": part["class"], "name": part["name"],
                  "origin": [float(v) for v in part["origin"]]}
        if "leaf" in part:
            joint = part["joint"]
            record["leaf"] = part["leaf"]
            record["hosts"] = part.get("hosts", [])
            record["joint"] = {"axis": joint["axis"]["value"], "lower_rad": joint["lower_rad"]["value"],
                               "upper_rad": joint["upper_rad"]["value"], "upper_source": joint["upper_rad"]["value_source"]}
        records.append(record)
    info = {"title": title, "generator": f"luxdata {__version__}", "leaf_density": ASSUMED_LEAF_DENSITY,
            "leaf_gap": ASSUMED_LEAF_GAP_M, "parts": records, "ground": ground_of(parts, storey),
            "storey": {"space_id": storey["space_id"], "name": storey.get("name")} if storey else None}
    with path.open("wb") as handle:
        numpy.savez(handle, info=numpy.array(json.dumps(info, ensure_ascii=False)), **arrays)


def find_blender(given: str | None = None) -> str:
    """--blender, BW_BLENDER_EXE (the Blender worker's own setting), the PATH, then the usual Windows folder."""
    named = given or os.environ.get("BW_BLENDER_EXE")
    if named:
        if not Path(named).is_file():
            raise SceneError(f"no Blender at {named}")
        return named
    found = shutil.which("blender")
    if found:
        return found
    installed = sorted(Path(os.environ.get("ProgramFiles", "/nonexistent")).glob("Blender Foundation/Blender */blender.exe"))
    if installed:
        return str(installed[-1])
    raise SceneError("writing OpenUSD needs Blender, which brings the USD library; install it or pass --blender PATH")


def write_usd(package: Path, output: Path, blender: str | None = None) -> dict:
    """Run the writer in Blender and return what it found when it read its own file back."""
    writer, result = Path(__file__).with_name("usd_writer.py"), package.with_suffix(".json")
    run = subprocess.run(
        [find_blender(blender), "--background", "--factory-startup", "--python-exit-code", "1", "--python", str(writer),
         "--", str(package), str(output), str(result)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
    )
    if run.returncode != 0 or not result.is_file():
        print(run.stdout[-2000:], run.stderr[-2000:], file=sys.stderr)
        raise SceneError("Blender could not write the scene; its output is above")
    return json.loads(result.read_text(encoding="utf-8"))
