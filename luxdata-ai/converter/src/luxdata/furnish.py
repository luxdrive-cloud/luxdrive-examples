"""Furniture a BIM model leaves out, put into a storey's scene at random.

A model of a building has walls and doors and few of the things that stand in its rooms. Compared with a laser scan of
a real laboratory, a robot's sensors met such things first for a third to a half of their beams, so a scene without them
is easier than the place. Here simple pieces of furniture are scattered over the free floor of a scene: desks, cabinets
and shelves against walls, chairs, boxes, bins and screens anywhere. Every size is assumed and every place is drawn by a
seed, so a set of scenes can differ as real rooms do.

Three rules keep a scene usable:

- nothing stands in a wall or another piece, or within `DOOR_CLEAR_M` of a door or a stair;
- no piece cuts one part of the free floor from another, judged with the robot's own size: what could be reached
  before can be reached after;
- nothing is put where the model has no floor.

The pieces are written into a copy of the scene by `furnish_writer`, inside Blender, with `luxdata:kind` naming what
each one is and `luxdata:valueSource = "assumed"`.
"""
from __future__ import annotations

import copy
import json
import math
import subprocess
import sys
from pathlib import Path

import numpy

from . import __version__
from .episodes import CELL_M, STEP_OVER_M, World
from .scene import SceneError, find_blender

#: Entity ids of added pieces start with this; they are not in the dataset.
PREFIX = "furniture/"
DOOR_CLEAR_M = 1.0
STAIR_CLEAR_M = 0.6
#: A piece's outline must stay this far from anything the model has, seen from above at the robot's height.
GAP_M = 0.02
#: Seen from behind, a piece "against a wall" has something within this.
WALL_REACH_M = 0.15
#: Share of the floor a laboratory's things took between 0.1 and 1.2 m above it, measured with a laser scan
#: (luxdata-ai/field). One place; a default, not a rule.
MEASURED_SHARE = 0.13

#: Width (along the wall), depth, height in metres, each drawn evenly between the two values; and how often it is drawn.
KINDS = {
    "desk": {"against_wall": True, "size": ((1.2, 1.8), (0.6, 0.8), (0.72, 0.76)), "weight": 4},
    "cabinet": {"against_wall": True, "size": ((0.8, 1.2), (0.4, 0.6), (0.75, 2.0)), "weight": 2},
    "shelf": {"against_wall": True, "size": ((0.8, 1.2), (0.3, 0.45), (1.8, 2.2)), "weight": 2},
    "chair": {"against_wall": False, "size": ((0.45, 0.6), (0.45, 0.6), (0.8, 1.0)), "weight": 4},
    "box": {"against_wall": False, "size": ((0.3, 0.6), (0.3, 0.6), (0.25, 0.5)), "weight": 4},
    "bin": {"against_wall": False, "size": ((0.25, 0.35), (0.25, 0.35), (0.35, 0.5)), "weight": 1},
    "divider": {"against_wall": False, "size": ((1.2, 1.8), (0.3, 0.4), (1.5, 1.8)), "weight": 1},  # depth: its feet
}


def boxes_of(kind: str, width: float, depth: float, height: float, random) -> list[tuple]:
    """The piece as boxes in its own frame: x across its width, y from its front (0) to its back (depth), z up."""
    w = width / 2
    if kind == "desk":
        top, leg = 0.03, 0.05
        legs = [((x, y, 0), (x + leg, y + leg, height - top)) for x in (-w, w - leg) for y in (0, depth - leg)]
        return [((-w, 0, height - top), (w, depth, height))] + legs
    if kind == "chair":
        seat, leg = 0.45, 0.04
        legs = [((x, y, 0), (x + leg, y + leg, seat - 0.03)) for x in (-w, w - leg) for y in (0, depth - leg)]
        return [((-w, 0, seat - 0.03), (w, depth, seat)), ((-w, depth - 0.04, seat), (w, depth, height))] + legs
    if kind == "shelf":
        side, board = 0.02, 0.02
        parts = [((-w, 0, 0), (-w + side, depth, height)), ((w - side, 0, 0), (w, depth, height))]
        levels = max(2, int(height / 0.38))
        parts += [((-w + side, 0, z), (w - side, depth, z + board)) for z in numpy.linspace(0.05, height - board, levels)]
        return parts
    if kind == "box":
        stack, z, parts = int(random.integers(1, 4)), 0.0, []
        for _ in range(stack):
            parts.append(((-w, 0, z), (w, depth, z + height)))
            z += height
        return parts
    if kind == "divider":
        panel = 0.04
        return [((-w, depth / 2 - panel / 2, 0.03), (w, depth / 2 + panel / 2, height)),
                ((-w, 0, 0), (-w + 0.05, depth, 0.03)), ((w - 0.05, 0, 0), (w, depth, 0.03))]
    return [((-w, 0, 0), (w, depth, height))]  # cabinet, bin


def box_mesh(low, high) -> tuple[numpy.ndarray, numpy.ndarray]:
    (x0, y0, z0), (x1, y1, z1) = low, high
    points = numpy.array([(x, y, z) for z in (z0, z1) for y in (y0, y1) for x in (x0, x1)], dtype=float)
    faces = numpy.array([(0, 2, 1), (1, 2, 3), (4, 5, 6), (5, 7, 6), (0, 1, 4), (1, 5, 4),
                         (2, 6, 3), (3, 6, 7), (0, 4, 2), (2, 4, 6), (1, 3, 5), (3, 7, 5)])
    return points, faces


def main_angle(world: World) -> float:
    """The direction most wall length runs in, folded into 0 to 90 degrees."""
    along = world.b - world.a
    length = numpy.hypot(along[:, 0], along[:, 1])
    angle = numpy.mod(numpy.arctan2(along[:, 1], along[:, 0]), math.pi / 2)
    counts, edges = numpy.histogram(angle, bins=180, range=(0, math.pi / 2), weights=length)
    return float((edges[counts.argmax()] + edges[counts.argmax() + 1]) / 2)


def _to_segments(points: numpy.ndarray, a: numpy.ndarray, b: numpy.ndarray) -> numpy.ndarray:
    """Distance of every point (N, 2) from every segment a-b (M, 2), as (N, M)."""
    along = b - a
    length = numpy.maximum((along ** 2).sum(axis=1), 1e-12)
    share = numpy.clip(((points[:, None, :] - a) * along).sum(axis=2) / length, 0, 1)
    return numpy.hypot(*(points[:, None, :] - a - share[..., None] * along).transpose(2, 0, 1))


def outline_distance(points: numpy.ndarray, corners: numpy.ndarray) -> numpy.ndarray:
    """Distance of points from a convex outline whose corners run anticlockwise; 0 inside it."""
    following = numpy.roll(corners, -1, axis=0)
    away = _to_segments(points, corners, following).min(axis=1)
    inside = numpy.ones(len(points), dtype=bool)
    for p, q in zip(corners, following):
        inside &= (q[0] - p[0]) * (points[:, 1] - p[1]) - (q[1] - p[1]) * (points[:, 0] - p[0]) >= 0
    return numpy.where(inside, 0.0, away)


def clear_of(corners: numpy.ndarray, a: numpy.ndarray, b: numpy.ndarray, gap: float) -> bool:
    """Whether no segment a-b comes within `gap` of the outline, crossing it included."""
    if not len(a):
        return True
    if (outline_distance(a, corners) < gap).any() or (outline_distance(b, corners) < gap).any():
        return False
    if (_to_segments(corners, a, b) < gap).any():
        return False
    # A segment can pass right through with both ends and all corners far from it: then it crosses an edge.
    following = numpy.roll(corners, -1, axis=0)
    for p, q in zip(corners, following):
        side_a = (q[0] - p[0]) * (a[:, 1] - p[1]) - (q[1] - p[1]) * (a[:, 0] - p[0])
        side_b = (q[0] - p[0]) * (b[:, 1] - p[1]) - (q[1] - p[1]) * (b[:, 0] - p[0])
        side_p = (b[:, 0] - a[:, 0]) * (p[1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (p[0] - a[:, 0])
        side_q = (b[:, 0] - a[:, 0]) * (q[1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (q[0] - a[:, 0])
        if ((side_a * side_b < 0) & (side_p * side_q < 0)).any():
            return False
    return True


def _labels(free: numpy.ndarray) -> numpy.ndarray:
    """Like episodes._areas, on a small window: a number per free cell, the same for cells joined through free cells."""
    area, count = numpy.zeros(free.shape, dtype=int), 0
    for cell in map(tuple, numpy.argwhere(free)):
        if area[cell]:
            continue
        count += 1
        area[cell], queue = count, [cell]
        while queue:
            i, j = queue.pop()
            for there in ((i + 1, j), (i - 1, j), (i, j + 1), (i, j - 1)):
                if 0 <= there[0] < free.shape[0] and 0 <= there[1] < free.shape[1] and free[there] and not area[there]:
                    area[there] = count
                    queue.append(there)
    return area


def _still_joined(before: numpy.ndarray, after: numpy.ndarray) -> bool:
    """Whether taking cells away inside a window keeps what was joined joined, and leaves no new pocket."""
    a, b = _labels(after), _labels(before)
    border = numpy.zeros(after.shape, dtype=bool)
    border[[0, -1], :] = border[:, [0, -1]] = True
    for number in numpy.unique(b[border & after]):
        if number and len(numpy.unique(a[border & after & (b == number)])) > 1:
            return False  # one part of the floor became two
    reaches_border = set(numpy.unique(a[border])) - {0}
    pockets = set(numpy.unique(a)) - {0} - reaches_border
    was_closed = set(numpy.unique(b)) - {0} - set(numpy.unique(b[border]))
    return all(set(numpy.unique(b[a == p])) <= was_closed for p in pockets)


class Floor:
    """Where pieces may go: the scene's free floor on a grid, what is taken, and what the robot can still reach."""

    def __init__(self, world: World, keep_clear: numpy.ndarray, ways: list[World] | None = None):
        self.world = world
        self.open = world.has_floor & (world.clear >= GAP_M) & ~keep_clear
        self.taken = numpy.zeros(world.shape, dtype=bool)
        self.reach = world.robot["radius_m"] + 0.07
        # Each way the robot may find the scene (doors open, doors shut) keeps its own free floor: one grid that blocks a
        # doorway both ways can call a corner closed off already that is reached round an open leaf.
        ways = ways or [world]
        if any(w.shape != world.shape or not numpy.allclose(w.low, world.low) for w in ways):
            raise SceneError("the scene's floor differs with the doors open and shut")
        self.passable = [w.free & world.has_floor for w in ways]
        # The edges by the 1 m squares their boxes touch, so that a piece is tested against the few near it.
        self.edges_low = numpy.minimum(world.a, world.b)
        self.edges_high = numpy.maximum(world.a, world.b)
        first = numpy.floor(self.edges_low).astype(int)
        last = numpy.floor(self.edges_high).astype(int)
        self.buckets: dict[tuple[int, int], list[int]] = {}
        for number, (f, l) in enumerate(zip(first.tolist(), last.tolist())):
            for i in range(f[0], l[0] + 1):
                for j in range(f[1], l[1] + 1):
                    self.buckets.setdefault((i, j), []).append(number)

    def near(self, low, high) -> numpy.ndarray:
        """The edges whose boxes overlap the box low-high."""
        found = {n for i in range(int(math.floor(low[0])), int(math.floor(high[0])) + 1)
                 for j in range(int(math.floor(low[1])), int(math.floor(high[1])) + 1) for n in self.buckets.get((i, j), ())}
        found = numpy.fromiter(found, dtype=int, count=len(found))
        keep = ((self.edges_low[found] <= high) & (self.edges_high[found] >= low)).all(axis=1)
        return found[keep]

    def cells(self, corners) -> numpy.ndarray:
        """The cells whose centres lie in a rotated rectangle."""
        low, high = corners.min(axis=0), corners.max(axis=0)
        first = numpy.maximum(numpy.floor((low - self.world.low) / CELL_M).astype(int), 0)
        last = numpy.minimum(numpy.ceil((high - self.world.low) / CELL_M).astype(int) + 1, self.world.shape)
        if (first >= last).any():
            return numpy.zeros((0, 2), dtype=int)
        grid = numpy.stack(numpy.meshgrid(numpy.arange(first[0], last[0]), numpy.arange(first[1], last[1]), indexing="ij"), -1).reshape(-1, 2)
        centre = self.world.low + (grid + 0.5) * CELL_M
        inside = numpy.ones(len(grid), dtype=bool)
        for p, q in zip(corners, numpy.roll(corners, -1, axis=0)):
            inside &= (q[0] - p[0]) * (centre[:, 1] - p[1]) - (q[1] - p[1]) * (centre[:, 0] - p[0]) >= 0
        return grid[inside]

    def fits(self, corners, behind) -> bool:
        """Free floor under the whole outline and, for a piece that belongs against a wall, a wall right behind it."""
        cells = self.cells(corners)
        if not len(cells):
            return False
        where = tuple(cells.T)
        if not self.open[where].all() or self.taken[where].any():
            return False
        near = self.near(corners.min(axis=0) - GAP_M, corners.max(axis=0) + GAP_M)
        if not clear_of(corners, self.world.a[near], self.world.b[near], GAP_M):
            return False
        if behind is not None:
            back = numpy.floor((behind - self.world.low) / CELL_M).astype(int)
            if (back < 0).any() or (back >= self.world.shape).any():
                return False
            return bool((self.world.clear[tuple(back.T)] < WALL_REACH_M).all())
        return True

    def try_place(self, corners, body) -> bool:
        """Take the outline's cells unless the body, what stands at the robot's height, cuts its free floor."""
        cells = self.cells(corners)
        where = tuple(cells.T)
        grow = int(math.ceil(self.reach / CELL_M))
        first = numpy.maximum(cells.min(axis=0) - grow - 15, 0)
        last = numpy.minimum(cells.max(axis=0) + grow + 16, self.world.shape)
        window = (slice(first[0], last[0]), slice(first[1], last[1]))
        local = numpy.stack(numpy.meshgrid(numpy.arange(first[0], last[0]), numpy.arange(first[1], last[1]), indexing="ij"), -1)
        spot = self.world.low + (local + 0.5) * CELL_M
        # Cells the robot's centre can no longer take: as near the piece's outline as World.free allows near a wall.
        lost = (outline_distance(spot.reshape(-1, 2), body) < self.reach).reshape(local.shape[:2])
        changed = []
        for passable in self.passable:
            before = passable[window]
            after = before & ~lost
            if not _still_joined(before, after):
                return False
            changed.append(after)
        for passable, after in zip(self.passable, changed):
            passable[window] = after
        self.taken[where] = True
        return True


def either(first: World, second: World) -> World:
    """One grid with what stands in either scene, without building it again from the triangles: the scene with its doors
    shut and the same scene with them open."""
    if first.shape != second.shape or not numpy.allclose(first.low, second.low):
        raise SceneError("the scene's floor differs with the doors open and shut")
    both = copy.copy(first)
    both.a, both.b = numpy.concatenate([first.a, second.a]), numpy.concatenate([first.b, second.b])
    both.owner = numpy.concatenate([first.owner, second.owner])
    both.has_floor = first.has_floor & second.has_floor
    both.clear = numpy.minimum(first.clear, second.clear)
    both.free = first.free & second.free
    return both


def keep_clear(world: World, classes: numpy.ndarray) -> numpy.ndarray:
    """Cells near doors and stairs: a piece there would shut a door or block a way up."""
    near = numpy.zeros(world.shape, dtype=bool)
    for kind, reach in (("Door", DOOR_CLEAR_M), ("Stair", STAIR_CLEAR_M)):
        mine = classes[world.owner] == kind
        for a, b in zip(world.a[mine], world.b[mine]):
            window = world._window(numpy.minimum(a, b) - reach, numpy.maximum(a, b) + reach)
            if window is None:
                continue
            where, x, y = window
            along = b - a
            share = numpy.clip(((x - a[0]) * along[0] + (y - a[1]) * along[1]) / max(along @ along, 1e-12), 0, 1)
            near[where] |= numpy.hypot(x - a[0] - share * along[0], y - a[1] - share * along[1]) < reach
    return near


def scatter(world: World, classes: numpy.ndarray, share: float, seed: int, tries: int = 6000,
            ways: list[World] | None = None) -> tuple[list[dict], dict]:
    """Pieces placed until they cover `share` of the open floor, or `tries` draws found no more room.

    `world` holds everything a piece must keep clear of; `ways` are the scenes whose free floor must stay joined (default:
    `world` itself)."""
    random = numpy.random.default_rng(seed)
    floor = Floor(world, keep_clear(world, classes), ways)
    angle = main_angle(world)
    open_area = float(floor.open.sum()) * CELL_M ** 2
    names, weights = list(KINDS), numpy.array([KINDS[k]["weight"] for k in KINDS], dtype=float)
    spots = numpy.argwhere(floor.open)
    if not len(spots):
        raise SceneError("this storey has no open floor for furniture")
    pieces, covered, failed = [], 0.0, 0
    while covered < share * open_area and failed < tries:
        kind = names[random.choice(len(names), p=weights / weights.sum())]
        rule = KINDS[kind]
        width, depth, height = (random.uniform(*span) for span in rule["size"])
        turn = angle + math.pi / 2 * int(random.integers(4))
        if not rule["against_wall"]:
            turn += float(random.normal(0, 0.15)) if kind in ("chair", "box", "bin") else 0.0
        middle = world.low + (spots[random.integers(len(spots))] + random.uniform(0, 1, 2)) * CELL_M
        c, s = math.cos(turn), math.sin(turn)
        frame = numpy.array([[c, -s], [s, c]])
        outline = numpy.array([(-width / 2, 0), (width / 2, 0), (width / 2, depth), (-width / 2, depth)])
        corners = middle + (outline - (0, depth / 2)) @ frame.T
        behind = None
        if rule["against_wall"]:
            # Of the places a metre either way along its depth, the one nearest the wall behind it, if there is a wall.
            back = numpy.stack([numpy.linspace(-width / 2 + 0.1, width / 2 - 0.1, 5), numpy.full(5, depth + 0.05)], axis=1)
            behind = (back - (0, depth / 2)) @ frame.T
            towards = frame @ numpy.array([0.0, 1.0])
            for shift in numpy.arange(1.0, -1.0, -0.02):
                if floor.fits(corners + shift * towards, middle + shift * towards + behind):
                    middle, corners, behind = middle + shift * towards, corners + shift * towards, middle + shift * towards + behind
                    break
            else:
                failed += 1
                continue
        elif not floor.fits(corners, None):
            failed += 1
            continue
        boxes = boxes_of(kind, width, depth, height, random)
        standing = numpy.array([b for b in boxes if b[1][2] > STEP_OVER_M])
        low, high = standing[:, 0, :2].min(axis=0), standing[:, 1, :2].max(axis=0)
        body = middle + (numpy.array([low, (high[0], low[1]), high, (low[0], high[1])]) - (0, depth / 2)) @ frame.T
        if not floor.try_place(corners, body):
            failed += 1
            continue
        number = len(pieces)
        pieces.append({"kind": kind, "entity_id": f"{PREFIX}{seed}/{number}", "prim": f"F{number:04d}_{kind}",
                       "origin": [float(middle[0]), float(middle[1]), float(world.floor)], "turn_rad": turn,
                       "size_m": [round(width, 3), round(depth, 3), round(height, 3)],
                       "boxes": [[[float(v) for v in low], [float(v) for v in high]] for low, high in boxes],
                       "front_offset_m": -depth / 2})
        covered += float(len(floor.cells(corners))) * CELL_M ** 2
    summary = {"open_floor_m2": round(open_area, 1), "covered_m2": round(covered, 1),
               "covered_share": round(covered / open_area, 4) if open_area else 0.0, "wanted_share": share,
               "pieces": len(pieces), "draws_without_room": failed, "main_angle_deg": round(math.degrees(angle), 2)}
    return pieces, summary


def meshes_of(piece: dict) -> tuple[numpy.ndarray, numpy.ndarray]:
    """The piece's triangles relative to its origin, turned into the map's directions."""
    c, s = math.cos(piece["turn_rad"]), math.sin(piece["turn_rad"])
    turn = numpy.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])
    points, faces = [], []
    for low, high in piece["boxes"]:
        p, f = box_mesh(low, high)
        faces.append(f + sum(len(q) for q in points))
        points.append((p + (0, piece["front_offset_m"], 0)) @ turn.T)
    return numpy.concatenate(points), numpy.concatenate(faces)


def write(scene: Path, pieces: list[dict], output: Path, package: Path, blender: str | None = None) -> dict:
    arrays, records = {}, []
    for index, piece in enumerate(pieces):
        arrays[f"p{index}"], arrays[f"f{index}"] = (a.astype(t) for a, t in zip(meshes_of(piece), ("float32", "int32")))
        records.append({key: piece[key] for key in ("kind", "entity_id", "prim", "origin", "size_m")})
    with package.open("wb") as handle:
        numpy.savez(handle, info=numpy.array(json.dumps({"generator": f"luxdata {__version__}", "parts": records})), **arrays)
    result = package.with_suffix(".json")
    run = subprocess.run(
        [find_blender(blender), "--background", "--factory-startup", "--python-exit-code", "1", "--python",
         str(Path(__file__).with_name("furnish_writer.py")), "--", str(scene), str(package), str(output), str(result)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
    )
    if run.returncode != 0 or not result.is_file():
        print(run.stdout[-2000:], run.stderr[-2000:], file=sys.stderr)
        raise SceneError("Blender could not write the furnished scene; its output is above")
    return json.loads(result.read_text(encoding="utf-8"))

