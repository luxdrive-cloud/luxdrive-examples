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
