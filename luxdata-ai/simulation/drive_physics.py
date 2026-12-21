"""Drive the recorded runs of a scene again, this time inside MuJoCo, and say what changed.

    python drive_physics.py scene.usdc runs/ep_bare --doors open --report open.json
    python drive_physics.py scene.usdc runs/ep_bare --doors shut --report shut.json

`luxdata episodes` moved its robot by speeds alone. Here the same robot (an upright cylinder) is a body with a weight,
pushed by limited forces towards the speeds the same steering rule asks for, and it meets what stands in its way
instead of the run ending. Every run starts where the recorded one started, heads for the same goal along the same
planned way, and the steering rule reads where the robot is from the engine.

--doors open: the doors stand open to their limit, as in the recorded runs; a comparison of the two ways of moving.
--doors shut: every hinged leaf is shut and free to turn on its hinge, with nothing holding it. The robot can only push.
--wider 0.15 is the control: a robot wider than the one the way was planned for must touch walls.

Walls and everything else that stands still are the outline the recorded runs were judged against, between the
floor and the robot's top, made into plates 4 mm thick. Only what lies within 1.5 m of the planned way goes in.
The wheels are not simulated. Exit code 1 means the scene is not the one the runs were made from.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import subprocess
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import mujoco
import numpy

try:
    from luxdata import episodes as E
    from luxdata.scene import find_blender
except ImportError:  # run from a checkout, without installing the converter
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "converter" / "src"))
    from luxdata import episodes as E
    from luxdata.scene import find_blender

TIMESTEP_S = 0.002
CORRIDOR_M = 1.5
PLATE_M = 0.004
OPENED_DEG = 60.0
LEAF_GROUP = 1  # the leaves' geoms, so that a scan can look for them alone
# Assumed values: none of them is a measurement of a real robot or door.
ASSUMED = {
    "robot_mass_kg": 40.0,
    "push_force_n": 100.0,       # the most the base can push with, each way along the floor
    "turn_torque_nm": 20.0,
    "speed_gain_s": 0.05,        # how quickly the base takes up a new speed
    "leaf_density_kg_m3": "as the scene gives it",
    "leaf_damping_nm_s_rad": 2.0,
}


def blender_read(scene: Path, work: Path, blender: str | None) -> dict:
    """The scene's still shapes and its hinged leaves, read with read_scene.py in Blender."""
    out = work / "scene.npz"
    run = subprocess.run([find_blender(blender), "--background", "--factory-startup", "--python-exit-code", "1", "--python",
                          str(Path(__file__).with_name("read_scene.py")), "--", str(scene), str(out)],
                         capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
    if run.returncode != 0 or not out.is_file():
        print(run.stdout[-2000:], run.stderr[-2000:], file=sys.stderr)
        raise SystemExit("Blender could not read the scene; its output is above")
    return dict(numpy.load(out, allow_pickle=False))


def near_way(a, b, way, reach):
    """Edges whose box comes within `reach` of a point of the way."""
    low, high = numpy.minimum(a, b) - reach, numpy.maximum(a, b) + reach
    keep = numpy.zeros(len(a), dtype=bool)
    for point in way:
        keep |= ((low <= point) & (point <= high)).all(axis=1)
    return numpy.flatnonzero(keep)


def build(case: dict):
    """One MuJoCo model for one run: the plates near its way, the leaves near it, and the robot."""
    robot, floor, band = case["robot"], case["floor"], case["band"]
    spec = mujoco.MjSpec()
    spec.option.timestep = TIMESTEP_S
    spec.option.integrator = mujoco.mjtIntegrator.mjINT_IMPLICITFAST
    spec.option.gravity = [0, 0, 0]  # the robot moves in the plane; the leaves turn about upright axes
    low, high = floor + band[0], floor + band[1]
    plates = {}
    for k, (p, q, who) in enumerate(zip(case["a"], case["b"], case["owner"])):
        middle, along = (p + q) / 2, q - p
        name = f"w{k}"
        plates[name] = int(who)
        spec.worldbody.add_geom(name=name, type=mujoco.mjtGeom.mjGEOM_BOX,
                                size=[numpy.hypot(*along) / 2 + PLATE_M / 2, PLATE_M / 2, (high - low) / 2],
                                pos=[middle[0], middle[1], (low + high) / 2],
                                # the compiler reads angles in degrees, as for the hinge limits
                                euler=[0, 0, math.degrees(math.atan2(along[1], along[0]))], contype=2, conaffinity=1)
    leaves = {}
    for n, leaf in enumerate(case["leaves"]):
        body = spec.worldbody.add_body(name=f"leaf{n}", pos=leaf["pivot"])
        body.add_joint(name=f"hinge{n}", type=mujoco.mjtJoint.mjJNT_HINGE, axis=leaf["axis"], limited=True,
                       range=[leaf["lower_deg"], leaf["upper_deg"]], damping=ASSUMED["leaf_damping_nm_s_rad"])
        for m, points in enumerate(leaf["meshes"]):
            spec.add_mesh(name=f"leaf{n}_{m}", uservert=(points - leaf["pivot"]).reshape(-1),
                          inertia=mujoco.mjtMeshInertia.mjMESH_INERTIA_CONVEX)
            body.add_geom(name=f"leaf{n}_{m}", type=mujoco.mjtGeom.mjGEOM_MESH, meshname=f"leaf{n}_{m}",
                          density=leaf["density"], contype=2, conaffinity=1, group=LEAF_GROUP)
        leaves[f"leaf{n}"] = leaf["entity_id"]
    x, y, yaw = case["start"]
    base = spec.worldbody.add_body(name="robot", pos=[0, 0, floor + robot["height_m"] / 2 + 0.01])
    for name, kind, axis in (("x", mujoco.mjtJoint.mjJNT_SLIDE, [1, 0, 0]), ("y", mujoco.mjtJoint.mjJNT_SLIDE, [0, 1, 0]),
                             ("yaw", mujoco.mjtJoint.mjJNT_HINGE, [0, 0, 1])):
        base.add_joint(name=name, type=kind, axis=axis)
    radius, half = robot["radius_m"] + case["wider"], robot["height_m"] / 2
    base.add_geom(name="robot", type=mujoco.mjtGeom.mjGEOM_CYLINDER, size=[radius, half, 0], contype=1, conaffinity=2,
                  mass=ASSUMED["robot_mass_kg"])
    mass, inertia = ASSUMED["robot_mass_kg"], ASSUMED["robot_mass_kg"] * radius ** 2 / 2
    for name, gain, limit in (("x", mass, ASSUMED["push_force_n"]), ("y", mass, ASSUMED["push_force_n"]),
                              ("yaw", inertia, ASSUMED["turn_torque_nm"])):
        actuator = spec.add_actuator(name=name, target=name, trntype=mujoco.mjtTrn.mjTRN_JOINT)
        actuator.set_to_velocity(kv=gain / ASSUMED["speed_gain_s"])
        actuator.forcelimited, actuator.forcerange = True, [-limit, limit]
    if case.get("grip"):
        # One hold per leaf, off until the robot grips that leaf: a ball joint, so the robot can turn about the handle.
        for n in range(len(case["leaves"])):
            spec.add_equality(name=f"grip{n}", type=mujoco.mjtEq.mjEQ_CONNECT, objtype=mujoco.mjtObj.mjOBJ_BODY,
                              name1=f"leaf{n}", name2="robot", active=False)
    model = spec.compile()
    data = mujoco.MjData(model)
    data.qpos[model.joint("x").qposadr[0]], data.qpos[model.joint("y").qposadr[0]] = x, y
    data.qpos[model.joint("yaw").qposadr[0]] = yaw
    mujoco.mj_forward(model, data)
    return model, data, plates, leaves


def drive(case: dict) -> dict:
    model, data, plates, leaves = build(case)
    robot, way, goal = case["robot"], numpy.asarray(case["way"]), numpy.asarray(case["way"][-1])
    qx, qy, qyaw = (model.joint(n).qposadr[0] for n in ("x", "y", "yaw"))
    vx, vy, vyaw = (model.joint(n).dofadr[0] for n in ("x", "y", "yaw"))
    robot_geom = model.geom("robot").id
    hinge = {f"leaf{n}": model.joint(f"hinge{n}").qposadr[0] for n in range(len(case["leaves"]))}
    widest = {name: 0.0 for name in hinge}
    length = float(numpy.hypot(*numpy.diff(way, axis=0).T).sum())
    limit = math.ceil((length / robot["speed_m_s"] * 3 + 20) / E.DT_S)
    substeps = round(E.DT_S / TIMESTEP_S)
    v = w = 0.0
    at, result, states, actions = 0, "timed_out", [], []
    walls, deepest, off_floor = set(), 0.0, False
    first_met = {}  # leaf -> where the robot stood when it first touched it
    for _ in range(limit):
        x, y, yaw = data.qpos[qx], data.qpos[qy], data.qpos[qyaw]
        here = numpy.array([x, y])
        heading = numpy.array([math.cos(yaw), math.sin(yaw)])
        states.append((x, y, (yaw + math.pi) % (2 * math.pi) - math.pi, data.qvel[vx] * heading[0] + data.qvel[vy] * heading[1],
                       data.qvel[vyaw]))
        cell = case["world_cell"](x, y)
        if cell is None:
            off_floor, result = True, "off_floor"
            actions.append((0.0, 0.0))
            break
        if math.dist(here, goal) <= E.NEAR_GOAL_M:
            result = "arrived"
            actions.append((0.0, 0.0))
            break
        at, wanted_v, wanted_w = E.steer(way, at, here, yaw, robot)
        actions.append((wanted_v, wanted_w))
        v += max(-robot["accel_m_s2"] * E.DT_S, min(robot["accel_m_s2"] * E.DT_S, wanted_v - v))
        w += max(-robot["turn_accel_rad_s2"] * E.DT_S, min(robot["turn_accel_rad_s2"] * E.DT_S, wanted_w - w))
        for _ in range(substeps):
            turn = data.qpos[qyaw]
            data.ctrl[0], data.ctrl[1], data.ctrl[2] = v * math.cos(turn), v * math.sin(turn), w
            mujoco.mj_step(model, data)
            for contact in data.contact[:data.ncon]:
                if robot_geom not in contact.geom:
                    continue
                other = model.geom(contact.geom[0] if contact.geom[1] == robot_geom else contact.geom[1]).name
                if other in plates:
                    walls.add(plates[other])
                    deepest = max(deepest, -contact.dist)
                else:
                    first_met.setdefault(other.split("_")[0], (data.qpos[qx], data.qpos[qy]))
            for name, address in hinge.items():
                widest[name] = max(widest[name], abs(math.degrees(data.qpos[address])))
    states = numpy.array(states)
    recorded = case["recorded"]
    gap = numpy.hypot(*(states[:, None, :2] - recorded[None, :, :2]).transpose(2, 0, 1)).min(axis=1)
    return {
        "episode": case["episode"], "recorded_result": case["recorded_result"], "recorded_frames": len(recorded),
        "result": result, "frames": len(states),
        "walls_touched": sorted(case["names"][i] for i in walls), "deepest_mm": round(deepest * 1000, 1),
        "away_from_recorded_m": {"mean": round(float(gap.mean()), 3), "max": round(float(gap.max()), 3)},
        "leaves": [{"entity_id": leaves[n], "side": side_of(case["leaves"][int(n[4:])], first_met[n]),
                    "first_touched_at_m": [round(float(v), 3) for v in first_met[n]],
                    "widest_deg": round(widest[n], 1), "opened": widest[n] >= OPENED_DEG} for n in sorted(first_met)],
        "off_floor": off_floor,
    }


def side_of(leaf: dict, where) -> str:
    """'push' when the robot came from the side the leaf swings away from, 'pull' when from the side it swings into.

    The side is the one the shut leaf first moves towards when it opens: across its face, not towards where it ends up.
    """
    points = numpy.concatenate(leaf["meshes"])
    centre, pivot = points.mean(axis=0), numpy.asarray(leaf["pivot"])
    axis = numpy.asarray(leaf["axis"], dtype=float)
    towards = numpy.cross(axis, centre - pivot)[:2]
    return "pull" if (numpy.asarray(where) - centre[:2]) @ towards > 0 else "push"


class FloorCells:
    """Picklable stand-in for the world's floor test: None when a point is off the floor."""

    def __init__(self, world):
        self.low, self.has_floor = world.low, world.has_floor

    def __call__(self, x, y):
        i, j = int((x - self.low[0]) // E.CELL_M), int((y - self.low[1]) // E.CELL_M)
        if 0 <= i < self.has_floor.shape[0] and 0 <= j < self.has_floor.shape[1] and self.has_floor[i, j]:
            return i, j
        return None


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("scene", type=Path, help="the .usdc the runs were made from")
    parser.add_argument("runs", type=Path, help="a folder written by luxdata episodes")
    parser.add_argument("--doors", choices=("open", "shut"), required=True)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--episodes", type=int, help="only the first N runs")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--wider", type=float, default=0.0, metavar="M",
                        help="control: make the robot this much wider than the one the way was planned for; it must then touch walls")
    parser.add_argument("--blender")
    args = parser.parse_args()

    report, records = E.read_runs(args.runs)
    digest = hashlib.sha256(args.scene.read_bytes()).hexdigest()
    if digest != report["scene_sha256"]:
        print(f"{args.scene} is not the scene these runs were made from", file=sys.stderr)
        return 1
    robot, floor = report["robot"], report["floor_m"]
    band = (E.STEP_OVER_M, robot["height_m"])
    with tempfile.TemporaryDirectory() as work:
        work = Path(work)
        triangles, names, owner = E.triangles_of(args.scene, work / "open.npz", True, args.blender)
        world = E.World(triangles, owner, floor, robot)
        if args.doors == "shut":
            scene = blender_read(args.scene, work, args.blender)
    if args.doors == "shut":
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
    else:
        a, b, edge_owner, edge_names, leaves = world.a, world.b, world.owner, names, []

    cases, skipped = [], []
    for record in records[:args.episodes]:
        if "file" not in record:
            skipped.append(record["episode"])
            continue
        frames = numpy.load(args.runs / record["file"])
        start = frames["state"][0]
        way = E.plan(world, start[:2].astype(float), numpy.array(record["goal_m"]))
        # The same way and the same steering, moved by speeds alone, must give the recorded run back.
        again = E.drive(world, way, float(start[2]), numpy.random.default_rng(0))
        # The start is stored in single precision, which can tip a turn one control step earlier or later on the way, so
        # the run must end the same way, as long, and at the same place.
        if (again["result"] != record["result"] or len(again["state"]) != len(frames["state"])
                or numpy.hypot(*(again["state"][-1, :2] - frames["state"][-1, :2])) > 0.01):
            raise SystemExit(f"run {record['episode']} does not come out as recorded; the planner or the scene differ")
        keep = near_way(a, b, way, CORRIDOR_M)
        cases.append({"episode": record["episode"], "recorded_result": record["result"], "recorded": frames["state"],
                      "robot": robot, "wider": args.wider, "floor": floor, "band": band, "way": way.tolist(), "start": tuple(map(float, start[:3])),
                      "a": a[keep], "b": b[keep], "owner": edge_owner[keep], "names": edge_names,
                      "leaves": [leaf for leaf in leaves
                                 if min(math.dist(leaf["pivot"][:2], p) for p in way) <= CORRIDOR_M + 1.0],
                      "world_cell": FloorCells(world)})
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        results = list(pool.map(drive, cases))

    counts = {}
    for r in results:
        counts[r["result"]] = counts.get(r["result"], 0) + 1
    touched_walls = sum(bool(r["walls_touched"]) for r in results)
    summary = {
        "mujoco": mujoco.__version__, "scene_sha256": digest, "runs": str(args.runs.name), "doors": args.doors,
        "replayed": len(results), "not_replayed_no_path": skipped,
        "recorded_arrived": sum(r["recorded_result"] == "arrived" for r in results), "results": counts,
        "runs_touching_a_wall": touched_walls,
        "away_from_recorded_m": {"mean_of_means": round(float(numpy.mean([r["away_from_recorded_m"]["mean"] for r in results])), 3),
                                 "largest": max(r["away_from_recorded_m"]["max"] for r in results)},
        "timestep_s": TIMESTEP_S, "control_step_s": E.DT_S, "corridor_m": CORRIDOR_M, "plate_m": PLATE_M,
        "assumed": ASSUMED, "robot": robot, "wider_m": args.wider,
    }
    if args.doors == "shut":
        met = [leaf for r in results for leaf in r["leaves"]]
        summary["leaves"] = {
            "different_leaves_touched": len({leaf["entity_id"] for leaf in met}),
            "met_from_push_side": sum(leaf["side"] == "push" for leaf in met),
            "opened_from_push_side": sum(leaf["side"] == "push" and leaf["opened"] for leaf in met),
            "met_from_pull_side": sum(leaf["side"] == "pull" for leaf in met),
            "opened_from_pull_side": sum(leaf["side"] == "pull" and leaf["opened"] for leaf in met),
        }
        summary["stopped_at_a_leaf"] = sum(r["result"] != "arrived" and any(not leaf["opened"] for leaf in r["leaves"]) for r in results)
    print(json.dumps(summary, indent=2))
    if args.report:
        args.report.write_text(json.dumps({"summary": summary, "runs": results}, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
