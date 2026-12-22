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
| `safety.py` | `--safety` of the two drivers: lets a command through only if the robot could still brake clear of what its scan shows |
| `recover.py` | `--recover` of the two drivers: a way out, planned on the map, for a robot that has stood on one spot; and the way round a leaf that was pulled open |
| `through_doors_policy.py` | Lets it drive them in MuJoCo with every door shut, gripping a handle when it asks to and one is in reach |

`prepare.py`, `baseline.py` and `evaluate.py` with the baseline run in the environment of [`lerobot-export/`](../lerobot-export/).
The diffusion policy needs `lerobot[training,diffusion]==0.7.1`, which `train_diffusion.sh` installs; LeRobot's
command-line configuration reader fails on Python 3.14 (`TypeError: ... is not callable`), so train on 3.12;
`evaluate.py` reads the saved configuration itself and runs the policy on 3.14 too, on a GPU or the processor.
`through_doors_policy.py` also needs `mujoco==4.2.0` and the simulation folder next to this one.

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

### With the doors shut

`through_doors_policy.py` drives the same 46 test runs of Digital Hub E01 in MuJoCo with every door shut, with the
scene, robot, grip and time allowed of `simulation/through_doors.py --way pull`. The policy decides every step; when it
asks to grip and a handle is within reach, the engine joins the robot to the handle.

| | Pulling by rule | Diffusion policy |
|---|---|---|
| Arrived | 46/46 | 26/46 |
| Touched the outline | 0 | 7 |
| Ran out of time | 0 | 13 |

- It gripped the handle of all 41 leaves it met from the pull side, and none of the 39 met from the push side; it never
  asked to grip with no handle in reach. All 5 runs that met no pull-side door arrived, and the runs that arrived took
  as long as the rule's (median 1.00).
- All 13 that ran out of time held the first handle to the end, 8 of them with the leaf open 76 to 90 degrees. In the
  training set, a frame that grips is followed by one that grips in all but one frame per door, and the policy learned
  to keep doing what it was doing.
- 7 touched the door frame (or a wall or a railing) about 5 s after gripping, 6 of them with the leaf open 38 to 66 degrees: the
  rule stops pulling when its scan sees anything within 8 cm beside or behind, and the policy did not learn when to stop.

A second training tried to teach it when to let go (`prepare.py --grip countdown --repeat-doors 4`): the grip in the
action became the steps left until the release, at most 30, scaled to 1, and -1 when not holding, and every stretch
round a door was repeated four more times (456 episodes, 129,944 frames; 30,000 steps, 18 minutes on one L40S). On the
same 46 runs it did worse, 22 arrived, 7 collisions and 17 out of time:

- It now lets go at once: half of its 128 grips lasted one step, against 51 steps before, and it gripped again and
  again (one run 52 times). The countdown it predicts is near zero, where one step of noise means "release".
- 9 of the 17 that ran out of time had the leaf open 75 to 90 degrees and still did not get past it.
- Without doors it is as good as the first: on its own test it arrived in 40 of 46 E01 runs and 36 of 54 Fantasy Office
  runs with the doors open (42 and 37 before).

Why neither learned to let go: in the recorded runs a frame's grip action equals that frame's grip state - the frame
that lets go is already one that does not hold - so no frame shows "holding, and now let go". `release_head.py` takes
the decision out of the driving: a small network (trained on this PC in 11 seconds, on the 3,249 holding frames of the
original runs, with the last 3 frames before each of the 70 recorded releases as "yes") says, while the robot holds a
handle, whether to let go now. It sees what the policy sees, how the scan changed since the frame before, and how long
it has held; on 14 held-out grips it let go on time in 11, early in 2 and never in 1. The first policy keeps driving and
grabbing. On the same 46 runs (`through_doors_policy.py ... --release-head release_head.pt`):

| | Rule | First policy | Countdown | First policy + release head | ... + no re-grip |
|---|---|---|---|---|---|
| Arrived | 46 | 26 | 22 | 28 | 25 |
| Collisions | 0 | 7 | 7 | 7 | 15 |
| Out of time | 0 | 13 | 17 | 11 | 6 |

It lets go now, but the policy's own grip output still says "hold" afterwards, so it takes the handle again: 297 grips
in 46 runs, up to 34 in one. `--no-regrip` bars a released leaf until the robot has crossed its doorway or is
1.5 m (assumed) from its hinge: grips fell to 79 (the policy asked for 956 more), but collisions doubled to 15, 14 of
them in runs that had held a door.

Nor does overruling the head's timing. `--release-after past` (let go only once across the doorway) arrives in 4 runs
of 46 with 41 out of time: fixed to the handle, the robot cannot pass a door it pulls, and none of the 41 runs that took
a handle arrived. `--release-after open` (let go only once the leaf is within 2 degrees of where the rule stops pulling)
arrives in 11, with 33 out of time.

What works is to leave the pull to the rule. With `--doors rule` the policy drives until 1.5 m (assumed) before a shut
pull-side door on its way, the rule of `simulation/through_doors.py` pulls it and rounds its edge, the way is planned
again and the policy, its memory cleared, drives on; push-side doors are the policy's. Same policy, same 46 runs:

| | Arrived | Collisions | Out of time |
|---|---|---|---|
| Rule alone | 46 | 0 | 0 |
| Policy + release head | 28 | 7 | 11 |
| Policy drives, rule pulls the doors | 42 | 4 | 0 |

The rule drove 6,734 of the 33,928 steps and got the robot through all 41 pull-side doors. It is told which leaves are
shut and which way they swing, from the model. The four collisions all happened while the policy drove, 6, 62, 334 and
578 steps after it got the wheel back, within about 3 m of each other on the storey.

### With a safety filter

This part was measured at commit 547fd74, where `--safety` watched the policy's driving only. It now also covers the
rule's steering round a door; the next part measures that.

`safety.py` stands between the policy and the robot. A command goes through unchanged if, after one step of it, the robot
could still brake at least 3 cm (assumed) clear of everything its scan shows; otherwise the filter picks the safe command
that gets nearest to a point 0.5 m (assumed) further along the planned way, or stops and turns towards it. It knows the
scan, the way and the robot's limits, not the building. Its settings were fixed after a try on 12 runs of E01, and not
changed for the second building.

Doors open, `evaluate.py --seed 0`, `1` and `2`, every run seeded by itself, with and without `--safety` (the table
further up is from one shared random stream, so its counts differ):

| | Arrived | Collisions | Out of time |
|---|---|---|---|
| Digital Hub E01, 3 x 46 runs, policy alone | 118 (36, 42, 40) | 20 | 0 |
| ... with the filter | **134** (45, 45, 44) | 0 | 4 |
| Fantasy Office Building 1, 3 x 54 runs, policy alone | 118 (41, 38, 39) | 44 | 0 |
| ... with the filter | **154** (51, 51, 52) | 0 | 8 |

Every run that arrived without the filter arrived with it. In the runs that arrived the filter stepped in for 104 of
82,646 steps in E01 and 271 of 24,642 in the office. The 12 runs out of time had all been collisions: there the filter
keeps the robot off the wall but does not get it out, and steps in until the time is up. They are 2 of the 46 runs in
E01 (one of them in all three seeds) and 4 of the 54 in the office (two in all three).

Doors shut, `through_doors_policy.py --doors rule`, one seed. The filter watches the policy's driving only, and not the
leaves, which are there to be pushed:

| | Arrived | Collisions | Out of time |
|---|---|---|---|
| Digital Hub E01, 46 runs | 42 | 4 | 0 |
| ... with the filter | **45** | 0 | 1 |
| Fantasy Office Building 1, 54 runs | 21 | 28 | 5 |
| ... with the filter | **34** | 9 | 11 |
| Fantasy Office Building 1, rule alone | 20 | 0 | 34 stopped at a door |

- While the policy drove, collisions fell from 22 to 0 in the office. All 9 that are left happened while the rule was
  pulling a door or rounding its edge, against furniture, where the filter does not act.
- Of the 11 out of time in the office, 9 ended with the policy driving, most of them held by the filter for nearly the
  whole run, and 2 with the rule at a door.

The filter takes what it sees as standing still, and the scan here is exact. It is a filter in a simulation, not a
safety function for a real robot.

### With a way out

Two things were left: the filter could hold the robot on one spot until the time was up, and nothing watched the rule at
a door. So:

- `--recover`: when the robot has moved less than 0.1 m in 5 s, `recover.py` plans a new way from the map, first to the
  nearest place with room, follows it at half speed for 1 m (2 m the next time, and so on) through the filter, and hands
  back to the policy with its memory cleared.
- `--safety` in `through_doors_policy.py` now also filters the rule's steering after a pull, and the way round the leaf is
  planned past the furniture and the leaf as it stands. The pull itself keeps its own stop at 8 cm.

All these settings are assumed. They were worked out on failed runs of the office's seed 101, so the seed-101 rows below
are not a blind test. The seed-202 runs are: new starts and goals in both buildings, made after the settings were fixed.
The way out uses the map and the planner; the policy did not learn it.

Doors open, `evaluate.py --safety --recover`:

| | Runs | Policy alone | Filter | Filter + way out |
|---|---|---|---|---|
| Digital Hub E01, seed 101, three repeats | 138 | 118 | 134 | **138** |
| Fantasy Office Building 1, seed 101, three repeats | 162 | 118 | 154 | **162** |
| Digital Hub E01, seed 202 | 46 | 37 | - | **46** |
| Fantasy Office Building 1, seed 202 | 55 | 32 | - | **55** |

Doors shut, `through_doors_policy.py --doors rule --safety --recover`, one repeat:

| | Runs | Policy, rule at the doors | Filter on the policy | Filter on both + way out |
|---|---|---|---|---|
| Digital Hub E01, seed 101 | 46 | 42 | 45 | **46** |
| Fantasy Office Building 1, seed 101 | 54 | 21 | 34 | **51** |
| Digital Hub E01, seed 202 | 46 | 42 | - | **46** |
| Fantasy Office Building 1, seed 202 | 55 | 23 | - | **50** |

- No run with both ended in a collision. On the seed-202 runs without them, 9 and 23 did with the doors open, 4 and 24
  with the doors shut.
- The way out drove 182 of 84,974 steps in E01 and 343 of 26,202 in the office with the doors open (seed 101), and 1,304
  of 29,331 in the office with the doors shut (seed 202), where the filter also changed 1,123 of the policy's steps and
  2,221 of the rule's.
- The 8 runs that did not arrive, all in the office with the doors shut, stopped at a door the rule had pulled: at the
  end the leaf stood open 0.3 to 5.4 degrees, and the rule does not pull a second time.
- 5 of those 8 had arrived before (1 of seed 101 with the filter on the policy only, 4 of seed 202 without any), after
  two to four minutes at that door. With the filter on the rule the robot stops there instead. No other run that arrived
  before was lost.

### Pulling again

`--pull-again 2`: when the robot could not get round a pulled leaf and the leaf stands open less than 40 degrees, the
rule pulls it again, up to twice more. Both numbers are assumed. They were fixed after a try on the 8 runs above (6 of
them then arrived) and not changed after; seed 303 is new starts and goals made after that.

Doors shut, one repeat:

| | Runs | Policy, rule at the doors | Filter + way out | ... + pulling again |
|---|---|---|---|---|
| Digital Hub E01, seed 303 | 39 | 36 | 39 | **39** |
| Fantasy Office Building 1, seed 303 | 55 | 24 | 52 | **55** |
| Digital Hub E01, seed 101 and 202 | 92 | 84 | 92 | **92** |
| Fantasy Office Building 1, seed 101 and 202 | 109 | 44 | 101 | **107** |

- No run touched the outline with all three. Without them, 3 and 26 did on seed 303.
- The rule pulled a leaf again in 3 runs of seed 303, and these 3 arrived; every other run drove step for step as
  without the option. No run that arrived before was lost.
- The 2 left, both in the office, seed 101: in one the leaf stood open 6 degrees after the second pull and the robot
  stopped in front of it; in the other, which starts right at the door, the time ran out with the leaf at 34 degrees.
- With the doors open on seed 303, the filter and the way out took the policy from 31 to 39 of 39 in E01 and from 36 to
  55 of 55 in the office, without a collision.

What this does not show:

- How it drives in the physics engine, among other furniture, or with a real robot's sensors. It is moved by its speeds,
  as the recorded runs are; `simulation/drive_physics.py` showed that the engine changes such runs by a few centimetres.
- How it does without the planner's way: it is told where the way goes.
