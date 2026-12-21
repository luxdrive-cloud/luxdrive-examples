# A driving policy learned from the runs

Trains a policy on the recorded robot runs (`luxdata run-episodes`, and `simulation/through_doors.py` for the runs that
pull doors open), then lets it drive runs it has not seen, judged as `luxdata run-episodes` judges its own.

| File | What it does |
|---|---|
| `features.py` | What the policy sees and does, in the robot's own frame |
| `prepare.py` | Writes folders of runs as one LeRobotDataset v3.0 in those terms, and reads it back to compare |
| `baseline.py` | A small network that copies the recorded action from one frame, with no memory: the yardstick |
| `train_diffusion.sh` | Trains LeRobot's diffusion policy on a Linux machine with an NVIDIA GPU, then evaluates it and the baseline |
| `evaluate.py` | Lets a policy drive the runs of a test folder |

`prepare.py`, `baseline.py` and `evaluate.py` with the baseline run in the environment of [`lerobot-export/`](../lerobot-export/).
The diffusion policy needs `lerobot[training,diffusion]==0.7.1`, which `train_diffusion.sh` installs; LeRobot's
configuration reader fails on Python 3.14 (`TypeError: ... is not callable`), so train and evaluate it on 3.12.

## What the policy sees

| Feature | What it is |
|---|---|
| `observation.state` | speed, turn, gripping (0 or 1) |
| `observation.environment_state` | 72 distances around the robot; the point of the planned way 1.5 m ahead; the goal. Each point as a distance (cut at 10 m) and the cosine and sine of its direction from the robot |
| `action` | the speed and the turn asked for, and the grip |

The robot's position and heading are left out, so that it cannot learn the coordinates of one building. A first version
showed only the goal, and the baseline ran into a wall in all 6 runs it tried: from behind a wall, the goal does not say
which door leads to it, while the recorded actions follow a way planned over the whole storey. So, as on most mobile
robots, the planner gives the way and the policy learns to follow it among what stands around, doors included.

```bash
# folders of runs, each with its scene as scene_triangles.py writes it with the doors open
python prepare.py train ep_bare=e01.open.npz ep_0=e01-furnished.open.npz bare-pull=e01.open.npz furn-pull=e01-furnished.open.npz
python baseline.py train baseline.pt
WORK=/data/s8 bash train_diffusion.sh     # WORK holds train/, baseline.pt, <name>-test/ and <name>.open.npz
python evaluate.py baseline.pt e01.open.npz e01-test --triangles --report baseline-e01.json
```

## Measured (2026-12-21)

Training set: the runs of Digital Hub E01 that arrived, 176 runs and 105,748 frames. They are, with the doors open,
47 runs without furniture and 46 with it (seed 0), and the 47 and 36 runs of `through_doors.py --way pull`.

Diffusion policy: 2 frames seen, 16 steps planned and 8 carried out at 10 a second, DDIM with 10 steps, 65 million
parameters. Trained for 30,000 steps with batch 256 on one L40S in 18 minutes; the loss fell from 0.27 at step 500 to
0.005. The rented machine ran 31 minutes, the evaluation included. The baseline trained on the processor in 12 s.

Test: the start and goal of every run of a test folder, with the doors open. A run fails when the robot touches the
outline of the scene or leaves the floor, or when it takes more than three times the planned length at full speed
plus 20 s.

| Test runs | Planner | Baseline | Diffusion policy |
|---|---|---|---|
| Digital Hub E01, seed 101: the same storey, other starts and goals | 46/46 | 10/46 | **42/46** |
| Fantasy Office Building 1, seed 101: a building not in the training set | 54/54 | 10/54 | **37/54** |

Every run that did not arrive ended against the outline; none ran out of time. A policy that arrived took as long as the
planner's run (median 1.00 and 0.98 of its frames). The baseline gave the same counts on this PC and on the rented machine.

What this does not show:

- Whether the policy pulls a shut door open. The pulling runs are in the training set, but every test ran with the doors open.
- How it drives in the physics engine, among other furniture, or with a real robot's sensors. It is moved by its speeds,
  as the recorded runs are; `simulation/drive_physics.py` showed that the engine changes such runs by a few centimetres.
- How it does without the planner's way: it is told where the way goes.
