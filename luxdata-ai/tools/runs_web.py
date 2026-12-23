"""Recorded runs as one small JSON file a web viewer can play: where the robot was, when, and where it was going.

    python runs_web.py RUN_DIR SPACES_JSONL -o runs.json [--label "..."] [--tolerance 0.05]

RUN_DIR is a `run-episodes` folder (report.json, episodes.jsonl, frames/NNNNN.npz); SPACES_JSONL is the dataset's
spaces.jsonl, for storey heights and room names. Positions stay in the dataset's `map` frame (metres, Z up), so a
viewer that shows the same IFC model in world coordinates needs no offset. Each track keeps the frames a straight
line through its neighbours cannot stand in for (Douglas-Peucker on x, y and heading, then more frames where the
robot changed speed), so playback evenly in time stays within --tolerance metres of the recording; a run that never moved is left out.
"""
import argparse
import json
from pathlib import Path

import numpy

YAW_M = 0.3  # a radian of turning on the spot weighs as much as 0.3 m of driving


def simplify(points, tolerance):
    """Indices of the points to keep (always the first and last), iterative Douglas-Peucker."""
    keep = {0, len(points) - 1}
    stack = [(0, len(points) - 1)]
    while stack:
        a, b = stack.pop()
        if b - a < 2:
            continue
        p, q = points[a], points[b]
        span = q - p
        length = float(numpy.dot(span, span))
        inner = points[a + 1:b]
        if length == 0.0:
            dist = numpy.linalg.norm(inner - p, axis=1)
        else:
            t = numpy.clip((inner - p) @ span / length, 0.0, 1.0)
            dist = numpy.linalg.norm(inner - (p + t[:, None] * span), axis=1)
        i = int(numpy.argmax(dist))
        if dist[i] > tolerance:
            keep.add(a + 1 + i)
            stack += [(a, a + 1 + i), (a + 1 + i, b)]
    return sorted(keep)


def playback_error(state, kept, dt):
    """Per frame, the distance (m) between the recording and playback that moves straight and evenly in time
    through the kept frames."""
    times = numpy.arange(len(state)) * dt
    kt = times[kept]
    x = numpy.interp(times, kt, state[kept, 0])
    y = numpy.interp(times, kt, state[kept, 1])
    return numpy.hypot(x - state[:, 0], y - state[:, 1])


def refine(state, kept, dt, tolerance):
    """Douglas-Peucker keeps the shape, not the timing: the robot speeds up and slows down along a straight line.
    Add the frame playback misses most until playback in time stays within the tolerance."""
    kept = list(kept)
    while True:
        error = playback_error(state, kept, dt)
        i = int(numpy.argmax(error))
        if error[i] <= tolerance:
            return kept, float(error.max())
        kept = sorted(set(kept) | {i})


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("run", type=Path)
    parser.add_argument("spaces", type=Path)
    parser.add_argument("-o", "--output", type=Path, required=True)
    parser.add_argument("--label", default="")
    parser.add_argument("--tolerance", type=float, default=0.05)
    args = parser.parse_args()

    report = json.loads((args.run / "report.json").read_text(encoding="utf-8"))
    spaces = {s["space_id"]: s for s in map(json.loads, args.spaces.read_text(encoding="utf-8").splitlines()) if s}
    storey = spaces[report["storey"]]
    dt = float(report["dt_s"])

    def room(space_id):
        s = spaces.get(space_id, {})
        return {"id": space_id, "name": s.get("long_name") or s.get("name") or ""}

    tracks, worst = [], 0.0
    for line in (args.run / "episodes.jsonl").read_text(encoding="utf-8").splitlines():
        episode = json.loads(line)
        if not episode.get("file") or episode.get("frames", 0) < 2:
            continue
        state = numpy.load(args.run / episode["file"])["state"].astype(numpy.float64)
        if float(numpy.hypot(*(state[:, :2].max(axis=0) - state[:, :2].min(axis=0)))) < 0.05:
            continue
        yaw = numpy.unwrap(state[:, 2])
        kept = simplify(numpy.column_stack([state[:, 0], state[:, 1], yaw * YAW_M]), args.tolerance)
        kept, error = refine(state, kept, dt, args.tolerance)
        worst = max(worst, error)
        tracks.append({
            "episode": episode["episode"],
            "result": episode["result"],
            "start": room(episode["start_room"]),
            "goal": room(episode["goal_room"]),
            "goal_m": [round(float(v), 3) for v in episode["goal_m"]],
            "rooms": [room(r) for r in episode.get("rooms", [])],
            "seconds": round((len(state) - 1) * dt, 1),
            "length_m": round(float(numpy.hypot(*numpy.diff(state[:, :2], axis=0).T).sum()), 2),
            # t (s), x (m), y (m), heading (rad, unwrapped so a viewer can interpolate it)
            "track": [[round(i * dt, 1), round(float(state[i, 0]), 3), round(float(state[i, 1]), 3), round(float(yaw[i]), 3)] for i in kept],
        })

    out = {
        "format": "luxdata-runs-web",
        "version": 1,
        "dataset_id": report["dataset_id"],
        "frame": "map",
        "units": {"length": "m", "angle": "rad", "time": "s"},
        "storey": {"id": storey["space_id"], "name": storey.get("long_name") or storey.get("name"),
                   "elevation_m": storey["elevation_m"]["value"], "floor_m": report.get("floor_m")},
        "robot": {"radius_m": report["robot"]["radius_m"], "height_m": report["robot"]["height_m"]},
        "source": {"label": args.label, "run": args.run.name, "generator": report["generator"], "seed": report["seed"],
                   "split": report["split"], "results": report["results"], "tolerance_m": args.tolerance},
        "runs": tracks,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    points = sum(len(t["track"]) for t in tracks)
    print(json.dumps({"runs": len(tracks), "points": points, "worst_m": round(worst, 3), "bytes": args.output.stat().st_size,
                      "results": {r: sum(t["result"] == r for t in tracks) for r in {t["result"] for t in tracks}}}))
    if worst > args.tolerance + 1e-9:
        raise SystemExit(f"playback strays {worst:.3f} m from the recording")


if __name__ == "__main__":
    main()
