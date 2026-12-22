# luxdata: BIM model to dataset

Reads the IFC files of one building, or the Revit add-in's exports of it, and writes a LUXData dataset: spaces, entities and relations, with the BIM
identifier on every record and the source on every value. The format is the
[dataset specification 0.4](../schema/README.md).

It writes what the model states, including how the building services are joined at their ports, and works out
two things the model usually does not state:

- the **space graph**: which rooms each door and stair joins and which rooms are open to each other, so that a
  route from one room to another can be listed;
- **what rests on what**, from the objects' boxes: a first, crude reading (see its limits in the specification).

With the services network it can also answer which valves shut an object off.

## Install

Python 3.10 or later. From this folder:

```powershell
python -m venv .venv ; .venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

This installs [IfcOpenShell](https://ifcopenshell.org) (LGPL-3.0) and `jsonschema`. Install it from a checkout, as
above: the validator reads the schemas from `../schema`.

## Convert

```powershell
luxdata convert-ifc -o out\my-building --name "My building" architecture.ifc heating.ifc
```

- The first file is the primary source: its site, building and storeys become the dataset's. The other files'
  storeys are matched to them by elevation.
- A source is named after its file; write `ID=FILE` to choose the name.
- `--license`, `--rights-holder` and `--origin-url` are recorded in `dataset.json` for every source. Record them:
  a dataset is a derived work of the model.
- `--no-geometry` skips the bounding boxes. It is much faster; `geometry` is then `null` and there is no space
  graph, which needs the rooms' and doors' shapes.

Bounding boxes come from IfcOpenShell's geometry engine and take most of the time (see the measurements below).

## Convert Revit exports

```powershell
luxdata convert-revit -o out\my-building --name "My building" arc.extract.json arc.rooms.json str.extract.json
```

Reads what the [Revit add-in](../revit-bridge) writes: extracts, room schedules, or a `.twin/<model>` folder holding
them. It does not need Revit. Give the architectural extract first, then its rooms. What differs from IFC:

- **A door joins the rooms Revit says it does** (From Room, To Room), so `connects` is `design` here and not
  `inferred`. An export made before the add-in wrote them gives doors that join nothing, and a note says so. Stairs
  and open passages are not worked out: the export has no room outlines.
- **Storeys of several documents are matched by elevation** when the exports carry their levels, and by name when they
  do not. "2F" and "2FL" then stay two storeys, with a note.
- **No valves.** Revit's pipe accessories hold valves, strainers and drains alike, so `isolate` finds none to close.
- **Open connection points are not counted**; the export does not list them all.
- Boxes are Revit's own and can be larger than the object: a door's includes its drawn swing.

Measured on 2026-12-20 on the exports of one building in three documents (architecture with 113 rooms, structure,
services), made before the add-in wrote levels and door rooms: 13,051 entities, 137 spaces and 28,286 relations, with
no schema errors, duplicate identifiers or missing references. None of its 133 doors joins a room, for the reason
above.

The architecture of the same building, exported again with the current add-in in Revit 2027: of its 133 doors, 113 join
two rooms, 14 one and 6 none. All 240 of those relations lead to a room on the door's own storey whose box is within
300 mm of the door's. That shows the two belong together; it was not compared with a plan by eye. 18 of the 113 rooms
are reached by no door. The services model, exported again with its levels, now shares the architecture's storeys from
the pit to the roof; one of its levels has no counterpart there and stays its own. In the structural model every
level is 0.1 m lower than the architecture's of the same name, so those are matched by name, and a note reports the
offset. Whether the two models really have different origins is not known; no geometry is moved.

## Validate

```powershell
luxdata validate out\my-building --report out\my-building\report.json
```

Exit code 0 means no errors. Warnings do not fail the check; they are listed in the
[specification](../schema/README.md#checks).

## Routes and plans

```powershell
luxdata route out\digital-hub 0-8 2-13
```

```
start 0-8 (Lager2)
  -> 0-1 (Flur - UG)   through Door ifc:3LJODRGPbDdfXHXShFL8Ua
  -> 0-11 (Treppenhaus Ost - UG)   through Door ifc:3LJODRGPbDdfXHXShFLBtN
  -> 2-26 (Treppenhaus Ost - OG)   through Stair ifc:3LF03GdXv2GhSTK1xTZzXh
  -> 2-1 (Flur - OG)   through Door ifc:3LJODRGPbDdfXHXShFLASv
  -> 2-13 (Gruppenbüro 12)   through Door ifc:1oTOc$LbLC8Ob8HP$$4q0L
```

A room is named by its name or its `space_id`. The route is the shortest by straight-line distance between the
doors passed: a way to list the doors on the way, not a path a robot can drive. Exit code 1 means there is no way.

```powershell
luxdata plan out\digital-hub E01_OKRD -o e01.svg
```

draws one storey from the dataset: room outlines, numbered doors, and a line from each door to the rooms it joins.
Doors joining two rooms are green, one room orange, none red; a room nothing leads to is shaded red.

```powershell
luxdata compare out\digital-hub ..\samples\digital_hub\reference\e01_doors.json
```

holds the door-to-room connections against a reference and prints precision, recall and F1 over (door, room) pairs.

## One storey as a simulation scene

```powershell
luxdata export-scene out\digital-hub E01_OKRD ..\samples\digital_hub\arc.ifc -o e01.usdc
```

writes the storey as an [OpenUSD](https://openusd.org) scene, with a report beside it. Give every IFC file that has
objects on the storey: the dataset holds no meshes, so they are read again, and a file that is not the one the dataset was
made from is refused. It needs [Blender](https://www.blender.org), whose USD library writes the file: `--blender PATH`,
`BW_BLENDER_EXE`, the `PATH`, or the usual Windows folder. Tested with Blender 5.2.6.

- Metres, Z up, the dataset's `map` frame. The building's own tree: each object is
  `/World/Site/Building/Storeys/<storey>/Elements/<Class>/<Class>_<key>` with its identifier in `luxdata:entityId` and
  its class as a semantic label; the storey prim carries the storey's `luxdata:spaceId`. Read a scene by these
  attributes, not by its paths: scenes written before 2026-12-22 have `/World/<Class>/<Class>_<key>`.
- The report lists, under `scene.mapping`, which prim each object of the dataset became, and each door leaf as a part
  of its door.
- What does not move is a static collider with its own triangles. A door leaf is a rigid body with a convex hull, on a
  revolute joint whose axis, position and limits are the dataset's.
- `/World/Ground` is not from the model: one flat mesh 2 cm under the floor the storey's doors stand on, reaching 10 m
  past the storey's objects, so that a robot leaving by an outside door has something to stand on. It is marked
  `luxdata:synthetic`, has no entity id, is in no mapping and in no rendered view, and the report gives its height
  under `scene.ground` with `value_source: assumed`. It also closes any hole in the storey's floor (a stair opening):
  a scene of one storey does not say where a robot could fall.
- Each mesh has one normal a face. A leaf is kept from colliding with its own frame and with the wall it stands in
  (`hosted_by` in the dataset): it is drawn inside both, and a simulator that lets them collide holds it short of shut.
- **A leaf moves only when the dataset gives it a joint and its shape can be told from the frame**: one solid without
  holes, nearly as large as the door. Any other door stays whole and shut, and the report says why. A glazed leaf drawn as
  a ring and a pane is not recognised.
- **Every leaf is swung open in steps of 5 degrees** against everything around it. `clear_to_deg` and `blocked_by` say
  how far it gets and what stops it. A leaf drawn partly inside its own closed frame is marked `drawn_into_own_frame`;
  the two do not collide in the scene.
- **Assumed, and marked so in the scene and the report:** the density of a leaf (500 kg/m3), because a simulator needs a
  mass and models give none; the opening angle of 90 degrees; and a gap of 5 mm at the sides, top and bottom of a leaf.
  Models draw a leaf touching the floor and the leaf beside it, and a simulator then holds it shut. Friction is not set. Do
  not judge forces, clear widths or safety by these.

Exit code 1 means the file was written and its own checks found a problem: an object missing or written twice, a hinge
whose two sides do not meet, or anything OpenUSD's validators report.

Measured on 2026-12-21:

| Storey | Objects | Moving leaves | Doors kept shut | Leaves stopped on the way | Validator problems |
|---|---|---|---|---|---|
| Digital Hub, E01, architecture | 280 | 23 | 2, opening disputed | 0 | 0 |
| Digital Hub, E01, with its three services models | 1,978 | 23 | 2, opening disputed | 0 | 0 |
| Fantasy Office Building 1, EG, architecture | 883 | 14 in 12 doors | 4, opening disputed | 0 | 0 |

As a control, the 37 leaves of the two architectural scenes were swung the wrong way: every one ran into its own frame.
In [MuJoCo](../simulation) all 37 open fully and shut again.

## Virtual cameras and labels

```powershell
luxdata render-views out\digital-hub E01_OKRD e01.usdc -o out\e01-views --views 100
```

walks a camera through the storey's scene, room to room along the space graph, and writes for every view:

| File | What it is |
|---|---|
| `rgb/00000.png` | The colour image |
| `depth/00000.png` | 16 bit, millimetres along the camera's Z; 0 where there is nothing |
| `index/00000.png` | 16 bit, the number of the object in each pixel; 0 for none |
| `lidar/00000.npz` | `points` in the camera's frame, the object's number in `index`, the `ring`: 16 rings of 900 rays from -15 to 15 degrees |
| `labels.json` | [ASAM OpenLABEL](https://www.asam.net/standards/detail/openlabel/) 1.0.0: camera, poses, a 3D box for each object, and for each view the 2D box of what is visible, its pixels and the visible share |
| `report.json` | What was assumed, what was checked, how long it took |

An object's number in the images is its key in `labels.json`, where `name` is its `entity_id` and `type` its class.

- The camera's frame is X right, Y down, Z forward. Pixel (0, 0) is the centre of the top left pixel.
- Views are shared out equally among the rooms. A place counts only with a floor under it and 0.3 m free around it.
  The height is measured from the scene's floor, which can lie above the level the model gives a room.
- Hinged doors stand open to their limit, or shut with `--doors-shut`. 3D boxes are fitted to the doors as they stand.
- The 3D boxes are upright and fitted to the shape; their turn is not the way an object faces.
- Depth and number come from one ray through the centre of each pixel, so no pixel mixes two objects.
- The same input gives the same depth, numbers, lidar and labels.

**It checks itself with rays that do not come from the renderer.** In every view 400 random pixels are cast again; the object
must be the same, and the point that depth and camera give must lie on that object's surface. Exit code 1 means more than
1 % of the pixels name another object, or 1 % of the points are over 10 mm off.

Measured on 2026-12-21, 640 x 480, 16 samples a pixel, on an NVIDIA T400 with 4 GB, a small card:

| Storey | Views | Labelled | Pixels naming another object | Point to surface: median / 99 % / worst | Time |
|---|---|---|---|---|---|
| Digital Hub, E01 | 100 from 24 rooms | 164 objects, 1,106 boxes | 23 of 40,000 | 0.18 / 0.56 / 2.7 mm | 490 s (4.9 s each) |
| Fantasy Office Building 1, EG | 30 from 14 rooms | 370 objects, 492 boxes | 4 of 12,000 | 0.22 / 0.53 / 6.3 mm | 160 s (5.3 s each) |

Most of it is the colour image, 4.1 s each. Both label files passed the OpenLABEL 1.0.0 JSON Schema.

**What these pictures are not:**

- Not photographs. Every class has one plain colour, so a network trained on the colour images can learn the colour and not the
  thing. Depth, numbers and lidar do not have that problem.
- The lamps are made up: one under each ceiling. Models say little about light.
- The sensors are ideal: no noise, no distortion, no lost rays. Glass is opaque to the camera, the depth and the lidar.
- The rooms are as empty as the model. One storey is in the scene, so a stairwell or an atrium ends in nothing.
- Nothing was compared with a real camera or scanner.

## Runs from room to room

```powershell
luxdata run-episodes out\digital-hub E01_OKRD e01.usdc -o out\e01-runs --episodes 50 --split train
luxdata check-splits out\e01-runs out\other-runs
```

drives a simple robot between rooms drawn at random and records every tenth of a second:

| File | What it is |
|---|---|
| `episodes.jsonl` | One line a run: start and goal, the result, the rooms passed, how close it came to anything, what it touched |
| `frames/00000.npz` | `state` (x, y, yaw, speed, turn), `action` (the speed and turn asked for), `scan` (72 distances, the first ahead and on to the left, up to 10 m), `goal` |
| `report.json` | The robot, the seed, the split, the count of each result, what is assumed |

- The robot is an upright cylinder, 0.25 m in radius and 1.2 m high by default, on two driven wheels. It moves by its speeds
  alone: no weight, no slip and no physics engine.
- **Whether it fits through a door is decided by the opening in the scene**, not by the door's nominal width. When planning it
  keeps 7 cm free on either side.
- The plan is made on a grid; every step is then tested against the shapes themselves.
- A run ends as `arrived`, `collision`, `no_path` or `timed_out`. Runs without a way are kept in the list, with no frames.
- The same seed gives the same runs, and asking for more keeps the first ones. `--disturbance` adds a random error to the speeds.
- **A split is a whole storey.** Rooms would be too fine, because every run uses the same corridors. `check-splits` fails when a
  storey is in more than one split.

Measured on 2026-12-21:

| Storey | Split | Runs | Arrived | No path | Collision | Timed out | Frames |
|---|---|---|---|---|---|---|---|
| Digital Hub, E01 | train | 50 | 44 | 6 | 0 | 0 | 21,446 |
| Fantasy Office Building 1, EG | eval | 50 | 6 | 44 | 0 | 0 | 747 |

Every run that arrived passed the same rooms as the space graph's route. Every run without a path is explained by it
too: the graph has no way between the rooms either, or its way leads over another storey. The second building's wings are
not joined in its model. As controls, 12 runs each with the doors shut and with a radius of 0.45 m all ended as `no_path`.

What these runs are not: the robot knows exactly where it is, nothing else moves, the doors already stand open, and the
floor counts as flat. [`lerobot-export/`](../lerobot-export/) turns them into a LeRobotDataset.

## Furniture the model leaves out

```powershell
luxdata furnish out\digital-hub E01_OKRD e01.usdc -o e01-furnished-0.usdc --seed 0
luxdata run-episodes out\digital-hub E01_OKRD e01-furnished-0.usdc -o out\e01-furnished-runs
```

writes a copy of a storey's scene with desks, cabinets and shelves against the walls, and chairs, boxes, bins and screens
anywhere, until they cover `--share` of the open floor (default 13 %, what things the model lacked took in one scanned
laboratory, see [`field/`](../field/)). Each piece is a few boxes; its size is drawn between the bounds in
`src/luxdata/furnish.py` and marked `luxdata:valueSource = "assumed"`, and `luxdata:kind` says what it is. The views and the runs
take such a scene as it is, and the labels name a piece by its kind.

- Nothing is put in a wall or another piece, within 1 m of a door, shut or open, or within 0.6 m of a stair.
- **No piece closes a way.** What the robot could reach before, with the doors open and with them shut, it can still reach.
  This is judged on the grid the runs plan on, from what each piece has at the robot's height.
- The same seed gives the same pieces in the same places; another seed, another room.

Measured on 2026-12-21, Digital Hub E01, 50 runs with the same seed in the bare storey and in three furnished ones (401 to 430
pieces on 116 of 889 m² each):

| Scene | Arrived | No path | Collision | Timed out |
|---|---|---|---|---|
| Bare | 47 | 3 | 0 | 0 |
| Furnished, seed 0 | 46 | 4 | 0 | 0 |
| Furnished, seed 1 | 46 | 3 | 1 | 0 |
| Furnished, seed 2 | 45 | 5 | 0 | 0 |

The three runs without a path in the bare storey have none in any. Every other one started or ended in a corner the robot
cannot reach in the bare storey either, such as behind a column: with furniture, fewer places are left to draw from, and those
corners are drawn more often. No furnished storey has a part cut off that the bare one has joined. The one collision is the
robot's steering: it came 2 mm closer to a chair than its radius.

## One package to publish

```powershell
luxdata package out\digital-hub -o out\e01-package --id digital-hub-e01 --scene e01.usdc --scene e01-furnished-0.usdc --runs out\e01-runs
```

writes one folder: `dataset/` (the dataset folder), `scenes/` (each scene with the `.report.json` its command wrote
beside it) and `runs/` (each folder `run-episodes` wrote), plus `package.json`. The manifest lists every file with its
size and SHA-256, and says what a reader needs before downloading: the dataset's id, specification version and record
counts, each source's license as the dataset recorded it (`null` when none was given to `convert-ifc`), and for each
scene and run its storey, object or furniture count, seed and number of runs and frames.

For a scene whose report has a mapping, the package also holds `scenes/<scene>.mapping.jsonl`, one line a prim
(`dataset_id`, `entity_id`, `part_key` for a door leaf, `prim_path`): the way from what a simulator reports about a
prim back to the object of the model. A furnished scene's report has no mapping yet, so it gets no such file. Each
scene's `static_status` in the manifest says what the writer found when it read its own file back: `passed`, `failed`,
or `not_checked` for a report without that check. It says nothing about any simulator: none is started.

Nothing is converted. The command refuses, and writes nothing, when the dataset has errors, a scene or a run was made
from another dataset, a scene has no report beside it (the report counts the assumed values), two parts would land on
the same file, or the output folder is not empty. The importer's `publish-package` command uploads the folder into a
LUXDrive project (see the [top README](../README.md#running-it)).

## Shutting off a part of the services

```powershell
luxdata isolate out\digital-hub ifc:0KDl_Pd9bF6RK3eO7wIX_z
```

```
to shut off SpaceHeater RADIATOR ifc:0KDl_Pd9bF6RK3eO7wIX_z  Heizkörper Plan Ventil Unten:Rechts:7413411  [E00_OKRD]
close 2 valves:
  Valve ifc:3xZIHu$zHEXugu3xVQCDrC  Kugelhahn DN 10 - 50 - Gewinde:DN 15 1/2":7627010  [E00_OKRD]   (type not stated in the model: check that it shuts)
  Valve ifc:3xZIHu$zHEXugu3xVQCDrS  Kugelhahn DN 10 - 50 - Gewinde:DN 15 1/2":7627026  [E00_OKRD]   (type not stated in the model: check that it shuts)
shut off with it: 77 objects (38 PipeSegment, 36 PipeFitting, 3 SpaceHeater)
  SpaceHeater RADIATOR ifc:0KDl_Pd9bF6RK3eO7wIXui  Heizkörper Plan Ventil Unten:Rechts:7413554  [E00_OKRD]
  SpaceHeater RADIATOR ifc:0KDl_Pd9bF6RK3eO7wIY3f  Heizkörper Plan Ventil Unten:Rechts:7414263  [E00_OKRD]
```

It spreads from the object along `connected_to` and stops at every valve that shuts. The valves reached are the
ones to close; what was passed on the way goes off with the object. `--json` prints the same as data. This reads
the drawing: it does not know the valves on site.

## What an object rests on

```powershell
luxdata supports out\digital-hub ifc:0YVU7tDBX86u6UVVsSmcTA
```

```
Beam BEAM ifc:0YVU7tDBX86u6UVVsSmcTA  STB Träger - rechteckig:STB 250 x 500:2418820  [E00_OKRD]
  rests on:
    Column COLUMN ifc:3BmeJtEDj3AQO77Os2w6b_  STB Stütze - rechteckig:STB 250 x 250:2396170  [E00_OKRD]
    Column COLUMN ifc:3BmeJtEDj3AQO77Os2w7Qn  STB Stütze - rechteckig:STB 250 x 250:2396101  [E00_OKRD]
    which rest on:
      Slab FLOOR ifc:3BmeJtEDj3AQO77Os2w6hN  Geschossdecke:STB 220:2397091  [E00_OKRD]
      ...
```

follows `supported_by` downwards, level by level.

## What comes out

```json
{"entity_id":"ifc:03fYK2KZb9bQXMSPptFYJv","name":"TU DF 1 - Rahmenstock flächenbündig:DL - 1000 x 2000:2549876",
 "source":{"source_id":"arc","type":"IFC","class":"IfcDoor","key":"03fYK2KZb9bQXMSPptFYJv","name":"…"},
 "semantic":{"class":"Door","domain":"architecture","source_class":"IfcDoor","predefined_type":"DOOR",
             "type_name":"TU DF 1 - Rahmenstock flächenbündig:DL - 1000 x 2000"},
 "storey":"ifc:1OVsTAdVr0zxMeLRn9FNzI",
 "geometry":{"frame_id":"map","position_m":[47.435,20.8975,0.0],"bbox_min_m":[47.435,20.8975,0.0],
             "bbox_max_m":[48.525,21.1075,2.045],"value_source":"design"},
 "dimensions":{"width_m":{"value":1.09,"value_source":"design","basis":"IfcDoor.OverallWidth"},
               "height_m":{"value":2.045,"value_source":"design","basis":"IfcDoor.OverallHeight"}}}
```

One line of `entities.jsonl` from the Digital Hub sample (wrapped here). See [`../samples`](../samples) for how to
get the sample and its license.

## Measured on Digital Hub

The four files of the [Digital Hub sample](../samples) (architecture, heating, plumbing, ventilation; 68 MB),
converted with geometry on 2026-12-20:

| | |
|---|---|
| Records | 19,397: 69 spaces, 4,893 entities, 14,434 relations, and the manifest |
| Spaces | 1 site, 1 building, 3 storeys, 64 rooms, every room with a footprint. Each of the site, the building and the storeys has 3 aliases: the three services files' copies were matched to the architectural model's |
| Entities by domain | 4,115 building services, 384 architecture, 179 structure, 65 systems, 150 other |
| Relations | 4,896 `contains`, 4,266 `member_of`, 4,208 `connected_to`, 689 `supported_by`, 136 `connects`, 128 `part_of`, 109 `hosted_by`, 2 `open_to` |
| Schema errors, duplicate identifiers, missing references | 0 |
| Warnings | 150 `unclassified` (parking bays, markings, trees and the like, modelled as `IfcBuildingElementProxy`), 60 `port_joined_to_nothing`, 8 `no_geometry`, 6 `room_unreached`, 4 `door_proportions` |
| Objects with a bounding box | 4,820 of 4,828 |
| Time | 165 s to convert, 2 s to validate, on a desktop PC |
| Second run | The three record files were byte-identical (checked on the architectural file, with specification 0.2) |

The space graph of the same dataset:

| | |
|---|---|
| Doors | 64: 60 join two rooms, 4 join one (the outside doors), 0 join none. Every probe landed at the first distance, 0.15 m |
| Stairs | 5, joining the stairwell rooms of the storeys they pass |
| Open passages | 2: the two open lounges of the upper storey, each open to the corridor over 6.8 m |
| Rooms that can reach each other | 58 of 64 in one group |
| Rooms nothing leads to | 6: two lifts and four service shafts. The model has no lift object and no lift door |
| Against the reference (upper storey, 25 doors, 50 door-room pairs) | 50 of 50 correct: precision 1.0, recall 1.0, F1 1.0 |

The building services:

| | |
|---|---|
| Connections | 4,208 between 4,097 objects; 3,886 of them with a flow direction stated by the ports |
| Networks | 4, of 1,795, 1,310, 962 and 30 objects. The heating file alone is one network of 1,795 |
| Objects with a port joined to nothing | 60 |
| Valves | 68: 36 of a type that shuts, 20 with no type stated, 12 that do not shut (check, mixing, pressure-reducing) |
| Shut-off sections around the 63 radiators | Each is bounded by exactly 2 valves and holds 59 to 120 objects (median 84). 70 of the 126 bounding valves have no type stated in the model |

What rests on what:

| | |
|---|---|
| Support relations | 689 |
| Columns with something under them | 62 of 62 |
| Beams | 14 of 14, each on two columns |
| Slabs | 14 of 23. The other 9 are the base slab and ground layers, and 5 stair landings (stairs are not supports in this version) |
| Walls | 171 of 178 |
| Supports the model itself calls load-bearing | 127 of 689. The other 562 have a support the model calls non-bearing: this model states `LoadBearing = false` for every wall, the concrete ones included |

What these numbers do and do not say:

- The output is consistent with the specification, and the door connections agree with one storey read by eye.
- The reference was read from a plan drawn from the same model geometry, by the converter's developer. It checks
  the reasoning, not the model against the building, and one storey of one building is not a measure of how the
  method does elsewhere.
- The services numbers describe the model's ports. That every radiator sits between two valves is a property of
  how this model was drawn; nothing was compared with the building or with a schematic.
- The support relations were not checked against anything. Their counts show the rule finds something under most
  objects, not that what it finds carries them: slabs come out resting on light partition walls.
- Nobody has checked a sample of the objects' classes against the building yet.

A second building, [Fantasy Office Building 1](../samples) (one architectural file, 13 MB), converted in 16 s:

| | |
|---|---|
| Records | 5,159, with no schema errors, duplicate identifiers or missing references |
| Doors | 34: 26 join two rooms, 8 join one, 0 join none. Every probe landed at 0.15 m |
| Rooms that can reach each other | The largest group is 4 of 44 rooms, in 18 groups |
| Supports | 236: all 34 columns and all 8 beams have something under them, 14 of 18 slabs, 62 of 64 walls |

The doors were placed, but the graph is in pieces: this model has rooms for its four wings and their toilets and
none for the corners, cores and stairs between them. The space graph is only as connected as the model's rooms.
The validator shows it (`rooms_in_largest_group`, `groups` in the report's summary); it cannot repair it. There is
no reference for this building, so the door connections were looked at on the plan and not counted.

## Tests

```powershell
python -m pytest -q
```

The tests build a small building with IfcOpenShell, and write a small Revit export by hand, so they need no model
file. They cover the conversion, the
merge of two source files with different units, the validator's errors and warnings, that the class table in
the specification is the converter's, the space graph on shapes small enough to check by hand (doors in
straight and turned walls, outside doors, stairs, open and partitioned edges, routes), support relations on boxes,
port connections and isolation on a small network, door hinges on boxes, the camera's axes on known points, the robot on floors and walls made of boxes,
furniture that keeps clear of walls, doors and ways on boxes, packages and what they refuse,
and a scene, furniture, views and runs of a one-door storey made by a real Blender (skipped when there is none).

## Layout

| File | What it does |
|---|---|
| `src/luxdata/ifc_source.py` | Reads one IFC file into records |
| `src/luxdata/revit_source.py` | Reads the Revit add-in's extracts and room schedules into records |
| `src/luxdata/dataset.py` | Joins several sources into one dataset; writes and reads the folder |
| `src/luxdata/vocabulary.py` | Which IFC class or Revit category becomes which dataset class |
| `src/luxdata/space_graph.py` | Room footprints, which rooms doors, stairs and open passages join, routes |
| `src/luxdata/openings.py` | Where a door is hinged, checked against its handle; which of its solids is the leaf |
| `src/luxdata/plan.py` | The SVG plan of a storey |
| `src/luxdata/furnish.py`, `furnish_writer.py` | Furniture put into a scene at random, and its writer inside Blender |
| `src/luxdata/package.py` | One folder with a dataset, its scenes and runs, and the manifest listing every file |
| `src/luxdata/reference.py` | Comparison with a reference graph |
| `src/luxdata/structure.py` | What rests on what, from the boxes |
| `src/luxdata/services.py` | The services network read back from a dataset; which valves shut an object off |
| `src/luxdata/scene.py` | A storey as the parts of a scene; swinging the door leaves; starting Blender |
| `src/luxdata/usd_writer.py` | Writes the OpenUSD file and checks it; runs inside Blender |
| `src/luxdata/views.py` | Where the cameras go; the OpenLABEL file |
| `src/luxdata/pinhole.py` | The camera's geometry, outlines and boxes |
| `src/luxdata/render_views.py` | Renders the views and checks them; runs inside Blender |
| `src/luxdata/episodes.py` | The robot: where it fits, its plan, its steps, the runs |
| `src/luxdata/scene_triangles.py` | Reads a scene's triangles; runs inside Blender |
| `src/luxdata/validate.py` | Schema and consistency checks |
| `src/luxdata/cli.py` | The `luxdata` command |
