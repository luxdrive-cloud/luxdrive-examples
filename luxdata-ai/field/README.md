# Comparing a scene with a real laser scan

Everything else in LUXData AI is computed from a BIM model. These scripts measure how far such a scene is from a
real place, using a laser scan of it.

```powershell
luxdata convert-ifc lab.ifc -o out\lab
luxdata export-scene out\lab "TÉRREO" lab.ifc -o out\lab.usdc
blender --background --python ..\converter\src\luxdata\scene_triangles.py -- out\lab.usdc shut out\model.npz
python thin_scan.py scan.zip out\scan.npz              # needs numpy and pyarrow
blender --background --factory-startup --python register_scan.py -- out\model.npz out\scan.npz cras_labels.json out\labels.json -9.97 -0.34 1.25
blender --background --factory-startup --python compare_scan.py -- out\model.npz out\scan.npz out\labels.json out\compare.json
```

| Script | What it does |
|---|---|
| `thin_scan.py` | Keeps one measured point in each cube of 1 cm, reading the zip as a stream |
| `register_scan.py` | Finds the rotation and shift that lay the scan over the model. One half of the points finds it, the other half tests it. No scale |
| `compare_scan.py` | Distance of scanned surfaces from the model, floor taken by things the model does not have, and a level lidar in both |
| `test_compare_scan.py` | A made-up room with a wall moved by 3 cm and a crate the model does not have |

## Result, 2026-12-21

The place is the CRAS robotics laboratory at the University of Porto: 21 laser scans joined with a mean error of 3 mm
(584,701,977 points) and an IFC model. 256 m² of its floor was scanned.

| Scanned surface | Median distance from the model | Within 2 cm | Within 5 cm |
|---|---|---|---|
| Floor | 4 mm | 98.8 % | 99.4 % |
| Ceiling | 4 mm | 90.9 % | 96.8 % |
| Wall | 18 mm | 53.3 % | 85.7 % |
| Window | 25 mm | 46.0 % | 88.0 % |
| Door | 26 mm | 45.1 % | 73.0 % |

- **Walls.** Many scanned walls stand in front of the modelled face, by 3 to 5 cm along the length of the building and on both sides of
  it. An error of the alignment cannot do that. The model does not say why.
- **Doors** are shut in the scene, because this model does not say how they open. Some scanned doors are far from that, as open ones would be.
- **Things.** Between 10 cm and 1.2 m above the floor, 34.5 m² are taken by things the model does not have, 13 % of the scanned floor. The
  model does have some desks and cabinets; boxes, robots, dividers and most chairs are far from anything in it.

A level lidar with 360 beams, at 100 places with 40 cm free around them:

| Height | Beams within 5 cm | Within 10 cm | Scan nearer by more than 20 cm | First thing met in the scan: building / things / unnamed points |
|---|---|---|---|---|
| 0.3 m | 15.5 % | 29.5 % | 52.5 % | 30 % / 47 % / 23 % |
| 1.2 m | 25.6 % | 42.1 % | 36.3 % | 49 % / 36 % / 15 % |

Of the beams that met the building itself first, 71 % and 74 % were within 10 cm. So a lidar simulated in the bare model is not a
stand-in for one in the furnished room, and most of the difference is furniture.

### With furniture put in at random

The same comparison with `luxdata furnish` scenes of the model, three seeds, each about 150 pieces on 13 % of the open floor
(the share measured above). Nothing was put where the real furniture stands; only how much of it there is was taken from the
scan.

| Scene | Floor taken, 0.1 to 1.2 m | Lidar at 0.3 m: median reach | Under 1 m | Lidar at 1.2 m: median reach | Beams within 10 cm of the scan, 0.3 m / 1.2 m |
|---|---|---|---|---|---|
| Scan | 86.3 m² | 1.98 to 2.09 m | 14 to 18 % | 2.50 to 2.68 m | |
| Bare model | 48.7 m² | 2.70 m | 7 % | 2.92 m | 30 % / 42 % |
| Furnished, three seeds | 83.2 to 85.0 m² | 1.65 to 1.90 m | 21 to 24 % | 2.46 to 2.58 m | 21 to 24 % / 35 to 39 % |

The scan's columns differ a little between rows because each scene leaves other places free for the lidar.

- **How much stands in the way now matches**, and so does how far a lidar reaches at 1.2 m. At 0.3 m the furnished scenes are a
  little more crowded than the room: low beams stop sooner than in the scan.
- **Beam by beam they agree less**, because the pieces are not where the real ones are. Furniture at random makes a scene like the
  room, not a copy of it.

## Limits

- **The model was made of the place as it is, not drawn before it was built**, and possibly from this very scan. The figures say
  nothing about how far a building differs from its design, and they are the good case.
- The alignment uses the same walls, floors and ceilings that are measured afterwards, so a shift common to all of them does not show.
- The scan is the scanner's, not a robot's. The lidar in the scan is read from joined, thinned points and comes out about 7 mm short in the
  made-up room.
- A fifth of the thinned points has no label in the data; they are kept and listed apart.
- One storey of one building. The model has no rooms, so no route was tested.

## Data

Abreu, N., Souza, R., Pinto, A., Matos, A., Pires, M.: *Indoor point cloud dataset for BIM related applications*, INESC TEC,
<https://doi.org/10.5281/zenodo.7948116>. Zenodo states CC BY 4.0; the institute's own repository states Attribution-ShareAlike. The data is
not in this repository, only figures measured on it.
