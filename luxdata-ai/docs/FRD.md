# BimTwin Functional Requirements (FRD)

**Written 2026-11-21 · Revised 2026-11-23 · Target v1 · Based on [PRD.md](PRD.md)**

If the PRD says "what we build and why", this document says **"what must work, and how far
it works today"**. Every item carries its implementation location and its verification method, and **what is not done is recorded as not done.**
The schema and structure are in [ARCHITECTURE.md](ARCHITECTURE.md), and the status summary is in [STATUS.md](STATUS.md).

## How to read this

| Status | Meaning |
|---|---|
| ✅ | Implemented and **verified by measurement** (a figure or a test in the Verification column) |
| ◑ | Partly implemented — the item states what is missing |
| ○ | Not implemented — only designed, or not started yet |
| ✖ | Explicitly out of scope (PRD §4.2 / §4.3) |
| ⏸ | **Stopped** — an item that, as of 2026-11-22, will not be taken further. This differs from not implemented: it was not left untouched, it was **decided to stop**, and the reason for each item is kept as written |

A requirement ID has the form `FR-<area>.<number>` and never changes once assigned.

**Target premise (revised 2026-11-22)**: the target is an office building with VRF air conditioning, and the system classification
uses the `systemClassification` declared by Revit as it is. The previous edition treated this model as a **surrogate**
for a FAB (semiconductor fabrication plant) and stated that facility-specific requirements were met by topological isomorphism — that premise has been
discarded ([PRD §0.2](PRD.md)). In the items below, "met" therefore does not mean met by surrogate;
it means **met for this building**.

---

## FR-1. Revit import

| ID | Requirement | Status | Implementation | Verification |
|---|---|---|---|---|
| FR-1.1 | Extract MEP elements, parameters and system topology from the model open in a running Revit 2027 | ✅ | `revit-bridge` `bimtwin_export_model` | 4,424 assets · 4,178 edges extracted |
| FR-1.2 | Extraction must be **read-only** and must not open any `Transaction` | ✅ | Every implemented command is read-only; write commands return `MethodNotFound` | PRD §4.3 boundary |
| FR-1.3 | Length units are exported uniformly in mm (Revit uses feet internally) | ✅ | `RevitFacts` feet×304.8 | Asset coordinates in mm |
| FR-1.4 | An exception on one element does not stop the whole extraction | ✅ | Defensive property access in `RevitFacts` | 4,424 items extracted without interruption |
| FR-1.5 | Graph quality is **reported along with the data** (isolated elements, open connectors, elements not assigned to a system) | ✅ | `quality` block | Required, because an incomplete graph gives confident wrong answers |
| FR-1.6 | Every element referenced by an edge must be inside the asset set (graph closure) | ✅ | `outsideFilter` asset supplement | Before the fix, 255 edges (6.1%) referenced absent elements |
| FR-1.7 | Export the 3D view to FBX and write the **document revision stamp** next to it as a sidecar | ✅ | `bimtwin_export_geometry` → `<name>.stamp.json` | `versionGuid`, `numberOfSaves`, `isModified` |
| FR-1.8 | Any command that modifies the model directly (create, delete, manipulate, tag, execute code) | ✖ | Not implemented on purpose | PRD §4.3 |
| FR-1.9 | Rooms are extracted with a **dedicated command** (they must be read through `BuiltInParameter`, not through the localized display name) | ✅ | `bimtwin_export_rooms` — `ROOM_AREA`/`ROOM_NUMBER`/`ROOM_NAME`/`ROOM_PERIMETER` | 113 rooms · 6,015.87 m² · 0 unplaced. Reading by display name silently returns empty values in a Japanese Revit |
| FR-1.11 | Export the **materials** of elements (including transparency and color) | ✅ | `MaterialCatalog` — `Element.GetMaterialIds(false)` → `Material.Transparency/Color/Class`. Read-only | 152 materials · **0** lookup failures. This is not possible through instance parameters — every `マテリアル-*` in this model is `<카테고리별>` (By Category), and walls have none at all |
| FR-1.10 | **Refuse an export from a nearly empty view** | ✅ | `GeometryExport.MeasureCoverage` — elements of the in-scope categories in the view / in the whole document, refused below 25%. Bypassed with `allowPartialView` | The dialog remembers the view, so the export ran twice from the working view `AW1` (69/6,327 = 1.1%) and a 0.4 MB FBX **passed every later stage**. The three paths (negative, positive, bypass) were verified live |

---

## FR-2. Geometry pipeline

| ID | Requirement | Status | Implementation | Verification |
|---|---|---|---|---|
| FR-2.1 | Convert FBX to GLB for web delivery | ✅ | `blender-worker` convert job | 1,988,717 triangles |
| FR-2.2 | Conversion is separated into an external batch service so that it blocks neither the UI nor Revit | ✅ | `blender-worker` REST + SSE, one headless subprocess per job | 77 tests |
| FR-2.3 | Geometry nodes must be identifiable **by UniqueId** | ✅ | `glb_stamp.py` → node `extras{elementId, uniqueId}` | UniqueId display confirmed in the viewer |
| FR-2.4 | **Detect and refuse a revision mismatch** between geometry and asset data | ✅ | Stamper refusal + importer re-check (**per model**) + `--strict-revision` | All 33 sets are `verifiedSets`, 0 mismatches. A cross-document stamp is refused with exit code 1 |
| FR-2.5 | Geometry must be split by floor so that it can be loaded selectively | ✅ | `split_by_level.py` | 11 sets per model × 3 = **33 sets**. The three models are cut with **the same band table** (`_bands.json`) |
| FR-2.6 | A floor set must contain the elements that **physically pass through that floor** (not by the level property) | ✅ | `MODE=spatial`, `world_z_range`/`bands_touched` | The whole 25.04 m riser is shown with 1F alone · 162 spanning |
| FR-2.7 | Floor boundaries are derived from measurement (the floor elevation cannot be read directly from Revit) | ✅ | Midpoint of the medians of the asset bboxes of adjacent floors | `1.19 … 30.58` m |
| FR-2.8 | Height is judged by the actual vertices (bounding boxes are forbidden) | ✅ | `world_z_range` | For a FamilyInstance the Revit box always exceeds the visible solid |
| FR-2.9 | Splitting **does not discard** node extras | ✅ | `split_by_level.py` `export_extras=True`, after which `glb_stamp.py` **merges** (does not overwrite) | The 16,706 parameters planted by the add-in (IfcGUID, level, type) used to remain only in the ALL set and disappear from the 10 per-floor sets |

---

## FR-3. Building the twin model

| ID | Requirement | Status | Implementation | Verification |
|---|---|---|---|---|
| FR-3.1 | The persistent key of an asset must be the Revit **UniqueId** (PRD §1.4, 100% ID stability) | ✅ | `asset.uid` | ElementId is reassigned on rework |
| FR-3.2 | Map the Revit system classification to building service systems | ✅ | `mapping/office_mapping.toml` | 9 systems (SA·RA·EA·HYD·DCW·SAN·VENT·FP·PWR) — 1:1 with the Revit declaration |
| FR-3.3 | Keep the basis of the mapping in the data | ✅ | `rationale` per entry (quoting the Revit declaration + the measured asset count), `[meta].source_kind` | The `surrogate` flag of the previous edition was **removed** — every asset is real, so it was always false |
| FR-3.4 | Compute the connectivity graph and the connected components | ✅ | `graph.py` union-find | 602 components |
| FR-3.5 | Identify the devices that can isolate (valves, breakers) | ✅ | `isolationDevices` | 44 |
| FR-3.6 | Join geometry sets with assets and **report the join key and the coverage** | ✅ | `build.py` geometry report | 4,297 joined · 175 geometry only · 127 asset only |
| FR-3.7 | Apply a different soundness criterion per split mode | ✅ | `--geometry-mode`: `view`/`level` warn at 95% coverage, `spatial` reports `spanningAssets` | A mode in which duplication is by design must not warn about duplication |
| FR-3.8 | IDs must be 100% stable when assets are re-imported | ✅ | Based on UniqueId | **Comparison of 3 extractions across 2 Revit sessions: assets 4,621/4,621, edges 4,178/4,178, systems 150/150, all 100.0000% identical** — details in §11.7 |
| FR-3.9 | Accept **several** documents, but there must be **exactly one** asset registry | ✅ | `--manifest data/models.json`; the build is refused when two or more have `role: registry` | Tag numbers follow the uid sort order, so if even one more asset enters the registry, **every tag after it shifts** |
| FR-3.10 | Reference documents (architecture, structure) come in **as inventory only** | ✅ | `context.byModel` — uid, elementId, category, level, bbox | Architecture 6,327 + structure 2,080. They can be selected, identified and filtered, but they take no part in impact, isolation, energy or alarms |
| FR-3.11 | **Compute the ElementId intersection between documents and refuse when it is not empty** | ✅ | `identity.collisions`, `enforced: true` | Measured as 0, but that is chance, not a guarantee of the design. Merging with an overlap makes the geometry of one model disappear silently |

---

## FR-4. 3D viewer — common

| ID | Requirement | Status | Implementation | Verification |
|---|---|---|---|---|
| FR-4.1 | Load GLB and display the building services geometry | ✅ | R3F + `GLTFLoader` | MEP ALL set = 5,375 nodes / 4,933 elements. **These are two different numbers** (FR-4.6) |
| FR-4.2 | Click an asset → show a panel with Revit properties and system information | ✅ | `AssetPanel` + `preferAsset` — picks **the nearest element that has an asset record** along the ray | Role, system, floor, category, family, type, degree, component, ElementId, UniqueId |
| FR-4.3 | Status color per system + geometry without asset data is **rendered neutral** | ✅ | Geometry without an asset inside the MEP model uses `materials.context`; reference documents use an **opaque material per discipline** (or the material color, FR-4.13). MEP assets are **not** subject to material color — the system color is the operational information, and almost all MEP materials are galvanized steel or insulation, so painting them would lose the distinction between systems | The previous edition said "**not selectable**", but **it actually is selectable** (as intended) — reference geometry also shows its name and classification. /qa aligned the wording with the fact |
| FR-4.4 | Search for an asset by ElementId or tag and go to it | ✅ | `TopBar` search | `17295280` → selected + camera moved |
| FR-4.5 | The camera moves to the selected asset | ✅ | `CameraFit`, driven by a token | |
| FR-4.6 | Draw **exactly one set** per element, and draw **all the meshes of that set** | ✅ | `visibility.ts` — the set with the largest triangle total for that element wins | The previous edition said "one mesh per element" and the check was `drawnMeshes === distinctElementIds`. **That assumption erased the stairs** — 1 assembled stair = 105 meshes, and in `arc1f` **37.2%** of the meshes were suppressed. Pinned by 5 regression tests |
| FR-4.13 | Paint reference geometry in the **actual material color** | ✅ | Importer `materials.py` → bundle `models.context[*].materials` → one shared material per color. `Material color` toggle | 52 architectural materials (37 real / 15 Revit defaults). The defaults are all pure white in this model, so they are **not painted** and keep the discipline color — if 3,195 elements turn white, that says less than the discipline color does. The structure was also re-exported on 2026-11-23 — its 5 materials are **all real** (0 Revit defaults, 0 multi-material elements), 1,954/2,080 are painted, and steel (metal, reddish brown) separates from concrete (grey) |
| FR-4.12 | Windows and curtain walls are drawn **as glass** | ✅ | Bridge `MaterialCatalog` → importer `glazing.py` → bundle `models.context[*].glazing` → `materials.glass` | 464 in architecture (260 of them drawn). Judged by **the model's `Material.Transparency`**, with the category as the gate — all 1,040 lighting fixtures have transparency 80, so looking at transparency alone would turn the ceiling lights into glass. The structure is `null` (= an extraction without materials, not "no glass") |
| FR-4.7 | When geometry may appear cut off, show **the displayed size and the actual size together** | ✅ | `GeometryNotice` (linear assets only) | `shown 25.04 m / actual 25.04 m` |
| FR-4.8 | Count identity mismatches between geometry and asset data | ✅ | `identityMismatches` | **0 / 4,933** |
| FR-4.9 | Section and see-through views | ✅ | `section.ts` + `ViewControls`. X/Y/Z axis selection, slider, flip, see-through toggle | Section caps are not implemented (they need a stencil pass) — §4.9 |
| FR-4.10 | System schematic (2D) | ✅ | `schematic.ts` + `SchematicPanel`. Piping collapsed, header nodes, layered layout from the source | Measured: 132 assets → 9 nodes — §4.10 |
| FR-4.11 | Tag trend chart | ✅ | `TrendChart.tsx` — threshold lines overlaid on an SVG sparkline, switched by clicking a measurement row | Draws 600 points without a library |

---

### §4.10 Detail — system schematic (implemented 2026-11-21)

**The value of a schematic lies in discarding the geometry.** Where the piping runs is answered by 3D, and
the schematic answers "what feeds what". It therefore collapses two things:

1. **Only equipment is a node.** Forty elbows between an outdoor unit and an indoor unit are **one line**,
   not forty nodes. Pipes, ducts and plenums are waypoints.
2. **One circuit at a time.** Drawing all 830 cooling-water assets gives a hairball that nobody can read.
   The connected zone (limited to the system) that contains the selected asset is the circuit, and in this model that is one outdoor unit and
   the indoor units it feeds — exactly the unit an operator thinks in.

**What was corrected during implementation.** At first a line was drawn whenever two pieces of equipment reached each other through piping, and **the equipment
attached to a shared header became a complete graph.** Twenty units on one header produce 190
lines and claim 190 connections that do not exist. A shared piping run is **an object
in its own right**, so it is drawn as a header node (a square):

| Number of equipment items the piping run reaches | What is drawn |
|---|---|
| 2 | One straight line |
| 3 or more | **Header node** + a line to each item |
| 0–1 | Nothing (dead leg) |

**Layout** runs from top to bottom by the number of hops from the source (rank). Systems without a designated source
(fire protection, power distribution and so on) are entirely unranked and are placed in one row — **without a source there is no upstream
either**, so no direction is invented.

**Measured (PHF-CH-004 selected)**: 132 assets → 7 equipment + 2 headers = **9 nodes, 14 lines**.
The picture shows one outdoor unit feeding six indoor units through two headers.
The alarm color is reflected on the nodes as it is, and clicking a node selects that equipment in 3D.

### §4.9 Detail — section and see-through (implemented 2026-11-21)

Seen from outside, an MEP model is a lump of piping. To see what is in the middle you have to **cut it or
look through it**, and the two answer different questions — a section answers "what is at this height" (the floor plan of a plant room
you cannot enter), and see-through answers "where in this lump is that equipment".

**Implementation**: three.js `clippingPlanes` are set on the shared materials (there are twelve materials and five thousand meshes).
Unless `localClippingEnabled` is turned on, **nothing happens and no error is raised.**

**See-through exempts the status colors.** Alarm, selection and analysis colors stay opaque and only the rest
is faded — that is the very reason for turning it on. Measured: in see-through, the selected exhaust fan
is clearly visible as a white dot inside the plant, which shows through like a ghost.

**What was caught during implementation.** The slider range was taken from the bounding **sphere**. This building is
wide and low, so the sphere radius is set by the horizontal width, and as a result a 30 m building got a range of **−10.8 m to
39.4 m** and half of the slider did nothing. It was changed to the **bounding box** of what is actually drawn
so that the two correspond 1:1 (currently Y: −0.6 to 29.25 m).

**Limitation**: the cut face is not closed. It is normal for pipes to look hollow, and section caps need
a stencil pass. The UI says so.

**Relation to demand mode**: both are material mutations and need `invalidate()`, and see-through raises the cost per frame because of transparency
sorting and overdraw — this is felt especially in headless runs.

## FR-5. Floor · system filters

| ID | Requirement | Status | Implementation | Verification |
|---|---|---|---|---|
| FR-5.1 | Turn each floor (geometry set) on/off individually | ✅ | `FloorPanel` checkboxes | |
| FR-5.2 | Bulk operations: all / none / solo | ✅ | `All`·`None`·`1F only`·per-row `Solo` | 0 meshes when cleared, 0 console errors |
| FR-5.3 | Turn each system on/off individually | ✅ | `Legend` | Turning HYD off gives exactly −112 meshes |
| FR-5.4 | Floor × system combine as **independent subtractive rules** | ✅ | Two independent filters in `Model.tsx` | Independent of the order of application |
| FR-5.5 | Unchecking must not mean unmounting the GLB (no re-download when it is selected again) | ✅ | `mountedSets` ≠ `visibleSets` | |
| FR-5.6 | Statistics are counted on the **visible sets, not the mounted ones** | ✅ | Fixed in QA | 1F solo 28→0, all cleared 28→0, the real duplication of 28 is kept |
| FR-5.7 | Show per system the number of assets visible in the current selection | ✅ | `Legend` recalculation | `112 / 830` |
| FR-5.8 | Show the triangle budget and warn when it is exceeded, but **do not block** | ✅ | Budget 2.00M | All MEP sets 1.99M (within budget), the three models' ALL sets at once 5.99M (exceeded, warning). Not blocking is the requirement, and the fact that it can be exceeded is FR-11.8 |
| FR-5.9 | The **explanatory text must differ** by split mode | ✅ | Both `FloorPanel` and `Legend` branch on `geometryMode` | QA found and fixed the omission in `Legend` |
| FR-5.10 | Show progress during lazy loading | ✅ | `Receiving N MB…` | |
| FR-5.11 | Turn on/off per **discipline (document)** | ✅ | Discipline rows in `Legend` + `hiddenModels` | The system filter requires `asset.sys`, and walls have no system, so until this existed **reference geometry could not be hidden by any filter** |
| FR-5.12 | Discipline rows also show the two numbers **on screen / whole document** | ✅ | `SceneStats.drawnByModel` — aggregated from the actual draws, not from the sum of the sets | The previous edition printed only the document total, so with only 1F on it said "Architecture 4,618" (actually 825). Because of elements that span bands, it cannot be obtained from the sum of the sets |

---

## FR-6. Telemetry

| ID | Requirement | Status | Implementation | Verification |
|---|---|---|---|---|
| FR-6.1 | Generate measurement tags automatically from the asset role | ✅ | `tags.py` `points_for(role, type_name)` | 347 instrumented assets → 810 tags |
| FR-6.2 | Tags follow the scheme `{floor}-{equipment code}-{number}-{measurement kind}` | ◑⏸ | `1F-FAN-002-XS`, `1F-AT-001-FT` | **The system segment of PRD §5.3 is missing** — on hold because D-3 is undecided |
| FR-6.3 | Each tag has a unit, a normal range and thresholds (hi_hi/hi/lo/lo_lo) | ✅ | `PointSpec`, `Thresholds` | |
| FR-6.4 | Values are generated on a physical basis (no random walk) | ✅ | Affinity laws (pressure ∝ speed²), mean reversion | 9.6 hours of continuous running, **0 false alarms** |
| FR-6.5 | Faults can be injected to reproduce scenarios | ✅ | `POST /scenarios/{name}`, `DELETE /faults` | 5 scenarios |
| FR-6.6 | Measurements that cannot be supported are **explicitly declared as excluded** | ✅ | `unsupportedMeasurements` | Per-room temperature and occupancy · outdoor air temperature and humidity · zone CO₂ · domestic hot water · lighting circuit metering · incoming power factor · elevators — 7 items |
| FR-6.7 | Integration with a real SCADA/DCS | ✖ | Adapter interface only | PRD §4.2 |
| FR-6.8 | Value changes are reflected in 3D within 1 second | ✅ | 1-second tick, SSE deltas | PRD §1.4 ≤ 1 second |

---

## FR-7. S1 — Real-time monitoring and alarms

| ID | Requirement | Status | Implementation | Verification |
|---|---|---|---|---|
| FR-7.1 | Compare tag values with thresholds and run the alarm state machine (normal → raised → acknowledged → cleared) | ✅ | `alarms.py` | `raised`/`acked`/`cleared` |
| FR-7.2 | Alarm evaluation covers the **whole state** (not the delta) | ✅ | `runtime.py` passes `source.latest()` | Evaluating on deltas reports a latched state only once, so the debounce is never satisfied |
| FR-7.3 | A momentary spike does not raise an alarm | ✅ | `DEBOUNCE_TICKS = 3` | |
| FR-7.4 | Oscillation near a threshold does not make an alarm flicker | ✅ | `DEADBAND` = 2% of span | |
| FR-7.5 | Priority is classified automatically **on the basis of consequence** | ✅ | `_priority_for(tag, condition)`, consequence ∈ {safety, process, redundancy, advisory} | Loss of exhaust = P1 (personal safety) |
| FR-7.6 | Loss of redundancy is judged as P2 | ✅ | `_evaluate_redundancy`, 4 groups | |
| FR-7.7 | **Suppress alarm floods** — 1 root cause + N derived | ✅ | `_suppress_flood`, `_pick_root` | When a fan stops, 2 of the 3 alarms are tied together by `rootCauseId` |
| FR-7.8 | Distinguish a sensor fault from an equipment excursion | ✅ | `bad_quality` as a separate condition | Escalated only on safety points |
| FR-7.9 | The operator acknowledges an alarm (Ack) | ✅ | `POST /alarms/{id}/ack` | `state=acked, ackedBy=viewer` |
| FR-7.10 | Highlight the alarmed asset in 3D with the status color | ✅ | `assetAlarmState{elementId: priority}` → `materials.alarm` | |
| FR-7.11 | Click an alarm → the camera moves to that equipment | ✅ | | |
| FR-7.12 | Shelving (a reason is mandatory) | ✅ | `alarms.py` shelve/unshelve/automatic expiry, `POST /alarms/{id}/shelve` | No reason, safety class and more than 8 hours are all refused — §7.12 |
| FR-7.13 | Create a work order | ✅ | `workorders.py` + JSONL persistence, created from an alarm with one click | Stays open after a restart — §7.13 |
| FR-7.14 | Visual representation of equipment state | ◑⏸ | **Pulse** for unacknowledged alarms, **dedicated materials** for under maintenance and sensor fault | Dashed outline and grid pattern need a shader and UVs — §7.14 |

> **S1 has the whole flow of PRD §3**: status color → alarm panel → pulse → camera move
> on click → trend chart + properties → acknowledge / shelve / work order.

---

### §7.12 Detail — a shelve always ends

It is the only operation that silences an alarm, so **the refusal conditions are the substance of the feature**.

| Refused | Why |
|---|---|
| No reason | A silence that cannot be explained later is a gap in the record. The reason is the only basis for an audit |
| **Safety class (`safety`)** | There is no path at all for silencing an alarm that bears directly on personal safety (PRD §4.3) |
| More than 8 hours, or indefinite | The failure mode named by ISA-18.2 — an alarm that was "turned off for now" cannot be told apart from an alarm that was never configured |

**A shelve applies to the alarm point, not to the instance.** The reason for shelving is almost always
chattering, and a chattering alarm clears and then comes back. If the shelve were on the instance, that very behavior
would defeat it, so an alarm that recurs inside the window is **born shelved**.
A manual unshelve also removes the silence on the point — otherwise the next occurrence right after it was revived
would be silenced again for no reason.

Expiry is processed **before** the evaluation of each tick. If it came after the evaluation, the alarm would stay silent
one tick longer than the operator asked for.

### §7.13 Detail — why only work orders are persisted

They are **the only thing this backend writes to disk**. Keeping alarms, energy totals and forecasts
all in memory is intended — all of them are derived from live telemetry, so they recover
one tick after a restart. A work order is not a derived product; it is **a person's decision
to send someone**, and if it is lost, that was the only copy.

Because the file is append-only JSONL, the earlier records are not corrupted if the process dies while writing (a truncated last line is skipped),
and completion is also an appended record, not an overwrite, so the file is a **history** and not the current state.
When a work order is created from an alarm with one click, the title is filled with the alarm message and `sourceAlarmId` remains,
so "what happened → who was sent" stays connected.

### §7.14 Detail — visual representation of state and its limits

| State | Implementation | Difference from the original PRD proposal |
|---|---|---|
| Unacknowledged alarm | **Pulse** (emissive, 1.1-second period) | As proposed |
| Under maintenance | Dedicated teal material | The proposal was a grid pattern. Applying procedural hatching to arbitrary Revit geometry needs a shader and UVs, and this model has no UVs |
| Sensor fault | Wireframe | The proposal was a dashed outline. three.js cannot dash a solid silhouette without a separate edge pass. "You can see through it" conveys the same meaning as "it is not actually being measured" |

**The precedence is the core of the design**: sensor fault > alarm > under maintenance > system color.
Painting a dead sensor red would claim an equipment excursion, when it actually means **nobody is
measuring**, and the two call for different actions. Confirmed by measurement:

```
RF-PIPE-050  #2dd4bf  maintenance (open work order)   ← covers the system color (HYD)
1F-FAN-002   #ef4444  alarm P1                        ← a work order is also open, but the alarm takes precedence
```

**The pulse requests its own frames.** Because `frameloop="demand"`,
`useFrame` alone stops after one frame. `invalidate()` is called every frame, but
**only while there is an unacknowledged alarm**, so the cost of continuous rendering is limited exactly to "the situations in which the screen
has to be alive".

## FR-8. S2 — Fault impact tracing ★

The **key differentiating feature** of the PRD. It gives all of **what · which equipment · until when**.
The remaining gaps are the downstream judgment in systems with sparse direction data (§8.5) and the severity classification (FR-8.9).


| ID | Requirement | Status | Implementation | Verification |
|---|---|---|---|---|
| FR-8.1 | Traverse the connectivity graph from any asset and give the impact range | ✅ | `graph.reachable(confine_to_system)` | 83 assets, classified by role |
| FR-8.2 | Confine the traversal to the same system | ✅ | `confine_to_system` | |
| FR-8.3 | Give the result in ≤ 500 ms | ✅ | Graph precomputed on the client side | Feels instant |
| FR-8.4 | State the limits of the graph in the UI | ✅ | "The connector graph is undirected — this is the same connected region, not strictly downstream" | |
| FR-8.5 | Traverse in the **downstream direction** | ◑⏸ | **Implemented; its coverage is limited by the data.** The importer preserves and propagates `flowDirection`, and the viewer has downstream/upstream tracing. Edges with a direction: **1,084/4,178 (25.9%)**, with large variation between systems, so on cooling water it is effectively undirected | Details in §8.5 |
| FR-8.6 | Redundancy judgment (units available vs units required under N+1) | ◑⏸ | In addition to the group judgment of the alarm engine (FR-7.6), designating sources **separates dual-fed assets from the impact range** (`held`). Inside one connected zone, however, it degenerates — §8.6 | |
| FR-8.11 | **Designate sources** and answer "what loses supply when this source stops" | ✅ | Mapping `[[source]]` rules → supply territory calculation. Viewer `Supply loss`, CLI `--supply` | HYD 88.3% · EA 81.6% attributed — §8.6 |
| FR-8.7 | Ride-through time calculation | ✅ | `forecast.py` first-order heat balance + standby units taken into account. `GET /forecast`, viewer `Time limit` tab | 14 heat sources, margin 15–27 minutes — §8.7 |
| FR-8.8 | Predict the time at which a threshold is reached (first-order heat and mass balance) | ✅ | Least-squares extrapolation of the observed trend, R² lower bound and periodicity filter | **Announced 8 seconds ahead** when condenser fouling is injected — §8.7 |
| FR-8.9 | Classify impacted assets as severe/caution/minor | ○⏸ | Aggregation by role only | |
| FR-8.10 | ~~Propagate the impact up to the process equipment on the FAB floor~~ | ✅ | **The requirement itself has ceased to exist** — see below | The end of propagation is the 74 VRF indoor units inside the model |

> **FR-8.10 has been resolved (2026-11-22).** This item was the requirement that "the impact of plant-room equipment
> must propagate up to the process equipment on the FAB floor", and it was **the only pure domain blocker**,
> stuck waiting for an equipment list that we do not have (open **D-5**).
>
> When the target became an office building, the end of impact propagation changed. In this building the final load
> fed by the heat sources is **the 74 VRF indoor units, and they are already in the model, already mapped
> and already carry measurement tags.** In fact both the supply territory calculation of §8.6 and the
> time-limit calculation of §8.7 answer per indoor unit — when `PHF-ODU-003` trips, the 4 indoor units it serves,
> the terminal with the least margin `2F-IDU-008`, 71.5 minutes. There is no external input to wait for.
>
> When the target is a building whose end points lie outside the model (process equipment, server racks, medical equipment), this
> requirement comes back in that form. So the ID is not deleted and only the reason is recorded.
> **D-5 is discarded.**

> **Summary**: S2 has the form the PRD asked for — **what** (§8.1, connected range) ·
> **which equipment loses supply** (§8.6, per indoor unit) · **until when** (§8.7, time limit).
> What remains is the downstream judgment in systems with sparse direction data (§8.5) and the severity classification (FR-8.9).


#### §8.5 Detail — directional traversal (implemented 2026-11-21)

**Correction history.** The previous edition of this document stated that *"Revit connectors record only the fact of a connection and carry no flow
direction, so downstream traversal is impossible"*. Measuring the raw extraction showed that this was **too strong
a claim**: the bridge was already exporting `connector.Direction`. The importer simply did not
read that field, so it was being thrown away.

**Raw distribution** (`bimtwin_export_model`, 4,178 edges)

| `flowDirection` | Edges | Share |
|---|---|---|
| `Bidirectional` | 3,061 | 73.3% |
| `In` | 528 | 12.6% |
| `Out` | 524 | 12.5% |
| `None` | 65 | 1.6% |

The value is relative to the connector of the element on the `from` side. `Out` means from→to, `In` means to→from.
**Because the importer sorts `from`/`to` and uses them as the dedup key, the direction has to be taken before the sort
and preserved in a separate field (`flowFrom`)** — the sort destroys the direction.

**Propagation.** A pass-through element (2 connections) can do nothing but pass the flow on, so
when one side is known, the other side is known too. The propagation repeats up to a fixed point but **stops at branch points** — which branch the flow takes at
a tee is a hydraulic question that this data cannot answer, and the moment a guess is made there,
the result starts to be wrong while looking authoritative.

The effect of propagation is **frankly small: 1,052 → 1,084 (+32, +0.7 pp).** The directed edges are already adjacent to one another inside the same
system, and a system with 0% direction has no seed to propagate from.
In addition there are 43 degree-2 nodes whose two sides have the same direction; this is not a contradiction but **something that is not
a pass-through element** (a return air inlet discharging into two ducts), so they are excluded from propagation and only their count is reported.

**Coverage per system — this is the real limit of the feature**

| System | Edges | With direction |
|---|---|---|
| RA return air | 70 | **100.0%** |
| EA exhaust | 529 | 45.7% |
| SAN sanitary drainage | 1,009 | 44.3% |
| VENT vent | 127 | 27.6% |
| SA supply air | 1,115 | 20.3% |
| DCW domestic cold water | 366 | 7.7% |
| **HYD chilled/hot water** | 828 | **4.2%** |
| FP fire protection / PWR power | 130 | **0.0%** |

> **The chilled/hot water system, where the flagship scenario of S2 (a heat source trip) runs, has almost no direction.**
> It works properly on the air and drainage systems, but reproducing the PRD S2 example as written needs source
> designation separately. This feature does not close that gap.
>
> The only thing that the switch to the office changed in this table is the **breakdown**. The previous edition reported sanitary drainage and vent
> together as one `WWT` row (1,136 edges · 42.4%), but they are different systems and their direction
> coverage also differs, 44.3% against 27.6%. Reporting them together makes downstream tracing on the vent system look more
> trustworthy than it is.

**Traversal rule.** An edge with a declared direction is passed only in the flow direction, and an edge without a direction
is passed undirected. Blocking the undirected edges would leave the result almost empty on the cooling water
system, and that is an empty answer that looks precise. Instead, **the share of the traversal that was actually constrained by direction
(`confidence`) is returned with the result**.

**UI.** The asset panel has `Downstream` and `Upstream` buttons; when the direction coverage of the system is 0%
the buttons are disabled and the reason appears in the tooltip. The result shows the constrained share and the number of excluded reverse branches,
and **when the direction constraint is 0 a warning says "This is the same result as the connected range. Do not read it
as downstream"**. The structure does not allow the label to pretend to know more than it does.

**Measured (exhaust fan 1F-FAN-002)**

| Query | Result |
|---|---|
| Impact trace (undirected) | 14 assets |
| Downstream | **4 assets**, direction constraint 100%, 1 reverse branch excluded |

The same operation on a cooling water asset (2F-EQ-003) gives 131, identical to undirected, and the warning appears.

FR-8.7 (ride-through) and FR-8.8 (time to threshold) need the **equipment capacity (D-4)** separately
from this.

#### §8.7 Detail — time-limit calculation: D-4 decided and implemented (2026-11-21)

**D-4 was a decision for the user, but what actually blocked it was a single value.** The four below
were fixed as assumptions, and **the fact that they are assumptions was built into the data**
(`backend/src/bimtwin_backend/capacities.py`). The API response carries `assumed: true` and `basis`
with it, and the UI exposes them as "View 4 assumed values (D-4)". When real plant data exists,
**replacing this file alone** gives the output authority.

| Assumption | Value | Basis |
|---|---|---|
| Design cooling density | 0.10 kW/m² | Usual practice for VRF offices, 100 W/m². Used only to convert nameplate capacity → served area |
| Effective heat capacity of a zone | 150 kJ/(m²·K) | The value with which structure and interior finishes actually take part on a scale of tens of minutes |
| Source restart | 180 seconds | Includes the anti-short-cycle of the VRF outdoor unit |
| Lower bound of trend confidence | R² 0.5 | Below this, the time limit would be drawn from noise |

**What is not assumed — values the model measures**: the heat being supplied (nameplate × load ratio), the end limit
(the `hi` threshold of the terminal unit itself), the current temperature and the remaining margin, the number of standby units. **The assumption is isolated
to the heat capacity alone.**

**The two calculations are of different standing**

| | Formula | Basis |
|---|---|---|
| Time to threshold (FR-8.8) | Least-squares extrapolation of the observed trend | **measured** — no assumption |
| Ride-through (FR-8.7) | `t = C × (limit − current) / Q` | **assumed** — C is an assumed value |

They are distinguished by the `basis` field, and the UI also shows them separately.

**False positives were removed twice.**

1. **Periodic signals.** A sump fills up and is then pumped out. Looking only at the rising section, it is a perfect
   ramp with R² 1.0, and "69 seconds to 80%" is literally true, but **the pump empties it first.** Most of the 46 measured
   cases were this. A long window is divided into 10 segment averages, and with 3 or more reversals of direction
   it is not treated as a trend. A single overshoot of the equipment (up-down-up = 2 reversals) is kept.
2. **Insufficient history.** With a short history a ramp cannot be told apart from one side of a cycle. Right after a restart,
   150 samples gave 43 cases, and once the buffer covered several cycles it became **0**. A minimum of
   300 samples (5 minutes) is therefore required — there is no forecast for a few minutes after a restart, and the alarms
   cover that interval instead.

**Measured (condenser fouling injected)**

```
t+1   PHF-ODU-001  condensing temp 56.9 °C → limit 58     announced 8 s ahead (+7.9 °C/min, R² 0.97)
                   power input 4.08 kW → limit 6.53       357 s
t+2   PHF-ODU-001  condensing temp 61.4 °C → limit 63(hi_hi) 27 s
t+3   0 cases ← once the limit is crossed it is the job of the alarm, not of the forecast
```

**Ride-through measured** (2026-11-22, 14 heat sources): served area 224–730 m², hold of **about 58–76 minutes** with an indoor unit supply air temperature
margin of 1.7–1.9 K. Every verdict is `no_spare` — this building has no standby units,
so even when the 3-minute restart fits inside the hold it does not become `covered`. The one who restores is
not a standby unit but **a person**.

**8 of the 14 units are reported as "cannot be calculated".** A source whose served indoor units are not reached by a temperature
measurement (`loadsServed = 0`) is **not estimated.** Knowing only the heat capacity and not the limit temperature,
no time limit can be written, and giving a plausible number in that case is worse than leaving a gap.

> **The margin of an office is longer than that of a FAB — a difference of input, not of vocabulary.** The previous edition
> set the tolerance of the indoor units to ±0.8 K (derived from the cleanroom's ±0.5 °C) and reported a hold of 15–27 minutes.
> The actual tolerance of an office is **±2 K** (20–24 °C), and putting that value into the same formula gives a hold of
> 58–76 minutes. This alone is also why the time limit of PRD S2 changed from "3 minutes 30 seconds" to "71.5 minutes".
> The formula is unchanged and **this building really does hold out that much longer.**

#### §8.6 Detail — source designation (implemented 2026-11-21)

§8.5 solved the air and drainage systems, but **cooling water has a direction coverage of 4.2%** and remained as it was.
Source designation fills that hole.

**Why edge directions were not fabricated.** The easiest implementation is to assign outward directions by BFS from the source,
and it **is wrong.** Measurement showed that the circulating water system is not a tree but a **loop**
(4–6 independent circulations in each of the top connected components). Orienting outward from the source **flips the return section exactly
the wrong way round.** There is no label to tell supply from return either — it is VRF refrigerant piping, so everything is
`순환수 공급` (Hydronic Supply) and the types are only `00_供給`/`Common`.

So instead of edge directions, the **supply territory** is computed: "the range this source reaches" and
"the number of sources that feed this asset". It holds on loops too, and the redundancy judgment follows for free.

**How sources are designated.** `[[source]]` rules in the mapping TOML declare (system, role) pairs.
Guessing the system from the role name alone is wrong — the 40 `heat_recovery_ventilator` units of this model are
classified not as supply air (SA) but as **exhaust (EA)**, and the 8 `distribution_panel` units have **an empty system
altogether**. This was corrected by measurement, and **a rule that matched no asset shows up in the report
as it is** (currently 1 case, `PWR/distribution_panel`) — that is the only way to tell a typo from a documented
gap.

> The fact that heat recovery ventilators belong to EA is **pinned** in `SYSTEM_PRIORITY`. The 40 units declare supply air and
> exhaust at the same time, so putting SA before EA in the priority array silently moves the 40 units to SA
> and raises the assets without an attributed source from 1,251 to 1,465. It was actually done that way once during the switch to the office,
> and `test_a_heat_recovery_ventilator_lands_in_exhaust_not_supply` in `test_mapping_vocabulary.py`
> pins it.

**Attribution rate (79 sources)**

| System | Assets | Sources | Attributed | Note |
|---|---|---|---|---|
| HYD chilled/hot water | 830 | 14 | **88.3%** | VRF outdoor units. The direction coverage was 4.2% |
| EA exhaust | 561 | 61 | **81.6%** | 21 fans + 40 heat recovery ventilators |
| SA supply air | 1,137 | 4 | 7.6% | There are only 4 fans |
| SAN sanitary drainage / VENT vent | 1,102 | 0 | — | Gravity drainage has no source. The meaningful query is the reverse direction |
| DCW domestic cold water | 367 | 0 | — | The single booster water supply pump is not in the source rules |
| FP fire protection / PWR power | 115 | 0 | — | The fire pump is normally stopped / no electrical circuit data |

Systems at 0% are marked separately in the UI as "systems without a designated source", stating that this is by design and not a data defect.

**Measured (PHF-ODU-004 stopped)** — the viewer and the CLI give the same answer.

```
source: PHF-ODU-004  [chilled/hot water]
loses supply: 131          held by another source: 0
starved by role:  conduit 65 · (pipe/duct) 60 · VRF indoor unit 6
```

For the first time this answers, per item of equipment, the question PRD S2 asked: **"what is affected when a heat source trips"**.


**Two limits to be aware of**

1. **Reachability is symmetric.** The sources inside one connected zone share all of one another's territory,
   so inside it no asset can be exclusive. The dual-supply judgment therefore goes only as far as
   **"are there two or more sources in this zone"**, and it cannot tell real N+1 from "merely touching the same header".
   Telling them apart needs flow direction or supply/return labels, and this model has neither.
2. **This model has 0 dual-fed assets.** In VRF each outdoor unit has an independent refrigerant circuit, so
   the result is physically correct. The separation logic (`starved`/`held`) is implemented and tested, but in this
   model it is not triggered.

---

## FR-9. S3 — Maintenance and isolation planning (LOTO)

| ID | Requirement | Status | Implementation | Verification |
|---|---|---|---|---|
| FR-9.1 | Compute the set of devices that isolates the target asset | ✅ | `isolation.minimum_device_cut` — vertex-split max-flow/min-cut | Computed for all 359 equipment items, worst case 5 ms |
| FR-9.2 | It must be a **minimum cut** | ✅ | Node splitting (`in→out`, isolation device = capacity 1, everything else = ∞) forces the cut to consist of isolation devices only | See §9.2 below — blocks the **15 targets for which the boundary search gave a wrong plan** |
| FR-9.3 | Compute the collateral loss | ✅ | `reachable_without` + instrumented equipment aggregated separately | Aggregated by role, instrumented equipment listed by tag |
| FR-9.4 | When there is no isolation device, **say that there is none** | ✅ | An empty result is split into four cases — §9.4 below | A unit test per branch |
| FR-9.5 | State the limits of the calculation in the UI | ✅ | Minimum cut / boundary search marked on every result; when the backend is not connected, "browser boundary search result only" | Checked in the browser with the backend stopped |
| FR-9.6 | State that it **does not replace the statutory LOTO procedure** | ✅ | "This is decision-support information and does not replace the statutory LOTO procedure / BimTwin does not write control signals to equipment" | PRD §4.3 (not negotiable) |
| FR-9.7 | Give the result in ≤ 1 second | ✅ | All 359 cases in 0.3 s, worst single case **5 ms** | Measured |
| FR-9.8 | Agreement of ≥ 90% with manually written procedures | ○⏸ | **Cannot be verified** — no procedure exists to compare against | PRD §1.4 |
| FR-9.9 | Permissibility check (current load, redundancy, conflicts with other maintenance schedules) | ✅ | 4 check items, passed items are always shown too — §9.9 below | 22 unit tests |
| FR-9.10 | Generate the isolation sequence (energy → fluid → residual pressure, restoration in reverse order) | ◑⏸ | `sequence()` — consecutive numbers per stage, empty stages omitted, restoration in reverse order | The electrical stage **cannot be triggered in this model** — §9.10 below |
| FR-9.11 | Direct control of equipment | ✖ | Permanently out of scope | PRD §4.3 |

### §9.2 What the minimum cut actually prevented

In this model the minimum cut and the boundary search give **the same number of devices** (1 against 1 for all 5 comparable targets).
The piping network is radial, so the adjacent device is the minimum cut, and no reduction in over-isolation was measured.

What the minimum cut actually changed is **the distinction between an empty answer and a wrong answer**. Of the 57 targets that a source reaches
but that no set of isolation devices can separate, **for 15 the boundary search offers a damper
to close** — and with that damper closed the target is still connected to the designated source.
It looks like a finished plan, and until the piping is opened it cannot be told apart from a correct plan.
The minimum cut turns all 15 of these into "cannot be isolated".

```
2F-AT-093 … 2F-AT-100 (8 return air outlets), 1F-FD-002/003 … (fire dampers)
  boundary search: answers that 1 damper should be closed
  state after closing: still connected to the designated source
  minimum cut:    cannot be isolated (cannot be separated with the installed devices)
```

### §9.4 The four meanings of an empty device list

"0 things to close" is not one answer. Unless the four cases are distinguished, all of them read as "ready
for work".

| situation | Meaning | Verdict |
|---|---|---|
| `disconnected` | The model has no wiring at all (145 cases in the electrical system — Revit does not export electrical connectors) | Blocked — it is "unknown", not "nothing to close" |
| `no_device` | A source reaches it but there is no device to separate it | Blocked — work is impossible without shutting the system down |
| `no_boundary` | The circuit has no isolation device at all | Blocked — the scope of work cannot be defined from the model |
| `no_source_on_circuit` | The target itself is a source, or the circuit is cut off from every source | Conditional — the boundary search result is presented, stating that it is not a minimum cut |

Measured distribution (359 equipment items): `disconnected` 145, `no_boundary` 97, `no_device` 57,
`boundary` 38, `no_source_on_circuit` 17, `cut` 5.

### §9.9 The 4 permissibility check items

Passed items are always shown as well. "Redundancy was checked and there is no problem" and "redundancy was not
checked" must not look the same on screen.

| Check | Blocking condition | Caution condition |
|---|---|---|
| `feasible` | Cannot be isolated · no connection · no isolation device | A boundary search result that is not a minimum cut |
| `redundancy` | Units available after isolation < units required | 0 standby units / a member's state is a **bad measurement**, so it was assumed available |
| `running` | — | Running equipment exists inside the scope / the running state **cannot be measured** / bad status signal |
| `work_orders` | An open work order on **the isolation device itself** that has to be closed | An open work order on another asset inside the scope |

The handling of a bad measurement (`bad quality`) differs in two places. In `running` it is not read as "stopped"
but raised as a caution, and in `redundancy` it is counted as available while **stating that it was
counted that way**. Both are on the side of not hiding an optimistic reading.

### §9.10 The electrical isolation stage is not triggered in this model

The sequencing logic (electrical → fluid → residual pressure, restoration in reverse) is implemented and tested, but in this model
**not a single plan** containing an electrical stage is generated. All 8 distribution panels are
`disconnected` — Revit does not export electrical connectors, so there is no edge between a panel and
its loads. The ordering guarantee was therefore verified only by unit tests and not
end to end on the real model. The same applies to the residual pressure (`residual`) stage: this model
has no drain or vent valves.

**On 2026-11-22 it was confirmed that this is a problem of the model, not of the bridge.** The `systems`
collector of the bridge is `OfClass(MEPSystem)` and `ElectricalSystem` derives from it, so electrical circuits are already
extracted — this extraction also contains 1 circuit (`memberCount: 1`, no name).
The whole model has only 1 `OST_ElectricalCircuit`, the connected load of all 11 panelboards is 0, and
the `급전원` (Supply From) parameter does not exist at all. It is not that the breaker to open is unknown; **the model
has no circuits**. Detailed measurements are in [STATUS.md §6](STATUS.md).

Extraction of member ids was **implemented and verified** on 2026-11-22 — the systems records now
carry `members[]`, `baseEquipment` and `electrical{}`, and 149 piping and duct systems (276 members,
0 mismatches between `len(members)` and `memberCount`) actually exercised the code path. Even so, no electrical
edge appears: the only circuit has `baseEquipment: null` and `panelName: ""`, so its
single load (`1F-HRV-002`) **is not attached to any panelboard**. `baseEquipment` is 0/150 across
all systems, so replacing the FR-8.11 inference rules with sources declared by Revit is also
impossible in this model. The importer was not changed, because there is no data for it to consume.

---

## FR-10. S4 — Energy efficiency management

| ID | Requirement | Status | Implementation | Verification |
|---|---|---|---|---|
| FR-10.1 | kW / kWh per system and per equipment item | ✅ | `energy.py` totalization, `GET /energy`, viewer energy panel | 96 metered units, measured ~290 kW |
| FR-10.1b | Energy intensity (power density W/m²) | ✅ | `energy.intensity` | **Total floor area 6,015.87 m²** — 113 rooms of the architectural model. Measured 49.3 W/m² |
| FR-10.1c | **Measured** annual EUI (kWh/m²·year) | ◑ | Annualized upper bound only | The denominator now exists and the numerator does not — the backend accumulates kWh only since startup and does not persist it. The upper bound of 431.7 kWh/m²·year at the current load is published explicitly as `measured: false` |
| FR-10.2 | Heat source COP calculation | ✅ | Nameplate cooling capacity × load ratio ÷ power input | COP 3.53–3.70 (plausible for air-cooled VRF). `kW/RT` was **deleted** — the self-contradiction of declaring that a metric based on refrigeration tons does not hold and then computing and publishing it |
| FR-10.2b | Degradation judgment **against the design curve** | ◑⏸ | Replaced by its own baseline per load band | When manufacturer curves arrive, the place to replace is the single file `capacities.py` |
| FR-10.3 | Pump efficiency = flow × head / shaft power | ✖ | Not possible | Only the discharge pressure is measured and there is nothing on the suction side, so **the head (differential pressure) cannot be known**. This model has 1 pump |
| FR-10.4 | Cooling tower approach | ✖ | Not possible | It is a VRF building, so there is no cooling tower, and no outdoor wet-bulb temperature measurement either |
| FR-10.5 | Detect departure from the baseline **under the same load condition** | ✅ | Baseline per load band + exponential smoothing | 0 cases in normal operation / 1 case under a fault — details in §10 |
| FR-10.6 | Efficiency metrics per equipment item, such as specific fan power (SFP) | ✅ | Fan SFP, HRV heat recovery efficiency | Median of 33 fans 4.28 kW/(m³/s) |

The 4 unsupported items are **carried in the API response and in the UI together with the reason** (`unsupported`). A dashboard from which
things are silently missing looks finished.

### §10 Detail — baseline design and two failures (2026-11-21)

**As soon as S4 was attached, a bug in the existing simulator came to light: every heat source COP ≈ 1.0.**
The nameplate `45.0kW` is the **cooling capacity (heat)**, and the simulator was using it as the power input.
It was in effect an electric heater, not a heat pump. This was corrected to electrical input = heat ÷ COP
(`RATED_COP = 3.6`), and at the same time the physics was connected so that **COP falls as the condensing temperature rises**.
As a result the condenser fouling scenario shows up not only as a temperature alarm but **also as an efficiency drop**.

The baseline design failed twice and was right the third time.

| Attempt | Result |
|---|---|
| Single baseline | **False positives on all 33 fans.** Efficiency moves by itself with the load, and it was compared against one baseline |
| Single baseline + tolerance band | The false positives were gone but **a real fault was buried** — condenser fouling pushed the load from 63.6 to 75.0%, out of the band, and COP −36% was not reported |
| **Baseline per load band** | 0 cases in normal operation / exactly 1 case under a fault |

The *"against the same load and outdoor air condition"* of PRD S4.5 had to be taken literally. The baseline
must be a **curve**, not a point, and the operating range is cut into bands 10% wide, each band having its own
baseline. An operating point that has never been visited reports "no deviation"; it does not give a wrong value.

In addition, **baseline learning stops while in a fault state.** If the exponential baseline is left alone it follows the fault
down (measured: 3.54→3.14 in 5 minutes) and an old fault hardens into the new normal — normalisation of deviance
implemented in code.

**Measured (condenser fouling injected)**

```
normal     0 efficiency-drop cases
t+1        PHF-ODU-001  COP 2.350 (baseline 3.549, -33.8%, load 79.95, band samples 160)
t+4        PHF-ODU-001  COP 2.156 (baseline 3.549, -39.2%)   ← the baseline is held at 3.549
```

> In the previous edition this output had one more line, `kW/RT 1.497 (baseline 1.001, +49.5%)`.
> `tags.UNSUPPORTED` declared that "a metric based on refrigeration tons does not hold in this model" while
> `energy.py` computed and published it, and a test pinned that self-contradiction.
> The metric and the constant (`KW_PER_RT`) were deleted together.

The *"outdoor unit power input worse than the baseline → consider cleaning the condenser"* of PRD S4 comes out automatically.

**Scope of aggregation**: only equipment with measurement tags, only since the process started. There is no persistence —
in a real plant that is the job of the historian, and claiming a cumulative total that cannot be backed up is worse.

---

## FR-11. Non-functional requirements

| ID | Requirement | Target | Status | Measured |
|---|---|---|---|---|
| FR-11.1 | Initial model display | ≤ 5 seconds (local network, no cache) | ✅ | **Met by measurement.** Production build, cache disabled, with the **default load of 3 models (21.1 MB)**: **0.84 seconds** on a 1 Gbps LAN, **2.24 seconds** at 100 Mbps — details in §11.1. Re-measured 2026-11-23 |
| FR-11.2 | Rendering performance | ≥ 50 fps (RTX 3060, 1920×1080) | ◑ | **Met in the default state, not met at full load.** Re-measured on a GTX 1660 SUPER: default load (1F × 3 disciplines, 2,582 meshes) **218 fps** · frame 4.3 ms — 21% of the budget. All 33 sets (12,252 meshes) **29–30 fps** · frame 33 ms — 60% of the target. The point where 50 fps breaks is between **about 7,000 and 8,800 meshes** — details in §11.2. The solution is not unknown; it is **measured and not started**: the instancing + merging hybrid gives 946 calls · 150 fps (§11.3) |
| FR-11.3 | Asset selection response | ≤ 200 ms | ✅ | Feels instant (bundle preloaded) |
| FR-11.4 | Telemetry reflection delay | ≤ 1 second | ✅ | 1-second tick + SSE push |
| FR-11.5 | Impact calculation | ≤ 500 ms | ✅ | |
| FR-11.6 | Isolation plan calculation | ≤ 1 second | ✅ | |
| FR-11.7 | Asset ID stability on re-import | 100% | ✅ | **100.0000%** (3 extractions / 2 Revit sessions) — details in §11.7 |
| FR-11.8 | Triangle budget | 2.0M | ◑ | All MEP sets are within budget at 1,988,717. Turning on the ALL sets of the three models **at the same time** gives **5,992,010** (MEP 1.99M + architecture 0.72M + structure 3.28M) and exceeds the budget — which is why the default is **one floor × three disciplines**, and the budget is a warning, not a block (FR-5.8) |
| FR-11.9 | The bridge binds to loopback only | — | ✅ | No authentication — tunneling is forbidden |
| FR-11.10 | Document that the blender-worker `script` job is arbitrary code execution | — | ✅ | Bearer token + `BW_ALLOWED_ROOTS`; `BW_AUTH_DISABLED=true` is an RCE hole |
| FR-11.11 | The viewer's data serving refuses anything outside `DATA_ROOT` | — | ✅ | 403, verified with a raw socket |
| FR-11.12 | User permission system | — | ✖ | Single role in v1 (PRD §4.2). **Required before going into operation** |

### §11.7 Detail — ID stability on re-import (measured 2026-11-21)

**3 extractions** taken from the same `.rvt` were compared. Revit was restarted between v2 and v3, so
this is **a test that crosses a session boundary**. v4 was taken fresh from the live document on the day of measurement.

| Comparison | Asset UniqueId | Edges (uid pairs) | Systems |
|---|---|---|---|
| v2 ↔ v3 (different sessions) | **4,621 / 4,621 = 100.0000%** | 4,178 / 4,178 | 150 / 150 |
| v2 ↔ v4 | **100.0000%** | 100.0000% | 100.0000% |
| v3 ↔ v4 | **100.0000%** | 100.0000% | 100.0000% |
| **v4 ↔ v5 (crosses a save boundary)** | **4,621 / 4,621 = 100.0000%** | 4,178 / 4,178 | 150 / 150 |

> ⚠️ **This table cannot be reproduced.** The extractions v1–v4 used in the comparison were deleted on 2026-11-22
> (only v5 remains in `data/extract/`), and at the time of deletion the document revision was already 141, so revision 140,
> where v2–v4 were, cannot be extracted again either. The figures above are the record at the time of measurement, and checking them again means
> taking two or more new extractions and comparing from the start.

Not a single asset appeared or disappeared, and levels, categories and system names also show 0 changes.

**v4 ↔ v5 is a stronger test than the three comparisons before it** (2026-11-22). v2–v4 were all taken from the same saved file
(`numberOfSaves: 140`) and so were close to "the same file was read again", whereas v5 was taken
**after one real save had happened** while Revit was closed and reopened (140 → 141, versionGuid replaced as well).
Even across that save boundary **all 4,621 ElementIds were unchanged**
(0 uid→elementId rebindings), and the rebuilt twin was also identical in all of assets 4,424 · edges 4,178 · isolation devices 44 ·
connected components 602.

Even so, **a situation in which the advantage of UniqueId comes into play has still not been seen.** ElementId
moves not on a plain save but when the model is **reworked**, and there was no rework this time either.
All that was additionally confirmed is that a save alone does not reassign ElementIds.

> **What this test proves**: however many times the same saved file is read again, and even when Revit is restarted,
> the asset IDs and the graph are identical bit for bit. The requirement of PRD §1.4 that "if the ID moves, the history breaks"
> is met.
> **What it does not prove**: stability after the model has actually been edited and reworked. That has to be tested separately
> when the original .rvt can be modified.

Reproduction: outside `tools/perf/`; the extraction comparison is a comparison of `data/extract/mep_all_v{2,3,4}.json`.

### §11.1 Detail — initial display time (re-measured 2026-11-23)

**Conditions** production build (`vite preview`) · **cache fully disabled** through CDP · network emulation ·
median of 3 runs per condition. Measuring the build output and not the dev server measures the product and not the toolchain.

**Definition of "displayed"** — the first frame in which the WebGL draw calls per frame exceed 100. The scene draws
the floor grid from the first frame, so measuring by "first draw call" would measure **the grid before the geometry has even arrived**
(on localhost the inversion really occurs: first draw 567 ms < model displayed 2,202 ms).

| Condition | Model displayed | Grid | Bundle | GLB (max) | Verdict |
|---|---|---|---|---|---|
| localhost (unlimited) | **604 ms** | 275 | 108 | 309 | ✅ |
| LAN 1 Gbps | **837 ms** | 357 | 185 | 743 | ✅ |
| LAN 100 Mbps | **2,241 ms** | 603 | 439 | 2,306 | ✅ |

Even in the worst condition it uses **45% of the 5-second budget**. This is because the initial payload grew from 9.5 MB
to **21.1 MB** — the default load is no longer the single MEP 1F set but **1F × 3 disciplines**, so
three GLBs are fetched (the largest `sp1f.glb` 7,155 KB + bundle 2,275 KB). The rise of the 100 Mbps figure
from 1.75 seconds to 2.24 seconds is that cost, and it is within the budget.

The first frame in which the model appears has 929–2,098 draw calls, the same order of magnitude as the 2,582 drawn meshes —
a value that confirms the signal is the geometry and not the grid.

> **Scope**: the "whole building model" of the PRD is **1F × 3 disciplines**, which is what the default load covers. The path in which the user
> presses `All` and turns on all 33 sets is about 139 MB, so at 100 Mbps the transfer alone takes
> more than 4 seconds. That is a user operation, not the initial load, and progress is shown (FR-5.10).

> **The measuring tool does not capture the JS bundle time.** The `js` column of `loadtime.mjs` is `null` in the 2026-11-23
> run — the build emits the chunk name as `assets/main-<hash>.js` and the detection pattern missed it.
> Bundle, GLB and total transfer are still measured, so the verdict is not affected; one breakdown item is empty.
> The fact that it is empty is recorded — read as 0, it would mean "JS is free".

Reproduction: [`tools/perf/loadtime.mjs`](../tools/perf/README.md).

### §11.2 Detail — rendering performance on a real GPU (re-measured 2026-11-23)

**Equipment** NVIDIA GeForce GTX 1660 SUPER (driver 32.0.16.1088) · 1920×1080 ·
Edge 157 / ANGLE D3D11 · `frameloop="always"` (render every frame) ·
the renderer string confirms that it is not software rendering.

> **The measurement was made on a GPU one class below the PRD target equipment (RTX 3060).** The figures below are therefore
> **conservative** relative to the target, and on an RTX 3060 they cannot be lower than this.

**The result of the measurement is a curve, not a single number.** The state in which the viewer opens and the state in which the user
has checked every checkbox differ in performance by a factor of 7, and the requirement is met in only one of the two.
Both are therefore recorded separately.

**Default load (the state the viewer opens in) — met, with a margin of 4.6×**

| State | Sets | Meshes | Triangles | fps | Median | p95 |
|---|---|---|---|---|---|---|
| 1F × 3 disciplines (default) | 3 | 2,582 | 1,061,270 | **218** | 4.3 ms | 5.8 ms |

The target of 50 fps = a frame budget of 20 ms. The measured 4.3 ms uses only **21% of the budget**.

**Full load (all 33 sets) — not met**

| State | Sets | Meshes | Triangles | fps | Median | p95 |
|---|---|---|---|---|---|---|
| 33 sets (10 seconds) | 33 | 12,252 | 5,992,010 | **30.1** | 32.0 ms | 49.9 ms |
| 33 sets (20 seconds continuous) | 33 | 12,252 | 5,992,010 | **30.6** | 31.4 ms | 48.8 ms |

A frame of 33 ms is **165% of the 20 ms budget**, at 60% of the target. The measuring equipment is one class below the PRD target
equipment (RTX 3060), so it will be higher on a 3060, but **a factor of 1.7 is needed to reach
the target** — not a gap that one class can close.

**Where does 50 fps break** — measured from the default state while turning floors on cumulatively, one floor at a time (3 disciplines together):

| Sets | Meshes | Draw calls | fps | Median | p95 | Verdict |
|---|---|---|---|---|---|---|
| 3 | 2,582 | 2,132 | 218.1 | 4.3 ms | 5.8 ms | ✅ |
| 6 | 3,204 | 3,243 | 138.4 | 6.7 ms | 9.5 ms | ✅ |
| 9 | 4,195 | 4,234 | 107.0 | 8.7 ms | 11.8 ms | ✅ |
| 12 | 6,500 | 6,539 | 68.9 | 13.6 ms | 27.5 ms | ✅ |
| 15 | 6,968 | 7,007 | 58.9 | 15.7 ms | 33.8 ms | ✅ |
| 18 | 8,761 | 8,911 | 44.1 | 21.8 ms | 29.8 ms | ✖ |
| 21 | 10,369 | 10,630 | 35.0 | 27.5 ms | 46.0 ms | ✖ |
| 24 | 10,546 | 10,807 | 32.6 | 29.0 ms | 47.3 ms | ✖ |
| 27 | 11,092 | 11,353 | 31.8 | 30.0 ms | 48.1 ms | ✖ |
| 30 | 11,776 | 12,037 | 30.2 | 31.6 ms | 50.5 ms | ✖ |
| 33 | 12,252 | 12,513 | 29.1 | 33.0 ms | 51.1 ms | ✖ |

**The crossover lies between 6,968 meshes (58.9 fps) and 8,761 (44.1 fps)** — about 7,500–8,000 objects.
That is lower than the value **expected** on 2026-11-21, "60 fps held up to about 10,000 objects". That was
an estimate extrapolated linearly from a 2× margin, and this is a measurement. The estimate was optimistic.

The building has 10 bands, so **up to about 5 floors (15 sets) is the 50 fps range**. Beyond that the sets
turn on but it is not smooth.

**Resolution is irrelevant — this time too.** At full load, raising the pixel count by a factor of 3.06 changes nothing:

| Drawing buffer | Pixels | fps |
|---|---|---|
| 1282×891 | 1.14 Mpx | 30.8 |
| 1730×1202 (**above the PRD reference**) | 2.08 Mpx | 30.9 |
| 2243×1559 | 3.50 Mpx | 30.8 |

**The bottleneck is draw calls (confirmed by measurement).** At full load there are per frame
**12,513 draw calls / 12,252 drawn meshes = 1.02**, with no batching at all. At the default load it is
2,132 / 2,582 = **0.83** — it is below 1.00 because frustum culling removes off-screen meshes, and
it is above 1.00 at full load not because batching failed but because of extra passes such as shadows and overlays.
In the same measurement the triangles submitted to the GPU were 5,996,942, within 0.08% of the viewer's own count (5,992,010),
so **the instrument of FR-11.8 was verified as well**.

> **Hidden duplication costs money too.** Turning on the 3 per-model `ALL` sets in addition to the 30 band sets
> leaves the drawn meshes **the same** at 12,252 (`chooseDrawn` suppresses the duplicates, so the screen does not
> differ by a single pixel), yet fps **drops by 9%**, 29.1 → 26.4. Suppressed meshes still go through scene
> graph traversal and matrix updates. This is a measured value showing that what is not visible on screen is not free.

The direction for scaling is therefore clear:

- Raising the resolution (4K and so on) and increasing the detail per mesh are **practically free**
- The cost attaches to the **number of objects**, so the lever is **instancing and mesh merging**, not LOD
- To bring the full load up to 50 fps the draw calls have to come down from 12,513 to **below about 8,000**.
  Which merging actually gets there was measured in §11.3 — merging per element
  **does not.**

Reproduction: **[`tools/perf/`](../tools/perf/README.md)** — `fps.mjs` (full) ·
`fps_default.mjs` (default) · `fps_curve.mjs` (cumulative curve) · `fps2.mjs` (resolution) ·
`drawcalls.mjs` (draw calls) · `loadtime.mjs` (load time). CDP, dependency-free Node 24.
It cannot be measured headless, and Edge has to be started with `--disable-gpu-vsync --disable-frame-rate-limit`
for the margin to be visible. The viewer uses `frameloop="demand"`, so each script forces continuous
rendering with `__bimtwin.setFrameloop("always")` and restores it when done —
without this, the rAF period of an idle page is mistaken for rendering performance and reported.


### §11.3 Detail — four ways of reducing draw calls were measured (2026-11-23)

§11.2 fixed the cost model: CPU **2.0–2.6 µs** per draw call, insensitive to pixels.
The 20 ms budget is then **about 8,000** draw calls, and the full load issues 12,513.
There are several ways to reduce them and **their gains and side effects are all different**, so instead of estimating, the live
scene was actually changed and measured.

| Strategy | Draw calls | fps | Median frame | Build time | Object identification |
|---|---|---|---|---|---|
| Current — 1 call per mesh | 12,513 | 28.6 | 33.5 ms | — | Unchanged |
| Merging **inside** an element | 11,670 | 30.3 | 32.0 ms | 26 ms | Unchanged |
| Instancing `(geometry, material)` | 6,906 | 33.4 | 28.8 ms | 13 ms | Kept through `instanceId` |
| Merging by set + material | **188** | **272** | **3.5 ms** | 293 ms | **Broken** |

In all four measurements the triangles submitted to the GPU are **identical at 5,996,942** — evidence that no geometry was dropped or
drawn twice, and if this value moves, that measurement has to be thrown away.

#### Merging per element has almost no effect in this model

When this was first written on 2026-11-23 it said **"the 12,252 meshes come from 6,327 elements, so merging per element
alone removes almost half"**. **That was wrong.** 6,327 is the element count of the architectural document
alone, and the elements actually drawn at full load number **11,409**.
Of these, **11,308 (99.1%) have exactly one mesh**:

| Number of meshes an element has | Number of elements |
|---|---|
| 1 | **11,308** |
| 2–5 | 73 |
| 6–20 | 19 |
| 21–100 | 8 |
| More than 100 | 1 |

The stair with 105 meshes is **the exception, not the rule.** Merging inside elements combines 944 meshes into
101 and gains **843 draw calls (6.7%)** and **1.7 fps**. Reaching the target needs
4,500 more calls.

> How this error arose is recorded here. That `drawnMeshes` and the element count differ was already
> a known fact (§5.1), and the stair case had been measured too. Multiplying the two, a **distribution** of "several meshes
> per element" was inferred, but the actual distribution is extremely skewed.
> The cause is that something a single count would have settled was inferred from two facts.

#### Instancing alone is not enough, but the reason is not instancing

There are 6,728 unique geometries, and **849 of them are reused by 6,373 meshes**. Instancing by
`(geometry, material)` therefore brings 12,252 down to **6,906 calls**. three.js returns
`instanceId` from the raycast and supports `instanceColor`, so **selection and per-element
coloring are kept as they are**, which is the advantage of this strategy.

The overall fps stops at **33.4**. At first, pointing out that the §11.2 curve gave 15.7 ms at the same 7,000-call point,
this document said **"instanced draws are expensive per call, cause not identified"**.
**That comparison was wrong** — the 7,000-call point of the curve is **15 sets**, that is, a different scene with
half the triangles. Measured again with the same 6,322 objects:

| | Draw calls | Frame | Per call | **Per object** |
|---|---|---|---|---|
| Plain | 6,414 | 17.8 ms | 2.78 µs | 2.78 µs |
| Instancing | **914** | **4.8 ms** | 5.25 µs | **0.76 µs** |

Instancing is **3.7 times faster** on the range it covers. It is true that it is expensive per call, but that is because one call
carries about 7 objects, and the correct reading is that **per object it is 3.7 times cheaper**.

Then what were the 28.8 ms — **the 5,930 meshes that instancing cannot touch**.
Each has its own unique geometry (walls, floors, individual ducts), so there is no geometry to share, and they use **18.4 ms
on their own**. `4.8 + 18.4 = 23.2 ms` accounts for the whole.

Hypotheses ruled out along the way: re-upload of `instanceMatrix` every frame (`needsUpdate` stays 0,
`StaticDrawUsage`) · shader program switches (4 → 7) · frustum culling (no effect) ·
object sorting (a 15% saving, but **the same 15% in the plain scene too**, so it does not explain instancing).

> **Sorting is worth recording separately.** Turning it off with `renderer.sortObjects = false` gives 17.1 →
> 14.5 ms (−15%). It is not free — the glass and the translucent context material depend on back-to-front
> sorting, so with it off the transparent surfaces overlap wrongly. Reducing the number of translucent materials
> gets the same gain safely.

#### Combining the two exceeds the target with a 3× margin

**Instancing for what repeats, merging for what is unique.** The two strategies cover different populations, so
they do not overlap:

| | Draw calls | fps | Median frame | Build |
|---|---|---|---|---|
| Current | 12,513 | 27.8 | 34.4 ms | — |
| **Hybrid** | **946** | **150** | **6.3 ms** | 187 ms |

The triangles are **identical at 5,996,942**. It uses only **32%** of the 20 ms budget, so it exceeds the 50 fps target
with a **3.2× margin**. The 5,930 unique meshes become **28 merged meshes** following the 31 materials
(3 are alone in their material and stay as they are), and even the cost of building the **triangle range → original mesh table of 5,927 entries**
during merging is included in the 174 ms.

#### Selection survives merging — even without a table

The textbook solution to "merging breaks selection" is a `faceIndex` → element table. But there is a cheaper
way: **the three.js raycaster takes an array of objects directly and does not look at the scene
graph.** Simply holding the original meshes that were taken out of drawing in an array is enough for them to be hit as before.

Measured: a raycast against **12,249 meshes detached** from the scene returned the intersection
(`object` valid, `faceIndex` valid) and took **3.8 ms**. As the cost of one click, 3.8 ms is
a budget with nothing competing for it. In other words **the selection path can stay practically as it is** while the draw calls are reduced to
one twentieth.

The real work that remains is not selection but **coloring and hiding**:

- The instanced half → per-element color through `instanceColor`. A basic three.js feature.
- The merged half → overwriting ranges of the vertex color attribute. The range table is already an output of merging.
- Hiding one element → re-merge only the merged group concerned (174 ms for everything, far less per group)
  or set the alpha of the vertex color to 0.
- **Transparent materials are the risk point.** Merging the glass into one mesh makes back-to-front
  sorting between glass faces impossible. At present sorting is per mesh. The window opacity is 0.22, so it is probably
  fine, but it is **an item that has to be checked by eye** and does not show up in numbers.

Reproduction: [`tools/perf/instancing.mjs`](../tools/perf/README.md).

> **One instrument trap.** The draw call hook did not multiply the triangles of `drawElementsInstanced`
> by `instanceCount`, so instancing appeared to have **halved the triangles (2.99M)**.
> It is an error that reads like good news. The invariant that the triangles of all four measurements must be equal
> caught it.

#### Only merging **across** element boundaries exceeds the target

Merging by set + material turns 12,240 meshes into **168**, with 188 draw calls ·
**272 fps · 3.5 ms**. That is a margin of **5.4×** over the target, and the triangles are identical.
The full build takes **293 ms** — each time a filter changes, only the affected groups have to be rebuilt,
so it fits as the cost of one user operation.

In exchange, **element identification breaks.** A merged mesh is one object, so a raycast cannot point to
an element, a single element cannot be hidden with `.visible`, and color cannot be applied per element.
Almost every feature of this viewer stands on those three things (FR-4.2 selection · FR-6 system coloring ·
FR-5 filters · FR-8 alarm color). The way to restore them is known — build a
**triangle range → element table** during merging and find the element again through `faceIndex`, overwrite the ranges of the vertex color
attribute for color, and re-merge only the group concerned for hiding — but **it is not free and
it touches the core path of this viewer.** Which way to choose is not decided by the performance figures alone.

Reproduction: [`tools/perf/merge.mjs`](../tools/perf/README.md). It mutates the live scene, so
**the page must be reloaded after measuring**. The script does this itself between stages.

> **This experiment at first gave the opposite conclusion.** The original meshes were hidden with `visible = false`, but
> `setFrameloop` caused a re-render and the coloring effect of `Model.tsx` rewrote the `.visible` of every mesh,
> so **both the originals and the merged copies were drawn.** Draw calls 12,513 →
> 12,688, fps 29.7 → 28.8 — which reads as "merging is actually slower". The only clue was that the triangles went from 6.0M →
> 12.0M, **exactly double**. Now the meshes are not hidden but **detached** from the scene
> — that effect writes only `.visible` and `.material`, so it cannot bring them back.

---

## FR-12. Rooms — the spaces of the architectural model

Rooms **have no mesh.** They therefore cannot go into a geometry set; they come out as their own document and
have their own screen. The denominator of the EUI comes from here (FR-10.1b).

| ID | Requirement | Status | Implementation | Verification |
|---|---|---|---|---|
| FR-12.1 | Publish rooms as **their own document** (not mixed into the asset registry) | ✅ | `rooms_model.json` — `counts`·`bands`·`rooms[]` | 113 rooms · 6,015.87 m². They have no mesh, so putting them into a geometry set would mix in **113 items that cannot be drawn** |
| FR-12.2 | **Count and report unplaced and not-enclosed rooms** (do not drop them silently) | ✅ | `placed` / `unplaced` / `notEnclosed` | In the current model all 113 are placed and enclosed. The fact that it is 0 is itself the verification value |
| FR-12.3 | Aggregate by floor and by type | ✅ | `RoomSummary` — area bar per floor + top N by type | **29 types**. Only the top 6 are shown, so the header reads `Top 6 / 29` and the rest is **stated** as `23 other types · 97 rooms` — cut silently, it would read as if the 6 types were everything |
| FR-12.4 | **Sort, filter and search** the room list | ✅ | `RoomList` — by floor and number / by area / by room name, floor filter, search by room name, number and level | 113 rows |
| FR-12.5 | Selecting a room shows **the facts of that room** | ✅ | `RoomDetail` — area, perimeter, height, upper limit, extent box, volume, ElementId | /qa caught that on selection only the row was highlighted and **nothing appeared**. The perimeter, height, upper limit and bbox that were in the data were on no screen |
| FR-12.6 | State **what was not extracted** | ✅ | Finishes (床·壁·天井) and the per-room lighting and power loads are in Revit, but `bimtwin_export_rooms` does not read them | Stopping silently at the fields that exist **reads as if they were not in the model** |
| FR-12.7 | Explain why the area and the extent box disagree | ✅ | `roomExtent` + a note in the detail panel | Revit measures the area by the **room boundary line** (default: wall centerline) and the box by the **outline of the room geometry**. In **84** of the 113 rooms the area > the floor area of the box (+47% for a 0.34 m pipe shaft). Showing the two side by side without an explanation reads as if one of them were wrong |
| FR-12.8 | **Draw the room extent box in 3D** and move the camera | ✅ | `RoomBox` + `CameraFit`, `toSceneBox` | The transform is **measured** — the bundle bbox is in mm and Z-up and the scene is in m and Y-up, so Y changes sign and min/max are swapped. Derived from the reference element `1F-PIPE-256` and pinned by a test |
| FR-12.9 | Open the room list in a **separate window** and synchronize the selection | ✅ | `rooms.html` (a second Vite entry) + `postMessage`, **explicit origin check** | One entry added, without a router. Opened on its own it works as a read-only schedule and says so on screen |

---

## Traceability matrix

| PRD | Corresponding FR | Degree of fulfillment |
|---|---|---|
| §4.1 Import | FR-1, FR-3 | ✅ 3 documents · the build enforces the single registry and the ElementId intersection |
| §4.1 Processing | FR-3 | ✅ |
| §4.1 3D | FR-4, FR-5 | ✅ Everything, including section, see-through, schematic, discipline axis and glass |
| §4.1 Dashboard | FR-4.11, FR-7 | ◑ No trend chart UI |
| §4.1 Telemetry | FR-6 | ✅ |
| §3 S1 Monitoring · alarms | FR-7 | ✅ Monitoring, alarms, shelving, work orders and trends. Only the visual representation is partly substituted (§7.14) |
| §3 S2 Impact ★ | FR-8 | ◑ Range, sources and time limit implemented. Only the severity classification (FR-8.9) and the downstream judgment in sparse systems remain |
| §3 S3 Isolation | FR-9 | ◑ Minimum cut, sequence, permissibility and collateral loss implemented. For the electrical stage the model has no wiring (§9.10), and the agreement rate (FR-9.8) cannot be verified |
| §2.7 Rooms · area | FR-12 | ✅ Extraction, schedule, detail, 3D box, separate window. Finishes and per-room loads are not extracted (FR-12.6) |
| §3 S4 Energy | FR-10 | ◑ Consumption, efficiency and degradation detection implemented. Pump efficiency, cooling tower approach and intensity have **no data in the model** (reason stated) |
| §1.4 Success criteria | FR-11 | ◑ **6 met by measurement, FR-11.2 met only at the default load** (§11.1 / §11.2 / §11.7) |
| §4.3 Safety boundary | FR-1.2, FR-1.8, FR-9.6, FR-9.11 | ✅ |

## What blocks the v1 release — ⏸ all items stopped (2026-11-22)

> **All three items below have been stopped.** They are kept in order of priority, but none of them is in progress now. Two (FR-9.8 · FR-9.10) are blocked not by code but **because the input data does not exist**, and that input is not something that can be made on this side — making it would be self-grading. Resuming requires a reference LOTO procedure and a model with electrical circuits to come in from outside.
>
> The fourth, **FR-8.10, has left the stopped list — the requirement itself has ceased to exist** (§FR-8).
> In an office building the end of impact propagation is the VRF indoor units inside the model, and there is no external input to wait for.

In order of priority.

1. **FR-9.8** — there is no reference procedure against which to verify the 90% agreement rate of the isolation plan.
2. **FR-9.10 electrical stage** — the sequencing logic is implemented, but all 11 distribution panels have no wiring, so
   no electrical isolation stage is generated on the real model (§9.10). On 2026-11-22 it was confirmed that **this is not a problem of the bridge's
   functionality but the absence of circuits in the model** — it is unblocked only when a model with circuits
   comes in.
3. **FR-6.2** — the system segment of the tag naming rule (open **D-3**). In the switch to the office it was
   **decided not to include a system segment** — when one asset declares two
   systems, as the 40 heat recovery ventilators do, a tag becomes false the moment it asserts a system (PRD §5.3). Once D-3
   is decided, the real operating scheme takes precedence.

> **D-4 was fixed with assumed values on 2026-11-21** (§8.7). When real equipment capacities and performance curves
> exist, only the single file `backend/src/bimtwin_backend/capacities.py` has to be replaced, and until then
> every output goes out carrying `assumed: true` and its basis.

> **Reopened 2026-11-23**: **FR-11.2** is **not met again**, at 29–30 fps at full load
> (§11.2). The default load, at 218 fps, is met. The resolution of 2026-11-21 was for the single MEP model, and
> with three models coming in the number of objects became 2.5 times as large.
>
> **Resolved 2026-11-21**: ~~FR-11.2 fps~~ (95 fps for the full view, §11.2) ·
> ~~FR-11.1 initial display~~ (0.72 seconds on a 1 Gbps LAN, §11.1) ·
> ~~FR-3.8 / FR-11.7 ID stability~~ (100.0000%, §11.7) ·
> ~~FR-8.5 directional traversal~~ (§8.5) · ~~FR-8.11 source designation~~ (§8.6) ·
> ~~FR-10 S4 energy~~ (§10) · ~~FR-8.7 / 8.8 time-limit calculation~~ (§8.7, D-4 assumptions fixed).
> **Resolved 2026-11-22**: ~~FR-9.2 minimum cut~~ (§9.2 — blocks the 15 cases in which the boundary search gave a wrong plan) ·
> ~~FR-9.9 permissibility~~ (§9.9) · ~~FR-9.10 sequence~~ (§9.10, excluding the electrical stage).
> **All 7 success criteria of PRD §1.4 were met by measurement.**

## Open decisions (PRD §0.3 / §8)

| | Content | What it blocks | Status |
|---|---|---|---|
| D-3 | Fix the tag naming rule | FR-6.2 (system segment on hold) | ⏸ Stopped |
| D-4 | Equipment capacities · design performance curves | FR-8.7, FR-10.2 | ✅ Fixed with assumed values (`capacities.py`) |
| ~~D-5~~ | ~~List of process equipment on the FAB floor~~ | FR-8.10 | **Discarded** — the requirement ceased to exist (§FR-8) |
| ~~D-6~~ | ~~Whether to include rooms and area in the extraction scope~~ | FR-10.1b | **Resolved** — 113 rooms · 6,015.87 m² obtained from the architectural model. `bimtwin_export_rooms` |

D-3 and D-4 are decisions on the user's side and cannot be taken further here. They are recorded as stopped but the items are not deleted — once a decision is made they can be resumed as they are.

D-5 is **discarded** — it is not open; the question no longer applies.
D-6 is **resolved** — the area came in when the architectural model was put into the pipeline. It should be made clear, however, that it is only half resolved: the **denominator** of the EUI now exists and the **numerator** still does not. Giving an annual EUI as a number without a year of metered results is an estimate, not a measurement, and the moment it goes into a report the distinction disappears.
