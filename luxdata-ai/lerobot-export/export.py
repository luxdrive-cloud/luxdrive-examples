"""Write the runs of `luxdata run-episodes` as a LeRobotDataset and read it back with LeRobot's own reader.

    python export.py <folder of runs> <new folder>

One folder of runs is one split, and becomes one dataset. Nothing is sent to the Hugging Face Hub.
"""
import json
import sys
from importlib.metadata import version
from pathlib import Path

import numpy
from lerobot.datasets.lerobot_dataset import LeRobotDataset


def read(folder: Path):
    report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    records = [json.loads(line) for line in (folder / "episodes.jsonl").read_text(encoding="utf-8").splitlines()]
    return report, [r for r in records if r["frames"]]


def write(folder: Path, output: Path, name: str) -> int:
    report, records = read(folder)
    if not records:
        raise SystemExit("no run in this folder has frames")
    beams = report["scan"]["beams"]

    def floats(names):
        return {"dtype": "float32", "shape": (len(names),), "names": list(names)}

    data = LeRobotDataset.create(
        repo_id=name, fps=round(1 / report["dt_s"]), root=output, robot_type="differential_drive_cylinder", use_videos=False,
        features={
            "observation.state": floats(report["state"]),
            "observation.environment_state": floats([f"scan_{i}_m" for i in range(beams)] + ["goal_x_m", "goal_y_m"]),
            "action": floats(report["action"]),
            "next.done": {"dtype": "bool", "shape": (1,), "names": None},
            "next.success": {"dtype": "bool", "shape": (1,), "names": None},
        })
    for record in records:
        run = numpy.load(folder / record["file"])
        last = len(run["state"]) - 1
        for i in range(last + 1):
            data.add_frame({
                "observation.state": run["state"][i],
                "observation.environment_state": numpy.concatenate([run["scan"][i], run["goal"]]),
                "action": run["action"][i],
                "next.done": numpy.array([i == last]),
                "next.success": numpy.array([i == last and record["result"] == "arrived"]),
                "task": "Drive to the goal.",
            })
        data.save_episode()
    data.finalize()
    # What LeRobot has no field for: where the runs came from, and what was left out.
    (output / "luxdata.json").write_text(json.dumps({
        "lerobot": version("lerobot"), "runs": report,
        "episodes": [{"episode_index": i, **{k: r[k] for k in ("episode", "start_room", "goal_room", "result", "rooms")}} for i, r in enumerate(records)],
        "left_out": "runs without a path have no frames and are only counted in runs.results",
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return len(records)


def check(folder: Path, output: Path, name: str) -> tuple[int, int]:
    """Open the written dataset afresh and compare every value with the runs it came from."""
    report, records = read(folder)
    data = LeRobotDataset(name, root=output)
    if data.num_episodes != len(records) or data.num_frames != sum(r["frames"] for r in records):
        raise SystemExit(f"read back {data.num_episodes} runs and {data.num_frames} frames, not what was written")
    table = data.hf_dataset.with_format("numpy")[:]
    episode, frame = numpy.ravel(table["episode_index"]), numpy.ravel(table["frame_index"])
    state, seen, action = (numpy.stack(table[k]) for k in ("observation.state", "observation.environment_state", "action"))
    done, success = (numpy.ravel(table[k]).astype(bool) for k in ("next.done", "next.success"))
    if not numpy.allclose(numpy.ravel(table["timestamp"]), frame * report["dt_s"], atol=1e-4):
        raise SystemExit("the times of the frames are wrong")
    for i, record in enumerate(records):
        run, rows = numpy.load(folder / record["file"]), episode == i
        goal = numpy.repeat(run["goal"][None], rows.sum(), axis=0)
        ends = numpy.arange(len(run["state"])) == len(run["state"]) - 1
        same = (numpy.array_equal(state[rows], run["state"]) and numpy.array_equal(action[rows], run["action"])
                and numpy.array_equal(seen[rows], numpy.hstack([run["scan"], goal])) and numpy.array_equal(done[rows], ends)
                and numpy.array_equal(success[rows], ends & (record["result"] == "arrived")))
        if not same:
            raise SystemExit(f"run {record['episode']} does not read back as it was written")
    data[len(data) // 2]  # one frame the way a training loop asks for it
    return data.num_episodes, data.num_frames


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    runs, target = Path(sys.argv[1]), Path(sys.argv[2])
    if target.exists():
        raise SystemExit(f"{target} exists; give a new folder")
    label = f"local/{target.name}"
    write(runs, target, label)
    episodes, frames = check(runs, target, label)
    print(f"wrote {target}: {episodes} runs, {frames} frames, read back unchanged with lerobot {version('lerobot')}")
