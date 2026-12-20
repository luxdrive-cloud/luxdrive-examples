# Sample models

Public IFC models used by the examples and tests of the converter. The model files are **not in this repository**:
`python fetch.py` downloads them and checks each against a recorded SHA-256. Only models under a license that allows
use and redistribution with this MIT-licensed code are listed; each keeps its own license and copyright notice.

## Digital Hub

An office building in Germany, as four IFC4 files exported from Autodesk Revit 2019: architecture, heating,
plumbing and ventilation.

| | |
|---|---|
| Author and rights holder | RWTH Aachen University - E3D Institute of Energy Efficiency and Sustainable Building |
| License | MIT, Copyright (c) 2020 (see [`digital_hub/LICENSE.txt`](digital_hub/LICENSE.txt)) |
| Original source | <https://github.com/RWTH-E3D/DigitalHub> (its `LICENSE` is the same MIT text; checked 2026-12-20) |
| Downloaded from | [IFC-Bench](https://huggingface.co/datasets/ifc-bench/ifc-bench/tree/main/projects/digital_hub), revision `2cf7ed638dda9e2e5ab8ffbf235d66c938ad6bc1` |
| Files | `arc.ifc` (9.0 MB), `heating.ifc` (20.9 MB), `plumbing.ifc` (25.2 MB), `ventilation.ifc` (12.7 MB) |

What to expect from it:

- The architectural model is in metres, the three services models in millimetres.
- 3 storeys, 64 rooms, 64 doors. It has no `IfcRelSpaceBoundary`, so which rooms a door joins is not stated in the
  model; the converter works it out.
- Two open lounges on the upper storey have no door: they are open to the corridor. Six rooms are lift and service
  shafts that nothing leads to.
- A few doors have their overall width and height the other way round; the validator reports them.

```powershell
python fetch.py digital_hub
luxdata convert-ifc -o ..\out\digital-hub --name "Digital Hub" --license MIT `
    --rights-holder "RWTH Aachen University - E3D Institute of Energy Efficiency and Sustainable Building" `
    --origin-url "https://github.com/RWTH-E3D/DigitalHub" `
    digital_hub\arc.ifc digital_hub\heating.ifc digital_hub\plumbing.ifc digital_hub\ventilation.ifc
luxdata validate ..\out\digital-hub
```

### Reference

[`digital_hub/reference/e01_doors.json`](digital_hub/reference/e01_doors.json) lists, for the 25 doors of the upper
storey (`E01_OKRD`), the two rooms each one joins. It was read by eye from a plan of the storey drawn from the room
outlines and door positions, with the converter's own connections hidden. Mind its limits, which the file states
too: the plan comes from the same model geometry the converter reads, so the reference checks the converter's
reasoning and not the model against the building; it covers one storey; and the converter's developer made it.

A dataset made from a sample is a derived work of that model: keep the license and the rights holder with it. The
converter writes both into `dataset.json` when you pass them as above.
