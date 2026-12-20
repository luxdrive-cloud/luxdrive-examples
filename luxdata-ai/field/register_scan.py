"""Find the rigid motion that lays a laser scan over the scene made from a BIM model. Runs inside Blender.

    blender --background --factory-startup --python register_scan.py -- model.npz scan.npz labels.json moved.json dx dy dz

dx dy dz is a first guess in metres, for instance the difference of the two extents. The motion has no scale: a scan that is
too large stays too large, and shows up as an error. Only points labelled wall, floor and ceiling take part. They are split
in two by a chequerboard of 1 m: one half finds the motion, the other half tells how well it fits.
"""
import json
import sys
from pathlib import Path

import mathutils
import numpy

sys.path.insert(0, str(Path(__file__).parent))
from compare_scan import shares, tree_of  # noqa: E402

USED = ("wall", "floor", "ceiling")


def small_turn(w):
    """The rotation matrix of a rotation vector."""
    angle = float(numpy.linalg.norm(w))
    return numpy.array(mathutils.Matrix.Rotation(angle, 3, mathutils.Vector(w))) if angle > 1e-12 else numpy.eye(3)


def nearest(tree, points, reach):
    found = [tree.find_nearest(mathutils.Vector(p), reach) for p in points.tolist()]
    good = numpy.array([f[0] is not None for f in found])
    place = numpy.array([f[0] if f[0] is not None else (0, 0, 0) for f in found], dtype=float)
    normal = numpy.array([f[1] if f[0] is not None else (0, 0, 0) for f in found], dtype=float)
    return good, place, normal


def register(tree, points, guess):
    turn, shift = numpy.eye(3), numpy.array(guess, dtype=float)
    for reach in [1.0] * 8 + [0.5] * 8 + [0.2] * 10 + [0.1] * 15:
        moved = points @ turn.T + shift
        good, place, normal = nearest(tree, moved, reach)
        p, q, n = moved[good], place[good], normal[good]
        middle = p.mean(axis=0)
        off = ((q - p) * n).sum(axis=1)
        rows = numpy.hstack([numpy.cross(p - middle, n), n])
        step = numpy.linalg.lstsq(rows, off, rcond=None)[0]
        bend = small_turn(step[:3])
        turn, shift = bend @ turn, bend @ (shift - middle) + middle + step[3:]
    matrix = numpy.eye(4)
    matrix[:3, :3], matrix[:3, 3] = turn, shift
    return matrix, float(numpy.linalg.norm(step[3:]))


if __name__ == "__main__":
    model, scan, labels, output, *guess = sys.argv[sys.argv.index("--") + 1:]
    setting, cloud = json.loads(Path(labels).read_text(encoding="utf-8")), numpy.load(scan)
    tree, random = tree_of(numpy.load(model, allow_pickle=False)["triangles"]), numpy.random.default_rng(0)
    points, label = cloud["points"].astype(float), cloud["label"]
    fit, test = [], []
    for number in (int(k) for k, name in setting["names"].items() if name in USED):
        mine = points[random.choice(numpy.flatnonzero(label == number), 16_000, replace=False)]
        half = numpy.floor(mine).astype(int).sum(axis=1) % 2 == 0
        fit.append(mine[half])
        test.append(mine[~half])
    fit, test = numpy.concatenate(fit), numpy.concatenate(test)
    matrix, last = register(tree, fit, [float(g) for g in guess])
    again, _ = register(tree, fit, [float(g) + d for g, d in zip(guess, (0.3, -0.3, 0.2))])
    moved = test @ matrix[:3, :3].T + matrix[:3, 3]
    away = numpy.array([d if d is not None else 2.0 for d in (tree.find_nearest(mathutils.Vector(p), 2.0)[3] for p in moved.tolist())])
    middle = points.mean(axis=0)
    apart = float(numpy.linalg.norm((matrix - again)[:3, :3] @ middle + (matrix - again)[:3, 3]))
    turned = numpy.degrees([numpy.arctan2(matrix[1, 0], matrix[0, 0]), numpy.arccos(min(1.0, matrix[2, 2]))])
    setting["matrix"] = matrix.tolist()
    setting["registration"] = {"used": USED, "other_half": shares(away), "turned_deg": round(float(turned[0]), 3), "tilted_deg": round(float(turned[1]), 3),
                               "last_step_mm": round(last * 1000, 3), "other_guess_ends_apart_mm": round(apart * 1000, 2)}
    Path(output).write_text(json.dumps(setting, indent=1) + "\n", encoding="utf-8", newline="\n")
    print("REGISTERED", matrix.round(4).tolist(), json.dumps(setting["registration"]))
