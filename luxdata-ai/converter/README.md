# luxdata: BIM model to dataset

Reads the IFC files of one building and writes a LUXData dataset: spaces, entities and relations, with the BIM
identifier on every record and the source on every value. The format is the
[dataset specification 0.1](../schema/README.md).

Version 0.1 writes what the model states. It does not yet work anything out: no door-to-room connections, no
support relations, no pipe connectivity.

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
- `--no-geometry` skips the bounding boxes. It is much faster, and `geometry` is then `null`.

Bounding boxes come from IfcOpenShell's geometry engine and take most of the time (see the measurements below).

## Validate

```powershell
luxdata validate out\my-building --report out\my-building\report.json
```

Exit code 0 means no errors. Warnings do not fail the check; they are listed in the
[specification](../schema/README.md#checks).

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
| Records | 14,362: 69 spaces, 4,893 entities, 9,399 relations, and the manifest |
| Spaces | 1 site, 1 building, 3 storeys, 64 rooms. Each of the site, the building and the storeys has 3 aliases: the three services files' copies were matched to the architectural model's |
| Entities by domain | 4,115 building services, 384 architecture, 179 structure, 65 systems, 150 other |
| Relations | 4,896 `contains`, 4,266 `member_of`, 128 `part_of`, 109 `hosted_by` |
| Schema errors, duplicate identifiers, missing references | 0 |
| Warnings | 150 `unclassified` (parking bays, markings, trees and the like, modelled as `IfcBuildingElementProxy`), 8 `no_geometry`, 4 `door_proportions` |
| Objects with a bounding box | 4,820 of 4,828 |
| Objects filed under no storey | 0 |
| Time | 169 s to convert, 2 s to validate, on a desktop PC |
| Second run | The three record files were byte-identical |

These numbers say the output is consistent with the specification. They do not say the classes are right: nobody has
checked a sample of the objects against the building yet.

## Tests

```powershell
python -m pytest -q
```

The tests build a small building with IfcOpenShell, so they need no model file. They cover the conversion, the
merge of two source files with different units, the validator's errors and warnings, and that the class table in
the specification is the converter's.

## Layout

| File | What it does |
|---|---|
| `src/luxdata/ifc_source.py` | Reads one IFC file into records |
| `src/luxdata/dataset.py` | Joins several sources into one dataset; writes and reads the folder |
| `src/luxdata/vocabulary.py` | Which IFC class becomes which dataset class |
| `src/luxdata/validate.py` | Schema and consistency checks |
| `src/luxdata/cli.py` | The `luxdata` command |
