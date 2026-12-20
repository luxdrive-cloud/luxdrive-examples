# Multi-floor geometry pipeline · floor/system filter UI plan

Written 2026-11-21 · **Status: executed, measured values reflected**

> See §6 for a summary of the results. The number of assets with geometry rose from
> **895 → 4,297 (20% → 97%)**, and the open questions M-1 to M-3 are all resolved.
>
> **The split method changed once more, from §6.5 (level) → §6.6 (spatial overlap).** The method
> currently in operation is §6.6, and the part of the plan in §2–§3 about the split basis is
> superseded to that extent. The status of the whole system is in [STATUS.md](STATUS.md).

The viewer currently shows **only one floor, 1F**. Only 895 of the 4,424 assets (20%) can be selected
in 3D, and the remaining 3,529 are in the state "the data exists but it is not on screen".
All 14 heat-source units are among them — their alarms are raised but they cannot be seen in 3D.

This document secures geometry for all floors and defines the UI that filters by floor and system in combination.

---

## 1. Current state and constraints (measured)

### 1.1 3D views that exist in Revit

```
PIT · 1F · 2F · 3F · 4F · 5F · 6F · 7F · RF  - Integration - 3DView   (9 per-floor views)
■Integration - 3DView - ALL          everything
■ Integration - 3DView - MEP         all MEP
■Facility Management - 3DView        FM
Plumbing / Duct / HVAC Pipe - 3DView per trade
基準階 - 3DView · サムネイル · {3D}
```

> **There is no view for the PHF floor.** Yet 38 assets are on PHF, and all **14 heat-source units**
> are among them. This is the direct cause of the heat-source geometry count currently being 0.
> In step 1 of the execution we measure whether the `ALL` view includes PHF and decide from that.

### 1.2 Assets per floor (measured on the twin model)

| Floor | Assets | Notes |
|---|---:|---|
| 2F | 1,834 | The most |
| 1F | 949 | Currently the only one with geometry |
| 5F | 574 | |
| 7F | 322 | |
| RF | 308 | |
| (no floor) | 127 | Elements brought in by graph closure |
| 3F | 71 | |
| PIT | 68 | |
| 4F | 67 | |
| 6F | 66 | |
| PHF | 38 | **14 heat-source units** |

### 1.3 Performance baseline

1F alone: GLB 7.5 MB / 1,065 meshes / **408,880 triangles**.
2F has 1.9 times the assets of 1F, so assuming a similar ratio the total for all floors is
estimated at **roughly 1.5–2.5 million triangles, GLB 30–50 MB**.

> The targets of PRD §1.4 are initial display ≤ 5 seconds and ≥ 50 fps. Loading all floors at
> once puts both at risk. **Lazy loading is not an option but a requirement.**

---

## 2. Data pipeline

### 2.1 One GLB per floor

```
Revit 2027
  └─ bimtwin_export_geometry(viewName: "2F - Integration - 3DView")
       └─ data/geometry/fab2f.fbx  +  fab2f.stamp.json   (document revision)
            └─ blender-worker  POST /jobs {type: convert}
                 └─ data/geometry/fab2f.glb
                      └─ glb_stamp.py  → injects the UniqueId into node extras
                           └─ glb_element_ids.py → data/geometry/fab2f_ids.json
```

**Why the stamp step is mandatory** — the Revit FBX exporter can put only `[ElementId]` in the
node name, and the ElementId is **reassigned when the model is reworked**. Without the stamp, the geometry↔asset
join is correct only for "that revision of that extract" and silently drifts afterwards — in the form that every ID
resolves and every mesh is coloured, but some are attributed to a different asset.
`glb_stamp.py` injects the UniqueId through the extract (the only output in which elementId and uniqueId are together)
and refuses the job if the revisions of the two stamps differ. The importer
checks once more, and with `--strict-revision` it becomes a fatal error.

**Why split per floor** — merged into one, 40MB has to be downloaded even to look at 2F only.
The floor is the unit the user actually switches, and Revit already provides per-floor views, so
the cost of splitting is 0.

**Why the floors are not merged** — the per-floor views overlap (a riser appears in several floor
views). The same ElementId can be in several GLBs, and that is normal.
The viewer **uses the one loaded first** and does not create duplicate meshes.

### 2.2 Extending the asset↔geometry mapping

At present there is a single `hasGeometry: boolean`. Once it is split by floor, "which set is it in"
is needed.

```jsonc
// twin_model.json / asset
{
  "uid": "...", "elementId": 17293320, "level": "2F",
  "hasGeometry": true,              // backward compatible: true if it is in any set
  "geometrySets": ["2F", "ALL"]     // new: the sets that contain this asset
}
```

```jsonc
// viewer_model.json
{
  "geometrySets": [
    { "id": "1F", "label": "1F", "url": "/data/geometry/fab1f.glb",
      "bytes": 7667000, "elementIds": 1065, "matchedAssets": 895,
      "triangles": 408880 },
    { "id": "2F", "label": "2F", "url": "/data/geometry/fab2f.glb", ... }
  ]
}
```

Why `triangles` is put in the bundle: the budget has to be shown **before** loading so that the user
knows the cost before pressing "turn on all floors".

### 2.3 Importer changes

`-g/--geometry-ids` becomes repeatable:

```powershell
python -m bimtwin_importer build data/extract/mep_all_v2.json `
    -g 1F=data/geometry/fab1f_ids.json `
    -g 2F=data/geometry/fab2f_ids.json `
    ... `
    -o data/twin/twin_model.json
```

The format is `SET=file`. The set ID does not have to match a floor name (sets such as `ALL` and `MEP`
are allowed too). The existing single-file format is still accepted (`-g file.json` → set `default`).

---

## 3. Viewer UI plan

### 3.1 Screen layout

```
┌──────────────────────────────────────────────────────────────────────┐
│ BimTwin   [P1 3][P2 5][P3 0]  Assets 4,424  Geometry 2,910  Triangles 1.2M │
├──────────────────────────────────────────────────────────────────────┤
│   7-storey office building · VRF air conditioning · 9 systems          │
├────────────┬──────────────────────────────────┬──────────────────────┤
│ Floors     │                                  │ Alarms               │
│ ☑ PHF   38 │                                  │ ...                  │
│ ☐ RF   308 │                                  │                      │
│ ☐ 7F   322 │            3D view               │ Asset information    │
│ ☑ 2F 1,834 │                                  │ ...                  │
│ ☑ 1F   949 │                                  │                      │
│ ☐ PIT   68 │                                  │                      │
│ [All][Clear][1F only]                         │                      │
│ Triangles 0.8M / budget 2.0M                  │                      │
├────────────┤                                  │                      │
│ Systems    │                                  │                      │
│ ☑ Chilled/hot water 111/830                   │                      │
│ ☑ Exhaust air 149/561                         │                      │
│ ...                                           │                      │
└────────────┴──────────────────────────────────┴──────────────────────┘
```

### 3.2 Floor selection — the key decision

**It is multiple selection. It is not single selection.**

Rationale: the impact trace (S2) crosses floors. One riser runs from PIT through to RF,
and the heat source is on PHF while the load terminals are on 2F. If only one floor can be seen,
the core question of the twin, "if this stops, what goes down", **cannot be followed on screen.**

Instead, quick-selection buttons make single-floor work easy:

| Button | Behaviour |
|---|---|
| All | Select every set (with a budget warning) |
| Clear | Turn everything off |
| 1F only | 1F alone — the default scope of the PRD |
| Isolate selection | Keep only the floors the currently selected asset belongs to |

### 3.3 Lazy loading and state display

Each floor row is in one of four states:

| State | Display | Meaning |
|---|---|---|
| Not loaded | Unchecked, number grey | The GLB has not been downloaded yet |
| Loading | Spinner + "n MB" | Downloading, checkbox disabled |
| Loaded, shown | Checked, number clear | In the scene and visible |
| Loaded, hidden | Unchecked, number clear | In the scene but `visible=false` |

**A floor that has been loaded once is not unloaded.** Unchecking is only `visible=false`.
There is no re-download when it is turned on again, and the geometry is already on the GPU. If memory pressure
is actually observed, LRU release is added then — adding it now would be an optimisation for a problem
that has not been measured.

### 3.4 Semantics of combining floor × system

```
mesh visibility = the asset's set is selected  AND  the asset's system is not hidden
```

The two filters are **AND**. It is intuitive, and both are "subtractive" filters, so the order does not matter.

Derived rules:
- In the `visible / total` of the system legend, **the visible count reflects the current floor selection**.
  With only 2F on it changes to something like "Chilled/hot water 40 / 830". A fixed number would be a lie.
- Geometry without asset data (walls, slabs) has no system, so **only the floor filter** applies.
- If an asset with an alarm is hidden by the current filter, clicking it in the alarm panel
  **automatically relaxes the filter so that the asset is visible** and reports that with a toast.
  The worst case is clicking an alarm and nothing happening.

### 3.5 Triangle budget

The number of triangles currently displayed is shown at the top and in the floor panel, and the cost of each
floor is shown in its row **before selection**.

- Default budget **2.0M triangles** (a working assumption for the PRD 50fps target)
- A warning banner when the selection exceeds the budget — it does not block. If the user wants to see it
  even though it is slow, that is the user's decision.
- The measured fps is shown alongside so that the decision is made on fact, not on the assumption.

### 3.6 Camera

When the floor selection changes, **the camera is adjusted to what is visible**. If only 2F is on and the camera
is looking at 1F, the screen is empty.

- On a selection change: frame smoothly on the combined bounding box of the visible meshes
- However, after the user has moved the camera manually, automatic framing is suppressed
  (until the next explicit "Fit" button or a quick selection)

---

## 4. Execution steps

| Step | Content | Verification |
|---|---|---|
| **1** | Measure the `ALL` view — whether it includes PHF, size, triangles | Do the ElementIds of the 14 PHF heat-source units come out |
| **2** | Export FBX per floor (PIT, 1F–7F, RF) | Each file is created, byte counts recorded |
| **3** | Convert to GLB with blender-worker + extract IDs | Conversion succeeds, the ID count is consistent with the floor's asset count |
| **4** | Multi-set support in the importer | `geometrySets` recorded, the total number of assets with geometry rises |
| **5** | Viewer floor panel + lazy loading | The GLB is downloaded on a floor toggle, visibility switches |
| **6** | Combined filter + dynamic system counts | The system numbers follow when the floor changes |
| **7** | Camera, budget and alarm integration | Automatic relaxation when the alarm of a hidden asset is clicked |
| **8** | Browser verification | 0 console errors, screenshots, measured fps |

---

## 5. Open questions — all resolved

| ID | Question | Conclusion |
|---|---|---|
| M-1 | How to get the PHF geometry | **The `ALL` view includes 100% of PHF** — all 14 heat-source units confirmed. No Revit view has to be created, no work for the user |
| M-2 | Split by trade if `ALL` is too large? | **Not needed.** FBX 40.4MB → GLB **27.7MB**, below the 60MB criterion |
| M-3 | Is the 2.0M triangle budget right | **The budget figure is accurate but the criterion was wrong.** The ALL set is 1,988,717, 99.4% of the budget, and gives 95 fps on a real GPU. However, measurement showed that the bottleneck is not triangles but **draw calls**, so the budget is better set in number of objects than in triangles ([FRD §11.2](FRD.md)) |

---

## 6. Execution results (measured)

### 6.1 Geometry sets

| Set | Assets | Triangles | GLB | Own-floor coverage |
|---|---:|---:|---:|---:|
| RF | 357 | 133,472 | 2.7 MB | 97% |
| 7F | 144 | 40,261 | 1.0 MB | **38%** |
| 6F | 159 | 61,765 | 1.6 MB | **73%** |
| 5F | 624 | 393,195 | 5.6 MB | 97% |
| 4F | 92 | 31,957 | 0.8 MB | **90%** |
| 3F | 1,777 | 678,693 | 15.0 MB | 96% |
| 2F | 2,356 | 893,360 | 13.3 MB | 99% |
| 1F | 895 | 408,880 | 7.5 MB | **89%** |
| PIT | 223 | 152,607 | 3.3 MB | 100% |
| **ALL** | **4,297** | **1,988,717** | **27.7 MB** | 100% of all floors |

**Coverage: 895 → 4,297 assets (20% → 97%).** The remaining 127 are elements without a level that were
brought in by graph closure.

> **Some of the per-floor views are clipped by a section box.** The 7F view contains only 38% of the
> assets of that floor. The importer warns below 95%, and the UI shows a ratio badge on that
> row. To see all floors without gaps, the `ALL` set has to be used.

### 6.2 Overlap and cost — a fact not anticipated at the planning stage

The per-floor views overlap. Turning on all 9 floors gives **2.79M triangles**, while `ALL` alone is
**1.99M**. That is, **selecting all floors individually is more expensive than the whole-model set.** The UI states this
in the floor panel.

The viewer draws only one of the duplicate meshes with the same ElementId. Measured: with 1F+2F shown together,
the actual figure is **1,108,781** against a simple sum of 1,302,240 (529 duplicates, 193,459 triangles saved).

### 6.3 Verified behaviour

| Item | Result |
|---|---|
| Default state (1F) | 408,880 triangles / 1,065 meshes / 0 duplicates |
| Add 2F | 1,108,781 triangles, 529 duplicates removed |
| Turn 1F off | Drops to 893,360, **risers owned by 1F stay displayed through the 2F copy** |
| Turn 1F on again | Returns immediately, no re-download |
| ALL alone | 1,988,717 — exactly equal to the measured value of the set |
| Crossing with the system filter | With waste water + supply air hidden, 1,988,717 → 1,220,482 |
| Dynamic legend update | Chilled/hot water 111/830 (1F) → 310/830 (1F+2F) → 290/830 (2F alone) |
| Camera framing | Reframed automatically to the visible extent on a floor switch |
| Console errors | 0 |

### 6.4 Pitfalls found during implementation

- **The static `target` prop of `OrbitControls` overwrites the camera framing.**
  drei reapplies it on every render, so the prop has to be removed for the dynamic pivot to work.
- **Ownership has to be decided every time from the visible sets, not at load time.**
  If it is fixed, the riser disappears when the floor that was loaded first is turned off.
- **Loading and visibility have to be separated.** If unchecking meant unmounting,
  13MB would be downloaded again on reselection.

### 6.5 Revision — per-floor views dropped, ALL split by level (2026-11-21)

Starting from the report `element 17295280 is not visible`, we replaced the per-floor view method itself.

**Why the section box must not be turned off.** The per-floor views are narrowed only by **a spatial box, not a level
filter** — the 1F set contains 51 assets of other floors and is missing 105 1F assets,
and with a level filter both would have to be 0. A 3D view without a section box shows the whole model, so
turning it off makes all 9 floor views copies of ALL.

**What was done instead.** `tools/split_by_level.py` splits the ALL GLB by level assignment inside
blender-worker. The 636 pieces of architectural geometry without an asset have no level, so they are **assigned to the nearest floor by elevation**,
and since the floor elevation itself cannot be read from Revit, it was derived from **the bbox median of the assets of each floor**
(PIT −1.00 m, 1F 3.39, 2F 8.05, … PHF 31.13).

| | Former per-floor views | Level split |
|---|---|---|
| Own-floor coverage | 7F 38%, 6F 73%, 1F 89% | **100% on every floor** |
| Triangle total | 2,794,190 (more than ALL's 1,988,717) | **1,988,717 — exactly equal to ALL** |
| Duplicates | 529 (with 1F+2F alone) | **0 — a complete partition** |
| PHF (14 heat-source units) | **No set, 0 geometry** | **38 assets, with geometry** |

The former clipped sets were moved to `data/geometry/_superseded/` and then **deleted on 2026-11-22**
(120 MB). On the same day the level split outputs of §6.6, `lv*.glb` (32 MB), and the intermediate output `faball.fbx`
(41 MB) were deleted too — all of them can be regenerated with `tools/convert_floor.ps1` and `split_by_level.py`,
and the building services model uses 11 sets, `sp*` (10 spatial split sets) + `faball` (ALL). Architecture and structure produce 11 each, `arc*`/`str*`, by the same rule, so there are 33 in total.

### 6.6 Second revision — from the level split to the spatial overlap split (2026-11-21)

The level split of §6.5 solved the coverage and overlap problems, but **the essence of the original report remained.**

**A level is an attribute, not a spatial fact.** Riser 17295280 has its level assigned to RF
while it actually **runs through 25.04 m**, from 4.21 m to 29.25 m. In the level split
this riser goes only into the RF set, so for an operator who has only 1F on, **the pipe that passes
through 1F is not on screen.** The sets are a complete partition and coverage is 100%, and still the
operational question "the systems that pass through this floor" is not answered.

**What was done instead.** A `MODE` switch was put into `tools/split_by_level.py` and `spatial` was added.
An element is assigned not by its level attribute but by **the height range it actually occupies**, and if it
spans several floors it goes **into every one of those floors with its whole geometry**.

Two things that matter in the implementation:

- **Height is read from the actual vertices** (`world_z_range`). For a FamilyInstance, Revit's bounding box
  covers the extents of the whole family and always exceeds the visible solid, so
  using the box makes equipment spread into the wrong floors.
- **A floor boundary is not the floor elevation but the midpoint of the medians of adjacent floors.** Measured boundaries:
  `1.19, 5.72, 10.07, 14.12, 18.06, 21.97, 25.85, 28.89, 30.58` m.

| | Level split (§6.5) | **Spatial overlap split** |
|---|---|---|
| Assignment basis | Revit level attribute | **Occupied height range (actual vertices)** |
| Overlap between sets | 0 (a complete partition) | 162 assets on 2 or more floors |
| Triangle sum on disk | 1,988,717 (= ALL) | 2,447,856 (1.23 times ALL), 43.1 MiB |
| **Triangles on screen** | 1,988,717 | **1,988,717 — the same** |
| The riser with only 1F on | **Not visible** | **The whole 25.04 m is visible** |

**Why overlap is not a cost.** The viewer draws only one of the copies in the visible sets
(richest-copy-wins in `Model.tsx`). Even with all 11 building services sets on, `drawnMeshes` is
4,933, the same as `distinctElementIds`, and the triangles are 1,988,717, exactly the same as ALL alone.
Disk and transfer size grow 1.23 times, but **the on-screen cost is 0**.

**Verification (1F alone, no filter relaxation):**

```
loadedSets:["1F"] distinctElementIds:1015 drawnMeshes:1015 drawnTriangles:384,612
duplicateElements:0  meshesWithUniqueId:861  identityMismatches:0
Asset panel: displayed size 25.04 m / actual 25.04 m · set 1F · 7,315 triangles
```

**Reflected in the pipeline and UI.** The importer accepts `--geometry-mode {view,level,spatial}`, and
the bundle carries `geometryMode`/`geometryNote` so that the viewer shows a different explanation per mode.
In `view`/`level` it warns when coverage is below 95%, and in `spatial` it reports
`spanningAssets` (162) instead — because overlap is the design, not a bug.

**Caught in QA**:

- The legend (`Legend.tsx`) was not mode-aware, so in the spatial split too it was showing the **old view-mode
  explanation**, "because it is clipped by a section box". It said the exact opposite of the floor panel right above it,
  so it was fixed.
- The `N duplicates hidden` counter counted **the mounted sets, not the visible sets**. A GLB is deliberately left
  on the GPU when its floor is turned off, so it claimed 28 "hidden duplicates" with only 1F on, 28 with everything off (0 drawn),
  and 4,933, every element, with ALL + all floors. It was fixed to count only the cases where another
  copy actually took over the drawing.

### 6.7 What remains

- ~~Re-measure fps on a real GPU~~ → **done 2026-11-21.** On a GTX 1660 SUPER the full view (1.99M) runs at
  **95 fps / 10.3 ms**, meeting the 50 fps of PRD §1.4 with about a 2× margin
  ([FRD §11.2](FRD.md)).
- Above 2.0M it only warns and does not block (respecting the user's decision).
- **LOD turned out not to be the lever.** The bottleneck is not pixels or triangles but
  **draw calls (1.00 per mesh)**, so when the limit is reached, **instancing and mesh merging** have to be used.
  At the current 4,933 objects only half of the frame budget is in use.
