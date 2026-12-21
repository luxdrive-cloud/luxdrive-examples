"""Drive the recorded runs again with every door shut, and get through the doors that open towards the robot.

    python through_doors.py scene.usdc dataset runs/ep_bare --way pull      -o runs/ep_pull
    python through_doors.py scene.usdc dataset runs/ep_bare --way opened    -o runs/ep_opened
    python through_doors.py scene.usdc dataset runs/ep_bare --way automatic -o runs/ep_automatic

drive_physics.py showed that a robot that can only push stops at the first door that opens towards it. Three ways
through, each in MuJoCo, from the same starts to the same goals:

pull       The robot drives to the handle of the leaf, faces it, grips it and backs away on an arc round the hinge, so
           that the leaf turns with it; then it lets go and finds its way through the open door. The grip is a ball
           joint at the handle that the engine switches on and off: no gripper is simulated.
opened     The robot stops in front of the door and waits; after WAIT_S somebody opens it.
automatic  Every door opens by itself when the robot comes within AUTOMATIC_M, from either side.

Doors that open away from the robot are pushed open, as in drive_physics.py. The output folder has the layout of
`luxdata episodes` (report.json, episodes.jsonl, frames/*.npz), with a grip added to the state and the action, so
lerobot-export reads it as it reads the recorded runs. The scan is measured in the engine: the outline that stands
still, as for the recorded runs, and the leaves wherever they are.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import mujoco
import numpy

import drive_physics as P
from drive_physics import E

WAYS = ("pull", "opened", "automatic")
# Assumed values, as in drive_physics.ASSUMED: none of them is measured.
DOORS = {
    "handle_from_edge_m": 0.08,      # the handle, in from the free edge of the leaf
    "handle_height_m": 1.0,
    "reach_m": 0.6,                  # the farthest the robot's grip reaches beyond its body
    "pull_rate_rad_s": 0.25,         # about 3 cm a control step for the robot, as it stands about 1.3 m from the hinge
    "pull_to_deg": 85.0,
    "pull_give_up_s": 15.0,
    "partly_open_deg": 40.0,         # how the pull is named in the report; however far, the robot then goes round the edge
    "keep_behind_m": 0.08,           # the pull stops when the scan beside or behind sees anything closer than this
    "wait_for_somebody_s": 10.0,
    "somebody_sees_robot_m": 1.2,     # from the middle of the leaf
    "automatic_m": 1.5,               # from the middle of the leaf
    "door_opens_in_s": 2.0,
}
MAX_DOORS = 6
SCAN_HEIGHT_M = 0.6
AROUND = slice(E.BEAMS // 6, E.BEAMS - E.BEAMS // 6 + 1)  # every beam but those within 60 degrees of ahead, where the leaf is
# A wall counts as touched when the robot reaches the outline the recorded runs were judged against. The plates stand
# half their thickness in front of it, so the robot must go that far into a plate.
TOUCH_M = P.PLATE_M / 2
SHARED: dict = {}


def leaf_line(leaf: dict):
    """The leaf seen from above: its hinge, the unit vector to its free edge, the side it swings into, its width."""
    points = numpy.concatenate(leaf["meshes"])[:, :2]
    pivot = numpy.asarray(leaf["pivot"][:2])
    reach = numpy.hypot(*(points - pivot).T)
    width = float(reach.max())
    along = (points[reach.argmax()] - pivot) / width
    up = 1.0 if leaf["axis"][2] >= 0 else -1.0
    swing = numpy.array([-along[1], along[0]]) * up
    return pivot, along, swing, width, up


def crossings(way: numpy.ndarray, leaves: list) -> list[tuple[float, int, str]]:
    """The shut leaves a way passes, in order along it, with the side it comes from."""
    found = []
    for n, leaf in enumerate(leaves):
        pivot, along, swing, width, _ = leaf_line(leaf)
        far = pivot + along * width
        travelled = 0.0
        for p, q in zip(way[:-1], way[1:]):
            d, e = q - p, far - pivot
            across = d[0] * e[1] - d[1] * e[0]
            if abs(across) > 1e-12:
                t = ((pivot[0] - p[0]) * e[1] - (pivot[1] - p[1]) * e[0]) / across
                s = ((pivot[0] - p[0]) * d[1] - (pivot[1] - p[1]) * d[0]) / across
                if 0 <= t <= 1 and 0 <= s <= 1:
                    found.append((travelled + t * math.hypot(*d), n, "pull" if (p - pivot) @ swing > 0 else "push"))
                    break
            travelled += math.hypot(*d)
    return sorted(found)


def nearest_free(world, point, reach=0.5):
    """The middle of the free cell nearest to a point, within reach; None if there is none."""
    i, j = world.cell(*point)
    k = int(math.ceil(reach / E.CELL_M))
    best = None
    for a in range(max(i - k, 0), min(i + k + 1, world.shape[0])):
        for b in range(max(j - k, 0), min(j + k + 1, world.shape[1])):
            if world.free[a, b]:
                centre = world.centre((a, b))
                gap = math.dist(centre, point)
                if gap <= reach and (best is None or gap < best[0]):
                    best = (gap, centre)
    return None if best is None else best[1]


def way_to(world, here, goal):
    """A way from where the robot is, which may lie off the free cells, to a goal."""
    start = here if world.free[world.cell(*here)] else nearest_free(world, here)
    end = goal if world.free[world.cell(*goal)] else nearest_free(world, goal)
    if start is None or end is None:
        return None
    way = E.plan(world, numpy.asarray(start, dtype=float), numpy.asarray(end, dtype=float))
    if way is None:
        return None
    return numpy.vstack([[here], way[1:-1], [goal]]) if len(way) > 2 else numpy.array([here, goal], dtype=float)


class Drive:
    """One run in the engine: the robot, the leaves, what was recorded so far."""

    def __init__(self, case):
        self.case, self.robot = case, case["robot"]
        self.model, self.data, self.plates, self.leaf_ids = P.build(case)
        m = self.model
        self.q = [m.joint(n).qposadr[0] for n in ("x", "y", "yaw")]
        self.dq = [m.joint(n).dofadr[0] for n in ("x", "y", "yaw")]
        self.robot_body, self.robot_geom = m.body("robot").id, m.geom("robot").id
        self.hinges = [m.joint(f"hinge{n}") for n in range(len(case["leaves"]))]
        full = numpy.zeros((m.nv, m.nv))
        mujoco.mj_fullM(m, self.data, full)
        self.leaf_inertia = [full[h.dofadr[0], h.dofadr[0]] for h in self.hinges]
        self.opening = set()          # leaves something else is opening
        self.v = self.w = 0.0
        self.grip = 0.0
        self.frames = {"state": [], "action": [], "scan": []}
        self.walls, self.leaf_hits = {}, set()   # walls: what was touched, by what the robot was doing
        self.phase = "driving"
        self.deepest = {}
        self.limit = case["limit"]
        self.scan_from = None
        bearings = numpy.arange(E.BEAMS) * 2 * math.pi / E.BEAMS
        self.bearings = bearings

    @property
    def here(self):
        return numpy.array([self.data.qpos[self.q[0]], self.data.qpos[self.q[1]]])

    @property
    def yaw(self):
        return (self.data.qpos[self.q[2]] + math.pi) % (2 * math.pi) - math.pi

    def angle(self, n):
        return abs(math.degrees(self.data.qpos[self.hinges[n].qposadr[0]]))

    def scan(self):
        here, yaw = self.here, self.yaw
        if self.scan_from is None or math.dist(here, self.scan_from) > 1.0:
            a, b = SHARED["scan_a"], SHARED["scan_b"]
            reach = E.SCAN_M + 1.0
            keep = ((numpy.minimum(a, b) - reach <= here) & (here <= numpy.maximum(a, b) + reach)).all(axis=1)
            self.scan_a, self.scan_b, self.scan_from = a[keep], b[keep], here
        still = E._scan(here, yaw, self.scan_a, self.scan_b)
        if not self.hinges:
            return still
        angles = yaw + self.bearings
        rays = numpy.stack([numpy.cos(angles), numpy.sin(angles), numpy.zeros(E.BEAMS)], axis=1).reshape(-1)
        dist, geom = numpy.zeros(E.BEAMS), numpy.zeros(E.BEAMS, dtype=numpy.int32)
        group = numpy.zeros(6, dtype=numpy.uint8)
        group[P.LEAF_GROUP] = 1
        origin = numpy.array([here[0], here[1], self.case["floor"] + SCAN_HEIGHT_M])
        mujoco.mj_multiRay(self.model, self.data, origin, rays, group, 0, self.robot_body, geom, dist, None, E.BEAMS, E.SCAN_M)
        leaves = numpy.where(dist >= 0, dist, E.SCAN_M)
        return numpy.minimum(still, leaves)

    def record(self, wanted_v, wanted_w):
        heading = numpy.array([math.cos(self.yaw), math.sin(self.yaw)])
        d = self.data
        self.frames["state"].append((*self.here, self.yaw, d.qvel[self.dq[0]] * heading[0] + d.qvel[self.dq[1]] * heading[1],
                                     d.qvel[self.dq[2]], self.grip))
        self.frames["action"].append((wanted_v, wanted_w, self.grip))
        self.frames["scan"].append(self.scan())

    def out_of_time(self):
        return len(self.frames["state"]) >= self.limit

    def step(self, wanted_v, wanted_w):
        """Record what the robot sees and wants, then move one control step."""
        self.record(wanted_v, wanted_w)
        r = self.robot
        self.v += max(-r["accel_m_s2"] * E.DT_S, min(r["accel_m_s2"] * E.DT_S, wanted_v - self.v))
        self.w += max(-r["turn_accel_rad_s2"] * E.DT_S, min(r["turn_accel_rad_s2"] * E.DT_S, wanted_w - self.w))
        m, d = self.model, self.data
        for _ in range(round(E.DT_S / P.TIMESTEP_S)):
            turn = d.qpos[self.q[2]]
            d.ctrl[0], d.ctrl[1], d.ctrl[2] = self.v * math.cos(turn), self.v * math.sin(turn), self.w
            for n in self.opening:
                # Somebody, or the door's own drive, swings the leaf to its limit in about door_opens_in_s and holds it.
                h, k = self.hinges[n], self.leaf_inertia[n]
                rate = 2 * math.pi / DOORS["door_opens_in_s"]
                target = math.radians(self.case["leaves"][n]["upper_deg"] - 1.0)
                d.qfrc_applied[h.dofadr[0]] = k * rate ** 2 * (target - d.qpos[h.qposadr[0]]) - 2 * k * rate * d.qvel[h.dofadr[0]]
            mujoco.mj_step(m, d)
            for contact in d.contact[:d.ncon]:
                if self.robot_geom not in contact.geom:
                    continue
                other = m.geom(contact.geom[0] if contact.geom[1] == self.robot_geom else contact.geom[1]).name
                if other in self.plates:
                    if -contact.dist < TOUCH_M:
                        continue
                    self.walls.setdefault(self.phase, set()).add(self.plates[other])
                    self.deepest[self.phase] = max(self.deepest.get(self.phase, 0.0), -contact.dist)
                else:
                    self.leaf_hits.add(int(other[4:].split("_")[0]))

    def floor_lost(self):
        return SHARED["floor"](*self.here) is None

    def follow(self, way, tolerance=E.NEAR_GOAL_M, stop=None):
        """Steer along a way until it ends, `stop` says so, time runs out or the robot leaves the floor."""
        at = 0
        while not self.out_of_time():
            if self.floor_lost():
                return "off_floor"
            if math.dist(self.here, way[-1]) <= tolerance:
                return "arrived"
            if stop and stop():
                return "stopped"
            at, wanted_v, wanted_w = E.steer(way, at, self.here, self.yaw, self.robot)
            self.step(wanted_v, wanted_w)
        return "timed_out"

    def hold(self, seconds):
        for _ in range(round(seconds / E.DT_S)):
            if self.out_of_time():
                return False
            self.step(0.0, 0.0)
        return True

    def face(self, heading, seconds=5.0):
        for _ in range(round(seconds / E.DT_S)):
            error = (heading - self.yaw + math.pi) % (2 * math.pi) - math.pi
            if abs(error) < 0.03 and abs(self.w) < 0.05:
                return True
            if self.out_of_time():
                return False
            self.step(0.0, max(-self.robot["turn_rad_s"], min(self.robot["turn_rad_s"], 2.5 * error)))
        return False

    def round_the_edge(self, n) -> str:
        """After letting go: round the free edge of the leaf and go through the gap on its other face.

        Driving straight for the doorway would push the leaf's near face, which shuts it. On the far face, whatever
        the robot pushes, it pushes open.
        """
        leaf = self.case["leaves"][n]
        pivot, along, swing, width, up = leaf_line(leaf)
        turn = math.radians(self.angle(n)) * up
        cos, sin = math.cos(turn), math.sin(turn)
        e1 = numpy.array([cos * along[0] - sin * along[1], sin * along[0] + cos * along[1]])
        e2 = numpy.array([cos * swing[0] - sin * swing[1], sin * swing[0] + cos * swing[1]])
        r = self.robot["radius_m"]
        beside = (self.here - pivot) @ e2
        lane = width - r - 0.05
        corners = [pivot + e1 * (width + r + 0.3) + e2 * beside,
                   pivot + e1 * (width + r + 0.3) - e2 * (r + 0.1),
                   pivot + along * lane + swing * (r + 0.1),
                   pivot + along * lane - swing * (r + 0.6)]
        points = [self.here]
        for corner in corners:
            step = corner - points[-1]
            count = max(int(numpy.hypot(*step) / 0.1), 1)
            points += [points[-1] + step * (k + 1) / count for k in range(count)]
        self.phase = "round_the_edge"
        done = self.follow(numpy.array(points), tolerance=0.1)
        self.phase = "driving"
        return done

    def pull(self, n) -> str:
        """Drive to the handle of leaf n, grip it and back away round the hinge until it stands open."""
        leaf = self.case["leaves"][n]
        pivot, along, swing, width, up = leaf_line(leaf)
        # The nearest place in front of the handle with room for the robot; a leaf often sits deep in its frame.
        shut, need = SHARED["world_shut"], self.robot["radius_m"] + 0.03
        choice = None
        for off in numpy.arange(0.05, DOORS["reach_m"] + 1e-9, 0.05):
            for inset in (DOORS["handle_from_edge_m"], 0.25):
                handle = pivot + along * (width - inset)
                stand = handle + swing * (self.robot["radius_m"] + off)
                cell = shut.cell(*stand)
                if 0 <= cell[0] < shut.shape[0] and 0 <= cell[1] < shut.shape[1] and shut.has_floor[cell] and shut.clear[cell] >= need:
                    choice = handle, stand, float(off)
                    break
            if choice:
                break
        if choice is None:
            return "no_room_to_stand", None
        handle, stand, off = choice
        arm = stand - pivot
        radius = float(numpy.hypot(*arm))
        tangent = up * numpy.array([-arm[1], arm[0]]) / radius   # where the stand point moves as the leaf opens
        self.phase = "to_the_handle"
        way = way_to(shut, self.here, stand)
        if way is None:
            return "no_way_to_the_handle", off
        if self.follow(way, tolerance=0.05) != "arrived" and math.dist(self.here, stand) > 0.15:
            return "could_not_reach_the_handle", off
        # It backs away along the arc, so it faces against the way the stand point moves.
        if not self.face(math.atan2(-tangent[1], -tangent[0])):
            return "could_not_turn_to_the_handle", off
        m, d = self.model, self.data
        grip = m.equality(f"grip{n}").id
        leaf_body = m.body(f"leaf{n}").id
        point = numpy.array([*handle, self.case["floor"] + DOORS["handle_height_m"]])
        leaf_turn = d.xmat[leaf_body].reshape(3, 3)
        robot_turn = d.xmat[self.robot_body].reshape(3, 3)
        m.eq_data[grip][0:3] = leaf_turn.T @ (point - d.xpos[leaf_body])
        m.eq_data[grip][3:6] = robot_turn.T @ (point - d.xpos[self.robot_body])
        d.eq_active[grip] = 1
        self.phase = "pulling"
        self.grip = 1.0
        rate = DOORS["pull_rate_rad_s"]
        angles = []
        for _ in range(round(DOORS["pull_give_up_s"] / E.DT_S)):
            angles.append(self.angle(n))
            if angles[-1] >= DOORS["pull_to_deg"] or self.out_of_time():
                break
            if len(angles) > 15 and angles[-1] - angles[-16] < 1.0:
                break  # it has stopped turning
            if len(self.frames["scan"]) and self.frames["scan"][-1][AROUND].min() < self.robot["radius_m"] + DOORS["keep_behind_m"]:
                break  # its own scan sees something close beside or behind it: it stops before it touches
            self.step(-rate * radius, up * rate)
        d.eq_active[grip] = 0
        self.grip = 0.0
        self.hold(0.5)
        if self.angle(n) >= DOORS["pull_to_deg"] - 2:
            return "pulled_open", off
        return ("pulled_partly" if self.angle(n) >= DOORS["partly_open_deg"] else "pulled_a_little"), off


def drive_one(case: dict) -> tuple[dict, dict | None]:
    run = Drive(case)
    goal, way_kind = numpy.asarray(case["goal"]), case["way_kind"]
    doors, result, handled = [], None, set()
    for _ in range(MAX_DOORS + 1):
        way = way_to(SHARED["world_open"], run.here, goal)
        if way is None:
            result = "no_path"
            break
        ahead = [(n, side) for _, n, side in crossings(way, case["leaves"]) if run.angle(n) < P.OPENED_DEG]
        if way_kind == "automatic":
            def stop():
                for n in range(len(case["leaves"])):
                    middle = numpy.concatenate(case["leaves"][n]["meshes"])[:, :2].mean(axis=0)
                    if n not in run.opening and math.dist(run.here, middle) <= DOORS["automatic_m"]:
                        run.opening.add(n)
                        doors.append({"entity_id": case["leaves"][n]["entity_id"], "how": "opened_by_itself"})
                return False
            result = run.follow(way, stop=stop)
            break
        pull_side = [n for n, side in ahead if side == "pull" and n not in handled]
        for n, side in ahead:
            if side == "push" and n not in handled:
                handled.add(n)
                doors.append({"entity_id": case["leaves"][n]["entity_id"], "how": "pushed"})
        if not pull_side:
            result = run.follow(way)
            break
        n = pull_side[0]
        handled.add(n)
        record = {"entity_id": case["leaves"][n]["entity_id"]}
        doors.append(record)
        if way_kind == "opened":
            middle = numpy.concatenate(case["leaves"][n]["meshes"])[:, :2].mean(axis=0)
            reached = run.follow(way, stop=lambda: math.dist(run.here, middle) <= DOORS["somebody_sees_robot_m"])
            if reached != "stopped":
                result = reached
                record["how"] = "never_reached"
                break
            if not run.hold(DOORS["wait_for_somebody_s"]):
                result = "timed_out"
                break
            run.opening.add(n)
            run.hold(DOORS["door_opens_in_s"] + 0.5)
            record["how"] = "opened_by_somebody"
            continue
        record["how"], record["stood_off_m"] = run.pull(n)
        # Even a little: once round the edge, whatever the robot pushes it pushes open.
        if record["how"] in ("pulled_open", "pulled_partly", "pulled_a_little"):
            record["through"] = run.round_the_edge(n)
            if record["through"] != "arrived":
                result = "stopped_at_a_door"
                break
        else:
            result = "stopped_at_a_door"
            break
    else:
        result = "too_many_doors"
    if result == "arrived" and run.floor_lost():
        result = "off_floor"
    for record in doors:
        n = next(i for i, leaf in enumerate(case["leaves"]) if leaf["entity_id"] == record["entity_id"])
        record["widest_deg"] = round(run.angle(n), 1)
        record["open_at_the_end"] = run.angle(n) >= P.OPENED_DEG
    frames = {k: numpy.array(v, dtype=numpy.float32) for k, v in run.frames.items()}
    if not len(frames["state"]):
        run.record(0.0, 0.0)
        frames = {k: numpy.array(v, dtype=numpy.float32) for k, v in run.frames.items()}
    return ({"episode": case["episode"], "result": result, "frames": len(frames["state"]), "doors": doors,
             "walls_touched": {phase: sorted(case["names"][i] for i in who) for phase, who in run.walls.items()},
             "deepest_mm": {phase: round(depth * 1000, 1) for phase, depth in run.deepest.items()},
             "leaves_bumped": sorted(case["leaves"][n]["entity_id"] for n in run.leaf_hits)},
            frames)


def prepare(scene: Path, runs: Path, kind: str, episodes: int | None, blender: str | None):
    """The runs to drive, each with the leaves and the outline near its way, and what every worker shares."""
    report, records = E.read_runs(runs)
    digest = hashlib.sha256(scene.read_bytes()).hexdigest()
    if digest != report["scene_sha256"]:
        raise SystemExit(f"{scene} is not the scene these runs were made from")
    robot, floor = report["robot"], report["floor_m"]
    band = (E.STEP_OVER_M, robot["height_m"])
    with tempfile.TemporaryDirectory() as work:
        work = Path(work)
        tri_open, names, owner_open = E.triangles_of(scene, work / "open.npz", True, blender)
        tri_shut, _, owner_shut = E.triangles_of(scene, work / "shut.npz", False, blender)
        scene = P.blender_read(scene, work, blender)
    world_open = E.World(tri_open, owner_open, floor, robot)
    world_shut = E.World(tri_shut, owner_shut, floor, robot)
    info = json.loads(str(scene["info"]))
    leaf_bodies = {h["leaf"] for h in info["hinges"]}
    still = [i for i, s in enumerate(info["shapes"]) if s["body"] not in leaf_bodies]
    tri = numpy.concatenate([scene[f"p{i}"][scene[f"f{i}"]] for i in still])
    bodies = sorted({info["shapes"][i]["body"] for i in still})
    who = numpy.concatenate([numpy.full(len(scene[f"f{i}"]), bodies.index(info["shapes"][i]["body"])) for i in still])
    a, b, edge_owner = E._edges(tri, who, floor + band[0], floor + band[1])
    edge_names = [body.rsplit("/", 1)[-1] for body in bodies]
    leaves = [{**h, "meshes": [scene[f"p{i}"] for i, s in enumerate(info["shapes"]) if s["body"] == h["leaf"]]}
              for h in info["hinges"]]

    cases = []
    for record in records[:episodes]:
        if "file" not in record:
            continue
        start = numpy.load(runs / record["file"])["state"][0]
        goal = numpy.array(record["goal_m"])
        way = E.plan(world_open, start[:2].astype(float), goal)
        length = float(numpy.hypot(*numpy.diff(way, axis=0).T).sum())
        keep = P.near_way(a, b, way, P.CORRIDOR_M + 0.5)
        near = [leaf for leaf in leaves if min(math.dist(leaf["pivot"][:2], p) for p in way) <= P.CORRIDOR_M + 1.0]
        cases.append({"episode": record["episode"], "way_kind": kind, "robot": robot, "wider": 0.0, "floor": floor,
                      "band": band, "start": tuple(map(float, start[:3])), "goal": goal.tolist(), "grip": kind == "pull",
                      "a": a[keep], "b": b[keep], "owner": edge_owner[keep], "names": edge_names, "leaves": near,
                      "limit": math.ceil((length / robot["speed_m_s"] * 3 + 20) / E.DT_S) + round(60 * len(near) / E.DT_S)})
    shared = {"world_open": world_open, "world_shut": world_shut, "floor": P.FloorCells(world_open), "scan_a": a, "scan_b": b}
    return report, records, cases, shared


def share(shared):
    SHARED.update(shared)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("scene", type=Path)
    parser.add_argument("dataset", type=Path, help="the dataset folder, for the rooms a run passes")
    parser.add_argument("runs", type=Path, help="the recorded runs to start from")
    parser.add_argument("--way", choices=WAYS, required=True)
    parser.add_argument("-o", "--output", type=Path, required=True)
    parser.add_argument("--episodes", type=int)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--blender")
    args = parser.parse_args()
    if args.output.exists() and any(args.output.iterdir()):
        raise SystemExit(f"{args.output} is not empty")

    report, records, cases, shared = prepare(args.scene, args.runs, args.way, args.episodes, args.blender)
    spaces = [json.loads(line) for line in (args.dataset / "spaces.jsonl").read_text(encoding="utf-8").splitlines()]
    rooms = E.rooms_of({"spaces": spaces}, report["storey"])
    with ProcessPoolExecutor(max_workers=args.workers, initializer=share, initargs=(shared,)) as pool:
        done = list(pool.map(drive_one, cases))

    (args.output / "frames").mkdir(parents=True)
    by_episode = {r["episode"]: r for r in records}
    lines, counts, frames_total = [], {}, 0
    for case, (result, frames) in zip(cases, done):
        recorded = by_episode[case["episode"]]
        file = f"frames/{case['episode']:05d}.npz"
        numpy.savez_compressed(args.output / file, state=frames["state"], action=frames["action"], scan=frames["scan"],
                               goal=numpy.asarray(case["goal"], dtype=numpy.float32))
        passed: list[str] = []
        for x, y in frames["state"][:, :2]:
            room = next((r for r in ([passed[-1]] if passed else []) + sorted(rooms)
                         if E.contains(rooms[r]["footprint"]["loops_m"], x, y)), None)
            if room and (not passed or passed[-1] != room):
                passed.append(room)
        lines.append({"episode": case["episode"], "start_room": recorded["start_room"], "goal_room": recorded["goal_room"],
                      "goal_m": recorded["goal_m"], **result, "file": file, "rooms": passed,
                      "recorded_result": recorded["result"], "recorded_frames": recorded["frames"]})
        counts[result["result"]] = counts.get(result["result"], 0) + 1
        frames_total += result["frames"]
    ways = {}
    for line in lines:
        for door in line["doors"]:
            ways[door["how"]] = ways.get(door["how"], 0) + 1
    out = {**report, "generator": f"{report['generator']}; through_doors.py with MuJoCo {mujoco.__version__}",
           "episodes": len(lines), "results": counts, "frames": frames_total, "doors": f"shut; {args.way}",
           "door_handling": ways, "from_runs": args.runs.name,
           "state": [*report["state"], "gripping"], "action": [*report["action"], "grip"],
           "scan": {**report["scan"], "measured": f"outline that stands still, and the leaves by rays {SCAN_HEIGHT_M} m above the floor"},
           "assumed": [*report["assumed"][:1], "doors shut, without closer or latch", "the robot's weight and forces",
                       "how doors are opened: " + args.way],
           "assumed_values": {**P.ASSUMED, **DOORS},
           "ideal": ["the wheels are not simulated: the base cannot skid", "the grip is a joint the engine switches on",
                     "the robot knows where it is", "nothing else moves"]}
    out.pop("disturbance", None)
    (args.output / "report.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    (args.output / "episodes.jsonl").write_text("".join(json.dumps(line, ensure_ascii=False) + "\n" for line in lines),
                                                encoding="utf-8")
    print(json.dumps({"way": args.way, "runs": len(lines), "results": counts, "doors": ways, "frames": frames_total}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
