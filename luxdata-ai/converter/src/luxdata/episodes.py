"""Runs of a simple robot from room to room, judged by the shapes of the scene.

The robot is an upright cylinder on two driven wheels. It is moved by its speeds alone: no weight, no slip, no physics
engine. It plans on a grid, follows the plan with a steering rule, and every step is tested against the shapes
themselves, not against the grid it planned on. Whether it fits through a door is decided by the opening the scene has and
never by the door's nominal width.
"""
from __future__ import annotations

import heapq
import json
import math
import subprocess
import sys
from collections import Counter
from pathlib import Path

import numpy

from .scene import SceneError, find_blender
from .views import contains, middle_of

CELL_M = 0.1
MARGIN_M = 0.07     # kept free beside the robot when planning: half the diagonal of a cell
FLOOR_M = 0.2       # how far the scene's floor may lie from the level the model gives a room
STEP_OVER_M = 0.05  # lower things, such as a threshold, do not stop it; the floor may be off by as much
DT_S = 0.1
BEAMS = 72
SCAN_M = 10.0
NEAR_GOAL_M = 0.15
RESULTS = ("arrived", "collision", "no_path", "timed_out")

ROBOT = {"radius_m": 0.25, "height_m": 1.2, "speed_m_s": 0.6, "turn_rad_s": 1.5, "accel_m_s2": 0.5, "turn_accel_rad_s2": 3.0}


def triangles_of(scene: Path, package: Path, doors_open: bool, blender: str | None = None) -> tuple[numpy.ndarray, list[str], numpy.ndarray]:
    run = subprocess.run(
        [find_blender(blender), "--background", "--factory-startup", "--python-exit-code", "1", "--python",
         str(Path(__file__).with_name("scene_triangles.py")), "--", str(scene), "open" if doors_open else "shut", str(package)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
    )
    if run.returncode != 0 or not package.is_file():
        print(run.stdout[-2000:], run.stderr[-2000:], file=sys.stderr)
        raise SceneError("Blender could not read the scene; its output is above")
    data = numpy.load(package, allow_pickle=False)
    return data["triangles"], json.loads(str(data["names"])), data["owner"]


class World:
    """What stands between the floor and the robot's top, seen from above, and where there is a floor."""

    def __init__(self, triangles: numpy.ndarray, owner: numpy.ndarray, floor: float, robot: dict):
        self.robot, self.floor = robot, floor
        self.a, self.b, self.owner = _edges(triangles, owner, floor + STEP_OVER_M, floor + robot["height_m"])
        flat = triangles[(abs(triangles[:, :, 2] - floor) <= STEP_OVER_M).all(axis=1)][:, :, :2]
        if not len(flat):
            raise SceneError("the scene has no floor at this storey's level")
        self.low = flat.min(axis=(0, 1)) - CELL_M
        self.shape = tuple(numpy.ceil((flat.max(axis=(0, 1)) + CELL_M - self.low) / CELL_M).astype(int))
        self.has_floor = self._floor(flat)
        self.clear = self._clearance(limit=robot["radius_m"] + 0.5)
        self.free = self.has_floor & (self.clear >= robot["radius_m"] + MARGIN_M)
        self.area = _areas(self.free)

    def cell(self, x: float, y: float) -> tuple[int, int]:
        return int((x - self.low[0]) // CELL_M), int((y - self.low[1]) // CELL_M)

    def centre(self, cell) -> numpy.ndarray:
        return self.low + (numpy.asarray(cell) + 0.5) * CELL_M

    def _window(self, low, high):
        first = numpy.maximum(numpy.floor((low - self.low) / CELL_M).astype(int), 0)
        last = numpy.minimum(numpy.floor((high - self.low) / CELL_M).astype(int) + 1, self.shape)
        if (first >= last).any():
            return None
        x = self.low[0] + (numpy.arange(first[0], last[0]) + 0.5) * CELL_M
        y = self.low[1] + (numpy.arange(first[1], last[1]) + 0.5) * CELL_M
        return (slice(first[0], last[0]), slice(first[1], last[1])), x[:, None], y[None, :]

    def _floor(self, flat):
        covered = numpy.zeros(self.shape, dtype=bool)
        for p in flat:
            window = self._window(p.min(axis=0), p.max(axis=0))
            if window is None:
                continue
            where, x, y = window
            sides = [(q[0] - o[0]) * (y - o[1]) - (q[1] - o[1]) * (x - o[0]) for o, q in zip(p, numpy.roll(p, -1, axis=0))]
            covered[where] |= numpy.all([s >= -1e-9 for s in sides], axis=0) | numpy.all([s <= 1e-9 for s in sides], axis=0)
        return covered

    def _clearance(self, limit):
        clear = numpy.full(self.shape, limit)
        for a, b in zip(self.a, self.b):
            window = self._window(numpy.minimum(a, b) - limit, numpy.maximum(a, b) + limit)
            if window is None:
                continue
            where, x, y = window
            along = b - a
            share = numpy.clip(((x - a[0]) * along[0] + (y - a[1]) * along[1]) / (along @ along), 0, 1)
            clear[where] = numpy.minimum(clear[where], numpy.hypot(x - a[0] - share * along[0], y - a[1] - share * along[1]))
        return clear

    def near(self, point, reach) -> numpy.ndarray:
        """The edges that come within `reach` of a point, by their boxes."""
        low, high = numpy.minimum(self.a, self.b) - reach, numpy.maximum(self.a, self.b) + reach
        return numpy.flatnonzero(((low <= point) & (point <= high)).all(axis=1))


def floor_level(triangles: numpy.ndarray, rooms: dict) -> float:
    """The level of the scene's own floor under most rooms. A room's level in the model can be the raw slab's."""
    flat = triangles[numpy.ptp(triangles[:, :, 2], axis=1) < 0.01]
    levels: Counter = Counter()
    for room in rooms.values():
        point, level = middle_of(room["footprint"]["loops_m"]), room["footprint"]["z_m"]
        near = flat[abs(flat[:, 0, 2] - level) <= FLOOR_M]
        sides = [(near[:, k, 0] - point[0]) * (near[:, k - 2, 1] - point[1]) - (near[:, k, 1] - point[1]) * (near[:, k - 2, 0] - point[0])
                 for k in range(3)]
        under = near[numpy.all([s >= 0 for s in sides], axis=0) | numpy.all([s <= 0 for s in sides], axis=0)]
        if len(under):
            levels[round(float(under[:, 0, 2].max()), 2)] += 1
    if not levels:
        raise SceneError("the scene has no floor under this storey's rooms")
    return levels.most_common(1)[0][0]


def _areas(free: numpy.ndarray) -> numpy.ndarray:
    """A number for every free cell; cells with the same number can be reached from each other."""
    area, count = numpy.zeros(free.shape, dtype=int), 0
    for cell in map(tuple, numpy.argwhere(free)):
        if area[cell]:
            continue
        count += 1
        area[cell], queue = count, [cell]
        while queue:
            i, j = queue.pop()
            for there in ((i + di, j + dj) for di in (-1, 0, 1) for dj in (-1, 0, 1)):
                if 0 <= there[0] < free.shape[0] and 0 <= there[1] < free.shape[1] and free[there] and not area[there]:
                    area[there] = count
                    queue.append(there)
    return area


def _edges(triangles, owner, low, high):
    """The outline, from above, of the part of every triangle between two heights."""
    keep = (triangles[:, :, 2].max(axis=1) > low) & (triangles[:, :, 2].min(axis=1) < high)
    starts, ends, owners = [], [], []
    for triangle, who in zip(triangles[keep], owner[keep]):
        polygon = _cut(_cut(list(triangle), low, 1), high, -1)
        for p, q in zip(polygon, polygon[1:] + polygon[:1]):
            p, q = sorted((tuple(numpy.round(p[:2], 4)), tuple(numpy.round(q[:2], 4))))
            if p != q:
                starts.append(p)
                ends.append(q)
                owners.append(who)
    if not starts:
        return numpy.zeros((0, 2)), numpy.zeros((0, 2)), numpy.zeros(0, dtype=int)
    both, first = numpy.unique(numpy.hstack([starts, ends]), axis=0, return_index=True)
    return both[:, :2], both[:, 2:], numpy.array(owners)[first]


def _cut(polygon, level, side):
    kept = []
    for p, q in zip(polygon, polygon[1:] + polygon[:1]):
        inside, next_inside = side * (p[2] - level) >= 0, side * (q[2] - level) >= 0
        if inside:
            kept.append(p)
        if inside != next_inside:
            kept.append(p + (q - p) * (level - p[2]) / (q[2] - p[2]))
    return kept


def plan(world: World, start, goal) -> numpy.ndarray | None:
    """The cheapest way over free cells, preferring the middle of a passage; None when the robot does not fit through."""
    first, last = world.cell(*start), world.cell(*goal)
    if not world.area[first] or world.area[first] != world.area[last]:
        return None
    moves = [(dx, dy, math.hypot(dx, dy)) for dx in (-1, 0, 1) for dy in (-1, 0, 1) if dx or dy]
    tight = numpy.clip((world.robot["radius_m"] + 0.4 - world.clear) / 0.4, 0, 1) * 2 + 1
    best, came_from, queue, done = {first: 0.0}, {}, [(0.0, first)], set()
    while queue:
        _, here = heapq.heappop(queue)
        if here == last:
            break
        if here in done:
            continue
        done.add(here)
        for dx, dy, length in moves:
            there = here[0] + dx, here[1] + dy
            if not (0 <= there[0] < world.shape[0] and 0 <= there[1] < world.shape[1]) or not world.free[there]:
                continue
            cost = best[here] + length * float(tight[there])
            if cost < best.get(there, math.inf):
                best[there], came_from[there] = cost, here
                heapq.heappush(queue, (cost + math.hypot(there[0] - last[0], there[1] - last[1]), there))
    way = [last]
    while way[-1] != first:
        way.append(came_from[way[-1]])
    return numpy.array([start, *(world.centre(c) for c in way[::-1][1:-1]), goal], dtype=float)


def steer(way: numpy.ndarray, at: int, here, yaw: float, robot: dict) -> tuple[int, float, float]:
    """Towards the point of the way a little ahead, turning on the spot when it lies to the side.

    Returns the index of that point, which only moves forward, and the wanted speed and turn rate.
    """
    while at < len(way) - 1 and math.dist(here, way[at]) < 0.4:
        at += 1
    error = (math.atan2(way[at][1] - here[1], way[at][0] - here[0]) - yaw + math.pi) % (2 * math.pi) - math.pi
    left = math.dist(here, way[-1])
    wanted_v = 0.0 if abs(error) > 0.8 else min(robot["speed_m_s"], math.sqrt(2 * robot["accel_m_s2"] * 0.8 * left)) * math.cos(error)
    wanted_w = max(-robot["turn_rad_s"], min(robot["turn_rad_s"], 2.5 * error))
    return at, wanted_v, wanted_w


def drive(world: World, way: numpy.ndarray, yaw: float, random, disturbance: float = 0.0) -> dict:
    """Follow a way and record every step until it arrives, touches something or runs out of time."""
    robot, goal = world.robot, way[-1]
    length = float(numpy.hypot(*numpy.diff(way, axis=0).T).sum())
    limit = math.ceil((length / robot["speed_m_s"] * 3 + 20) / DT_S)
    x, y = way[0]
    v = w = 0.0
    frames: dict[str, list] = {"state": [], "action": [], "scan": []}
    result, touched, closest, at, around_from, around, beside = "timed_out", None, math.inf, 0, None, None, None
    for _ in range(limit):
        here = numpy.array([x, y])
        if around_from is None or math.dist(here, around_from) > 1.0:
            around, beside, around_from = world.near(here, SCAN_M + 1.0), world.near(here, 2.5), here
        a, b = world.a[around], world.b[around]
        away = _distances(here, world.a[beside], world.b[beside])
        if len(away):
            closest = min(closest, float(away.min()))
            if away.min() < robot["radius_m"]:
                result, touched = "collision", int(world.owner[beside][away.argmin()])
        cell = world.cell(x, y)
        if not (0 <= cell[0] < world.shape[0] and 0 <= cell[1] < world.shape[1]) or not world.has_floor[cell]:
            result = "collision"  # over the edge of the floor
        arrived = result != "collision" and math.dist(here, goal) <= NEAR_GOAL_M
        at, wanted_v, wanted_w = steer(way, at, here, yaw, robot)
        ended = arrived or result == "collision"
        if ended:
            wanted_v = wanted_w = 0.0
        frames["state"].append((x, y, yaw, v, w))
        frames["action"].append((wanted_v, wanted_w))
        frames["scan"].append(_scan(here, yaw, a, b))
        if ended:
            result = "arrived" if arrived else result
            break
        v += max(-robot["accel_m_s2"] * DT_S, min(robot["accel_m_s2"] * DT_S, wanted_v - v))
        w += max(-robot["turn_accel_rad_s2"] * DT_S, min(robot["turn_accel_rad_s2"] * DT_S, wanted_w - w))
        real_v, real_w = (v * (1 + disturbance * random.standard_normal()), w + disturbance * random.standard_normal()) if disturbance else (v, w)
        yaw_half = yaw + real_w * DT_S / 2
        x, y = x + real_v * math.cos(yaw_half) * DT_S, y + real_v * math.sin(yaw_half) * DT_S
        yaw = (yaw + real_w * DT_S + math.pi) % (2 * math.pi) - math.pi
    return {"result": result, "touched": touched, "closest_m": None if math.isinf(closest) else round(closest, 3),
            "planned_m": round(length, 2), **{k: numpy.array(v_, dtype=numpy.float32) for k, v_ in frames.items()}}


def _distances(point, a, b):
    along = b - a
    share = numpy.clip(((point - a) * along).sum(axis=1) / (along ** 2).sum(axis=1), 0, 1)
    return numpy.hypot(*(a + share[:, None] * along - point).T)


def _scan(point, yaw, a, b):
    """The distance to the nearest outline in BEAMS directions, the first ahead and on to the left; SCAN_M for none."""
    nearest = numpy.full(BEAMS, SCAN_M)
    a, b = a - point, b - point
    # Only the few beams between the two ends of an edge can meet it.
    start = (numpy.arctan2(a[:, 1], a[:, 0]) - yaw) % (2 * math.pi)
    turn = (numpy.arctan2(b[:, 1], b[:, 0]) - yaw - start + math.pi) % (2 * math.pi) - math.pi
    low, step = numpy.minimum(start, start + turn), 2 * math.pi / BEAMS
    first = numpy.ceil(low / step - 1e-9).astype(int)
    count = numpy.maximum(numpy.floor((low + abs(turn)) / step + 1e-9).astype(int) - first + 1, 0)
    edge = numpy.repeat(numpy.arange(len(a)), count)
    if not len(edge):
        return nearest
    beam = first[edge] + numpy.arange(len(edge)) - numpy.repeat(numpy.cumsum(count) - count, count)
    angle, along = yaw + beam * step, (b - a)[edge]
    ray = numpy.stack([numpy.cos(angle), numpy.sin(angle)], axis=1)
    across = ray[:, 0] * along[:, 1] - ray[:, 1] * along[:, 0]
    with numpy.errstate(divide="ignore", invalid="ignore"):
        distance = (a[edge, 0] * along[:, 1] - a[edge, 1] * along[:, 0]) / across
    # An edge that points at the robot is met at its nearer end.
    ends = numpy.minimum(numpy.hypot(*a[edge].T), numpy.hypot(*b[edge].T))
    distance = numpy.where(abs(across) < 1e-9, ends, distance)
    numpy.minimum.at(nearest, beam % BEAMS, numpy.where(distance >= 0, distance, SCAN_M))
    return nearest


def rooms_of(dataset: dict, storey_id: str) -> dict[str, dict]:
    return {s["space_id"]: s for s in dataset["spaces"]
            if s["kind"] == "room" and s["parent"] == storey_id and s.get("footprint")}


def run(world: World, rooms: dict, names: list[str], count: int, seed: int, disturbance: float, output: Path) -> tuple[list[dict], list[str]]:
    """Runs between rooms drawn at random. Rooms without a place for the robot are returned and never drawn."""
    places: dict[str, list] = {}
    free = numpy.argwhere(world.free)
    centres = world.low + (free + 0.5) * CELL_M
    for room in sorted(rooms):
        loops = rooms[room]["footprint"]["loops_m"]
        corners = numpy.array([p for loop in loops for p in loop])
        inside = ((centres >= corners.min(axis=0)) & (centres <= corners.max(axis=0))).all(axis=1)
        # Far enough inside that arriving near the place is arriving in the room.
        places[room] = [tuple(c) for c in centres[inside]
                        if all(contains(loops, c[0] + dx, c[1] + dy) for dx in (-NEAR_GOAL_M, NEAR_GOAL_M) for dy in (-NEAR_GOAL_M, NEAR_GOAL_M))]
    usable = [room for room in sorted(rooms) if places[room]]
    if len(usable) < 2:
        raise SceneError("fewer than two rooms of this storey have a place for the robot")
    (output / "frames").mkdir(parents=True, exist_ok=True)
    records = []
    for number in range(count):
        # Every run has its own generator, so that asking for more runs does not change the first ones.
        random = numpy.random.default_rng([seed, number])
        start_room, goal_room = (usable[int(i)] for i in random.choice(len(usable), 2, replace=False))
        start, goal = (numpy.array(places[r][int(random.integers(len(places[r])))]) for r in (start_room, goal_room))
        yaw = float(random.uniform(-math.pi, math.pi))
        record = {"episode": number, "start_room": start_room, "goal_room": goal_room,
                  "goal_m": [round(float(v), 3) for v in goal], "result": "no_path", "frames": 0, "touched": None, "rooms": []}
        way = plan(world, start, goal)
        if way is not None:
            done = drive(world, way, yaw, random, disturbance)
            file = f"frames/{number:05d}.npz"
            numpy.savez_compressed(output / file, state=done["state"], action=done["action"], scan=done["scan"],
                                   goal=goal.astype(numpy.float32))
            passed: list[str] = []
            for x, y in done["state"][:, :2]:
                room = next((r for r in ([passed[-1]] if passed else []) + usable if contains(rooms[r]["footprint"]["loops_m"], x, y)), None)
                if room and (not passed or passed[-1] != room):
                    passed.append(room)
            record.update(result=done["result"], frames=len(done["state"]), file=file, rooms=passed, closest_m=done["closest_m"],
                          planned_m=done["planned_m"], touched=None if done["touched"] is None else names[done["touched"]])
        records.append(record)
    return records, [room for room in sorted(rooms) if not places[room]]


def read_runs(folder: Path) -> tuple[dict, list[dict]]:
    report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    lines = (folder / "episodes.jsonl").read_text(encoding="utf-8").splitlines()
    return report, [json.loads(line) for line in lines]


def shared_zones(folders: list[Path]) -> list[str]:
    """Storeys that are in more than one split. Rooms would be too fine: every run uses the same corridors."""
    splits: dict[str, set] = {}
    for folder in folders:
        report, _ = read_runs(folder)
        splits.setdefault(report["zone"], set()).add(report["split"])
    return sorted(zone for zone, used in splits.items() if len(used) > 1)
