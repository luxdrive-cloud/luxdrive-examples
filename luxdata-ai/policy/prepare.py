"""Write one or more folders of runs as one LeRobotDataset for training, in the robot's own frame.

    python prepare.py <new folder> <folder of runs>=<triangles.npz> [...] [--grip countdown] [--repeat-doors 4]

Each folder of runs comes with its scene as scene_triangles.py writes it with the doors open, so that the way each run
followed can be planned again. The runs keep their own data; here the robot's position and heading leave the
observation, and the point of the way ahead and the goal are given as distances and directions from the robot (see
features.py). Runs without a grip get a grip of 0. Only runs that arrived
are written: the policy is to learn to arrive. The dataset is read back with LeRobot's reader and compared.
"""
import json
import sys
from importlib.metadata import version
from pathlib import Path

import numpy
from lerobot.datasets.lerobot_dataset import LeRobotDataset

import features as F

try:
    from luxdata import episodes as E
except ImportError:  # run from a checkout, without installing the converter
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "converter" / "src"))
    from luxdata import episodes as E


def runs_of(folder: Path):
    report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    records = [json.loads(line) for line in (folder / "episodes.jsonl").read_text(encoding="utf-8").splitlines()]
    return report, [r for r in records if r.get("file") and r["result"] == "arrived"]


def frames_of(folder: Path, record: dict, world, grip: str):
    run = numpy.load(folder / record["file"])
    goal = run["goal"]
    way = E.plan(world, run["state"][0][:2].astype(float), goal.astype(float))
    if way is None:
        raise SystemExit(f"{folder.name} run {record['episode']} arrived, yet no way is found again: wrong scene?")
    way = F.Way(way)
    seen = [F.frame(s, c, way, goal) for s, c in zip(run["state"], run["scan"])]
    return (numpy.stack([s for s, _ in seen]), numpy.stack([e for _, e in seen]),
            actions(run["action"], grip))


def actions(rows, grip: str) -> numpy.ndarray:
    act = numpy.stack([F.action(a) for a in rows])
    if grip == "countdown":
        act[:, 2] = F.countdown(act[:, 2])
    return act


def door_windows(grips, around: int = 20):
    """Every stretch in which the robot holds a handle, with `around` steps before and after."""
    held = numpy.flatnonzero(numpy.diff(numpy.concatenate([[0], (numpy.asarray(grips) > 0.5).astype(int), [0]])))
    return [(max(int(s) - around, 0), min(int(e) + around, len(grips))) for s, e in zip(held[::2], held[1::2])]


def main(output: Path, pairs: list[str], grip: str = "binary", repeat_doors: int = 0) -> None:
    if output.exists():
        raise SystemExit(f"{output} exists; give a new folder")
    folders = [Path(p.split("=", 1)[0]) for p in pairs]
    reports = [runs_of(f) for f in folders]
    worlds, scenes = [], {}
    for pair, (report, _) in zip(pairs, reports):
        scene = pair.split("=", 1)[1]
        if scene not in scenes:
            saved = numpy.load(scene, allow_pickle=False)
            scenes[scene] = E.World(saved["triangles"], saved["owner"], report["floor_m"], report["robot"])
        worlds.append(scenes[scene])
    beams = {r["scan"]["beams"] for r, _ in reports}
    rates = {r["dt_s"] for r, _ in reports}
    if len(beams) != 1 or len(rates) != 1:
        raise SystemExit("the folders differ in their scan or their rate")
    beams, dt = beams.pop(), rates.pop()

    def floats(names):
        return {"dtype": "float32", "shape": (len(names),), "names": list(names)}

    name = f"local/{output.name}"
    data = LeRobotDataset.create(repo_id=name, fps=round(1 / dt), root=output, robot_type="differential_drive_cylinder",
                                 use_videos=False, features={
                                     "observation.state": floats(F.STATE),
                                     "observation.environment_state": floats(F.environment_names(beams)),
                                     "action": floats(F.ACTION_COUNTDOWN if grip == "countdown" else F.ACTION),
                                 })
    written, expected = [], []
    for folder, (report, records), world in zip(folders, reports, worlds):
        for record in records:
            state, seen, act = frames_of(folder, record, world, grip)
            pieces = [(0, len(state), None)]
            # The stretches at a door again, so that the few steps that let go or stop weigh more.
            pieces += [(s, e, k) for s, e in door_windows(state[:, 2]) for k in range(repeat_doors)]
            for s, e, k in pieces:
                for i in range(s, e):
                    data.add_frame({"observation.state": state[i], "observation.environment_state": seen[i], "action": act[i],
                                    "task": "Drive to the goal."})
                data.save_episode()
                written.append({"from": folder.name, "episode": record["episode"], "frames": e - s,
                                **({} if k is None else {"door_stretch": [s, e], "copy": k + 1})})
                expected.append((state[s:e], seen[s:e], act[s:e]))
    data.finalize()
    (output / "luxdata.json").write_text(json.dumps({
        "lerobot": version("lerobot"), "frame": "the robot's own; see features.py", "goal_clip_m": F.GOAL_CLIP_M,
        "grip": grip, "door_stretches_repeated": repeat_doors,
        "from": [{"folder": f.name, "report": r} for f, (r, _) in zip(folders, reports)], "episodes": written,
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")

    back = LeRobotDataset(name, root=output)
    table = back.hf_dataset.with_format("numpy")[:]
    index = numpy.ravel(table["episode_index"])
    columns = [numpy.stack(table[k]) for k in ("observation.state", "observation.environment_state", "action")]
    for i, parts in enumerate(expected):
        rows = index == i
        if not all(numpy.array_equal(c[rows], p) for c, p in zip(columns, parts)):
            raise SystemExit(f"episode {i} does not read back as written")
    print(f"wrote {output}: {back.num_episodes} runs, {back.num_frames} frames from "
          + ", ".join(f"{f.name} ({len(r)})" for f, (_, r) in zip(folders, reports))
          + f"; read back unchanged with lerobot {version('lerobot')}")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("output", type=Path)
    parser.add_argument("runs", nargs="+", help="<folder of runs>=<triangles.npz>")
    parser.add_argument("--grip", choices=("binary", "countdown"), default="binary", help="see features.ACTION_COUNTDOWN")
    parser.add_argument("--repeat-doors", type=int, default=0, help="add every stretch at a door this many times more")
    args = parser.parse_args()
    if not all("=" in a for a in args.runs):
        raise SystemExit(__doc__)
    main(args.output, args.runs, args.grip, args.repeat_doors)
