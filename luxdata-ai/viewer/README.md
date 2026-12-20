# BimTwin Viewer

A three.js + React 3D viewer. It joins the geometry that comes out of Revit (glTF) with the twin data (assets and topology)
**by Revit ElementId**, so that clicking a piece of equipment shows its BIM properties and its MEP system, and
impact tracing (S2) and isolation planning (S3) run directly in the browser.

```
Revit 2027 ──FBX──> blender-worker ──GLB──┐
                                           ├─ joined by ElementId ──> viewer
Revit 2027 ──MCP──> bridge ──> importer ──JSON─┘
```

---

## Running

```powershell
# 1) Prepare the data (on the importer side)
#    Sets are given repeatedly in the form SET=path. The current layout is 10 spatial split sets + 1 ALL set.
python -m bimtwin_importer build data/extract/mep_all_v5.json `
    --geometry-mode spatial --strict-revision `
    -g 1F=data/geometry/sp1f_ids.json -g 2F=data/geometry/sp2f_ids.json `
    -g ... -g ALL=data/geometry/faball_ids.json `
    -o data/twin/twin_model.json
python -m bimtwin_importer viewer data/twin/twin_model.json `
    -o data/twin/viewer_model.json --geometry-file /data/geometry/faball.glb

# 2) The viewer
cd viewer
npm install
npm run dev     # http://127.0.0.1:5180
```

`npm` is a .cmd shim, so `Start-Process` cannot launch it directly. To run it in the background,
use `node node_modules/vite/bin/vite.js`.

---

## How the data is served

`../data` is not copied; a Vite middleware (`vite.config.ts`) serves it at `/data/*`.
The 7.5MB GLB and the 1.9MB bundle change with every re-extraction, so a copy in `public/` would
drift from the original. The middleware blocks paths that leave `DATA_ROOT` with a 403
(both `..` and the URL-encoded `%2F` were verified with a raw socket).

---

## The ElementId join — the core of this viewer and its trap

On FBX export, Revit appends the ElementId in square brackets to the name of every object:

```
011_エルボ Common [17293320]
```

After passing through the Blender glTF exporter, it remains **unchanged inside the GLB file**
(1,197/1,197 nodes, 1,065 unique IDs).

But **it changes when it passes through three.js.** `GLTFLoader` puts every node name through
`PropertyBinding.sanitizeNodeName`, which removes the reserved characters of animation paths
(`[`, `]`, `.`, `/`) and replaces spaces with `_`. By the time the Mesh is created, the
name looks like this:

```
011_エルボ_Common_17293320
```

Matching on the brackets **silently finds nothing**, and every asset is painted the unmapped grey.
There is no error and no warning. `elementIdFromName()` accepts both notations —
the bracket form for the path that reads the file directly, and the trailing-digits form that the loader produces. Only 5 or more digits
are accepted as an ID, so that `..._9` (the tail of a type name such as 9.0kW) is not mistaken for one.

The names themselves are not corrupted. Reading the JSON chunk of the GLB as UTF-8 gives correct Japanese —
if it looks broken in a terminal, that is a console encoding problem.

> **Matching must still be done by ID.** `Element.Name` is not unique and changes when the
> type changes. However, the value in the brackets is **an ElementId, not a UniqueId** —
> ElementIds are reassigned when the model is reworked, so they cannot be used as a persistent key.

### Name parsing is now the fallback — `extras` comes first

`tools/glb_stamp.py` injects the Revit **UniqueId** into each node of the GLB:

```json
"extras": {"elementId": 17293320, "uniqueId": "706c1fe4-…-0107e016"}
```

`GLTFLoader` copies the glTF `extras` of a node to `object.userData` as they are, so
even though the name is rewritten, the UniqueId reaches the browser **undamaged**.
`identityOf()` reads `userData` first and falls back to name parsing only when it is absent
(for GLBs made before stamping).

Why this matters: the geometry and the asset data come from different exports, and an ElementId is
unique **only within one revision**. If the two are paired across different revisions, every ID
resolves and every mesh is painted, but **some are attributed to a different asset.** It is a failure
with nothing odd on the screen at all. Two additional checks are therefore made:

- `Model.tsx` compares the `uniqueId` of the GLB with the `uid` of the bundle and
  counts the result in `stats.identityMismatches` (on a mismatch: a console error + a banner at the top).
- The `provenance` of the bundle records which key the join used (`uniqueId`/`elementId`) and whether the revision
  was verified. For an `elementId` join, an **ID unverified** banner is shown at the top.

In DEV builds, `__bimtwin.find(17293320)` shows `uidInBundle` and `uidInGeometry`
side by side.

---

## Layout

| File | Role |
|---|---|
| `src/App.tsx` | State (selection, filters, analysis), the canvas, panel layout |
| `src/scene/Model.tsx` | GLB loading, identity (UniqueId/ElementId) resolution, per-system materials, picking, highlighting |
| `src/model/graph.ts` | S2 and S3 graph operations (a mirror of the Python `graph.py`) |
| `src/model/types.ts` | The viewer bundle schema |
| `src/ui/TopBar.tsx` | Metrics, **identity provenance warning banners** (ID mismatch, unverified) |
| `src/ui/Legend.tsx` | System legend and filters, assets by level |
| `src/ui/AssetPanel.tsx` | Properties of the selected asset, running S2 and S3 and their results |
| `vite.config.ts` | Serving `/data/*` + blocking path escapes |

### One material per system

650 meshes share 9 materials. The Revit FBX has **no materials at all**
(`GLB materials: 0`), so everything has to be assigned anew anyway, and recolouring by system
takes 9 assignments.

Geometry without asset data (170 walls and slabs) uses a translucent grey `context` material that
only provides context and cannot be selected — it must not be confused with the tracked assets.

### The graph operations are deliberately identical to Python

`graph.ts` is a direct port of `importer/src/bimtwin_importer/graph.py`.
The browser and the batch tools must not diverge on the definition of "reachable".

- **It is undirected.** A Revit connector records only the fact that two elements are joined and does not
  carry the flow direction. The result is "the same connected region", not a strict downstream.
- **Traversal is limited to the same system.** Chilled/hot water and drainage are physically connected
  (VRF condensate), so walking without the limit reaches 1,001 assets from a single heat source.
  That is true, but it is useless to an operator who asks "what has lost cooling".
  With the limit it is 83.
- **Isolation is a boundary search, not a minimum cut.** In a radial pipe network the adjacent devices
  are the minimum cut (measured: pump → 2 suction and discharge valves, exhaust inlet → 1 damper),
  and for a device on a main it over-isolates (measured: water supply riser valve → 11).
  A directed cut needs the supply sources to be designated.

---

## Development hooks

They are exposed only under `import.meta.env.DEV`. They are not in the production bundle.

```js
window.__bimtwin        // mesh count per material, number of unique ElementIds, samples (name, colour, system)
window.__bimtwinNames   // 8 raw mesh names as three.js produced them
```

Looking at a screenshot cannot tell you whether 650 meshes received the right materials.
It was exactly this hook that found the ElementId bug above.

---

## Measured performance

Based on `1F - Integration - 3DView` — 1,065 meshes / 408,880 triangles / a 7.5MB GLB.
Headless Chromium (SwiftShader) gives 8 to 16 FPS, and a GPU gives far more.
The 50 FPS target of the PRD has to be measured again on a real GPU.

A larger scope (MEP of all levels) needs LOD, instancing and lazy loading per system.
LOD can be generated in advance with a `script` job of blender-worker.

---

## Limitations

- **Redundancy is not declared.** The redundancy check of the isolation panel shows
  **"cannot be determined"**, not "passed" — the VRF outdoor units have separate refrigerant circuits and cannot
  stand in for each other, and showing a margin that does not exist is the more dangerous choice.
- The geometry scope and the asset scope differ — of 4,424 assets, **4,297 can be selected in
  3D**, and 127 are in no geometry set (they cannot be clicked). Conversely, there are also 175
  pieces of geometry without an asset (walls and slabs). The `visible / total` counts in the legend show that difference
  instead of hiding it.
- There is practically no electrical topology (1 electrical circuit). The 43 items of the power system all have
  geometry, but **the connection degree of the 8 distribution panels is 0**. Feeder relationships need a
  separate table.
