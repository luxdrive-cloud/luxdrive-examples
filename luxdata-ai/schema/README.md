# LUXData dataset specification 0.4

A LUXData dataset describes one building as records a program can use: where the spaces are, what objects there
are, what each one is, and how they relate. Every record keeps the identifier of the BIM object it came from, and
every value says where it comes from.

This is version 0.4: the **as-designed** state, read from the model. It holds the relations the model states
itself, including how the building services are joined at their ports, and two things worked out from geometry and
marked as inferred: the **space graph** (which rooms each door, stair and open passage joins) and **what rests on
what**. The JSON Schemas are in [`v0.4/`](v0.4); what changed between versions is at the [end](#changes).

## Files

A dataset is a folder:

| File | Holds | Schema |
|---|---|---|
| `dataset.json` | The manifest: version, sources, units, coordinate frame, counts | [`dataset.schema.json`](v0.4/dataset.schema.json) |
| `spaces.jsonl` | Site, buildings, storeys and rooms, one per line | [`space.schema.json`](v0.4/space.schema.json) |
| `entities.jsonl` | Objects and systems, one per line | [`entity.schema.json`](v0.4/entity.schema.json) |
| `relations.jsonl` | Relations between them, one per line | [`relation.schema.json`](v0.4/relation.schema.json) |

The record files are JSON Lines (UTF-8, one JSON object per line), sorted by identifier, so that a large building
can be read a line at a time and two runs on the same input give the same files.
[`common.schema.json`](v0.4/common.schema.json) holds the definitions the others share.

## Rules

### Identifiers

An identifier is a source prefix and the source's own stable key:

| Prefix | Key | Example |
|---|---|---|
| `ifc:` | IFC `GlobalId` | `ifc:03fYK2KZb9bQXMSPptFYJv` |
| `rvt:` | Revit `UniqueId` | `rvt:01234567-89ab-cdef-0123-456789abcdef-0001e240` |
| `ds:` | a name the dataset defines itself | `ds:storey-3f2a…`: a level of a Revit export that has only its name |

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

This version writes `design`, `inferred`, `unknown` and, for how far a door opens, `assumed`.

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
storeys are the dataset's. The other files' copies are matched to them - the nearest storey by elevation, within 0.05 m - and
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

A building-services object also has `ports`: how many connection points it has (`count`) and how many of them are
joined to nothing in the model (`unconnected`). An unconnected port is an open end: the line may go on outside the
model, or the model may be unfinished there.

Openings, distribution ports, annotations and grids are not entities.

### How a door opens

A door read from IFC with geometry has an `opening`:

- `operation`: what the model states, for example `SINGLE_SWING_LEFT`, or `null`.
- `joints`: one per hinged leaf. `axis` is a unit vector and `pivot_m` a point on it, both in `map`. Opening is a
  positive angle about the axis from 0 (closed) to `upper_rad`. The axis is `design`; the pivot is `inferred` from the
  edge of the leaf, or of the whole door where no leaf can be told apart (`basis` says which), so it is where the hinge
  side is and not a measured hinge pin; `upper_rad` is `assumed` to be a quarter turn, because models do not say how far
  a door opens.
- `handle_check`: whether the door's own shape bears the operation out.

The check is there because exports get this wrong. IFC defines left and right as seen along the +Y axis of the door's
placement, the direction the leaf swings to. A handle is found as a separate narrow piece of the shape at hand height,
away from the edge; hinges and handle belong on opposite sides.

| `handle_check` | Meaning | `joints` |
|---|---|---|
| `agrees` | The handle is on the side away from the hinges | given |
| `no_handle_found` | Nothing to compare with; the statement is taken as it is | given |
| `disagrees` | The handle is on the side the operation puts the hinges | none |
| `not_checked` | A double door, or an operation that is not a hinged one | double doors only |

A door that disagrees is left without a joint and not corrected: either its side or the way it faces is wrong, and the
shape does not say which. In the sample models this is 9 of 64 doors (Digital Hub) and 4 of 34 (Fantasy Office
Building 1). Sliding, folding and revolving doors, and doors that swing both ways, have no joint in this version. A
Revit export does not say how its doors open, so those doors have no `opening`.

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

A Revit element is classed by its built-in category, which is coarser than an IFC class. Pipe and duct accessories
hold valves, strainers, drains and dampers alike, so they are the general `DistributionElement` and never `Valve`;
`OST_StructuralFraming` holds braces as well as beams. The domain is the class's own, as above; a category that is not
listed is `Other`.

| Revit category | `class` |
|---|---|
| `OST_Walls` | `Wall` |
| `OST_StackedWalls` | `Wall` |
| `OST_CurtainWallPanels` | `Plate` |
| `OST_CurtainWallMullions` | `Member` |
| `OST_Doors` | `Door` |
| `OST_Windows` | `Window` |
| `OST_Stairs` | `Stair` |
| `OST_MultistoryStairs` | `Stair` |
| `OST_StairsRuns` | `StairFlight` |
| `OST_StairsLandings` | `Slab` |
| `OST_StairsStringerCarriage` | `Member` |
| `OST_Ramps` | `Ramp` |
| `OST_StairsRailing` | `Railing` |
| `OST_StairsRailingBaluster` | `Railing` |
| `OST_RailingTopRail` | `Railing` |
| `OST_RailingSupport` | `Railing` |
| `OST_Ceilings` | `Covering` |
| `OST_Roofs` | `Roof` |
| `OST_Columns` | `Column` |
| `OST_StructuralColumns` | `Column` |
| `OST_StructuralFraming` | `Beam` |
| `OST_Floors` | `Slab` |
| `OST_StructuralFoundation` | `Footing` |
| `OST_StructuralTruss` | `Member` |
| `OST_PipeCurves` | `PipeSegment` |
| `OST_FlexPipeCurves` | `PipeSegment` |
| `OST_PipeFitting` | `PipeFitting` |
| `OST_DuctCurves` | `DuctSegment` |
| `OST_FlexDuctCurves` | `DuctSegment` |
| `OST_DuctFitting` | `DuctFitting` |
| `OST_CableTray` | `CableCarrierSegment` |
| `OST_Conduit` | `CableCarrierSegment` |
| `OST_CableTrayFitting` | `FlowFitting` |
| `OST_ConduitFitting` | `FlowFitting` |
| `OST_DuctTerminal` | `AirTerminal` |
| `OST_PlumbingFixtures` | `SanitaryTerminal` |
| `OST_Sprinklers` | `FireSuppressionTerminal` |
| `OST_LightingFixtures` | `FlowTerminal` |
| `OST_PipeAccessory` | `DistributionElement` |
| `OST_DuctAccessory` | `DistributionElement` |
| `OST_MechanicalEquipment` | `DistributionElement` |
| `OST_ElectricalEquipment` | `DistributionElement` |
| `OST_ElectricalFixtures` | `DistributionElement` |
| `OST_Casework` | `Furnishing` |
| `OST_Furniture` | `Furnishing` |

### Relations

Read as: `source` `type` `target`.

| `type` | Meaning | Read from |
|---|---|---|
| `contains` | A space contains a space or an entity | `IfcRelAggregates`, `IfcRelContainedInSpatialStructure` |
| `part_of` | An entity is a part of another entity | `IfcRelAggregates` |
| `hosted_by` | A door or window sits in an opening of the target | `IfcRelFillsElement`, `IfcRelVoidsElement` |
| `member_of` | An entity belongs to a system | `IfcRelAssignsToGroup` |
| `connected_to` | Two building-services objects are joined at a port | `IfcRelConnectsPorts` |
| `connects` | A door, stair, ramp or lift gives passage into a room | worked out: the space graph; a Revit door: its From Room and To Room |
| `open_to` | Two rooms are not walled off from each other; written once per pair | worked out: the space graph |
| `supported_by` | An object rests on another | worked out: structure |

Every relation carries `value_source` and `basis`. Each (type, source, target) appears once. A worked-out relation
has `value_source` `inferred` and a `detail` with the numbers behind it.

### The space graph

The rooms are the nodes. Two rooms are neighbours when one connector `connects` both, or when they are `open_to`
each other. Many models do not say which rooms a door joins (IFC has `IfcRelSpaceBoundary` for it, and exports often
leave it out), so it is worked out. Revit does say it for doors: those relations are `design`, with `detail.side`
`from` or `to`, and the rest of this section does not apply to them.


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

### Building services

`connected_to` is the model's own statement: two objects whose ports the model joins. Where one port is a source
and the other a sink, the relation runs from the source's object to the sink's and `detail.flow` is
`source_to_target`; otherwise the two are written in identifier order and `detail.flow` is `not_stated`. The
direction is what the ports say, which is how the model was drawn and not a measured flow.

From these relations a reader can ask what shuts an object off: spread from it along the connections and stop at
every valve. `luxdata isolate` does this. It treats as shutting every valve except the types that let flow pass
one way, relieve it or mix it (`CHECK`, `SAFETY`, `PRESSURERELIEF`, `PRESSUREREDUCING`, `AIRRELEASE`,
`ANTIVACUUM`, `MIXING`, `DIVERTING`, `CHANGEOVER`, `COMMISSIONING`, `DOUBLEREGULATING`, `REGULATING`,
`DRAWOFFCOCK`). A valve whose type the model does not state is used and reported as such. The answer is a property
of the drawing: it does not know which valves exist on site, whether they hold, or what else feeds the section.

### Structure

`supported_by` is worked out from the objects' boxes and is the crudest part of this version. B supports A when
B starts at least 0.1 m below A's underside, reaches up to it (within 0.06 m) or runs through it, and the two
overlap in plan by at least 0.01 m². A beam also rests on a column or wall it meets at the face (within 0.05 m),
because beams are usually drawn between their supports.

| What is carried | By |
|---|---|
| `Slab` | `Column`, `Wall`, `Beam`, `Footing`, `Pile` |
| `Beam` | `Column`, `Wall` |
| `Column` | `Slab`, `Footing`, `Pile`, `Column`, `Beam`, `Wall` |
| `Wall` | `Slab`, `Footing`, `Pile`, `Wall`, `Beam` |
| `Footing` | `Pile` |

`detail` has the plan overlap (`overlap_m2`, 0 for a beam meeting a face) and the vertical gap (`gap_m`, negative
when the support runs into or through what it carries). Know its limits before using it:

- **Every wall that reaches a slab is credited as a support**, including light partitions. Where the model states
  whether the support is load-bearing, `detail.support_stated_load_bearing` passes that on, so the relations the
  model calls non-bearing can be dropped. Many models do not state it, or state `false` for every wall.
- The boxes are axis-aligned. An object that runs diagonally in plan, or an L-shaped slab, can be credited with a
  support it only passes near.
- A beam is never said to rest on a slab or another beam, and a slab never on a slab.
- Nothing here knows about loads or connections. It answers "what is under this", not "what carries this".

`dataset.json` records the method and the tolerances under `structure`.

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
| `door_opening_disputed` | A door whose handle is on the side its operation puts the hinges |
| `door_without_joint` | A door whose operation is not stated, or not one this version describes |
| `no_area` | A room without a floor area |
| `no_parent` | A storey or room with no parent |
| `door_joins_no_room` | A door that stands at the edge of no room |
| `room_unreached` | A room no door, stair or open passage leads to (a shaft, or a lift with no modelled door) |
| `graph_source` | A worked-out relation that says `design` (a Revit door's rooms are stated, not worked out) |
| `port_joined_to_nothing` | A building-services object with a port the model joins to nothing |
| `nothing_below` | A column or beam under which no support was found |

A dataset with no errors is consistent with this specification. It is not thereby correct: the checks cannot tell
whether the model matches the building.

## Not in 0.4

Pipe sizes, media and capacities; clear widths and thresholds; mass and friction; which part of a door is the leaf;
affordances; observed state (open, locked, valve position); and the as-built, as-observed and predicted states.

## Changes

**0.4** (2026-12-21)
- `opening` on doors, with a joint per hinged leaf and a check against the handle.
- Warnings `door_opening_disputed`, `door_without_joint`.

**0.3** (2026-12-20)
- Relation `connected_to` with `detail.flow`; `ports` on building-services objects.
- Relation `supported_by`; `structure` in `dataset.json`.
- Warnings `port_joined_to_nothing`, `nothing_below`.

**0.2** (2026-12-20)
- Relations `connects` and `open_to`, with `detail`; the space graph.
- `footprint` on rooms.
- `space_graph` in `dataset.json`.
- Errors `graph`; warnings `door_joins_no_room`, `room_unreached`, `graph_source`.

**0.1** (2026-12-20): spaces, entities and the model's own relations.
