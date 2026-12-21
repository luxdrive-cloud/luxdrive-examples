# Robot runs as a LeRobotDataset

Writes the runs of `luxdata run-episodes` in the [LeRobot](https://github.com/huggingface/lerobot) dataset format v3.0, with
LeRobot's own writer, then opens the result with LeRobot's own reader and compares every value with the runs.

It has an environment of its own because LeRobot brings PyTorch with it (Python 3.12 or later):

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python export.py ..\out\e01-runs ..\out\e01-lerobot
```

One folder of runs is one split and becomes one dataset. Nothing is sent to the Hugging Face Hub.

| Feature | What it is |
|---|---|
| `observation.state` | x, y, yaw, speed, turn |
| `observation.environment_state` | 72 distances around the robot, the first ahead and on to the left, then the goal's x and y |
| `action` | The speed and the turn asked for |
| `next.done`, `next.success` | True on the last frame; success only when the robot arrived |

`luxdata.json`, next to LeRobot's own files, keeps what its format has no field for: the model, the storey, the split, the robot,
the rooms passed and the result of every run. Runs without a path have no frames, so they are only counted there.

Checked on 2026-12-21 with LeRobot 0.7.1 and PyTorch 2.15 on Python 3.14: 44 runs with 21,446 frames of Digital Hub and 6 runs
with 747 frames of Fantasy Office Building 1 read back unchanged. Changing one value by 0.0001 in the runs is caught.

There are no pictures in these runs. [`policy/`](../policy/) trains a driving policy on them, in the robot's own frame.
