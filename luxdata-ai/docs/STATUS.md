# BimTwin codebase status

**Updated 2026-11-23. ⏸ All further plans are on hold** (see §7). This document is the single source for "what exists now,
how the parts work together, and how far it has been verified".

### Reinstall and verification after the rename completed (2026-11-22 18:15)

Two things changed on 2026-11-22 — the **target building type** (FAB → office) and
the **product name** (FabTwin → BimTwin). The add-in was reinstalled as well and **verified live.**

| Check | Result |
|---|---|
| Install replacement | Removal of the old manifest `FabTwin.RevitBridge.addin` and the old folder `FabTwinBridge\` confirmed. 0 `FabTwin*` entries in `Addins\2027\` |
| `bridge_info` | `BimTwin.RevitBridge` · 9 implemented methods · `bimtwin_export_model` / `bimtwin_export_geometry` |
| Read-only boundary | All 17 write commands remain `notImplemented` |
| `test-bridge.ps1` | All 6 checks pass (including rejection of a method that does not exist) |
| Add-in log path | `…\Addins\2027\BimTwinBridge\logs\bridge_20261122.log`, no `STARTUP FAILED` |
| Extract round trip | `bimtwin_export_model` → 4,621 assets · 4,178 edges · 150 systems · `graphIsClosed: true` (same as v5) |
| Geometry round trip | `bimtwin_export_geometry` → FBX 40.6 MB + `.stamp.json` → worker convert (14.6 s) → GLB 23.6 MB |
| Stamp | **Only `bimtwin`** in `asset.extras` (no `fabtwin`), `revisionMatch: true`, UniqueId on 2,099 nodes |
| Revision guard (negative test) | Pairing a new extract with an old sidecar is **refused**, exit code 1 |
| Ribbon tab and dialog | `BimTwin` tab · buttons `BimTwinExport` / `BimTwinBridgeStatus`. The bridge keeps responding after the dialog is opened and cancelled (as designed, it is modeless) |
| Settings migration | `%APPDATA%\FabTwin\…` → `BimTwin\…` **byte-identical** (sha256 match, all 7 fields). The old file remains as it was |

> **A fact confirmed again: `numberOfSaves` is not evidence of the same revision.**
> Revit was only closed and reopened for the reinstall, yet `versionGuid` changed from
> `29be7106…` to `48e976e5…`, while `numberOfSaves` was **141 on both sides** and
> `isModified` was `false`. The GUID is reissued even without a save.
> That is why the revision guard decides by `versionGuid`, not by `numberOfSaves`, and
> that is why the add-in exports the model and the geometry **together, in one go** (§3b).
>
> The practical conclusion: `mep_all_v5.json` on disk and the 11 GLB sets are paired
> consistently at `29be7106…`, so they were **not re-extracted.** Everything from the import to the viewer
> can be reproduced as it is, without Revit (§8).

> **The settings migration was confirmed as well.** When the dialog was opened once, `ExportSettings.Load()`
> copied `%APPDATA%\FabTwin\export-settings.json` to `BimTwin\`, and the result is
> **byte-for-byte identical** (sha256 match, 310 B). All 7 fields are preserved —
> the view name, the output folder, the Japanese base name, the 3 parameters with Korean names (`레벨` (level) · `유형` (type) · `IfcGUID`),
> `WorkerUrl` and `AlsoExportModel`.
>
> Of these, **the fact that `WorkerToken` carried over as `fabtwin` is the key point.** The default of the new
> build is `bimtwin`, but the worker on this machine was started with `fabtwin`.
> Without the migration, the dialog would have fallen back to the default and the worker would have answered **401**, and
> that is the kind of failure that only looks like "the rename broke something" without revealing its cause.
>
> **It is a copy, not a move** — the old file (15:30) remains as it was, so a rollback does not
> lose the settings.

### Three-model integration (2026-11-22)

The architectural and structural models have entered the same pipeline. For the detailed structure see
[PRD §2.8](PRD.md), and for the schema see [ARCHITECTURE §3](ARCHITECTURE.md).

| | Document | Role | Assets/elements | Sets |
|---|---|---|---|---|
| MEP | `0_サンプル設備` | **Registry** | 4,424 assets | 11 |
| ARC | `2_サンプル意匠` | Reference | 6,327 elements · 113 rooms | 11 |
| STR | `1_サンプル構造` | Reference | 2,080 elements | 11 |

- **The MEP invariants did not move** — 4,424 assets · 4,178 edges · 602 components ·
  175 pieces of geometry without an asset · 162 band-spanning assets. The build enforces that there is only one registry.
- All 33 sets are `revision verified`, mismatched 0. The revision check compares **each model**
  against its own document.
- The ElementId intersection is 0 (STR 4.4–4.8M · MEP 17.3–19.3M · ARC 52.6–56.2M).
  The build refuses an overlap.
- The three models share coordinates — no transformation, confirmed by measurement.

### 2026-11-23 — the things that were not visible

Right after the integration, the architectural model **looked fine on screen but was silently wrong in three places.**
All of them are the kind that passes without an error, so all three were found **by counting**.

| What | Before | After |
|---|---|---|
| Extracted architectural elements | 4,618 | **6,327** |
| Drawn but without a record (orphan) | 1,531 | **23** |
| Meshes in the default view (stairs restored) | 2,094 | **2,582** |
| Elements drawn as glass | 0 | **260** |
| Tests | 438 | **459** |

#### 1. The extract goes by category, the geometry by view — the two did not line up

The FBX comes from a **view** (`{3D}`) and the extract comes from a **category filter**, and the architectural bundle
was short of categories. Of the 4,472 architectural elements that are drawn, **1,531 had no record in the extract**,
so they appeared on screen and could be clicked, but had no properties.

Twelve categories were added to the architectural bundle of `ExportScope` — lighting fixtures 1,040 · wall sweeps ·
stacked walls · plumbing fixtures · air terminals · multistory stairs · stair runs · stair landings · balusters ·
top rails · rail supports · stair stringers. As a result, orphans went **1,531 → 23**.

> **`OST_Parts` was left out on purpose.** The model has 1,385 of them, but **0** are visible
> in `{3D}`. Adding them would create 1,385 records that cannot be paired with a mesh, so the gap that was to be
> closed would widen instead. A category has to be **counted** before it is added.

There is also a remainder on the other side. **1,878 elements have a record but no geometry** — curtain wall panels 792 ·
mullions 695 · windows 132, because the Revit FBX **does not export** the sub-elements of a curtain wall **as individual nodes**
(they are merged into the host), and the same holds for balusters 83/83 · stacked walls 9/9 · multistory stairs 2/2.
**This is not a problem that the category list can fix**, which is why the discipline rows of the viewer
show the two numbers `on screen / whole document` side by side.

#### 2. The assumption that one ElementId is one mesh — why the stairs disappeared

This came from the report "the stairs are not visible". **A re-export does not fix it.**
The geometry was in the GLB from the start, and the viewer was hiding it.

Revit's assembled stairs and railings arrive as **dozens to a hundred meshes under one ElementId**.
`chooseDrawn` is a "one mesh per element" rule meant for *risers duplicated across several level sets* (§3.1),
but it was also being applied to **sibling meshes within one set**.

```
arc1f.glb : 18 elements share 506 meshes → 488 (37.2%) are not drawn
            53566185 assembled stair  105 meshes → 1
            53565494 assembled stair  100 meshes → 1
            53566800 外部階段手摺  100 meshes → 1
```

Deduplication must happen only **between sets**. The meshes are grouped by set, the set with the most geometry
for that element is chosen, and **all meshes of that set** are drawn. The section box problem (§3.1) still
works as before — the cut 2-mesh copy loses to the intact 105-mesh stair.

The assumption that `drawnMeshes` equals the number of elements also broke here, so `drawnElements`
was added separately. The legend counts elements, and the header counts meshes.

> This bug was found late **because the diagnostic tool was lying**. After the registry key moved to
> `model:elementId`, `__bimtwin.find()` still looked up only `MEP:<id>`, and answered "element not in the bundle"
> for every architectural element. Once that was fixed, "only 1 of 105 copies is visible"
> showed up at once.

#### 3. Exporting from an empty view — now refused

The dialog remembers the last view per document, so this model was exported **twice in a row from the working view `AW1`**
(FBX 0.4 MB). The GLB conversion, the stamp match and the revision verification all passed.
It was simply an almost empty building.

**"Is it a 3D view" cannot catch this** — Revit FBX export works only from a 3D view, so `AW1` is a 3D view too, and
a check on the view name is a convention, not a fact. What differs is **how many elements the view shows**.

| View | Elements in scope | Section/crop box | FBX | Default |
|---|---|---|---|---|
| `{3D}` | 4,623 / 6,327 (73.1%) | Both off | 23.6 MB | Pass |
| `AW1` | **69 / 6,327 (1.1%)** | **Both on** | 0.5 MB | **Refused** |

**Before** the export (the export is the slow part), `GeometryExport` compares the view with the extract scope
and refuses if it is below 25%, and `allowPartialView` lets it through. Even when it is let
through, `sectionBoxActive`, `cropBoxActive` and the coverage are recorded in the stamp. The same guard applies to both the dialog and
the RPC — they share the single `ExportScope.Categories()`, so
the ratio cannot compare different populations.

**Live verification (02:36)**: `AW1` default → refused, 0 files / `AW1` + `allowPartialView` →
pass, 0.5 MB / `{3D}` default → pass, 23.6 MB. There is nothing between 1.1% and 73.1%, so the 25%
threshold is close to neither side. It also came out at this point that `AW1` is **a working view with both the section box and the crop box
turned on** — the same root as §3.1.

#### 4. The envelope was intercepting every click

The report was "objects cannot be selected, so asset information cannot be checked". **The click was fine** —
instrumentation showed `hits 19 / missed 40`, so `onPick` was being called normally, and
the problem was what was being hit:

```
29 clicks across the whole screen → 19 different elements → all 19 ARC (architectural)
0 MEP
```

The architectural envelope completely covers the MEP, so every time the message "this geometry has no corresponding asset
record" appeared, and that **cannot be told apart from a dead UI.** It is a regression that came with bringing in the three models,
and it became apparent when the material colours and glass made the building look more solid.

`preferAsset` looks at the intersections along the ray **in order of distance, but prefers an element that has an asset
record**. Reference geometry can still be selected — clicking a wall with nothing behind it picks
the wall. It loses only in a contest with an asset, which is what the viewer exists to show. To look at the architecture
in front, turn it off in the discipline panel.

Measured: of 6 screen points with MEP behind them, **5 now select the MEP** (0 before).
8 regression tests.

> A note on why the diagnosis took so long. Synthetic pointer events do not reach R3F
> (it reads the coordinates from `offsetX`, and a generated event has that fixed at 0), so **"the click did not arrive" and
> "the click missed" look exactly the same from outside.** They could be told apart only after a
> `__bimtwinClicks` counter (hits/missed/last), available only under `import.meta.env.DEV`, was added. It was left
> in place — the same question will come again.

#### Other items

- **Glass**: windows and curtain walls are drawn translucent. At first the GLB had 0 materials, so glass was identified by the node
  name (telling the 83 `ガラリ` louvres apart from `ガラス`), but **on 2026-11-23 the bridge started exporting
  `Material.Transparency` and that heuristic was dropped.** The two rules agreed on
  **all 260 drawn elements** — 0 disagreements. Now the category asks and the material answers
  (all 1,040 lighting fixtures have transparency 80, so going by transparency alone would turn the ceiling lights into glass).
  464 architectural elements (whole document). Structural has **0** — not `null` (not asked) but **"asked, and
  none"**. It is correct that the structural model has no glass.
- **Material colours**: with the same material data, reference geometry is painted **in the real material colour instead of the single
  discipline colour** (the `Material colours` toggle, on by default). Of the 52 architectural materials, **37 are real materials**, and
  they paint 2,653 elements. The other 15 are Revit defaults (`#` prefix), and in this model they are
  **all pure white** — 3,195 elements, including lighting 1,040 · curtain mullions 453 · curtain panels 444 —
  so they are not painted and stay in the discipline colour. Painting them white would say less than the discipline colour does.
  1,376 elements have several materials (a wall per layer, a light for body and lens), so one representative had to be
  chosen, and the number of times this happened is reported as `multiMaterial` — because the GLB has no material index,
  it is not possible to know which mesh has which material.

  **The structural model is the opposite: it is clean** (re-exported 2026-11-23): **all 5 materials are real**
  materials, with 0 Revit defaults, **0** elements with several materials, and 1,954/2,080 (93.9%)
  painted.

  | Material | Class | Colour | Elements |
  |---|---|---|---|
  | `Fc24` · `Fc21` | コンクリート | (210,210,210) · (220,220,220) | 740 · 48 |
  | `SS400` | 金属 | (160,80,80) | 718 |
  | `SN490B` · `BCP325` | 金属 | (128,64,64) | 322 · 126 |

  On screen, **steel and concrete are told apart by colour** — exactly the distinction expected of a structural
  model, and one that could not be seen when everything was a single grey.
- **One /qa run** (2026-11-22): 6 defects fixed, health score 91.5 → 99.7. The discipline legend showing the whole
  document as if it were "on screen", nothing appearing when a room was picked, only 6 of the 29 room types
  being shown, silently, 4 unnamed form controls, and so on.
- **Node extras preserved**: the split was discarding the Revit parameters that the add-in plants on each node (IfcGUID, level, type;
  16,706 of them). With the one word `export_extras=True` they survive down to the per-level sets.

**D-6 is resolved — but only half of it.** The architectural model provides 113 rooms and **6,015.87 m²**,
so the EUI now has its **denominator**. **The numerator is still missing**: the backend accumulates only the kWh
since startup and does not persist it, so there is no record of a full year. For that reason the
`intensity` of `GET /energy` returns the **power density in W/m² (measured)** and an
**annualised upper bound in kWh/m²·year** based on the current load — an observed example: 49.3 W/m² · 431.7 kWh/m²·year,
which follows the simulator load and is therefore not a fixed figure — and the latter goes out with
`measured: false` and a sentence
stating its basis. It is an upper bound that does not reflect nights, weekends or the shoulder seasons, so the real EUI is lower
than that — if the number were emitted without qualification, a report could no longer tell it apart from a measured value.

The remaining items on hold are in §7, and all of them are waiting for external input (the tag scheme of the real operation D-3, the equipment nameplates D-4,
a reference LOTO procedure, a model that has electrical circuits).

## 1. Components

| Path | What | Stack | Tests |
|---|---|---|---|
| `luxdata-ai/blender-worker/` | Blender batch job service (REST + SSE) | Python, FastAPI, Blender 5.2.1 | **77** |
| `luxdata-ai/revit-bridge/` | Revit 2027 add-in — exposes the model over TCP + **ribbon export dialog** (WinForms) | C#, `net10.0-windows` | Manual (`test-bridge.ps1`) + `tools/glb-conformance` |
| `luxdata-ai/tools/` | GLB split, stamp and sidecar | Python standard library only | (covered on the importer side) |
| `luxdata-ai/tools/glb-conformance/` | Equivalence check of the C# stamper ↔ the Python stamper | C# + Python | `run.ps1` (Revit not needed) |
| `luxdata-ai/importer/` | **N** bridge extracts → normalised twin + reference inventory + room schedule + glass and material decisions → viewer bundle | Python standard library only | **149** |
| `luxdata-ai/backend/` | Simulator + alarms, shelving and work orders + energy + time-limit prediction + isolation plan + SSE | Python, FastAPI | **145** |
| `luxdata-ai/viewer/` | 3D dashboard + room list window (`/rooms.html`) | Vite 7, React 19, three.js 0.180, R3F 9 | **117** (vitest) |

**488 tests pass in total** (as of 2026-11-23). 21 of the viewer tests are regression tests for defects that /qa found — per-model draw totals, room extent boxes, glass identification (ガラス vs ガラリ).

### 1b. Models that cannot become a twin — the path that takes only quantities from the geometry (2026-11-26)

`luxdata-ai/tools/bom_from_mesh.py` is a **separate path** from the pipeline above. The whole pipeline of this
repository joins geometry and extract on the premise "one Revit element = one node = one ElementId",
and there are models for which that premise does not hold.

Measured case — `rvt-warehouse/warehouse.rvt` (a membrane-structure warehouse model: a tent-type temporary warehouse facility, 20.2 × 45.25 × 10.15 m):
the whole geometry is **a single Revit import symbol (ImportInstance)**. Of the 2,101,957 triangles
of the FBX, 2,101,885 are in the one node `가져오기 기호 위치 <공유되지 않음> [135328]` (the name Korean Revit gives it: "import symbol location <not shared>"),
and the other 6 nodes are level symbol graphics (12 triangles each). For comparison, the office model has
1,065 meshes/1,065 ElementIds for MEP and 5,311 meshes/4,472 ElementIds for architecture.

There is only one element, so there is nothing to join; the asset registry, systems, rooms and element selection are all
impossible, and **exporting the FBX again does not solve it** — the subdivision does not exist in the source.
`split_by_level.py` cannot be used either (it splits by object, and there is one object).

Instead, the geometry itself holds the answer. A prefabricated structure repeats a small number of member kinds, and those
members are **shells separated from each other**, so they can be recovered without BIM data:

1. Connected components of the edge graph → members (the warehouse model: 23,639)
2. Bounding dimension signature (matching within a tolerance) → types (176 kinds, with quantities that repeat by module, such as 32 · 64 · 112 · 160 · 256)
3. Aspect ratio → linear / plate / block / small hardware

The outputs are `bom.json` + `model.glb` in `data/structures/<name>/`, and **the GLB node name is the
BOM type id**, so one row of the table can point at geometry. The `CAFM > Structure BOM`
(`/structure-bom`) page of LUXDrive reads this pair — it was deliberately separated from the digital twin screen,
which is built around asset selection and system analysis.

To be clear about the limits: **this is inference from geometry, not BIM data.** It can say "64 linear members, length 5.70 m,
section 100×100", but whether that is SHS 100×100×3.2 is nowhere in the file.
Section specification, material and member number must come from the fabricator's take-off, and this output is **a measured
inventory to check that take-off against**. Because grouping uses a dimension tolerance, left-right mirrored members fold into one type, and
other members whose bounding dimensions happen to be equal fold in with them — the table marks these as `mixed`.

Reproduction (Revit not needed, blender-worker not needed — headless Blender alone):

```powershell
# 1) FBX -> GLB. bom_from_mesh.py discards the level symbols and cameras by itself.
#    Use the same axis convention as the convert job of the worker (glTF export export_yup).
# 2) Member recovery + quantities + GLB per type. The arguments are passed as a JSON file —
#    PowerShell 5.1 strips double quotes from arguments that go to a native exe.
$blender = "<path to blender.exe>"
& $blender -b --factory-startup --python luxdata-ai\tools\bom_from_mesh.py -- bom-args.json

# bom-args.json
# {
#   "source": ".../rvt-warehouse/warehouse-twin.glb",
#   "outGlb": ".../luxdata-ai/data/structures/warehouse/model.glb",
#   "outBom": ".../luxdata-ai/data/structures/warehouse/bom.json",
#   "tolerance": 0.05, "fittingMax": 0.05, "name": "Warehouse"
# }
```

Measured on the membrane-structure warehouse model (2026-11-26): 23,639 members / 176 types / linear 13,345.7 m / plate 509.4 m² /
surface area 1,467.2 m², `model.glb` 60.1 MB (uncompressed — Draco would bring it to about 1/6, but the decoder
would have to be self-hosted, so it was not applied).

**The member count is in doubt (2026-12-20).** Until then the tool counted the faces of a flat-shaded GLB as members of
their own: four boxes gave 24. It now stitches split hard edges. Run again on that `model.glb`, because the source file
was not at hand, it gives 6,577 members, but 32 of them are 20 m wide, so some separate members are probably joined now.
Neither figure is a count to rely on; it has to be run on the source and checked against the drawings.

### How to start it

```powershell
luxdata-ai\blender-worker\start-worker.ps1         # :8777  (Bearer token)
luxdata-ai\backend  : python -m bimtwin_backend    # :8800  (SSE /events)
luxdata-ai\viewer   : npm run dev                  # :5180
The bridge starts automatically when Revit 2027 starts   # :8080  (loopback only)
```

---

## 2. Data flow

The fact that geometry and data **come in by different paths and meet at ElementId/UniqueId** is
the core of this system and also the place where accidents happen.

```
Revit 2027 (open model)
  │
  ├── bimtwin_export_model ──► export.json         assets + connection edges + quality report
  │                              (the only output that has both ElementId and UniqueId)
  │
  └── bimtwin_export_geometry ─► fab.fbx + fab.stamp.json
                                   │              (versionGuid, numberOfSaves, isModified)
                                   ▼
                        blender-worker (convert) ─► fab.glb
                                   │
                        split_by_level.py (spatial) ─► sppit/sp1f/…/sprf/spphf.glb
                                   │
                        glb_stamp.py ─► extras{elementId, uniqueId} on every node
                                   │     asset.extras.bimtwin in every file (revision check)
                                   ▼
                        glb_element_ids.py ─► <set>.ids.json sidecar
                                   │
                                   ▼
        importer build  --manifest data/models.json  ──► twin.json ──► viewer-bundle.json
                     (3 models × extract, stamp, sets)    └─► rooms_model.json
                                   │
         ┌─────────────────────────┴─────────────────────────┐
         ▼                                                   ▼
   viewer (:5180) ◄────── SSE alarms/readings ──────── backend (:8800)
```

**The join key is the UniqueId.** ElementIds are reassigned when the model is reworked, so they are valid only within
one revision. The FBX has no way to carry the UniqueId (§3.2), so it is put in afterwards by stamping.

---

## 3. What came in with this work

Two tracks progressed in parallel and are now merged into one.

### 3.1 Spatially overlapping split — being able to answer "the systems that pass through this level"

It started from the report `element 17295280 is not visible on the web` and was redone from scratch three times.

| Stage | Method | Why it was dropped |
|---|---|---|
| First | One FBX per Revit 3D view of each level | The views were **section boxes, not level filters** — a 25 m riser was cut to 0.38 m |
| §6.5 | Split of the ALL GLB by **level assignment** | 100% coverage and 0 duplicates, but the level is a property, so a riser that passes through 1F does not show on 1F |
| **Current** | Split by the **height range actually occupied**, with the whole geometry on every level it spans | — |

The key implementation (`tools/split_by_level.py`, `MODE=spatial`):

- The height is read from the **actual vertices**. For a FamilyInstance the Revit bounding box covers the extents of the whole
  family and always exceeds the visible solid, so assigning by box would spread equipment onto levels
  where it does not belong.
- The level boundary is not the level elevation but **the midpoint of the medians of the asset bboxes of adjacent levels** (the level
  elevation cannot be read directly from Revit). Measured: `1.19, 5.72, 10.07, 14.12, 18.06, 21.97, 25.85, 28.89, 30.58` m.

Result: 11 MEP sets, **162 assets duplicated on 2 or more levels**, 2,447,856 triangles on disk (1.23 times ALL, 43.1 MiB).
**The triangles on screen are 1,988,717, exactly the same as ALL alone** — because the viewer draws only one of the
visible copies. 1.23 times on disk, 0 cost on screen.

The importer gained `--geometry-mode {view,level,spatial}`, and the bundle carries `geometryMode`
so that the viewer shows a different explanation per mode. `view`/`level` warn when coverage is below 95%, and
`spatial` reports `spanningAssets` instead — because **the duplication is the design, not a bug**.

### 3.2 UniqueId stamping and the revision guard — preventing a join that is silently wrong

**The failure to be prevented is not visible.** If geometry taken from one revision is paired with the extract of
another revision, every id resolves and every mesh is drawn, but some of them **attach to a different asset.**
That nothing looks odd on screen is precisely the danger.

Revit's `FBXExportOptions` has no hook for a custom identifier, and writing the UniqueId to a shared parameter
first would need a write transaction (the bridge is read-only, PRD §4.3). The FBX therefore can only come out
carrying **the ElementId alone**.

| File | Role |
|---|---|
| `tools/glb.py` | The single implementation of reading/writing the GLB container. If the 4-byte chunk padding is wrong, most viewers open the file and only three.js refuses it, so it is kept in one place |
| `tools/glb_stamp.py` | `extras{elementId, uniqueId}` on every node, the `asset.extras.bimtwin` revision stamp in every file |
| `tools/glb_element_ids.py` | Reads the identities from the GLB into the sidecar that the importer joins on |
| Bridge `ExportGeometryCommand` | `<name>.stamp.json` next to the FBX (`versionGuid`, `numberOfSaves`, `isModified`) |

There are two orders that must be kept:

- **The stamp goes on the final GLB, after the split.** Blender round-trips node extras only with
  `export_extras=True`, and it **does not preserve `asset.extras` at all.**
- **It has to be `extras`.** `PropertyBinding.sanitizeNodeName` of three.js removes
  `[ ] . /` from the node name and turns it into `_17293320`, but `GLTFLoader` passes `extras`
  on to `object.userData` as they are.

The guard has three layers: the stamper **refuses** a revision mismatch, the importer checks again, and
with `--strict-revision` the build fails. The 11 tests of `importer/tests/test_geometry_join.py`
cover this path — a reassigned ElementId must not match a stamped set,
an unstamped set must be "cannot be verified" rather than "verified", an unsaved model must raise a warning, and so on.

---

## 3b. The add-in export dialog (2026-11-22)

The single Revit ribbon button **BimTwin → Export** runs FBX → GLB → BIM parameter injection →
sidecar. Before that, the three services had to be wired together by hand with `convert_floor.ps1`.

Measured on one run of the button:

| Item | Value |
|---|---|
| Outputs | `.fbx` 11.6 MB · `.glb` 8.0 MB · `.extract.json` 8.6 MB · `_ids.json` 62 KB · `.stamp.json` |
| Nodes | 1,197 (1,065 distinct elementIds), uniqueId **1,197/1,197** |
| Baked parameters | `IfcGUID` 1,197 · `유형` (type) 1,197 · `레벨` (level) 762 (no key on elements without a value) |
| Revision | The same GUID for both geometry and data → `revisionMatch: true`, `notes: []` |
| Twin build | `--strict-revision` **sets verified 1 / mismatched 0** |
| Cross-check | C# sidecar == sidecar regenerated by Python (exact match) |

The design and its constraints are in [ARCHITECTURE §5.7](ARCHITECTURE.md). In summary there are three points:

- **It is cut into two phases.** Phase A (FBX, identifiers, extract) is Revit API and so runs on the UI thread,
  and Revit is frozen for that time. Phase B (conversion, injection, sidecar) has no Revit API and runs in the
  background, so the bridge stays alive.
- **The dialog is modeless.** If it were modal, Revit would not become idle, `ExternalEvent` would not
  fire, and the whole TCP bridge would be dead while it is open.
- **There are two stampers** (C# for the add-in / Python for batch). To keep them from silently diverging,
  `tools/glb-conformance/run.ps1` runs both on one input and compares the `extras` of every node and the whole
  stamp block. It runs without Revit.

> **The trap confirmed this time**: an equal `numberOfSaves` does not mean the same revision. Just closing and
> reopening the document issues a new `versionGuid` (a case was observed in which both were save #141 but the GUIDs differed and the pairing
> was refused). The dialog therefore exports geometry and extract **together in one session**, and then
> a mismatch is structurally impossible.

---

## 4. Measured figures

| Item | Value |
|---|---|
| Assets / with geometry | 4,424 / 4,297 |
| Connection edges / isolation devices | 4,178 / 44 |
| Instrumented assets / tags / redundancy groups | 347 / 810 / 4 |
| Geometry sets | **33** — 3 models × (PIT, 1F–7F, RF, PHF, ALL) |
| MEP ALL set | **5,375 meshes / 4,933 elements**, 1,988,717 triangles — the number of meshes and the number of elements are **not equal** (§5.1) |
| Identity mismatches | **0 / 4,933** |
| Continuous simulator run | **34,208 ticks / 9.6 hours, 0 false alarms** |
| Render performance (GTX 1660 SUPER) | Default load (1F × 3 disciplines, 2,582 meshes) **218 fps / 4.3 ms** — a 4.6-fold margin over the 50 fps target. All 33 sets (12,252 meshes) **29–30 fps / 33 ms** — **below the target.** 50 fps breaks at about 7,500–8,000 meshes ≈ 5 levels |
| Draw calls per frame | Full load **12,513** / 12,252 drawn meshes = **1.02**, no batching. The default load is 2,132 / 2,582 = 0.83 (frustum culling). Raising the pixels 3.06-fold changes the fps by 0 — **confirmed draw-call bound** |
| Render loop | `frameloop="demand"` — idle **1.15 fps** (the 1 Hz telemetry tick). Headless CPU 74.8% → **22.4%** |
| Initial display (production, no cache) | LAN 1 Gbps **0.84 s** / 100 Mbps **2.24 s** — the target is 5 s. Default payload **21.1 MB** (3 GLBs + the bundle) |
| ID stability on re-import | **100.0000%** (3 extracts / 2 Revit sessions, all assets, edges and systems) |
| Edges with a flow direction | **1,083 / 4,178 (25.9%)** — 1,051 declared + 32 propagated. Ventilation 100% · exhaust 45.7% · soil and waste drainage 44.3% · **chilled/hot water 4.2%** · fire protection and power 0% |
| Supply sources designated / attribution rate | **79 units** — HYD **88.3%** · EA **81.6%** · SA 7.6% (the other systems have no supply source designated) |
| Energy metering / consumption | **96 units**, about 310 kW in normal operation. Heat source COP **3.53–3.70**. Of this, **170 kW (54%) is not mapped to a system** — 8 distribution panels, the electrical topology gap |
| Efficiency degradation detection | Normal **0 false positives** / **exactly 1** when a condenser blockage is injected (COP −39%) |
| Operator actions (S1) | Shelving (reason and expiry required, safety class refused) · work orders (persisted as JSONL) · pulse on unacknowledged alarms · trend chart |
| Time-limit calculation (S2) | Ride-through: **6 of the 14 heat sources about 58–76 minutes** (margin 1.7–1.9 K, all `no_spare` because there are 0 spare units) · **8 cannot be calculated** (the indoor units they serve have no temperature measurement) · the prediction of reaching the limit gives **8 seconds of advance notice** on a condenser blockage |

---

## 5. Invariants that break silently

These were learned the hard way. When they break, the screen still looks fine.

0. **Touching a mesh outside React requires requesting a frame.** With `frameloop="demand"`,
   leaving out `invalidate()` changes the state and leaves the screen as it was — the kind of bug
   that a screenshot does not show ([ARCHITECTURE §5.5](ARCHITECTURE.md)).
1. **Exactly one *set* is drawn per element — not one mesh.** Among the visible sets, the set with
   **the largest triangle total** for that element wins, and **all meshes of that set** are drawn
   (`visibility.ts`). Fixing ownership at load time makes a riser disappear when the level that was loaded first
   is turned off.

   > **The verification expression was `drawnMeshes === distinctElementIds`, and that was wrong.**
   > Revit's assembled stairs and railings are **dozens to a hundred meshes on one ElementId**
   > (stair 53566185 = 105 meshes). The moment it is read as "one mesh per element", only
   > one tread remains of a whole stair, and in `arc1f.glb` **37.2% of the meshes disappeared.**
   > There are two units of counting, so there are two names — `drawnElements` (elements) and
   > `drawnMeshes` (meshes). MEP is no exception: `faball` has 5,375 meshes / 4,933 elements.
   > Deduplication is done only **between** sets, not **within** a set.
2. **Loading and visibility are separate.** If unchecking meant unmounting, reselecting would download
   13 MB again. Statistics must therefore be counted over the **visible sets, not the mounted ones**
   (the `N duplicates hidden` figure violated this and was fixed in the 2026-11-21 QA).
3. **Geometry scope ≠ asset scope.** Geometry without an asset (walls, slabs) and assets without geometry both
   exist legitimately. This is something to measure, not to assume.
4. **An ElementId is valid only within a revision.** A join that crosses a save boundary uses the UniqueId.
5. **The unit is mm.** Revit's internal unit is feet, and every length that the bridge exports is in
   mm (feet × 304.8). Mixing them gives a silent error of a factor of 304.8.
6. **A bridge response is exactly one JSON value.** There is no length framing, so writing two in a row
   blocks the client buffer permanently.
7. **Check for the existence of a Blender operator only with `poll()` + catching `AttributeError`.**
   `hasattr(bpy.ops.wm, …)` is always True, and `dir(bpy.ops.export_scene)` is False even when the operator
   is registered.

---

## 6. Known limitations

- **Redundancy is not declared.** Each of the 14 VRF outdoor units has its own zone, and the refrigerant
  circuits are separate, so they cannot stand in for each other. `model._POOLED` was **deliberately left empty**,
  and the response states explicitly that the empty list of `GET /groups` means **"no redundancy"**, not
  "redundancy healthy". The redundancy check of isolation admissibility returns **"cannot be determined"**,
  not "passed" — saying that a margin exists when it does not is the more dangerous choice.
- **Rooms and areas are in; occupancy and room temperature are still out.** The architectural model provides
  113 rooms and **6,015.87 m²**, so the **denominator** of the EUI exists (D-6 half resolved, see above).
  What is missing is the **numerator** — the backend accumulates only the kWh since startup and does not persist it,
  so there is no record of a full year. There is also no occupancy information and no room temperature sensor, so the proxy for comfort
  is still the **supply air temperature of the indoor units**. The **4 items** that cannot be measured are exposed through `unsupportedMeasurements`
  together with their reasons.
- **The electrical topology gap — a problem of the model, not of the bridge** (measured 2026-11-22).
  The bridge already extracts electrical circuits: the `systems` collector uses `OfClass(MEPSystem)`, and
  `ElectricalSystem` is a class derived from it, so circuits are picked up as they are. This extract does in fact
  contain **1** circuit — `{elementId: 17387008, category: "전기 회로",
  classification: "전력", name: "<이름 없음>", memberCount: 1}` (the Korean Revit values mean "electrical circuit", "power" and "<unnamed>"). A circuit with 1 member
  connects nothing to anything.

  Four pieces of evidence that the model has no circuits:

  | Measurement | Value | Meaning |
  |---|---|---|
  | All of `OST_ElectricalCircuit` | **1** | 1 circuit for 461 lighting fixtures and 12 distribution panels |
  | `연결된 피상 전력 총합` (total connected apparent power) of the distribution panels | **All 0** | No load is wired to any distribution panel |
  | `급전원` (Supply From) parameter of the distribution panels | **Does not exist** | A parameter that would exist if the panel were wired to an upstream panel |
  | Edges between a distribution panel and another element | **0** | All 11 panels are in `isolatedElementIds` |

  `幹線記号` (feeder symbol) exists and raised hopes for a while, but **all 9 panels have the same value, `AL11 ー 11`**.
  It is the default of the family type, so it carries 0 topology information. `盤記号` only repeats the panel's own name.
  The cable trays produce 65 edges, but all of them are **tray↔tray fittings** and none reaches
  a panel. The 2 conduits are both isolated.

  In other words, power dependencies **have to be received as input, not inferred.** Estimating them from tray proximity
  is possible, but that is invention, not measurement, and the isolation plan must not stand on it.
  Power is the root of every system dependency, so it continues to be tracked as a PRD risk.

  > **Extraction of member ids was implemented and verified on 2026-11-22** (`ExportMepModelCommand`,
  > the bridge has to be reinstalled). A systems record now carries `members[]` (uniqueId · elementId ·
  > name · category) · `membersTruncated` · `baseEquipment` · and, for a circuit, `electrical{}`
  > (systemType · panelName · circuitNumber).
  >
  > Measured (`data/extract/mep_all_v5.json`):
  >
  > | Item | Result |
  > |---|---|
  > | Systems with `members` filled | **131 / 150**, 276 members |
  > | `len(members)` vs `memberCount` | **0 mismatches** |
  > | `membersTruncated` | All false (maximum 30, cap 2000) |
  > | Systems that declare `baseEquipment` | **0 / 150** |
  > | Electrical circuits | 1 — `PowerCircuit`, `panelName: ""`, `baseEquipment: null`, 1 member = `1F-HRV-002` |
  >
  > That is, **the code path was really exercised and verified by the 149 piping and duct systems**, and the electrical branch
  > ran too and read as far as `systemType: "PowerCircuit"`. But that circuit **is not attached to a distribution
  > panel** — a single load merely hangs on a circuit that is connected to nothing, so
  > it is not a feed relationship. `baseEquipment` is null on every system, so replacing the
  > mapping inference rule (FR-8.11) with the supply source declared by Revit is not possible in this model either.
  >
  > For that reason **the importer was not touched.** There is no data to consume —
  > code that synthesises edges from circuits would only remain unverifiable.
  >
  > Found and fixed during the run: `electricalCircuitsWithMembers = 1` reads as "there is electrical topology",
  > but in fact there is none (because there is no distribution panel). **`electricalCircuitsWithFeeder`**
  > (the number of circuits that have both a baseEquipment and members) was added, and when it is 0 it means there is no
  > electrical topology. **Confirmed live after the 2026-11-22 reinstall: `electricalCircuits: 1`, `electricalCircuitsWithMembers: 1`, `electricalCircuitsWithFeeder: 0`** — the one that has to be read is 0.
  >
  > Separately, `OST_LightingFixtures` is not among the collected categories, so the 461 lighting fixtures are missing
  > from the extract altogether. In an office **lighting is a large share of the real load**, so this is not a mere
  > fact about scope but a gap in the energy analysis — the
  > "lighting and receptacle metering" item of `unsupportedMeasurements` points at the same fact.
  >
  > **The revision guard really blocked a build once** (for the record). Right after v5 came out at revision 141,
  > the geometry was still at 140, and the `--strict-revision` build refused all 10 sets —
  > as designed. The geometry was then re-extracted at 141 and **the whole pipeline was run again**, and
  > now both the extract and the geometry agree at 141 (11/11 verified, mismatched 0).
- **The electrical disconnection step of the isolation plan is not generated for this model.** The ordering logic (electrical → fluid →
  residual pressure, restoration in reverse order) is implemented and tested, but all 11 distribution boards are unwired, so it cannot
  be triggered (the same cause as the electrical topology gap above). The residual pressure step is empty as well, because the model has no
  drain or vent valves. It does not replace a statutory LOTO procedure.
- **The backend produces the isolation plan.** It is a minimum cut (vertex-split max-flow), and the admissibility decision
  depends on the live state. When the backend is off, the viewer falls back to its own boundary
  search but **labels it "browser boundary search result only"** — an answer with neither the minimum cut nor the admissibility
  decision.
- **Of the 359 pieces of equipment, only 5 get a real minimum cut.** The model has only 56 isolating
  devices (24 valves + 12 dampers + 8 distribution boards + …), and the VRF circuits have no valves at all.
  All the others come back as "cannot be isolated" or "boundary search result", together with the reason
  ([FRD §9.4](FRD.md)).
- **The connection graph is undirected** — Revit records only the fact of being connected and does not carry
  the flow direction. The result of impact tracing is "the same connected region", not a strict set of downstream consumers.
- **The viewer tests cover pure logic only** (80 tests: visibility selection, graph traversal, system diagram reduction,
  section planes, identity parsing, the demand-mode guard). There are no rendering tests that bring up a WebGL canvas — they are slow and flaky,
  and besides, every bug this codebase has actually produced was **arithmetic or set logic
  that looked fine on screen**.
- **Render performance is met only in the default state** (measured 2026-11-23, [FRD §11.2](FRD.md)).
  The bottleneck is **draw calls**, and the cost attaches to the **number of objects**, not to resolution or triangles.
  The default load at 218 fps has room to spare, but turning on all 33 sets gives **29 fps, 60% of the target**.
  50 fps breaks at about 7,500–8,000 meshes, and what was written on 2026-11-21, "headroom up to about 10,000",
  was an **estimate** by linear extrapolation — the measurement is lower.
- **The ways of reducing it were measured, and a way forward was found** ([FRD §11.3](FRD.md)).
  **Merging per element does not help** — of the 11,409 drawn elements, 11,308 have only one
  mesh, so it gains only 843 calls (6.7%) and 1.7 fps. The answer is a **hybrid**:
  **instancing** for the 6,322 that share geometry (914 calls, 3.7 times cheaper per object than a plain draw),
  and **merging** for the 5,930 unique shapes (28 meshes). Together this gives **946 calls · 6.3 ms · 150 fps**,
  which exceeds the target with a 3.2-fold margin, with the same triangles. Build time 187 ms.
  **Selection does not break either** — the three raycaster does not look at the scene graph, so a raycast
  against the 12,249 detached originals works in 3.8 ms. The remaining work is colouring and hiding, and a
  visual check of the sorting of transparent materials. **Implementation not started.**
- **A `script` job is arbitrary Python without a sandbox.** blender-worker guards it with loopback by default +
  a Bearer token + `BW_ALLOWED_ROOTS`, and `BW_AUTH_DISABLED=true` is a remote code execution hole
  outside a trusted single-user machine.

---

## 7. Remaining work — ⏸ all on hold (2026-11-22)

**As of 2026-11-22, all remaining plans were put on hold.** What follows is not a list of discarded items but
a list of deferred ones. The items and their reasons were left as they are, so that nothing has to be investigated
again on resumption. Details and priorities are under "What blocks the v1 release" in [FRD.md](FRD.md).

> **After** the decision to stop, the add-in export dialog (§3b) was requested separately and implemented.
> It is not an item of the list below, and the on-hold state has not changed.

| | Description | Status | Condition for resuming |
|---|---|---|---|
| ~~Feature~~ | ~~Impact propagation to process equipment on the FAB level (FR-8.10)~~ | **Resolved** | The requirement went away — the propagation ends at the 74 VRF indoor units inside the model ([FRD §FR-8](FRD.md)) |
| Feature | Verification of the isolation plan match rate (FR-9.8) | ⏸ On hold | A reference LOTO procedure |
| Feature | Electrical disconnection step of isolation (FR-9.10) | ⏸ On hold | A model that has electrical circuits |
| Feature | Tag system segment (FR-6.2) | ⏸ On hold | The D-3 naming rule. In the switch to the office it was settled **not to include it** (PRD §5.3) |
| Feature | Severity classification of affected assets (FR-8.9) | ⏸ On hold | Agreement on the classification criteria |
| Decision | D-3 tag naming rule · D-4 nameplates and performance curves | ⏸ On hold | A decision on the user's side. **D-6 (rooms and areas) is resolved** — what remains is not a decision but one year of metering data |
| Other | Instancing and mesh merging (above 10,000 objects) | ⏸ On hold | The MEP ALL set has 5,375 meshes. Turning on all three models at once approaches the limit, so the default is one level × three disciplines |

### Proposed but not started (S3 follow-ups)

These were only proposed on 2026-11-22 and then put on hold. The data has already been checked, so
the investigation step can be skipped on resumption.

| | Description | Status | Confirmed premise |
|---|---|---|---|
| 1 | **Isolation verification** — detection of passing valves (position = closed but flow still present) by comparing the position readback of the isolating devices with the downstream impact | ⏸ On hold | **44/44** isolating devices have ZS position instrumentation. **29** of the 359 plans are instrumented on both sides |
| 2 | **Execution record + plan freshness** — linking isolation ↔ work orders, showing the calculation time, detecting state changes | ⏸ On hold | The two are currently **not connected at all**. The endpoint returns `t`, but the viewer does not use it |
| 3 | **Multi-target isolation** — generalising the minimum cut with a super-sink | ⏸ On hold | The code change is small, but this model has **only 5** real cuts, so the effect cannot be demonstrated |

**All 7 success criteria of PRD §1.4 were met by measurement as of 2026-11-21** — the stop is
not due to a shortfall.


---

## 8. Reproduction commands

These are the actual paths of the current outputs. Everything under `data/` is an intermediate
output regenerated by the commands below, and Revit has to be open for steps 1 and 2 to run.

> **If you only need a single GLB, you do not have to run all of the following.** The
> **BimTwin → Export** button of the Revit ribbon does steps 1 and 2 together with the stamp and the sidecar in one go (§3b).
> The procedure below is the path for **when the spatial split (10 level sets) is needed** — the split is
> outside the scope of the dialog.

```powershell
# The MEP path was run in exactly this form on 2026-11-22 and the architectural path (3b) on 2026-11-23,
# and both were verified.
# Two cautions are mixed into the following:
#   - the importer is not installed in any interpreter -> PYTHONPATH=src is needed
#   - PowerShell does not expand wildcards for native commands -> use Get-ChildItem

# 1) With Revit open - extract the assets + the connection graph
#    -OutFile must be an absolute path. A relative path is resolved against the script location, so
#    ..\data\... points outside the repository and a DirectoryNotFoundException is thrown.
cd luxdata-ai\revit-bridge
.\test-bridge.ps1 -Method bimtwin_export_model `
    -OutFile "$((Resolve-Path ..).Path)\data\extract\mep_all_v5.json" `
    -ParamsJson '{"includeCurves":true,"includeParameters":true,"limit":100000}'
#   A re-extraction can raise the revision. If it does, 2) to 4) all have to be run again, and
#   if only the geometry is left at the old revision, --strict-revision in 4) refuses it (as designed).

# 2) FBX of the whole 3D view -> GLB -> stamp -> sidecar (through blender-worker)
cd ..\tools
.\convert_floor.ps1 -Floor ALL -ViewName "■Integration - 3DView - ALL" -Name faball
#   The default of -Extract is mep_all_v5.json, so it can be omitted. Pass it only when using another extract.
#   -> data\geometry\faball.glb, faball.stamp.json, faball_ids.json

# 3) Spatially overlapping split of that GLB - submit split_by_level.py to the worker as a script job
$G = (Resolve-Path ..\data\geometry).Path -replace '\\','/'
$headers = @{ Authorization = "Bearer $env:BW_TOKEN" }
#   The token is printed on the console when blender-worker starts ([blender-worker] token : ...).
#   It is the value passed with start-worker.ps1 -Token, and if BW_TOKEN is empty a new one is
#   generated on every start — in that case put the value printed in the log into the line above directly.
$body = @{
    type = "script"; label = "spatial split"; timeout_sec = 1800
    params = @{
        script_path = (Resolve-Path .\split_by_level.py).Path -replace '\\','/'
        args = @{ source = "$G/faball.glb"; map = "$G/_level_split.json"
                  outDir = $G; prefix = "sp"; mode = "spatial" }
    }
} | ConvertTo-Json -Depth 6
$job = Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8777/jobs" `
                         -Headers $headers -ContentType 'application/json' -Body $body
do { Start-Sleep 3; $job = Invoke-RestMethod -Uri "http://127.0.0.1:8777/jobs/$($job.id)" -Headers $headers }
until ($job.status -in 'succeeded','failed','cancelled','timeout','interrupted')
$job.result.result.written | Format-Table level, objects, assets, bytes
#   The result is in $job.result.result (not in $job.result - it is nested one level deeper).
#   _level_split.json is the input map of the split. If it is deleted, this step cannot be run.
#   -> sppit.glb ... spphf.glb (10 levels). The 11th set, ALL, is faball.glb from 2).

#    The split erases the stamps (Blender does not preserve node extras by default and does not
#    preserve asset.extras at all). So stamp + sidecar again for every output "after" the split:
cd ..
python tools\glb_stamp.py (Get-ChildItem data\geometry\sp*.glb).FullName `
    --extract data\extract\mep_all_v5.json `
    --geometry-stamp data\geometry\faball.stamp.json
foreach ($g in Get-ChildItem data\geometry\sp*.glb) {
    python tools\glb_element_ids.py $g.FullName (Join-Path $g.DirectoryName ($g.BaseName + "_ids.json"))
}
#   The split GLBs have no .stamp.json of their own, so faball.stamp.json is passed to have the revision verified.
#   All ten must print [same revision].

# 3b) Architectural and structural are the same three steps - only the extract/stamp/prefix differ.
#     ARC: arc_all_v1.json / arcall.glb / prefix arc    (run and verified 2026-11-23)
#     STR: str_all_v1.json / strall.glb / prefix str
#     The split takes the _level_split.json of MEP together with the **shared band table** _bands.json
#     (without bands it cuts by the MEP level table and the architectural levels are off):
#       args = @{ source="$G/arcall.glb"; map="$G/_level_split.json"; bands="$G/_bands.json"
#                 outDir=$G; prefix="arc"; mode="spatial" }
python tools\glb_stamp.py (Get-ChildItem data\geometry\arc*.glb).FullName `
    --extract data\extract\arc_all_v1.json `
    --geometry-stamp data\extract\arc_all_v1.stamp.json
foreach ($g in Get-ChildItem data\geometry\arc*.glb) {
    python tools\glb_element_ids.py $g.FullName (Join-Path $g.DirectoryName ($g.BaseName + "_ids.json"))
}
#   For arcall, "6328 nodes, 6305 stamped, 23 elements with no asset" is the current value.
#   The 23 are a remainder that no category picks up (see the 2026-11-23 section above).
#
#   If you only want to widen the categories, Revit does not have to be closed - the extract does not depend on the view,
#   so you can pass categoryList to bimtwin_export_model directly. Leave the geometry as it is,
#   take only the extract again and then run only the two lines above (stamp, sidecar) again.

# 4) Twin model + viewer bundle (spatial split mode, revision guard enforced)
cd importer
$env:PYTHONPATH = "src"      # The package is not installed. Without this: No module named bimtwin_importer
$sets = @()
foreach ($f in Get-ChildItem ..\data\geometry\sp*_ids.json) {
    $id = $f.BaseName -replace '^sp','' -replace '_ids$',''
    $sets += "-g"; $sets += "$($id.ToUpper())=$($f.FullName)"
}
$sets += "-g"; $sets += "ALL=$((Resolve-Path ..\data\geometry\faball_ids.json).Path)"
# All 3 models at once. Which extract pairs with which sets, and which model is the registry, is
# declared by data/models.json - there is no need to type 33 -g flags by hand.
python -m bimtwin_importer build --manifest ..\data\models.json `
    -o ..\data\twin\twin_model.json --strict-revision
#   It must print "sets verified 33 / mismatched 0".
#   The build refuses if there is more than one registry model or if ElementIds overlap.
#
# To build MEP alone, the old form still works as it is:
#   python -m bimtwin_importer build ..\data\extract\mep_all_v5.json `
#       -o ..\data\twin\twin_model.json --geometry-mode spatial --strict-revision @sets
python -m bimtwin_importer viewer ..\data\twin\twin_model.json `
    -o ..\data\twin\viewer_model.json --geometry-file "/data/geometry/faball.glb"
#   There are 11 sets - 10 sp* + ALL. Leaving out ALL silently kills the "complete geometry" feature of the viewer.
#   It must print "sets verified 11 / mismatched 0".
#   The subcommands are build | viewer | isolate | impact. It is 'viewer', not 'view'.
#   The backend reads the twin once at startup, so it has to be restarted after a rebuild for the change to take effect.

# 5) All tests
#   blender-worker is a sibling folder of backend, importer and viewer, inside luxdata-ai.
#   The system python has no pytest, so the .venv of each package is called directly
#   (the importer has no venv of its own and borrows the one of backend).
blender-worker : .\.venv\Scripts\python.exe -m pytest -q         # 77
backend        : .\.venv\Scripts\python.exe -m pytest -q         # 145
importer       : $env:PYTHONPATH="src"
                 ..\backend\.venv\Scripts\python.exe -m pytest -q  # 128
viewer         : npx vitest run                                  # 97
viewer         : npx tsc -b --noEmit                             # type check
```
