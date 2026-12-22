# LUXData AI

Tools that take a BIM model apart and put it back together as data: a Revit add-in that exports a model, a pipeline
that turns the export into a normalised building twin, a 3D viewer for it, and (in development) converters that write
datasets a robot can read: a space graph, structural assets and MEP assets.

This is the source of the digital twin in the [LUXDrive](https://luxdrive.cloud) web console, published under the MIT
license. Progress is reported at <https://luxdrive.cloud/luxdata-ai>.

Inside the code the toolset is called **BimTwin**; you will see that name in namespaces, packages and messages.

## What is here

| Folder | What it is | Stack |
|---|---|---|
| [`revit-bridge/`](revit-bridge) | The Revit add-in: a JSON-RPC bridge into a running Revit 2027, and a ribbon dialog that exports a model | C#, `net10.0-windows` |
| [`importer/`](importer) | Turns the add-in's extracts, or IFC files (`from-ifc`), into one normalised twin, and that into the viewer's bundle | Python, standard library only (`from-ifc` needs IfcOpenShell) |
| [`tools/`](tools) | GLB splitting by storey, element-identity stamping, a conformance check, and a bill of materials from a bare mesh | Python, PowerShell |
| [`blender-worker/`](blender-worker) | A headless Blender batch service (REST and SSE): the FBX to GLB conversion runs here | Python, FastAPI |
| [`backend/`](backend) | A telemetry simulator with alarms, work orders, energy, a time-to-limit forecast and isolation plans | Python, FastAPI |
| [`viewer/`](viewer) | The 3D dashboard and the room schedule window | Vite, React, three.js, React Three Fiber |
| [`docs/`](docs) | Why it was built (PRD), requirements and how far they are met (FRD), design and schemas (ARCHITECTURE), current state and reproduction commands (STATUS) | |

The dataset work, which reads IFC files or the add-in's exports and does not need Revit:

| Folder | What it is | Stack |
|---|---|---|
| [`schema/`](schema) | The dataset specification 0.4 and its JSON Schemas | JSON Schema 2020-12 |
| [`converter/`](converter) | `luxdata`: IFC files or Revit exports of one building to a dataset with its space graph, services network and supports; a validator; routes, plans and shut-off sections; one storey as an OpenUSD scene, furniture put into it at random, labelled views of it, and robot runs through it | Python, IfcOpenShell; Blender for the scene, the views and the runs |
| [`simulation/`](simulation) | Opens and shuts every door of an exported scene in a physics engine, drives the recorded runs again in it, and gets them through shut doors by pulling, being let through or automatic doors | Python, MuJoCo; Blender to read the scene |
| [`policy/`](policy) | Trains a driving policy on the runs (LeRobot's diffusion policy, and a small network to compare with) and lets it drive runs it has not seen | Python, LeRobot, PyTorch |
| [`samples/`](samples) | Public IFC models to try it on, downloaded by a script, with their sources and licenses | |

## Status

| Part | Status |
|---|---|
| Revit add-in, importer, tools, Blender worker, backend, viewer | Working, with tests. Built for and measured on one building of three Revit documents (MEP, architecture, structure) |
| A twin from IFC files, without Revit (`bimtwin_importer from-ifc`) | Working, with tests. Measured on Digital Hub: 4,115 services elements in seven systems, 4,208 connections, 64 rooms, three storeys |
| Publishing a twin into a LUXDrive project (`bimtwin_importer publish`) | Working, with tests against a stand-in server. One bundle of 35 files was published to a real server and opened there |
| Dataset specification 0.4, IFC to dataset, validator | Working, with tests. Writes what the model states: spaces, objects, their classes and the model's own relations |
| Space graph: which rooms each door, stair and open passage joins; routes | Working, with tests. Checked against a hand-read reference of one storey of one sample |
| Building services: what is joined to what at the ports; which valves shut an object off | Working, with tests. Read from the model's ports; not checked against a building |
| Structure: what rests on what | A first version from bounding boxes, with tests. Crude: it credits every wall that reaches a slab as a support |
| Revit exports to dataset | Working, with tests, on the exports of one building. Doors join rooms through Revit's From Room and To Room, which needs an export made with the add-in of 2026-12-20 or later |
| One storey as an OpenUSD scene with collision shapes and door hinges | Working for IFC, with tests. Passes OpenUSD's own validators, and all 37 door leaves of two sample storeys open and shut in MuJoCo. Leaf mass, opening angle and the gap around a leaf are assumed |
| Virtual camera, depth, object index and lidar along a walk through a storey, with OpenLABEL labels | Working for IFC, with tests. Checked against rays cast without the renderer. Ideal sensors, plain colours and made-up lamps; not compared with a real sensor |
| Runs of a simple robot from room to room, with state, action and a distance scan | Working for IFC, with tests. Moved by its speeds, without a physics engine; driven again in MuJoCo they all still arrive with the doors open, and stop at the first door that opens towards the robot with the doors shut; a robot that grips the handle and backs away gets all 47 through ([`simulation/`](simulation/)). [`lerobot-export/`](lerobot-export/) writes them as a LeRobotDataset v3.0 and reads them back |
| A driving policy learned from the runs ([`policy/`](policy/)) | Trained once. Following the planner's way with the doors open, it arrives in 42 of 46 new runs of the storey it learned on and 37 of 54 runs in another building; a small network that copies each frame, 10 and 10. With a safety filter on its commands and a planned way out when it is stuck, all 46 and all 55 runs of a fresh test, and, on another fresh test with the doors shut, in MuJoCo, with a rule pulling the doors (again when a leaf swings back), 39 of 39 and 55 of 55; no collision. Real sensors are not tested |
| Bulk rendering of the samples on a rented GPU ([`bulk/`](bulk/)) | Done once: 3,000 views for US$1.53 |
| Comparison with a real laser scan ([`field/`](field/)) | One storey of one laboratory, against a model of the place as it is |
| Furniture put into a scene at random (`luxdata furnish`) | Working, with tests. In the scanned laboratory it brings how much stands in the way, and how far a lidar reaches, close to the scan; sizes are assumed |
| A dataset with its scenes and runs as one package (`luxdata package`), published to a LUXDrive project (`publish-package`) | Working, with tests. Web Admin > CAFM > Robot datasets lists and downloads it |

Two things to know before you start:

- **The interface text is Korean.** The viewer, the Revit export dialog, the backend's messages and the system
  vocabulary in `importer/mapping/office_mapping.toml` are written in Korean, and tests assert on some of that text.
  The documentation is English. An English interface is not part of this release.
- **No model is included.** The pipeline was built against Autodesk's Revit sample project (three `.rvt` files with
  Japanese names such as `0_サンプル設備`), which is Autodesk's and is not redistributed here. Everything under
  `data/` is generated by the pipeline and is ignored by git. The documents quote measurements from that model.

## Running it

Each folder has its own README with requirements and commands. The short version, from this folder:

```powershell
blender-worker\start-worker.ps1          # :8777
cd backend ; python -m bimtwin_backend    # :8800
cd viewer  ; npm install ; npm run dev    # :5180  (the room schedule is /rooms.html)
# Start Revit 2027 with the add-in installed: the bridge listens on :8080 (loopback only)
```

The commands that regenerate the whole pipeline from a Revit model are in [docs/STATUS.md](docs/STATUS.md), section 8.

To show a built twin in LUXDrive, on the Digital twin page of a project:

```powershell
cd importer ; $env:PYTHONPATH = "src"
$env:LUXDRIVE_TOKEN = Read-Host "Token"   # projects.read, files.read, files.write, versions.write
python -m bimtwin_importer publish ..\data --project "My project" --dry-run
python -m bimtwin_importer publish ..\data --project "My project"
```

It uploads the files the viewer loads into the project's `.twin/_fm/` folder through the content API. Running it again
sends only the files that changed, as new versions.

A dataset with its scenes and robot runs goes to the project the same way, as one package that Web Admin > CAFM >
Robot datasets lists for download:

```powershell
python -m bimtwin_importer publish-package ..\converter\out\e01-package --project "My project" --dry-run
python -m bimtwin_importer publish-package ..\converter\out\e01-package --project "My project"
```

It uploads into `.twin/_luxdata/<package id>/`, checks every file against the package's `package.json` first, and sends
`package.json` last. The package is made by `luxdata package` (see [converter/README.md](converter/README.md#one-package-to-publish)).

The worker needs Blender: set `BW_BLENDER_EXE` to your `blender.exe` (see `blender-worker/.env.example`). The add-in
needs Revit 2027 and its API assemblies, which come with Revit and are not in this repository.

## Tests

```powershell
cd blender-worker ; pip install -e ".[dev]" ; python -m pytest -q
cd backend        ; pip install -e . pytest ; python -m pytest -q
cd importer       ; $env:PYTHONPATH = "src" ; python -m pytest -q
cd viewer         ; npx vitest run ; npx tsc -b --noEmit
cd converter      ; pip install -e ".[dev]" ; python -m pytest -q
```

`importer` has no dependencies of its own beyond pytest. Tests that need a real Blender or a running Revit skip when
there is none.

## License and third parties

The code in this folder is MIT-licensed, like the rest of this repository (see [`LICENSE`](../LICENSE)).

- The converter uses [IfcOpenShell](https://ifcopenshell.org) (LGPL-3.0) as an installed dependency; it is not
  copied here. The sample models keep their own licenses (see [`samples/`](samples)).
- [blender-mcp](https://github.com/ahujasid/blender-mcp) by Siddharth Ahuja (MIT) is a separate project that was used
  alongside this work. It is not copied here.
- Revit and Autodesk are trademarks of Autodesk, Inc. Blender is a trademark of the Blender Foundation. This project
  is not affiliated with either.
