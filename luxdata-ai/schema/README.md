# LUXData dataset specification 0.2

A LUXData dataset describes one building as records a program can use: where the spaces are, what objects there
are, what each one is, and how they relate. Every record keeps the identifier of the BIM object it came from, and
every value says where it comes from.

This is version 0.2: the **as-designed** state, read from the model, with the relations the model states itself
and the **space graph** - which rooms each door, stair and open passage joins - worked out from geometry and marked
as inferred. What a beam rests on and what closing a valve isolates come in later versions. The JSON Schemas are in
[`v0.2/`](v0.2); what changed since 0.1 is at the [end](#changes).

## Files

A dataset is a folder:

| File | Holds | Schema |
|---|---|---|
| `dataset.json` | The manifest: version, sources, units, coordinate frame, counts | [`dataset.schema.json`](v0.2/dataset.schema.json) |
| `spaces.jsonl` | Site, buildings, storeys and rooms, one per line | [`space.schema.json`](v0.2/space.schema.json) |
| `entities.jsonl` | Objects and systems, one per line | [`entity.schema.json`](v0.2/entity.schema.json) |
| `relations.jsonl` | Relations between them, one per line | [`relation.schema.json`](v0.2/relation.schema.json) |

The record files are JSON Lines (UTF-8, one JSON object per line), sorted by identifier, so that a large building
can be read a line at a time and two runs on the same input give the same files.
[`common.schema.json`](v0.2/common.schema.json) holds the definitions the others share.

## Rules

### Identifiers

An identifier is a source prefix and the source's own stable key:

| Prefix | Key | Example |
|---|---|---|
| `ifc:` | IFC `GlobalId` | `ifc:03fYK2KZb9bQXMSPptFYJv` |
| `rvt:` | Revit `UniqueId` | reserved; no Revit reader yet |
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
- A dataset from several source files assumes they share one coordinate system. This version does not check it.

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

This version writes `design`, `inferred` and `unknown`.

### Spaces

`kind` is `site`, `building`, `storey` or `room`. `parent` is the space a space is part of. A storey has its
`elevation_m`; a room has its box (`geometry`), `area_m2`, `height_m` and `is_external` as far as the model gives
them.

A room also has its `footprint`: the outline of its floor as closed loops of `[x, y]` points in `map`, with the
floor's height `z_m`. It is the downward-facing side of the room's volume in the model, with the points on straight
runs removed. A room with a column or a core in it has more than one loop; outer boundaries and holes are not told
apart in this version. `footprint` is `null` when the room has no volume to read, and absent when geometry was not
read at all.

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
- `dimensions`, `materials`, `properties` where the model has them. `properties` in this version are `is_external`,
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
| `connects` | A door, stair, ramp or lift gives passage into a room | worked out: the space graph |
| `open_to` | Two rooms are not walled off from each other; written once per pair | worked out: the space graph |

Every relation carries `value_source` and `basis`. Each (type, source, target) appears once. A worked-out relation
has `value_source` `inferred` and a `detail` with the numbers behind it.

### The space graph

The rooms are the nodes. Two rooms are neighbours when one connector `connects` both, or when they are `open_to`
each other. Many models do not say which rooms a door joins (IFC has `IfcRelSpaceBoundary` for it, and exports often
leave it out), so it is worked out:

- **Doors.** The door's plane is the long horizontal direction of its own shape. A point is taken at standing
  height (1.0 m) a short way out from each face - 0.15 m, then 0.3, 0.5 and 0.8 m until it lands in a room's
  footprint. `detail` records the side (`a` or `b`) and the distance used (`probe_m`). A door with a room on one
  side only leads outside, or into a space the model has no room for.
- **Stairs, ramps and lifts** connect every room their own footprint lies in, on each storey they pass. One stair
  between three storeys therefore joins three stairwell rooms.
- **Open passages.** Two rooms on one storey are `open_to` each other where their outlines run along each other
  within 0.05 m for at least 0.8 m with no wall, window, door, plate, member, railing, column or unclassified
  object standing there, checked at 0.3, 1.0 and 1.7 m above the floor. `detail.clear_width_m` is the longest clear
  run. An open-plan area next to a corridor is found this way; two rooms with a wall between them are not, because
  a wall's thickness keeps their outlines apart.

`dataset.json` records the method and these distances under `space_graph`. The graph says where passage is
geometrically possible in the design. It does not say a door is unlocked, opens, or is wide enough for a given
robot: a door's `dimensions` are the overall size in the model, not a clear width.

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
| `graph` | A `connects` that does not point at a room, or an `open_to` that does not join two rooms |

| Warning | Meaning |
|---|---|
| `no_storey` | An object filed under no storey |
| `no_geometry` | An object whose geometry could not be read |
| `unclassified` | An object kept as `Other` |
| `door_proportions` | A door wider than it is high; the source may have the two swapped |
| `no_area` | A room without a floor area |
| `no_parent` | A storey or room with no parent |
| `door_joins_no_room` | A door that stands at the edge of no room |
| `room_unreached` | A room no door, stair or open passage leads to (a shaft, or a lift with no modelled door) |
| `graph_source` | A worked-out relation that says `design` |

A dataset with no errors is consistent with this specification. It is not thereby correct: the checks cannot tell
whether the model matches the building.

## Not in 0.2

Structural support relations, pipe and duct connectivity, clear widths and thresholds, physical properties (mass,
friction, joints), affordances, observed state (open, locked), and the as-built, as-observed and predicted states.

## Changes

**0.2** (2026-12-20)
- Relations `connects` and `open_to`, with `detail`; the space graph.
- `footprint` on rooms.
- `space_graph` in `dataset.json`.
- Errors `graph`; warnings `door_joins_no_room`, `room_unreached`, `graph_source`.

**0.1** (2026-12-20): spaces, entities and the model's own relations.
