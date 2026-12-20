"""Open and shut every hinged door of an exported scene in MuJoCo, and say which ones do not get there.

    blender --background --python read_scene.py -- e01.usdc e01.npz
    python open_doors.py e01.npz [--report doors.json] [--block]

Each leaf is pushed open by a torque, then shut by the opposite one, among everything near it. MuJoCo turns every mesh
into its convex hull, which would fill the doorways, so each nearby triangle of what stands still becomes a thin
plate behind its own surface. As in the scene, a leaf does not collide with its own frame.

--block is the control: it puts a post in the way of each leaf at about half its range. Every leaf must then stop early.
Exit code 1 means a leaf did not open fully, or did not shut again.
"""
import argparse
import json
import math
import sys
from pathlib import Path

import mujoco
import numpy

PLATE_M = 0.002
SECONDS = 4.0         # for each way; reaching the end takes about one second
ANGULAR_ACCELERATION = 2.0  # rad/s2 at the start, whatever the leaf weighs
REACHED_DEG = 2.0


def plates(points, faces, centre, reach, low, high):
    """The triangles a leaf could meet, each as a thin prism behind its surface."""
    for corners in points[faces]:
        if corners[:, 2].max() < low or corners[:, 2].min() > high:
            continue
        nearest = numpy.clip(centre[:2], corners[:, :2].min(0), corners[:, :2].max(0))
        if numpy.hypot(*(nearest - centre[:2])) > reach:
            continue
        normal = numpy.cross(corners[1] - corners[0], corners[2] - corners[0])
        if numpy.linalg.norm(normal) < 1e-9:
            continue
        yield numpy.vstack([corners, corners - normal / numpy.linalg.norm(normal) * PLATE_M])


def try_leaf(data, info, hinge, block=False):
    pivot, axis = numpy.array(hinge["pivot"]), numpy.array(hinge["axis"])
    index = next(i for i, s in enumerate(info["shapes"]) if s["body"] == hinge["leaf"])
    leaf = data[f"p{index}"] - pivot
    reach, low, high = numpy.hypot(leaf[:, 0], leaf[:, 1]).max(), leaf[:, 2].min(), leaf[:, 2].max()

    spec = mujoco.MjSpec()
    spec.option.timestep = 0.002
    spec.option.integrator = mujoco.mjtIntegrator.mjINT_IMPLICITFAST
    body = spec.worldbody.add_body(name="leaf")
    body.add_joint(name="hinge", type=mujoco.mjtJoint.mjJNT_HINGE, axis=axis, limited=True,
                   range=[hinge["lower_deg"], hinge["upper_deg"]])

    def add(parent, name, vertices, **how):
        spec.add_mesh(name=name, uservert=numpy.asarray(vertices).reshape(-1),
                      inertia=mujoco.mjtMeshInertia.mjMESH_INERTIA_CONVEX)
        parent.add_geom(name=name, type=mujoco.mjtGeom.mjGEOM_MESH, meshname=name, **how)

    add(body, "leaf", leaf, density=hinge["density"], contype=1, conaffinity=2)
    owners = {}
    for i, shape in enumerate(info["shapes"]):
        if shape["body"] in (hinge["door"], hinge["leaf"]):
            continue
        for n, plate in enumerate(plates(data[f"p{i}"] - pivot, data[f"f{i}"], numpy.zeros(3), reach, low, high)):
            owners[f"s{i}_{n}"] = shape["body"]
            add(spec.worldbody, f"s{i}_{n}", plate, contype=2, conaffinity=1)
    if block:
        far = leaf[numpy.hypot(leaf[:, 0], leaf[:, 1]).argmax()]
        turn = math.radians((hinge["lower_deg"] + hinge["upper_deg"]) / 2) * numpy.sign(axis[2])
        x, y = far[0] * math.cos(turn) - far[1] * math.sin(turn), far[0] * math.sin(turn) + far[1] * math.cos(turn)
        owners["post"] = "post"
        spec.worldbody.add_geom(name="post", type=mujoco.mjtGeom.mjGEOM_CYLINDER, size=[0.03, 0.5, 0],
                                pos=[x * 0.8, y * 0.8, (low + high) / 2], contype=2, conaffinity=1)
    model = spec.compile()
    state = mujoco.MjData(model)
    mujoco.mj_forward(model, state)
    mass_matrix = numpy.zeros((model.nv, model.nv))
    mujoco.mj_fullM(model, state, mass_matrix)
    torque = ANGULAR_ACCELERATION * mass_matrix[0, 0]

    def push(direction):
        touched = set()
        for _ in range(round(SECONDS / model.opt.timestep)):
            # A little drag keeps the speed human; it does not change where the leaf ends.
            state.qfrc_applied[0] = direction * torque - torque * state.qvel[0]
            mujoco.mj_step(model, state)
            for contact in state.contact[:state.ncon]:
                for geom in contact.geom:
                    name = model.geom(geom).name
                    if name in owners:
                        touched.add(owners[name])
        return round(math.degrees(state.qpos[0]), 1), sorted(touched)

    opened, met_opening = push(1)
    shut, met_shutting = push(-1)
    return {"entity_id": hinge["entity_id"], "leaf": hinge["leaf"], "range_deg": [hinge["lower_deg"], hinge["upper_deg"]],
            "mass_kg": round(float(model.body("leaf").mass[0]), 1), "plates_nearby": len(owners),
            "opened_to_deg": opened, "touched_while_opening": met_opening,
            "shut_to_deg": shut, "touched_while_shutting": met_shutting,
            "opens": opened >= hinge["upper_deg"] - REACHED_DEG, "shuts": shut <= hinge["lower_deg"] + REACHED_DEG}


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("scene", help="the .npz written by read_scene.py")
    parser.add_argument("--report", type=Path)
    parser.add_argument("--block", action="store_true", help="control: put a post in the way of every leaf")
    args = parser.parse_args()
    data = dict(numpy.load(args.scene, allow_pickle=False))
    info = json.loads(str(data["info"]))
    results = [try_leaf(data, info, hinge, args.block) for hinge in info["hinges"]]
    for r in results:
        if not (r["opens"] and r["shuts"]):
            print(f"{r['leaf']}: opened to {r['opened_to_deg']}, shut to {r['shut_to_deg']} degrees; "
                  f"touched {', '.join(r['touched_while_opening'] + r['touched_while_shutting']) or 'nothing'}")
    opened, shut = sum(r["opens"] for r in results), sum(r["shuts"] for r in results)
    print(f"MuJoCo {mujoco.__version__}: {opened} of {len(results)} leaves opened fully, {shut} shut again")
    if args.report:
        args.report.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if opened == shut == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
