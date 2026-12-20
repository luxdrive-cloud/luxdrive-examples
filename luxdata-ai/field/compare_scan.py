"""Compare a real laser scan with the scene made from a BIM model. Runs inside Blender (it has numpy and fast ray casting).

    blender --background --factory-startup --python compare_scan.py -- model.npz scan.npz labels.json out.json

model.npz: what `scene_triangles.py` writes. scan.npz: what `thin_scan.py` writes.
labels.json: {"names": {"3": "wall", ...}, "floor": 2, "building": ["wall", ...],
"matrix": null or 4x4 scan-to-model}.

Three questions:
  surfaces   how far are the scanned points of walls, floors and doors from the nearest surface of the model?
  occupied   how much of the floor is taken, at a robot's height, by things the model does not have?
  lidar      does a level lidar in the model read the same distances as one in the scan, standing in the same place?
"""
import json
import math
import sys
from pathlib import Path

import mathutils
import numpy
from mathutils.bvhtree import BVHTree

FAR_M = 2.0           # further from the model than this counts as "nothing near"
PER_LABEL = 20_000    # points compared for each label
CELL_M = 0.05
ROBOT_M = (0.10, 1.20)
BEAMS, RANGE_M, STEP_M, BAND_M = 360, 10.0, 0.02, 0.03
PLACES, HEIGHTS_M, CLEAR_M = 100, (0.30, 1.20), 0.40


def tree_of(triangles):
    return BVHTree.FromPolygons(triangles.reshape(-1, 3).tolist(), numpy.arange(len(triangles) * 3).reshape(-1, 3).tolist(), all_triangles=True)


def shares(distance):
    return {"points": len(distance), "median_mm": round(float(numpy.median(distance)) * 1000, 1), "p90_mm": round(float(numpy.percentile(distance, 90)) * 1000, 1),
            **{f"within_{c}_cm": round(float((distance <= c / 100).mean()), 4) for c in (1, 2, 5, 10)}}


def surfaces(tree, points, label, names, random):
    result = {}
    for number in numpy.unique(label):
        mine = numpy.flatnonzero(label == number)
        mine = random.choice(mine, min(PER_LABEL, len(mine)), replace=False)
        away, front = [], []
        for p in map(mathutils.Vector, points[mine].tolist()):
            place, normal, _, distance = tree.find_nearest(p, FAR_M)
            away.append(FAR_M if place is None else distance)
            if place is not None and distance < 0.2:
                front.append((p - place).dot(normal))  # positive: on the open side of the model's surface
        result[names.get(str(number), str(number))] = {**shares(numpy.array(away)), "in_scan": int((label == number).sum()),
                                                       "median_in_front_mm": round(float(numpy.median(front)) * 1000, 1) if front else None}
    return result


class Grid:
    """Cells of the floor: which were scanned as floor, and which hold something at a robot's height."""

    def __init__(self, low, high):
        self.low, self.shape = low, tuple(numpy.ceil((high - low) / CELL_M).astype(int) + 1)

    def mark(self, points, least=1):
        cell = numpy.floor((points[:, :2] - self.low) / CELL_M).astype(int)
        good = ((cell >= 0) & (cell < self.shape)).all(axis=1)
        count = numpy.zeros(self.shape, dtype=int)
        numpy.add.at(count, tuple(cell[good].T), 1)
        return count >= least

    def centre(self, cells):
        return self.low + (cells + 0.5) * CELL_M


def grown(mask, cells):
    out = mask.copy()
    for dx in range(-cells, cells + 1):
        for dy in range(-cells, cells + 1):
            if dx * dx + dy * dy <= cells * cells:
                out |= numpy.roll(mask, (dx, dy), axis=(0, 1))
    return out


def taken_by_model(tree, grid, floor):
    """Cells through which the model has a surface between the two heights: rays straight up, and nearness to a side."""
    taken = numpy.zeros(grid.shape, dtype=bool)
    middle, half = floor + sum(ROBOT_M) / 2, (ROBOT_M[1] - ROBOT_M[0]) / 2
    for cell in numpy.ndindex(grid.shape):
        x, y = grid.centre(numpy.array(cell))
        hit = tree.ray_cast(mathutils.Vector((x, y, floor + ROBOT_M[0])), mathutils.Vector((0, 0, 1)), 2 * half)[0] is not None
        for level in (-0.8, -0.4, 0.0, 0.4, 0.8):
            if hit:
                break
            hit = tree.find_nearest(mathutils.Vector((x, y, middle + level * half)), CELL_M / 2 * math.sqrt(2))[0] is not None
        taken[cell] = hit
    return taken


def lidar(tree, points, label, setting, places, floor, height, random):
    """Distances read in the model by rays, and in the scan by walking along each ray until a scanned point is near."""
    level = floor + height
    near = abs(points[:, 2] - level) <= BAND_M
    band = points[near][:, :2]
    low = band.min(axis=0) - RANGE_M
    size = tuple(numpy.ceil((band.max(axis=0) + RANGE_M - low) / STEP_M).astype(int) + 1)
    filled = numpy.full(size, -1, dtype=int)
    filled[tuple(numpy.floor((band - low) / STEP_M).astype(int).T)] = label[near]
    steps = numpy.arange(0.2, RANGE_M, STEP_M / 2)
    model, real, kind = [], [], []
    for x, y in places:
        turn = random.uniform(0, 2 * math.pi)
        for angle in turn + numpy.arange(BEAMS) * 2 * math.pi / BEAMS:
            c, s = math.cos(angle), math.sin(angle)
            hit = tree.ray_cast(mathutils.Vector((x, y, level)), mathutils.Vector((c, s, 0)), RANGE_M)[3]
            model.append(numpy.nan if hit is None else hit)
            cell = numpy.floor((numpy.stack([x + steps * c, y + steps * s], axis=1) - low) / STEP_M).astype(int)
            cell = numpy.clip(cell, 0, numpy.array(size) - 1)
            met = numpy.flatnonzero(filled[cell[:, 0], cell[:, 1]] >= 0)
            kind.append(setting["names"].get(str(filled[tuple(cell[met[0]])]), "?") if len(met) else "")
            real.append(steps[met[0]] + STEP_M / 4 if len(met) else numpy.nan)
    model, real, kind = numpy.array(model), numpy.array(real), numpy.array(kind)
    both = numpy.isfinite(model) & numpy.isfinite(real)
    off, first = real[both] - model[both], kind[both]

    def read(part):
        return {"share": round(len(part) / len(off), 4), "median_mm": round(float(numpy.median(part)) * 1000, 1),
                **{f"within_{c}_cm": round(float((abs(part) <= c / 100).mean()), 4) for c in (2, 5, 10)}} if len(part) else {"share": 0}

    building, unnamed = numpy.isin(first, setting["building"]), first == "unassigned"
    return {"height_m": height, "met_first": {"building": read(off[building]), "things": read(off[~building & ~unnamed]), "unassigned": read(off[unnamed])}, "places": len(places), "beams": len(model), "both_hit": int(both.sum()),
            "only_model": int((numpy.isfinite(model) & ~numpy.isfinite(real)).sum()), "only_scan": int((~numpy.isfinite(model) & numpy.isfinite(real)).sum()),
            "median_mm": round(float(numpy.median(off)) * 1000, 1), "median_size_mm": round(float(numpy.median(abs(off))) * 1000, 1),
            **{f"within_{c}_cm": round(float((abs(off) <= c / 100).mean()), 4) for c in (2, 5, 10)},
            "scan_nearer_by_20_cm": round(float((off < -0.2).mean()), 4), "scan_further_by_20_cm": round(float((off > 0.2).mean()), 4),
            # How far beams reach, each side on its own: a model with made-up furniture can match these without matching beam by beam.
            "reach": {side: {"median_m": round(float(numpy.median(d[both])), 3), **{f"under_{m}_m": round(float((d[both] < m).mean()), 4) for m in (0.5, 1, 2)}}
                      for side, d in (("model", model), ("scan", real))}}


def compare(triangles, points, label, setting):
    random = numpy.random.default_rng(0)
    if setting.get("matrix"):
        matrix = numpy.array(setting["matrix"], dtype=float)
        points = points @ matrix[:3, :3].T + matrix[:3, 3]
    tree = tree_of(triangles)
    result = {"surfaces": surfaces(tree, points, label, setting["names"], random)}

    floor_points = points[label == setting["floor"]]
    floor = float(numpy.median(floor_points[:, 2]))
    down = [tree.ray_cast(mathutils.Vector((p[0], p[1], floor + 0.05)), mathutils.Vector((0, 0, -1)), 0.5)[0] for p in floor_points[random.choice(len(floor_points), 2000)].tolist()]
    model_floor = float(numpy.median([d.z for d in down if d is not None]))
    result["floor"] = {"scan_m": round(floor, 4), "model_m": round(model_floor, 4)}

    grid = Grid(floor_points[:, :2].min(axis=0), floor_points[:, :2].max(axis=0))
    inside = grid.mark(floor_points)
    above = points[(points[:, 2] > floor + ROBOT_M[0]) & (points[:, 2] < floor + ROBOT_M[1])]
    in_scan, in_model = grid.mark(above, 3), taken_by_model(tree, grid, model_floor)
    seen = inside | (in_scan & grown(inside, 2))
    missing = in_scan & ~grown(in_model, 2) & seen
    extra = in_model & ~grown(in_scan, 2) & seen
    area = CELL_M ** 2
    result["occupied"] = {"heights_m": ROBOT_M, "seen_m2": round(float(seen.sum() * area), 1), "taken_in_scan_m2": round(float((in_scan & seen).sum() * area), 1),
                          "taken_in_model_m2": round(float((in_model & seen).sum() * area), 1), "not_in_model_m2": round(float(missing.sum() * area), 1),
                          "not_in_scan_m2": round(float(extra.sum() * area), 1)}

    clear = round(CLEAR_M / CELL_M)
    open_cells = numpy.argwhere(inside & ~grown(in_scan | in_model, clear))
    if len(open_cells):
        places = grid.centre(open_cells[random.choice(len(open_cells), min(PLACES, len(open_cells)), replace=False)])
        result["lidar"] = [lidar(tree, points, label, setting, places, model_floor, h, random) for h in HEIGHTS_M]
    # "." free in both, "#" taken in both within two cells, "+" only in the scan, "-" only in the model
    result["picture"] = {"cell_m": CELL_M, "low_m": grid.low.tolist(), "rows": [
        "".join("+" if a else "-" if b else "#" if (m or r) and s else "." for s, m, r, a, b in zip(*row))
        for row in zip(seen, in_model, in_scan, missing, extra)]}
    return result


if __name__ == "__main__":
    model, scan, labels, output = map(Path, sys.argv[sys.argv.index("--") + 1:])
    data, cloud = numpy.load(model, allow_pickle=False), numpy.load(scan)
    found = compare(data["triangles"], cloud["points"].astype(float), cloud["label"],
                    json.loads(labels.read_text(encoding="utf-8")))
    found["scan"] = {"points_read": int(cloud["points_read"]), "points_kept": len(cloud["points"]), "cube_m": float(cloud["cube_m"])}
    output.write_text(json.dumps(found, indent=1) + "\n", encoding="utf-8", newline="\n")
    print("COMPARED", json.dumps({k: v for k, v in found.items() if k != "picture"}, indent=1))
