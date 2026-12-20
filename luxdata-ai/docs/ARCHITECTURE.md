# BimTwin architecture and data model

**Written 2026-11-21.** This is the document that PRD §5.4 defers to with "the detailed schema is described in ARCHITECTURE.md".
Requirement coverage is in [FRD.md](FRD.md); the status summary and the reproduction commands are in [STATUS.md](STATUS.md).

The field tables are **taken from the actual outputs**; they are not a design proposal.

---

## 1. Processes and boundaries

The geometry pipeline has **two paths** that reach the same code: the ribbon button (used by a person) and
the PowerShell orchestration (batch and splitting).

```
┌─ Revit 2027 process ───────────────────────────┐
│  BimTwin.RevitBridge (add-in)  :8080 loopback, no authentication, read-only
│   UI thread ◄── ExternalEvent ──                │
│                                                 │
│   [Ribbon] Export ─► ExportDialog (WinForms, modeless)
│                        └─ Phase A  UI thread: FBX + identifiers/parameters + extract
│                           Phase B  background: worker ─► GLB extras ─► sidecar
└─────────────────────────────────────────────────┘
            │ JSON-RPC / TCP without framing          │ same outputs
            ▼                                         │
   test-bridge.ps1 / convert_floor.ps1  (batch path)  │
            │                                         │
            ├──► blender-worker  :8777   Bearer token, headless Blender per job
            │                                         │
            └──► tools/*.py             standard library only, pure file conversion
                        │                             │
                        ▼                             ▼
                 importer (CLI)         pure functions, no network
                        │
                        ▼
                 data/twin/*.json
                   ├──► backend :8800   simulator + alarms + energy + SSE
                   └──► viewer  :5180   refuses to serve outside DATA_ROOT
```

**What the boundaries mean**

- **The bridge lives only inside the Revit process.** Revit API members can be touched only on the
  thread that owns the `Document`, and `ExternalEvent` is the only legitimate path. `Raise()` is
  one of the few calls that are safe off-thread. A side effect: **an external event fires only
  while Revit is idle**, so every request is blocked while Revit shows a dialog. `RevitTask` reports
  that through its own timeout. **This is why the dialog is modeless** (§5.7):
  if it were modal, the whole bridge would be dead for as long as it is open.
- **The ribbon path does not go through `RevitTask`.** The ribbon handler is already on the UI
  thread, so if it waited for `RevitTask.Run` there, the only thread that can drain the queue would
  be itself, and it would deadlock. The two paths **share** `GeometryExport`/`GlbStamper` and differ only in their entry point.
- **blender-worker is its own folder** (`blender-worker`), beside the others. It is not specific to BimTwin;
  it is a general-purpose Blender batch service.
- **The importer knows nothing about the network.** Files in, files out. That is why it has 60 tests.

---

## 2. Identity model — the most important part of this system

Geometry and data **come in by different paths and meet later.** If they meet wrongly, the result is silently wrong.

| Identifier | Stability | Use |
|---|---|---|
| `UniqueId` (GUID) | Unchanged even when the model is reworked | **The persistent key of an asset.** The basis of every join |
| `ElementId` (integer) | Valid **only within one document revision** | The only identifier that FBX carries; the key of the viewer's internal registry |

### 2.1 Why the stamp is applied afterwards

Revit's `FBXExportOptions` has no hook for a custom identifier, and writing the UniqueId to a shared
parameter first would need a **write transaction**, while the bridge is permanently read-only (PRD §4.3).
So the FBX comes out with only `[17293320]` in the name.

```
011_エルボ Common [17293320]
```

The only solution is to translate afterwards through **the only output that contains both** —
the `bimtwin_export_model` extract.

### 2.2 Why `extras`

`PropertyBinding.sanitizeNodeName` in three.js removes the five characters `[ ] . : /` from a node
name and replaces spaces with `_`, which produces `_17293320`. `GLTFLoader`, on the other hand,
passes `extras` to `object.userData` **unchanged**. So the identity is kept in `extras`,
not in the name.

> It is worth confirming that it removes **only those five characters**
> (`_RESERVED_CHARS_RE` in `three.core.js`; the comment says "allow node names from any
> language"). Non-ASCII characters survive, so
> `パネル カーテン FIX ガラス 標準 [52770835]` arrives as
> `パネル_カーテン_FIX_ガラス_標準_52770835`, and glass can be identified **by name as well**
> (§5.8). An implementation that filtered with `\w` would have removed the Japanese entirely.

```jsonc
// Per node — the two identities are always present; after them come the BIM parameters the user chose
"extras": {
  "elementId": 17293320,                       // revision-scoped
  "uniqueId": "706c1fe4-…-0107e016",           // persistent key
  "IfcGUID": "1mR1$au9X2M8mL9MTBhFC4",         // the selected parameters follow
  "유형": "Common",
  "레벨": "1F"
}
// Per file (asset.extras.bimtwin) — stampVersion 2
{ "stampVersion": 2,
  "geometry": { "versionGuid": "…", "numberOfSaves": 141, "isModified": false },
  "data":     { "versionGuid": "…", "numberOfSaves": 141, "isModified": false },
  "revisionMatch": true,
  "notes": [],
  "counts": { "nodes": 1197, "distinctElementIds": 1065, "nodesWithUniqueId": 1197,
              "nodesWithoutElementId": 0, "elementIdsWithoutAsset": 0 },
  "bakedParameters": ["레벨", "유형", "IfcGUID"] }
```

**Why `bakedParameters` was added in `stampVersion 2`**: a parameter that is absent and a parameter
that was never requested cannot be told apart by looking at the nodes alone. Only with the manifest
can "this GLB has no `IfcGUID`" be read as either "that element had no value" or "it was not baked".
For an element without a value, **the key is omitted instead of writing an empty value** — measured
example: `레벨` (Level) exists on only 762 of the 1,197 nodes.

Raising `stampVersion` from 1 to 2 is safe. We confirmed that across the whole repository it is **only
written and never read**, and the consumers (`glb_element_ids.py`, `verify_revision`) are not
affected by an added key.

### 2.3 Ordering constraints (breaking them fails silently)

- **The stamp goes on the final GLB, after the split.** Blender round-trips node extras only when
  `export_extras=True`, and it **does not preserve `asset.extras` at all.**
- The sidecar (`glb_element_ids.py`) is extracted **after** the stamp. Otherwise only `elementId`
  comes out and the join is good for one revision only.

### 2.4 Three revision guards

| Stage | Behaviour |
|---|---|
| `glb_stamp.py` / `GlbStamper` | **Refuses** when the geometry stamp and the extract stamp are from different revisions |
| `importer build` | Checks again with `verify_revision()` → records the result in `provenance` |
| `--strict-revision` | **Fails the build** instead of warning |

Measured on the current bundle: all **33 sets** (3 models × 10 bands + 3 whole-model sets) are in `verifiedSets`, `mismatchedSets: []`. The check compares each set with its own document, **per model** — checking against a single document would mark every architecture set as "a different document", which is true but useless. Then
`unverifiableSets: []`, `strict: true`, target revision `numberOfSaves: 141, isModified: false`
(rebuilt 2026-11-22 — both the extract and the geometry are at revision 141).

> The failure this guard prevents is **invisible.** Even when the revisions differ, every id resolves and
> every mesh is drawn; only some of them are attached to a different asset. So it cannot be caught by
> comparing counts, only by the revision.

#### `numberOfSaves` is not evidence that two revisions are the same (measured 2026-11-22)

We observed a case in which two outputs taken from the same document were **refused although both
had `numberOfSaves: 141`**:

```
REVISION MISMATCH: geometry from 72102238-a81f-4dae-a64d-bce06f02289a (save #141)
                   id map   from 29be7106-6567-46c3-b8d6-66bc258ed462 (save #141)
```

`Document.GetDocumentVersion().VersionGUID` **does not change only on save.**
Closing the file and opening it again is enough for a new GUID to be issued (the two values above are
the same saved file before and after a Revit restart). An equal save count must not be taken to mean
the same revision, and this is why the guard compares `versionGuid` first.

Practical implication: **the geometry and the extract must be taken together in one session.** This is
why the add-in's export dialog has "Also create the model extract" as its default (§5.7); done that way,
both stamps come from the same `Document`, so a mismatch becomes **structurally impossible**.
Measured: the dialog's output has `revisionMatch: true`, `notes: []`.

---

## 3. Data model

### 3.1 `twin_model.json` — normalised twin (schemaVersion 0.1.0)

| Key | Type | Current |
|---|---|---|
| `source` | obj | `document`, `units`, `bridgeFilters`, `bridgeQuality`, `geometry` |
| `mapping` | obj | Mapping version, kind of source (`sourceKind`), note (`note`) |
| `models` | obj | Which document is the registry and what the others contribute |
| `identity` | obj | ElementId range of each document and their intersection — the build refuses if it is not empty |
| `context` | obj | Architecture and structure inventory (`elements[]`) and the room schedule (`rooms`) |
| `assets` | list | 4,424 |
| `edges` | list | 4,178 |
| `systems` | list | 150 (Revit system instances) |
| `isolationDevices` | list[uid] | 44 |
| `components` | list | 602 (connected components) |
| `excluded` | list | 197 (kept **together with the reason for exclusion**) |
| `report` | obj | `counts`, `warnings` |

**Asset**

| Field | Description |
|---|---|
| `uid` | Revit UniqueId — **the persistent key** |
| `elementId` | Integer, revision-scoped |
| `revit{}` | `category`, `builtInCategory`, `family`, `type`, `name`, `systemName`, `systemClassification`, `outsideFilter` |
| `level` | The Revit level **attribute** (not a spatial fact — see §5) |
| `isCurve` | Whether it is linear, such as a pipe or duct. The clipping decision is limited to these |
| `location`, `boundingBox` | mm |
| `system` / `systemLabel` / `systemCodes[]` | The mapped system |
| `medium` | SA/RA/EA/HYD/DCW/DRAIN/VENT/FP/PWR/TRAY |
| `discipline` | `piping` / `duct` / `electrical` / `mechanical` |
| `role`, `roleLabel`, `equipmentCode` | Role classification (the input of tag generation) |
| `isolation`, `normallyOpen` | Whether it is an isolation device |
| `tag` | Operations tag |
| `degree`, `component` | Graph degree, connected component number |
| `geometrySets[]`, `hasGeometry` | Which geometry sets contain it |

**TopologyEdge** — `{from, to, domain, systemName, medium, flowFrom, flowInferred}`.

`from`/`to` are UniqueIds and they are **sorted** — this is only a stable key for dedup and does not
mean direction. The direction is held separately in `flowFrom`, which is the uid of the endpoint the flow
leaves, or `null` when the model does not say.

> **Sorting destroys the direction.** The source `flowDirection` is relative to the connector on the `from` side,
> so it has to be interpreted **before** sorting. `Out` means `flowFrom = from`, `In` means `flowFrom = to`.
> If it is read after sorting, 25% of the edges are silently reversed.

`flowInferred` distinguishes whether that direction is declared by the model (false) or was propagated
along pass-through elements (true). Propagation happens only at elements with two connections and **stops at a branch point**.

Coverage is not global but **per system**: return air 100% · exhaust air 45.7% · soil and waste drainage 44.3% ·
vent 27.6% · supply air 20.3% · water supply 7.7% · chilled/hot water **4.2%** · fire protection/power **0%**. So a directional search
prunes where the direction is known and passes undirected where it is not, and returns the ratio of the two as `confidence`
([FRD §8.5](FRD.md)).

**excluded** — these are not thrown away but kept **together with the reason**.
Example: `{"category":"공기 터미널","type":"制気口吸込記号","reason":"Air terminal symbol. Annotation geometry."}`

### 3.2 `viewer_model.json` — viewer bundle (schemaVersion 0.2.0)

This is a projection that shortens the field names and turns `assets` into a **dictionary keyed by ElementId** to reduce the transfer size
(what the viewer gets from a geometry node is the ElementId, so the lookup is O(1)).

| Key | Notes |
|---|---|
| `geometrySets[]` | Per set: `url`, `bytes`, `triangles`, `elementIds`, `uniqueIds`, `joinKey`, `unstampedElements`, `matchedAssets`, `ownLevelCoverage`, and the document axes — `model`, `modelLabel`, `modelKind`, `band`, `level`, `kind`, `isFloor` |
| `models` | `registry` (which document supplies the assets) and `context{key→label,kind,document,elements,categories,rooms}` |
| `identity` | Per-document ElementId `ranges`, `collisions[]`, `enforced` — **the build refuses** if the intersection is not empty |
| `context` | `byModel`, `elements` (architecture 6,327 + structure 2,080 = 8,407), `rooms` summary |
| `defaultBand` | The band the viewer turns on when it opens. Replaces the hard-coded `"1F"` — deriving it from the set order silently opens the wrong floor when the model changes |
| `geometryMode` | `view` / `level` / `spatial` — **decides the explanatory text in the UI** |
| `geometryNote` | Human-readable explanation for each mode |
| `provenance` | `joinKey`, `revision`, `verifiedSets`, `unverifiableSets`, `mismatchedSets` |
| `systems[]` | `id`, `label`, `color`, `count`, `withGeometry` |
| `assets{elementId→…}` | `uid`,`tag`,`sys`,`role`,`level`,`cat`,`family`,`type`,`iso`,`curve`,`deg`,`comp`,`geo`,`sets[]`,`bbox` |
| `edges[]`, `isolationElementIds[]` | For graph traversal on the client |
| `stats` | Assets, edges, distribution by floor, geometry report |

There are currently 9 systems. `office_mapping.toml` is **the only source** of `id` and `label`, and `color` is
held only per code by `SYSTEM_COLORS` in `viewer.py` — in the earlier structure, where both sides held the labels,
a system that existed only in the TOML silently disappeared from the legend (this actually happened
to vent and power).

| id | label | Assets | Geometry |
|---|---|---|---|
| SA | 급기 (supply air) | 1,137 | 1,089 |
| SAN | 오배수 (soil and waste drainage) | 976 | 942 |
| HYD | 냉온수 (chilled/hot water) | 830 | 816 |
| EA | 배기 (exhaust air) | 561 | 543 |
| DCW | 급수 (water supply) | 367 | 365 |
| VENT | 통기 (vent) | 126 | 123 |
| RA | 환기 (return air) | 100 | 92 |
| FP | 소방 (fire protection) | 72 | 72 |
| PWR | 전력 (power) | 43 | 43 |

---

## 4. Tags and alarms

### 4.1 Tags

**Grammar** `{level}-{equipment code}-{number}-{measurement type}` — for example `1F-FAN-002-XS`, `1F-AT-001-FT`.

> PRD §5.3 proposed `{level}-{equipment code}-{number}-{system}-{measurement type}`, which includes a
> system segment. **Because D-3 is undecided, the system segment is left out**, and the system is held
> as a field (`system`), not in the tag string (FRD FR-6.2).

**PointSpec** — the definition of a measurement point, generated from the role and type.

| Field | Meaning |
|---|---|
| `id` | Measurement type (`TE` temperature · `PT` pressure · `FT` flow · `ME` humidity · `AE` analysis · `JT` power · `XS` status) |
| `label`, `unit`, `kind` | For display |
| `nominal`, `span` | Rated value, instrument range |
| `thresholds` | `loLo` / `lo` / `hi` / `hiHi` (`null` for a side that does not exist) |
| `consequence` | **`safety` / `process` / `redundancy` / `advisory`** — the input of the priority |

`consequence` is the key. The same `hi_hi` is P1 on a safety point and P3 on an advisory point.
**The priority is not assigned by hand for each tag; it is derived from the consequence.**

Currently 347 instrumented assets → 810 tags. Measurements that cannot be supported (room temperature and occupancy ·
outdoor air temperature and humidity · zone CO₂ · hot water supply · lighting circuit metering · incoming power factor · lifts) are
**explicitly excluded** as `unsupportedMeasurements`, because the source has no plant for them.

### 4.2 Alarm state machine

```
normal ──condition met── pending ──held for 3 ticks── raised ──ack──► acked
                      │                          │              │
                      └── condition gone ────────┴── back inside deadband ──► cleared
```

- **`DEBOUNCE_TICKS = 3`** — filters out momentary spikes.
- **`DEADBAND = 2% of the span`** — prevents flicker from oscillation near a threshold.
- **What is evaluated is the full state (`source.latest()`), not the delta.** Evaluating the delta means
  a latched state is reported only once and the debounce is never filled, so **a trip is never raised at all.**
  SSE sends deltas but evaluation uses the full state — separating these two is the core of the design.

**Priority matrix** (`_priority_for(tag, condition)`)

| consequence \ condition | trip / stopped | hi_hi · lo_lo | hi · lo |
|---|---|---|---|
| `safety` | **P1** | **P1** | P1(lo) / P2 |
| `process` | P2 | **P1** | P2 |
| `redundancy` | P2 | P2 | P3 |
| `advisory` | P3 | P3 | P3 |

`bad_quality` (sensor failure) is handled as a separate condition, distinct from an equipment excursion, and is
escalated only on safety points. **A dead sensor is not an equipment excursion.**

**Alarm record**

`id`, `tagId`, `assetUid`, `assetTag`, `elementId`, `system`, `systemLabel`, `level`,
`role`, `condition`, `priority`, `message`, `value`, `limit`, `unit`, `state`,
`raisedAt`, `ackedAt`, `ackedBy`, `clearedAt`, **`rootCauseId`**, **`derivedCount`**.

### 4.3 Operator actions (S1 · FR-7.12/7.13)

**Shelve** — this is the only operation that turns an alarm off, so refusing is its main job. It refuses
a missing reason, the safety class and more than 8 hours, each with 400, and expiry is handled **before** the evaluation on every tick.
The silence is attached to the **alarm point** (`_shelved_keys`), not to the instance — because when a chattering alarm
clears and recurs, it has to be born shelved.

**Work order** — the only thing this backend writes to disk (`data/twin/workorders.jsonl`).
Everything else is derived from telemetry and recovers within one tick after a restart, but a work order is
a person's decision, so if it is lost, that was the only copy. The file is append-only, so completion is also an added record, and
the file is the history, not the current state. The `elementId` of an open work order drives the under-maintenance
material in 3D.

### 4.4 Time-limit calculation (S2 · FR-8.7/8.8)

`forecast.py` produces two things. **They are of different standing, so the `basis` field distinguishes them.**

| | Formula | basis |
|---|---|---|
| Time to reach a threshold | Least-squares extrapolation of the observed trend | `measured` — no assumption |
| Ride-through | `t = C × (limit − current) / Q` | `assumed` — C is the D-4 assumed value |

**D-4 is isolated in the single file `capacities.py`**, and every entry goes out through the API with its
`basis` (the reason for that value). When real plant data becomes available, only this file needs to be replaced.
The **thermal capacity is the only** assumption; the supplied heat, the limit, the current temperature and the number of standby units are all measured.

Three mechanisms that prevent a false time limit:

- **R² lower bound 0.5** — no time limit is derived from noise.
- **Period filter** — the long window is divided into 10 interval averages, and three or more changes of direction mean it is not a trend.
  A sump fills and is pumped out, so looking only at the rising interval shows a perfect ramp with R² 1.0.
- **Minimum history of 300 samples** — with a short history, a ramp and one side of a cycle cannot be told apart.
  Measured: 43 false positives at 150 samples → 0 once the buffer covered several cycles.

A value that has **already passed** the limit is not forecast. That is the job of the alarm.

### 4.5 Energy and efficiency degradation (S4)

`energy.py` receives the full state on every tick and integrates it. For the same reason as the alarms, it looks at the **full
state, not the delta** — if it received only the changes, 45 kW would be reported once, nothing would follow, and the integration would stop.

| Metric | Formula | Scope |
|---|---|---|
| kWh | ∫ kW dt | 96 units that have a metering tag |
| COP | Nameplate cooling capacity × load ratio ÷ power consumption | 14 heat-source units |
| SFP | Power consumption ÷ (air flow in m³/s) | 33 fans |
| Heat recovery efficiency | Directly from the tag | 40 HRVs |

**The baseline is a curve, not a point.** The operating range is divided into bands 10% wide and each band has an exponential
baseline. Efficiency moves with load by itself, so with a single baseline a load change is read
as degradation (measured: 33 fans flagged falsely at the same time), and covering that with a tolerance band makes it **silent when
a fault pushes the operating point away** (measured: when a blocked condenser pushed the load from 63.6 to 75.0%, a COP of −36% was buried).
"Against the same load condition" in PRD S4.5 was a literal requirement.

**Baseline learning stops during a fault.** If the exponential smoothing is left running, it follows the fault down
(measured: 3.54→3.14 in 5 minutes) and an old fault becomes the new normal.

Items that cannot be supported (pump efficiency, cooling tower approach, energy intensity, comparison with the design curve) are **carried in the API response
with the reason.** A dashboard from which things were silently dropped looks complete.

### 4.6 Flood suppression

When one outdoor unit trips, dozens of correlated alarms pour in. If they are not grouped, the panel becomes useless.

**The grouping unit is `(system, connected component)`** — not the same asset but **the same fluid or electrical domain**.
The assumption is that alarms raised at the same time within one component are likely to be several symptoms of one event, and
this is one of the reasons the component number (`component`) is stored on the asset in advance.
Redundancy alarms are left out of the group — *"a group alarm is its own story"*.

`_pick_root` chooses in the order **condition rank → priority → time raised**:

```python
_ROOT_RANK = {"trip": 0, "stopped": 1, "bad_quality": 5}   # anything else = 3
# An equipment status alarm is the cause, and the rest in the same domain are consequences.
# Within the same rank, the one raised first is the starting point.
```

That is, **"the equipment stopped" beats "the flow dropped".** Sensor failure (`bad_quality`) is
deliberately sent to the very back (5), so that a dead sensor cannot take the root-cause place of a real
equipment excursion. The remaining alarms get a `rootCauseId` and are folded, and the root gets a `derivedCount`.

Measured (exhaust fan stop): 3 raised → root `1F-FAN-002-XS` (`derivedCount: 2`),
the 2 air flow and static pressure alarms grouped under `rootCauseId: A00001`. The UI shows 1 root + "Expand 2 derived".

**Redundancy alarms** are an axis separate from individual trips. `_evaluate_redundancy` compares the
available count with the required count of each group (currently 4) and raises a P2.

---

## 5. Geometry pipeline

### 5.1 Three split modes

| Mode | Assignment basis | Overlap between sets | Health indicator |
|---|---|---|---|
| `view` | One per Revit 3D view | Yes (unintended) | Coverage <95% → **suspect a section box** |
| `level` | The Revit level **attribute** | 0 (a complete partition) | Coverage <95% → something missing from the split |
| **`spatial`** (in operation) | **The height range actually occupied** | 162 assets (intended by design) | Reports `spanningAssets` |

The mode is carried in the data because **the same number means different things in different modes**.
Warning about overlap in a mode where overlap is the design would be a false alarm.

### 5.2 Two pitfalls of the spatial split

- **Height comes from the actual vertices.** For a FamilyInstance, the Revit bounding box covers the
  extents of the whole family and always exceeds the visible solid. Assigning by the box makes equipment
  spread into the wrong floors.
- **A floor boundary is not the floor elevation but the midpoint of the bbox medians of the assets of adjacent floors.** The floor elevation
  cannot be read directly from Revit. Measured boundaries `1.19 · 5.72 · 10.07 · 14.12 · 18.06 · 21.97 · 25.85 · 28.89 · 30.58` m.

### 5.3 Why overlap is not a cost — richest-**set**-wins

```ts
// visibility.ts — group by set; the set whose triangles for that element sum to the most wins.
// All meshes of the winning set are drawn.
const bySet = new Map<string, T[]>();
for (const entry of entries) {
  if (!visibleSets.has(entry.setId)) continue;
  (bySet.get(entry.setId) ?? bySet.set(entry.setId, []).get(entry.setId)!).push(entry);
}
let winner: T[] = []; let best = -1;
for (const list of bySet.values()) {
  const triangles = list.reduce((sum, e) => sum + e.triangles, 0);
  if (triangles > best) { best = triangles; winner = list; }
}
```

**Why "the one with the most wins"**: a set can contain a clipped copy.
A 25 m riser is in the 1F set as a 148-triangle fragment, and if that is drawn, the element looks as if it
has "disappeared" even though the complete geometry is in memory.

**Why the unit is the set — and how it was once the mesh and lost the stairs.**
The invariant of the earlier version was `drawnMeshes === distinctElementIds`. It looked plausible for
building services, but it is a **false proposition**. Revit's assembled stairs and railings come in as
**tens to a hundred meshes under one ElementId**:

```
arc1f.glb : 18 elements share 506 meshes
            53566185 조합된 계단 (assembled stair)  105 meshes
            53566800 外部階段手摺 100 meshes
→ read as "one mesh per element", 488 (37.2% of this set) are not drawn
```

The symptom was "the stairs are not visible", and there was no error anywhere. Deduplication is done **between
sets**, not **inside** a set. Building services are no exception —
`faball` has **5,375 meshes / 4,933 elements**.

There are two units of counting, so there are two names: `SceneTotals.drawnElements` (elements) and
`drawnMeshes` (meshes), plus `drawnByModel` (the number of **elements** per model) for the discipline legend.
`drawnByModel` cannot be obtained as a sum over sets because an element that spans bands is a member of
several sets and is drawn only once.

### 5.4 Performance characteristics — draw-call bound (measured 2026-11-23)

Measurement on a real GPU (GTX 1660 SUPER) shows that **the cost is attached to the number of objects, not to pixels or triangles**.
With everything loaded, raising the pixel count 3.06 times changes nothing:

| Drawing buffer | Pixels | fps |
|---|---|---|
| 1282×891 | 1.14 Mpx | 30.8 |
| 1730×1202 | 2.08 Mpx | 30.9 |
| 2243×1559 | 3.50 Mpx | 30.8 |

We confirmed the cause by counting GL calls: per frame **12,513 draw calls / 12,252 meshes drawn =
1.02**, no batching. On the default load it is 2,132 / 2,582 = **0.83**, below 1.00, because
frustum culling removes off-screen meshes.

**Measured curve by number of objects** (from the default state, adding one floor at a time):

| Meshes | Draw calls | fps | Frame |
|---|---|---|---|
| 2,582 (default load) | 2,132 | 218 | 4.3 ms |
| 4,195 | 4,234 | 107 | 8.7 ms |
| 6,968 | 7,007 | 58.9 | 15.7 ms |
| 8,761 | 8,911 | 44.1 | 21.8 ms |
| 12,252 (all 33 sets) | 12,513 | 29.1 | 33.0 ms |

**50 fps breaks at about 7,500–8,000 meshes.** What was written on 2026-11-21, "headroom up to about 10,000 objects",
was an **estimate** extrapolated linearly from a 2× margin, and the measurement is lower —
the estimate was optimistic. The building has 10 bands, so **about 5 floors is the 50 fps range**, and
that is why a default of one floor × three disciplines was the right choice.

Design implications:

- **Raising the resolution and adding detail per mesh are practically free** — 4K is no problem either
- The lever is not LOD but **reducing the number of draw calls**
- To bring the full load up to 50 fps, the draw calls have to come down from 12,513 to **below 8,000**.
  We measured four strategies (§5.4.1), and **the only one that passes the target is merging across element boundaries**.

> **What is not visible on screen is not free either.** Turning on the 3 per-model `ALL` sets in addition to the 30 band
> sets leaves the drawn meshes the same at 12,252 (`chooseDrawn` suppresses the duplicates, so the screen
> does not differ by a single pixel), and only the fps **drops by 9%**, from 29.1 to 26.4. Suppressed meshes still go through
> scene graph traversal and matrix updates.

As a side effect, in the same measurement the triangles submitted to the GPU (5,996,942) agreed with the viewer's own
count (5,992,010) within 0.08%, so **the instrument itself was cross-checked**.

Details and how to reproduce are in [FRD §11.2](FRD.md).

#### 5.4.1 Which merge actually works (measured)

| Strategy | Draw calls | fps | Median frame | Object identification |
|---|---|---|---|---|
| Current — 1 call per mesh | 12,513 | 28.6 | 33.5 ms | Unchanged |
| Merge **inside** an element | 11,670 | 30.3 | 32.0 ms | Unchanged |
| Instancing `(geometry, material)` | 6,906 | 33.4 | 28.8 ms | `instanceId` |
| Merge by set + material | **188** | **272** | **3.5 ms** | **Broken** |

**Merging inside an element has almost no effect on this model.** Of the 11,409 elements drawn on a full
load, **11,308 (99.1%) have only one mesh** — the stair with 105 meshes is
the exception, not the rule. The gain is 843 calls (6.7%) and 1.7 fps.

What §5.4 first said, "12,252 meshes come from 6,327 elements, so merging per element alone gives almost
half", was **wrong.** 6,327 is the element count of the architecture document alone, and
the distribution was **inferred** from `drawnMeshes ≠ element count` (§5.1) and the stair case.
The real distribution is extremely skewed. The cause was inferring from two facts something that
one count would have settled.

**The answer is to combine the two — instancing for what repeats, merging for what is unique.**
The two strategies cover different populations: the 6,322 meshes that share geometry become
914 calls with instancing (0.76 µs per object, **3.7 times cheaper** than an ordinary draw), and the 5,930
unique shapes become 28 meshes by merging.

| | Draw calls | fps | Median frame | Build |
|---|---|---|---|---|
| Current | 12,513 | 27.8 | 34.4 ms | — |
| **Hybrid** | **946** | **150** | **6.3 ms** | 187 ms |

The triangles are the same (5,996,942), and it uses only 32% of the 20 ms budget, passing the target with a **3.2× margin**.

Selection does not break. **The three.js raycaster takes an array of objects directly and does not look at
the scene graph**, so it is enough to keep the original meshes that were taken out of drawing in an array — a raycast
against the 12,249 detached meshes returns a valid intersection in **3.8 ms**.
The remaining work is colouring (`instanceColor` for instances, vertex colour ranges for merged meshes) and hiding (re-merging the group),
and **the sorting when transparent materials are merged into one mesh** is an item for visual inspection that does not show up in numbers.

The full analysis is in [FRD §11.3](FRD.md).

### 5.5 Rendering only on request (`frameloop="demand"`)

This scene has no animation. The camera does not fly, it jumps, and colours change only when telemetry or
a filter changes. If every frame is drawn nevertheless:

| | Headless (SwiftShader) | Real GPU |
|---|---|---|
| `always` | **15 / 20 cores (74.8%)** | 10.3 ms per frame |
| `demand` | **4.5 cores (22.4%)** | Practically 0 when idle |

The idle render rate is **1.15 fps** — the 1 Hz telemetry tick.

**The price: every piece of code that touches a mesh outside React has to request a frame.**
If one is missed, the state has changed but the screen has not, which is a bug that does not show in a screenshot.
There are currently only four `invalidate()` call sites:

| Location | Why |
|---|---|
| `Model.tsx` base visibility and material effect | Writes `mesh.visible`/`mesh.material` directly |
| `Model.tsx` analysis highlight effect | Impact, isolation and supply colouring |
| The cleanup of the same effects | So that a removed highlight does not stay on screen |
| `CameraFit.tsx` | After the camera moves |

OrbitControls is invalidated by drei itself. GLB mounting and React tree changes are
handled by the R3F reconciler.

**Performance measurement is a separate matter.** `invalidate()` calls are coalesced, so calling it repeatedly
measures only the "request frequency". Switch with the DEV-only `__bimtwin.setFrameloop("always")`,
measure, and switch back — details are in [tools/perf/README.md](../tools/perf/README.md).

### 5.6 Loaded ≠ visible

If unchecking meant unmounting, 13 MB would be downloaded again on reselection. So
`mountedSets ⊇ visibleSets`.

**The rule that follows: every statistic has to be counted on the visible sets.** Counted on the mounted
sets, the numbers do not go down when a floor is turned off, which tells the user something false (caught in QA on 2026-11-21).

### 5.7 The add-in export dialog (2026-11-22)

`tools/convert_floor.ps1` ties three services together — the bridge TCP, the worker HTTP and two Python
scripts. Only someone who knows PowerShell could use it. The **BimTwin → Export** button on the Revit
ribbon does the same work through a dialog.

```
Ribbon button (IExternalCommand, ReadOnly)
  └ UI/ExportDialog.cs           choose the view, output path and BIM parameters
      └ Export/ExportPipeline.cs
          Phase A  Revit API · UI thread · Revit blocked
                   FBX export → elementId→{uniqueId, parameters} map → model extract
          Phase B  no Revit API · background
                   worker convert (HTTP/SSE) → inject GLB extras → sidecar
```

**Cutting it into two phases is the whole design.** The ribbon handler is **already on the UI thread**,
so going through `RevitTask` here would deadlock until the timeout, because the only thread that can drain the
queue is itself. So the dialog does not call the RPC command and
calls `GeometryExport`/`ExportPipeline` directly. Conversely, if Phase B ran on the UI thread,
Revit and the TCP bridge would stop entirely while the 29 MB GLB is rewritten.

The reason the dialog is **not modal** is the same. `ShowDialog` runs its own message loop, so
Revit never becomes idle, `ExternalEvent` does not fire, and **the bridge is dead for as long as it is
open.** It is shown modeless to keep Revit's loop running.

| File | Role |
|---|---|
| `revit-bridge/Export/GeometryExport.cs` | FBX export. **Shared** by the RPC command and the dialog |
| `revit-bridge/Export/ExportPipeline.cs` | Phase A/B orchestration |
| `revit-bridge/Export/ParameterCatalog.cs` | Collects parameter candidates (a sample) + reads values by name |
| `revit-bridge/Glb/GlbFile.cs` | Port of `tools/glb.py` |
| `revit-bridge/Glb/GlbStamper.cs` | Port of `glb_stamp.py` + `glb_element_ids.py` |
| `revit-bridge/Worker/WorkerClient.cs` | Worker convert + SSE progress |
| `revit-bridge/UI/ExportDialog.cs` | WinForms. **Does not reference Revit types** |

**That `UI/` cannot see Revit is not a rule but a build setting.** `UseWindowsForms` adds
`System.Windows.Forms` as a global implicit using, which makes `TaskDialog` and `View`
collide with the Revit types (measured: 4 places). We **removed only that one** implicit using in the csproj so
that WinForms is visible only in files that name it explicitly. Not one line of the existing files
changed, and as a side effect the accident of the dialog touching the Revit API from a background thread
becomes impossible at compile time.

> **Mind the parameter cap**: `RevitFacts.AllParameters` scans in no particular order and stops at the cap
> (120 in the extract). If the chosen parameter is the 121st, it is **silently dropped**.
> So baking reads with `ParameterCatalog.Read`, **by name** — no cap.

#### On having two stampers

Python (`tools/glb_stamp.py`) handles the batch pipeline (the 10-floor split), and C# (`GlbStamper`) handles
the add-in's single GLB. Two implementations of the same file format diverge silently —
the GLB still opens and only the ids are subtly wrong.

`tools/glb-conformance/run.ps1` is the answer to that. It runs both on one input and compares **all `extras`
of every node and the whole `asset.extras.bimtwin` block**. The only differences allowed are
`stampVersion` and `bakedParameters`.

```
nodes compared : 1015
CONFORMANT: every node's extras and the whole stamp block match,
            apart from stampVersion and the new bakedParameters.
```

The C# side does not reference Revit types, so this test runs **without Revit**.

#### Measured (2026-11-22, one run of the button)

| Item | Value |
|---|---|
| Outputs | `.fbx` 11.6 MB · `.glb` 8.0 MB · `.extract.json` 8.6 MB · `_ids.json` 62 KB · `.stamp.json` |
| Nodes | 1,197 (distinct elementId 1,065) · uniqueId **1,197/1,197** |
| Baked parameters | `IfcGUID` 1,197 · `유형` 1,197 · `레벨` 762 |
| Revision | Both geometry and data `72102238…` → `revisionMatch: true`, `notes: []` |
| Twin build | `--strict-revision` **sets verified 1 / mismatched 0** |
| Python cross-check | C# sidecar == sidecar regenerated by Python |

The settings are saved in `%APPDATA%\BimTwin\export-settings.json`. They are not kept in the add-in
folder because `install.ps1 -Uninstall` runs `Remove-Item -Recurse` on that
folder — if the parameters had to be chosen again after every reinstall, nobody would use it.

**Out of scope**: the dialog does not do the spatial split or the twin build. After a split,
**a re-stamp is still needed** — since `export_extras=True` was turned on on 2026-11-23, the node
extras (identity + baked parameters) survive the split, but **no exporter preserves the file-level
`asset.extras.bimtwin` stamp**.
`glb_stamp.py` **merges into the node extras instead of overwriting them**, so running it twice does not
lose the parameters. Its input `_level_split.json` has no generator in the repository (it is a manually made
output), and the band table `_bands.json` is made by `tools/make_bands.py`.

### 5.8 Where glass comes from — identification when there is only a name

To draw the windows and curtain walls of the architecture model as glass, we need to know "is this mesh glass", and
**both of the obvious sources are empty.**

| Source | State |
|---|---|
| GLB materials | **The `materials` array has 0 entries.** Revit's FBX export writes 4,500 `LayerElementMaterial` index arrays and **0 material objects** (the same for all 3 documents and 3 views). The viewer did not overwrite them; they **never arrive in the first place** |
| Material parameters in the extract | **A dead end.** In this model every `マテリアル-*` has the value `<카테고리별>`, and walls have no material parameter at all — the wall material is in the compound structure of the type |
| **`Element.GetMaterialIds()`** | **It is here.** It resolves both of the above and returns the materials that the element's geometry actually uses |

So the bridge exports the materials **as data** (`MaterialCatalog`, read-only).
The extract carries a material table (`materials[]`) and per-element `materialIds`, and the importer
decides what is glass from `Material.Transparency` and exports it as
`models.context[key].glazing.elementIds` in the bundle. The viewer only looks that set
up — the decision is a question of "what is this element", so it belongs to the importer.

**The category asks and the material answers.** Transparency alone is not enough — all **1,040** lighting
fixtures have a single material, and that material has transparency **80** (`# 照明器具`, Revit's default category material),
so looking only at `transparency > 0` turns every ceiling light into window glass. The **number** of materials
cannot filter them either. So the category (windows, curtain wall panels, doors) decides what is asked, and the material answers.

"**All** materials are transparent" is not used either — **41** of the 260 are a combination of frame (opaque) +
glass, and that rule would drop all of them.

**The earlier version identified glass by the Japanese family name** (`ガラス` is glass; the 83 `ガラリ`
(gallery/louvre), one character different, are not; `外倒` and `框` are glass in my judgement). When the material data
arrived, the two rules **agreed on all 260** that are drawn — 0 disagreements. That is
the evidence that the heuristic was right, and the reason it is no longer needed.

Measured: **464** in the whole architecture document (**260 / 4,472** of what is drawn), structure **null**.
`null` does not mean "there is no glass" but **"it was not asked"** — the structure extract predates the
inclusion of materials and has no material table. Collapsing the two into the same value would read as
"this building has no glass".

> **The transparency Revit reports is not used directly as alpha.** The main glass is **18**
> (`# # ガラス`) and the vertical wall glass is **100**. Using 18 as it is makes the envelope almost
> opaque again — it is a material property for the renderer, not a readability choice for a 3D view of a
> schematic character. So the transparency is used as the **decision signal**, the viewing opacity is held by
> the viewer, and the model's value and colour (210,220,225) are recorded in the bundle.

> Translucency is given **only to glass**. If all the reference geometry were translucent, the 11,635 architecture
> and structure nodes would be subject to back-to-front sorting every frame, and that cost shows up neither in
> triangles nor in draw calls. Sorting 260 is cheap.

---

## 6. Graph operations

| Operation | Implementation | Limits |
|---|---|---|
| Connected components | union-find, precomputed (602) | — |
| Impact trace (undirected) | `trace(confine_to_system)` — BFS confined to the system | "The same connected region", not downstream |
| Directional trace | `trace(direction="downstream"\|"upstream")` | Edges with a declared direction are followed only in the flow direction; the rest are passed undirected. `confidence` reports that ratio |
| Direction propagation | `propagate_flow` — degree-2 chains only, to a fixed point | Stops at a branch point. Measured gain +32 edges (+0.7%p) |
| Supply territory | `source_territory(sources)` — BFS confined to the system, per source | For each asset, "the set of sources that reach it". Holds in loops too |
| Loss of supply | `supply_loss(source, territory)` | Separated into `starved` (single supply) / `held` (another source also reaches it) |

### 6.1 Source designation — why the direction is not fabricated

The circulating water system has a direction rate of 4.2%, so a directional search effectively falls back to undirected.
The easiest supplement is to orient outwards from the source by BFS, but that is **wrong**: this system is
not a tree but a **loop** (4 to 6 independent circulations per component), and there is no label that
distinguishes supply from return (VRF refrigerant piping, all `순환수 공급`), so outward orientation **reverses exactly the return sections.**

So a **territory** is computed instead of an edge direction. Sources are declared by `[[source]]` in the mapping
as (system, role), and each asset gets `isSource` / `sourceCount`.

- **Attribution rate**: HYD 88.3% · EA 81.6% · SA 7.6% · the rest have no designated source (by design)
- **Rules with 0 matches are exposed in the report** (`unmatchedRules`) — a typo and a documented gap
  cannot be told apart unless they are shown
- **Limit**: reachability is symmetric, so the sources within one connected zone share the whole territory.
  The redundancy decision degenerates to "are there two or more sources in this zone", and it cannot
  distinguish a real N+1 from sources that merely touch the same header
| Isolation set | `isolation.minimum_device_cut` — vertex-split minimum cut (backend) | §6.5 |
| Collateral loss | `collateral` | — |

The impact and supply search graph is carried in the bundle and traversed **on the client**. There is no round trip, so
the ≤500 ms / ≤1 second of PRD §1.4 is met with room to spare.

> Both limits are **shown as sentences in the UI**. An answer that knows its limits is better than
> a wrong answer given with confidence. The isolation plan additionally carries a notice that it **does not
> replace the legal LOTO procedure** (PRD §4.3).

### 6.5 Isolation plan (`isolation.py`, S3)

Only isolation is computed **on the backend**. There are two reasons it differs from the other graph queries:
the admissibility decision depends on live state (what is running, which work orders are open),
and **the procedure a person will carry out has to come from one place**. The viewer
keeps its own boundary search for offline use but labels it "browser boundary search result".

**The minimum cut is a vertex capacity problem.** What is closed is not an edge but a valve, that is, a node.
So node splitting is used — every node is split into two, `in → out`, with capacity 1 if it is a shut-off
device and ∞ otherwise. An ∞ edge cannot be in the cut, so **the minimum cut always consists of
shut-off devices only**. After pushing the maximum flow with Edmonds-Karp, the cut is taken by reading the
reachable side of the residual graph.

```
    SRC ──→ v1 ──→ TGT          v1 = shut-off valve
After split:  S* →∞→ SRC.in →∞→ SRC.out →∞→ v1.in ─1→ v1.out →∞→ TGT.in
          max flow = 1  →  cut = {v1}
```

**"From what" it is separated is what makes the problem well-posed.** "Isolate X" has no answer by
itself — separating something from nothing is satisfied without closing
anything. The question became defined when source designation (`[[source]]` of §6.4) came in.
Only the sources **inside the circuit** the target belongs to are counted (the sources of another circuit in the
system are already separated), and the search is confined to the system (cooling water and waste water are
physically connected through the VRF condensate, so without confinement the cut reaches the heat source through the building drainage).

**The cost goes into splitting the empty answer four ways** (FRD §9.4). `disconnected` /
`no_device` / `no_boundary` / `no_source_on_circuit` all end with "0 things to close",
but their meanings are completely different, and if they are not distinguished they are all read as "ready for work".
In this model the boundary search **returns dampers to close for 15 targets and leaves them still
connected to the source after closing** — this is what the minimum cut actually prevented.

**The 4 admissibility items** (FRD §9.9) are always sent, including the ones that passed. That is because
"redundancy was checked and it is fine" and "redundancy was not checked" must not look the same on screen.

**The order** (electrical → fluid → residual pressure, restoration in reverse) is not presentation but safety content, so it is
not left to the order the graph produces and is built explicitly. Empty steps are omitted —
this model has no drain valves, and printing "Release residual pressure (0 items)" would read as a step that
was reviewed and judged unnecessary.

---

## 7. Transport

### 7.1 SSE (`GET /events`)

A **snapshot** is sent once right after connecting. This is so that a client that joins midway is not
blind until something changes.

```jsonc
{ "type":"snapshot", "t":…, "values":{tagId:value}, "quality":{…},
  "alarms":[…], "alarmCounts":{…}, "assetAlarmState":{elementId:priority} }
```

After that, a **tick (delta)** every second:

```jsonc
{ "type":"tick", "t":…, "values":{only the tags that changed}, "quality":{…},
  // additionally, only when the alarms changed:
  "alarms":[…], "alarmCounts":{…}, "assetAlarmState":{…} }
```

After 15 seconds without change, a `: keep-alive` comment is sent. `assetAlarmState` is **keyed by ElementId**
because what the viewer gets from a geometry node is the ElementId.

### 7.2 REST

| Service | Endpoints |
|---|---|
| backend :8800 | `/healthz` `/meta` `/tags` `/tags/{id}/history` `/values` `/alarms` `/alarms/{id}/ack` `/groups` `/energy` `/forecast` `/workorders` `/alarms/{id}/shelve` `/isolation` `/scenarios` `/scenarios/{name}` `/faults` `/events` |
| blender-worker :8777 | `/healthz` `/capabilities` `/jobs` `/jobs/{id}` `/jobs/{id}/result` `/jobs/{id}/cancel` `/jobs/{id}/log` `/jobs/{id}/events` `/jobs/{id}/artifacts` |

### 7.3 Bridge wire protocol

To match the existing `mcp-server-for-revit` (npm) client, this convention was **not invented; it was read
and matched**.

- Plain-text TCP, `127.0.0.1:8080`, JSON-RPC 2.0
- **No framing.** The client appends bytes and retries `JSON.parse`.
  So **a response must be exactly one JSON value**; writing two in a row blocks the client
  buffer permanently.
- One request per connection. The client gives up after 2 minutes.

---

## 8. blender-worker

| Job type | Purpose |
|---|---|
| `script` | Arbitrary Python (`split_by_level.py` runs as this) |
| `convert` | Format conversion (FBX→GLB) |
| `inspect` | Scene statistics |
| `capabilities` | What this Blender build can actually do |

**States**: `queued → running → {succeeded, failed, cancelled, timeout, interrupted}`.
`interrupted` is a separate state meaning "the worker died, so it is unknown how far the job got" —
it has to be distinguished from failure for a retry decision to be possible.

**Three things that matter in the design**

- **A separate process per job** (`-b --factory-startup -P`). Blender's state sticks to a process,
  so isolation is the only reliable method.
- **The job_id is issued before the insert.** Otherwise the dispatcher picks the job up before the script
  code is written to disk.
- **When reaping orphan processes, the image name is checked first** (pid reuse).

**Whether an operator exists can be checked only with `poll()` + catching `AttributeError`.**
`hasattr(bpy.ops.wm, …)` is **always True**, and `dir(bpy.ops.export_scene)` returns **False** even when
it is registered. `runner/bridge.py` keeps a comment on why the three methods cannot be
trusted.

---

## 9. Security posture

| | |
|---|---|
| Bridge :8080 | Loopback only. **No authentication.** It can read the whole open model, so port forwarding and tunnelling are prohibited |
| worker :8777 | Loopback by default + Bearer token + `BW_ALLOWED_ROOTS`. **A `script` job is arbitrary Python with no sandbox**, and `BW_AUTH_DISABLED=true` is an RCE hole outside a trusted single-user machine |
| viewer dev server | The `/data/*` middleware refuses paths outside `DATA_ROOT` with 403 (verified with a raw socket) |
| Write path | **None.** The bridge does not open a `Transaction`, so it cannot modify the model. If a write command is added, this property is gone and the threat model has to be reviewed again |

---

## 10. Design decision record

| Decision | Choice | Reason |
|---|---|---|
| Persistent key | UniqueId | ElementId is reassigned on rework → the history is broken (PRD §1.4) |
| Identity transport | Node `extras` | three.js rewrites the node **name** |
| When to stamp | **After** the split | Blender does not preserve `asset.extras` |
| Floor split | Spatial overlap | A level is an attribute, not a spatial fact — the riser problem |
| Allow overlap | Yes (1.23× on disk) | Zero on-screen cost; answers the operational question ("the systems that pass through this floor") |
| Drawing unit | **One set per element**, all meshes of that set | The assumption that one element is one mesh erased the stairs — 1 assembled stair = 105 meshes (§5.3) |
| Glass identification | **`Material.Transparency`** (the category is the gate) | Replaces the name heuristic. The two rules agreed on all 260, and that is why the name side could be dropped (§5.8) |
| Reference documents | As inventory only | Merging them into the registry shifts every tag number (PRD §2.8) |
| Scope of material colours | **Reference documents only** | Building services keep the system colour — what the operator reads on screen is "which system is this", and almost all service materials are galvanised steel sheet and insulation, so colouring by material turns the system diagram uniformly grey. It is also blocked structurally: the palette lookup is behind `byModel` (which answers only for reference documents) |
| Alarm evaluation | Full state | Delta evaluation never fills the debounce |
| Priority | Derived from consequence | Assigning by hand per tag breaks consistency |
| Graph traversal | Client side | Removes the round trip → meets ≤500 ms with room to spare |
| Blender isolation | A process per job | State sticks to a process |
| Control functions | **Permanently excluded** | Control belongs to validated PLC/DCS and hard-wired interlocks (PRD §4.3) |

---

## 11. Extension points

- **Connecting real telemetry** — implement the source interface in `sources.py` and swap it for the simulator.
  The `source` field of `/meta` tells what is running.
- **A new system mapping** — add an entry to `mapping/office_mapping.toml` and write the
  **quotation of the Revit declaration and the measured asset count** in `rationale`. If you create a new code,
  it also has to go into `SYSTEM_PRIORITY` in `mapping.py` — if it is missing, it is **pushed to the very back**
  when the primary system of an asset that belongs to several systems is chosen. Keep the label only in the TOML and add only the colour
  to `SYSTEM_COLORS` in `viewer.py`. A new code is caught automatically by
  `tests/test_mapping_vocabulary.py`.
- **A new measurement point** — add it to the per-role `PointSpec` list in `tags.py`. Once the `consequence`
  is decided, the priority follows.
- **Adding a new source** — declaring (system, role) with `[[source]]` in the mapping is all it takes. The role has to be
  a value assigned by `[[equipment]]`, and the report tells you when there are 0 matches.
- **Ride-through / time-to-threshold forecast** — not possible without the buffer capacity and the design performance curve (D-4).
  Neither direction nor sources open this up. It is the only gap left in S2.
- **A real N+1 decision** — for now it goes as far as "two or more sources in one zone" (§6.1). It can be distinguished
  only when flow direction or supply/return labels come in.
