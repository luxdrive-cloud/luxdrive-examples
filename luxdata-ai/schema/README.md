# LUXData dataset specification 0.1

A LUXData dataset describes one building as records a program can use: where the spaces are, what objects there
are, what each one is, and how they relate. Every record keeps the identifier of the BIM object it came from, and
every value says where it comes from.

This is version 0.1: the **as-designed** state, read from the model, with the relations the model states itself.
Relations that have to be worked out (which rooms a door joins, what a beam rests on, what closing a valve isolates)
come in later versions and will be marked as inferred. The JSON Schemas are in [`v0.1/`](v0.1).

## Files

A dataset is a folder:

| File | Holds | Schema |
|---|---|---|
| `dataset.json` | The manifest: version, sources, units, coordinate frame, counts | [`dataset.schema.json`](v0.1/dataset.schema.json) |
| `spaces.jsonl` | Site, buildings, storeys and rooms, one per line | [`space.schema.json`](v0.1/space.schema.json) |
| `entities.jsonl` | Objects and systems, one per line | [`entity.schema.json`](v0.1/entity.schema.json) |
| `relations.jsonl` | Relations between them, one per line | [`relation.schema.json`](v0.1/relation.schema.json) |

The record files are JSON Lines (UTF-8, one JSON object per line), sorted by identifier, so that a large building
can be read a line at a time and two runs on the same input give the same files.
[`common.schema.json`](v0.1/common.schema.json) holds the definitions the others share.

## Rules

### Identifiers

An identifier is a source prefix and the source's own stable key:

| Prefix | Key | Example |
|---|---|---|
| `ifc:` | IFC `GlobalId` | `ifc:03fYK2KZb9bQXMSPptFYJv` |
| `rvt:` | Revit `UniqueId` | reserved; no Revit reader in 0.1 |
| `ds:` | a name the dataset defines itself | reserved |

The identifier is not invented and not renumbered: exporting the same model again gives the same identifiers, and
an identifier leads back to one object in the model. An identifier is used by one record only, across spaces and
entities together.

### Units and frame

- Lengths are metres, angles radians, mass kilograms, time seconds. Field names carry the unit (`_m`, `_m2`).
- Source lengths are converted with the source's own unit; the factor is recorded per source as
  `length_unit_to_m`. Two files of one building often differ (metres and millimetres).
- All coordinates are in the frame `map`: the project coordinate system of the primary source, right-handed,
  Z up. Where the source places the project on the earth, `dataset.json` records it as the frame's
  `georeference` (latitude, longitude, elevation, true north).
- A dataset from several source files assumes they share one coordinate system. Version 0.1 does not check it.

### Where a value comes from

A value that can be wrong carries its source:

```json
{ "value": 0.9, "value_source": "design", "basis": "IfcDoor.OverallWidth" }
```

| `value_source` | Meaning |
|---|---|
| `measured` | Measured on site |
| `manufacturer` | From the manufacturer's data |
| `design` | Stated in the design model |
| `sensor` | Observed by a sensor |
| `inferred` | Worked out by an algorithm |
| `synthetic` | Generated |
| `assumed` | A placeholder somebody chose |
| `unknown` | Not known; the value is `null` |

Two rules, both enforced by the schema: a value of `null` has `value_source` `unknown`, and a value that is not
`null` never has. `null` means "not known". A room whose `is_external` is `null` has not been said to be indoors.

Version 0.1 writes `design` and `unknown` only.

### Spaces

`kind` is `site`, `building`, `storey` or `room`. `parent` is the space a space is part of. A storey has its
`elevation_m`; a room has its box (`geometry`), `area_m2`, `height_m` and `is_external` as far as the model gives
them.

When a building comes as several files, the first one given is the primary source and its site, building and
storeys are the dataset's. The other files' copies are matched to them - storeys by elevation, within 0.05 m - and
listed under `aliases`. A storey that matches none is added as its own storey and reported in the manifest's
`notes`.

### Entities

An entity is an object of the building, or a system. It has:

- `source`: the source file, the source class and the source key.
- `semantic`: the dataset's `class` and `domain`, with the `source_class`, `predefined_type` and `type_name` kept
  beside them.
- `storey`: the storey the model files the object under.
- `geometry`: the placement origin and an axis-aligned box in `map`, or `null` when no geometry could be read.
- `dimensions`, `materials`, `properties` where the model has them. `properties` in 0.1 are `is_external`,
  `load_bearing` and `fire_rating`, read from the `Pset_…Common` property sets.

Openings, distribution ports, annotations and grids are not entities.

### Classes

| `class` | `domain` | From |
|---|---|---|
| `Wall` | architecture | `IfcWall` |
| `CurtainWall` | architecture | `IfcCurtainWall` |
| `Door` | architecture | `IfcDoor` |
| `Window` | architecture | `IfcWindow` |
| `Stair` | architecture | `IfcStair` |
| `StairFlight` | architecture | `IfcStairFlight` |
| `Ramp` | architecture | `IfcRamp` |
| `RampFlight` | architecture | `IfcRampFlight` |
| `Railing` | architecture | `IfcRailing` |
| `Covering` | architecture | `IfcCovering` |
| `Roof` | architecture | `IfcRoof` |
| `Plate` | architecture | `IfcPlate` |
| `TransportElement` | architecture | `IfcTransportElement` |
| `Column` | structure | `IfcColumn` |
| `Beam` | structure | `IfcBeam` |
| `Slab` | structure | `IfcSlab` |
| `Member` | structure | `IfcMember` |
| `Footing` | structure | `IfcFooting` |
| `Pile` | structure | `IfcPile` |
| `PipeSegment` | mep | `IfcPipeSegment` |
| `PipeFitting` | mep | `IfcPipeFitting` |
| `DuctSegment` | mep | `IfcDuctSegment` |
| `DuctFitting` | mep | `IfcDuctFitting` |
| `CableCarrierSegment` | mep | `IfcCableCarrierSegment` |
| `CableSegment` | mep | `IfcCableSegment` |
| `Valve` | mep | `IfcValve` |
| `Pump` | mep | `IfcPump` |
| `Fan` | mep | `IfcFan` |
| `Tank` | mep | `IfcTank` |
| `Sensor` | mep | `IfcSensor` |
| `SpaceHeater` | mep | `IfcSpaceHeater` |
| `AirTerminal` | mep | `IfcAirTerminal` |
| `SanitaryTerminal` | mep | `IfcSanitaryTerminal` |
| `FireSuppressionTerminal` | mep | `IfcFireSuppressionTerminal` |
| `UnitaryEquipment` | mep | `IfcUnitaryEquipment` |
| `FlowTerminal` | mep | `IfcFlowTerminal` |
| `FlowController` | mep | `IfcFlowController` |
| `FlowMovingDevice` | mep | `IfcFlowMovingDevice` |
| `FlowStorageDevice` | mep | `IfcFlowStorageDevice` |
| `FlowTreatmentDevice` | mep | `IfcFlowTreatmentDevice` |
| `EnergyConversionDevice` | mep | `IfcEnergyConversionDevice` |
| `FlowSegment` | mep | `IfcFlowSegment` |
| `FlowFitting` | mep | `IfcFlowFitting` |
| `ControlElement` | mep | `IfcDistributionControlElement` |
| `DistributionElement` | mep | `IfcDistributionElement` |
| `Furnishing` | furnishing | `IfcFurnishingElement` |
| `GeographicElement` | site | `IfcGeographicElement` |
| `System` | system | `IfcSystem` |
| `Other` | other | any other `IfcElement` |

A source class is matched by itself and then by its supertypes, so `IfcWallStandardCase` is a `Wall`. An object
whose class is not in the table is kept as `Other`, with its `source_class`, and the validator reports it.

### Relations

Read as: `source` `type` `target`.

| `type` | Meaning | Read from |
|---|---|---|
| `contains` | A space contains a space or an entity | `IfcRelAggregates`, `IfcRelContainedInSpatialStructure` |
| `part_of` | An entity is a part of another entity | `IfcRelAggregates` |
| `hosted_by` | A door or window sits in an opening of the target | `IfcRelFillsElement`, `IfcRelVoidsElement` |
| `member_of` | An entity belongs to a system | `IfcRelAssignsToGroup` |

Every relation carries `value_source` and `basis`. Each (type, source, target) appears once.

## Checks

`luxdata validate` reports errors and warnings.

| Error | Meaning |
|---|---|
| `schema` | A record does not match its schema |
| `duplicate_id` | An identifier is used by more than one record |
| `missing_reference` | A parent, storey, relation end or source that is not in the dataset |
| `duplicate_relation` | The same relation written twice |
| `count` | The manifest's counts differ from the files |
| `geometry` | A box whose minimum is above its maximum |

| Warning | Meaning |
|---|---|
| `no_storey` | An object filed under no storey |
| `no_geometry` | An object whose geometry could not be read |
| `unclassified` | An object kept as `Other` |
| `door_proportions` | A door wider than it is high; the source may have the two swapped |
| `no_area` | A room without a floor area |
| `no_parent` | A storey or room with no parent |

A dataset with no errors is consistent with this specification. It is not thereby correct: the checks cannot tell
whether the model matches the building.

## Not in 0.1

Door-to-room connections and routes (the space graph), structural support relations, pipe and duct connectivity,
physical properties (mass, friction, joints), affordances, observed state, and the as-built, as-observed and
predicted states.
