# Does a door of the scene open in a physics engine?

`luxdata export-scene` writes one storey as an OpenUSD scene. These two scripts read the scene back from the file and
open and shut every hinged door in [MuJoCo](https://mujoco.org) (Apache-2.0).

```powershell
python -m venv .venv ; .venv\Scripts\Activate.ps1
pip install -r requirements.txt

blender --background --python read_scene.py -- e01.usdc e01.npz
python open_doors.py e01.npz --report doors.json
python open_doors.py e01.npz --block    # the control: a post stands in the way of every leaf
```

MuJoCo's Python package does not read OpenUSD, so the first script runs in Blender, which brings the USD library. A
torque then pushes each leaf open for four simulated seconds, and the opposite torque shuts it. Exit code 1 means a leaf
did not reach one of its ends.

Measured on 2026-12-21 with MuJoCo 4.2.0:

| Scene | Leaves | Opened fully | Shut again | Opened fully with a post in the way |
|---|---|---|---|---|
| Digital Hub, E01, architecture | 23 | 23 | 23 | 0 |
| Fantasy Office Building 1, EG, architecture | 14 | 14 | 14 | 0 |

**The first run failed for 8 of the 37 leaves**, and the exporter was changed because of it. The models draw a leaf
touching the floor, and the two leaves of a double door touching each other. That is no overlap, so the exporter's own
sweep passed them, but contact was enough to hold them shut. The scene now leaves 5 mm around each leaf, an assumed value.

What this does and does not show:

- The hinges, their axes, their directions and their limits work in an engine, and the leaves pass what is around them.
- Each leaf is tried alone, with everything else standing still.
- MuJoCo turns a mesh into its convex hull, which would fill the doorways. The script therefore hands over the triangles
  near a door as plates 2 mm thick. Another engine treats the scene's meshes in its own way.
- The weight of a leaf is assumed, there is no closer and no latch, and friction is MuJoCo's default. Forces and times
  mean nothing here.
- Isaac Sim was not tried, and nothing was compared with a real door.

## Do the recorded runs hold up in a physics engine?

`luxdata episodes` moves its robot by speeds alone and ends a run at the first touch. `drive_physics.py` drives the same
runs again in MuJoCo: the robot is a body with a weight, pushed by limited forces towards the speeds the same steering
rule asks for, and what it meets pushes back.

```powershell
python drive_physics.py digital_hub.usdc runs/ep_bare --doors open --report open.json
python drive_physics.py digital_hub.usdc runs/ep_bare --doors shut --report shut.json
python drive_physics.py digital_hub.usdc runs/ep_bare --doors open --wider 0.15   # the control
```

It reads the scene with Blender itself, refuses a scene that is not the one the runs were made from (by its SHA-256),
plans every run again and checks that, moved by speeds alone, it still ends as recorded. Only then is it driven in the
engine. The steering rule is the converter's own function, so both drivers steer alike.

- What stands still is the outline the recorded runs were judged against, between 5 cm and the robot's top, as plates
  4 mm thick; only what lies within 1.5 m of the planned way goes in.
- With `--doors shut` every hinged leaf is shut and free on its hinge, with no closer and no latch. The robot can only
  push. A leaf counts as met from the push side when the robot, at its first touch, stood on the side the leaf swings
  away from.
- `--wider 0.15` makes the robot 15 cm wider than the one the ways were planned for. It must then touch walls; if it
  does not, the walls are not where the engine thinks.

Measured on 2026-12-21 with MuJoCo 4.2.0, Digital Hub E01, the runs that had a way (47 of 50 without furniture, 46 of
50 with furniture seed 0):

| Doors | Scene | Arrived (recorded) | Touched a wall | Away from the recorded track, mean / most |
|---|---|---|---|---|
| open | without furniture | 47 (47) | 0 | 1.7 cm / 5.2 cm |
| open | with furniture | 46 (46) | 0 | 1.9 cm / 5.6 cm |
| open, robot 15 cm wider (control) | without furniture | 30 | 30 | |
| shut | without furniture | 7 | 0 | |
| shut | with furniture | 6 | 0 | |

With the doors open, the engine changes little: every run still arrives, a few control steps later (median 3 without
furniture, 6 with it), and none touches anything.

With the doors shut, **a robot that can only push stops at the first door that opens towards it.** In both scenes,
all 6 leaves met from the push side swung fully open and all 40 met from the pull side stayed shut. Without furniture,
each of the 40 stopped runs was still inside the room it started from: these doors open into their rooms, so a run
stops on its way out. The runs that arrived met only doors that open away from them, or none.

What this does and does not show:

- The recorded runs do not depend on the robot having no weight, at these speeds and with the doors open.
- A recorded run with the doors open says nothing about getting through with the doors shut. A robot for this building
  needs to pull doors, or someone to open them, or doors that open by themselves.
- The wheels are not simulated: the base is pushed straight towards the speed it wants, so it cannot skid. The weight
  (40 kg), the force (100 N), the turning torque and the hinge damping are assumed; see `assumed` in the report.
- There is no scan in these runs, the robot knows where it is, and nobody else moves.

## Through doors that open towards the robot

`through_doors.py` drives the same runs with every door shut and gets through the ones `drive_physics.py` stopped at,
in one of three ways:

```powershell
python through_doors.py digital_hub.usdc dataset runs/ep_bare --way pull      -o runs/ep_pull
python through_doors.py digital_hub.usdc dataset runs/ep_bare --way opened    -o runs/ep_opened
python through_doors.py digital_hub.usdc dataset runs/ep_bare --way automatic -o runs/ep_automatic
```

- **pull**: the robot drives to a place in front of the handle, faces the leaf, grips the handle and backs away on an
  arc round the hinge, so that the leaf turns with it. It stops pulling when the leaf is open, when the leaf stops
  turning, or when its own scan sees anything within 8 cm beside or behind it. Then it lets go, goes round the free
  edge of the leaf and through the gap on the far face: driving straight for the doorway would push the near face and
  shut the leaf again, while on the far face whatever it pushes, it pushes open. The grip is a ball joint at the
  handle that the engine switches on and off; no arm or gripper is simulated, and the handle may be up to 0.6 m from
  the robot's body.
- **opened**: the robot stops 1.2 m from the leaf, and after 10 s somebody opens it.
- **automatic**: every door opens by itself, from either side, when the robot comes within 1.5 m of it.

Doors that open away from the robot are pushed. The output has the layout of `luxdata run-episodes`, with a grip
added to the state and the action, and the scan is measured in the engine (the outline that stands still, and the
leaves wherever they are by rays 0.6 m above the floor). `lerobot-export` writes it as it writes the recorded runs.

Measured on 2026-12-21 with MuJoCo 4.2.0, Digital Hub E01, the 47 runs of `drive_physics.py` without furniture and the 46
with furniture seed 0. A wall counts as touched when the robot reaches the outline the runs are judged against:

| Way | Scene | Arrived | Touched a wall | Time, against the recorded run (median) |
|---|---|---|---|---|
| pull | without furniture | 47 of 47 | 0 | 1.22 times |
| opened | without furniture | 47 of 47 | 0 | 1.22 times |
| automatic | without furniture | 47 of 47 | 0 | 1.00 times |
| pull | with furniture | 36 of 46 | 2 | 1.28 times |

Without furniture the robot pulled 40 times, at 19 different leaves, and went through every time. It seldom got a
leaf fully open: the pull stopped at 34 to 86 degrees (median 51) because the robot came close to the wall or the
corner behind it, and the rest was done by going round the edge. With furniture, 8 runs found no place in front of the
handle of two leaves, and 2 could not get round the edge past a bin, which they touched.

What this does and does not show:

- A robot that can grip a handle and back away can get through every door of this storey that it meets, without help,
  in about a fifth more time than with the doors open.
- Furniture near a door decides whether it can: the furniture of `luxdata furnish` keeps doorways and the sweep of the
  leaves free, but not the place where a robot must stand to pull.
- The grip, its reach, the handle's place, the speeds and the waiting time are assumed (see `assumed_values` in the
  report). No door has a closer, a latch or a handle that must be turned, and the leaf has no friction on its hinge
  beyond the damping.
