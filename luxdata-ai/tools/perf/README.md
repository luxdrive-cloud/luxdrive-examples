# Measuring render performance on a real GPU

This is a dependency-free CDP harness for judging the **≥ 50 fps** of PRD §1.4 (FRD FR-11.2).
It uses only the global `WebSocket` of Node 24 — there is nothing to install.

> **It cannot be measured headless.** Headless Chromium, including the `$B` of gstack,
> falls back to SwiftShader (software rendering) and gives 1 to 4 fps. That is no basis for a verdict.
> A **headed browser + a real GPU** is therefore required. `fps.mjs` checks the renderer string
> and aborts on software rendering, so always start a measurement with `fps.mjs`.

## Usage

With the viewer (`npm run dev`, :5180) running:

```powershell
$ud = "$env:TEMP\bimtwin-fps-profile"
$edge = "${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe"
Start-Process $edge -ArgumentList @(
  "--remote-debugging-port=9222", "--user-data-dir=$ud",
  "--no-first-run", "--no-default-browser-check", "--disable-extensions",
  "--window-size=1920,1080", "--window-position=0,0",
  # Turns off rAF throttling of occluded windows (the measurement is contaminated otherwise)
  "--disable-backgrounding-occluded-windows", "--disable-renderer-backgrounding",
  "--disable-background-timer-throttling",
  # For measuring headroom. Without these it is pinned at 60 fps and you cannot tell how much margin there is
  "--disable-gpu-vsync", "--disable-frame-rate-limit",
  "about:blank")
```

**After bringing the window to the foreground**:

```powershell
node fps.mjs http://localhost:5180          # GPU check + load all sets + sustained measurement
node fps2.mjs                               # measure again with the resolution raised above the PRD baseline
node drawcalls.mjs                          # actual count of draw calls and triangles per frame
node fps_default.mjs http://localhost:5180  # the state the viewer *opens* in (it reloads the page)
node fps_curve.mjs http://localhost:5180    # turns levels on cumulatively to find where 50 fps breaks
node merge.mjs http://localhost:5180        # how far merging and instancing bring the draw calls down
node instancing.mjs http://localhost:5180   # plain vs instanced A/B on the same objects + hybrid
```

> **`merge.mjs` mutates the live scene.** It merges meshes and detaches the originals from the scene, so
> the page is no longer the product after it finishes. The script reloads by itself between stages and at
> the end, but if you interrupted it by hand, **reload the page** before you continue with other measurements.
>
> Hiding the originals with `visible = false` **does not work.** `setFrameloop` causes a
> re-render, and the colouring effect of `Model.tsx` rewrites `.visible` of every mesh, so
> both the originals and the merged copies are drawn. That is why they are detached with `removeFromParent()`.
> **The triangle counts of the four measurements must all be equal**, and if they differ, discard that measurement — this invariant
> caught both the trap above and an error in counting instance triangles.

`fps2.mjs` and `drawcalls.mjs` take over the state in which `fps.mjs` left all sets turned on, so
run them **in that order**. `fps_default.mjs` and `fps_curve.mjs` reload the page themselves
and start from the default state, so run them **last** — if they run first, they destroy the state
that the first three take over.

> **Do not hard-code the number of sets as a constant.** `fps.mjs` originally waited for `loadedSets.length >= 11`,
> and when the models grew to three and the sets to 33, it nearly **measured one third of the whole and reported it
> as the whole**. It now waits until the count stops changing (`waitForSettled`) and prints the measured
> count in the label. The `< 11` check of `fps2.mjs` was removed for the same reason.

### Initial display time (FR-11.1)

It must target the **production build** — the dev server transforms modules on request, so
you would be timing the toolchain, not the product.

```powershell
cd ..\..\viewer ; npm run build ; npx vite preview --port 4173 --host 127.0.0.1
# in another window
cd ..\tools\perf ; node loadtime.mjs http://127.0.0.1:4173 3
```

The script turns the cache off through CDP (the "no cache" of the PRD). The network is emulated under three
conditions: unlimited / 1 Gbps / 100 Mbps.

> **The criterion for "displayed" is not the first draw call.** The scene draws the floor grid from the first frame, so
> timing the first draw call times the grid before the geometry has even arrived (in the measurement the first draw at
> 282 ms came before the GLB finished arriving at 316 ms). That is why **more than 100 draw calls per frame** is used as the
> signal that the model is up. The 1F set has 1,015 meshes, so this is a safe threshold.
>
> `window.__bimtwin` is inside an `import.meta.env.DEV` guard and **does not exist in the production build.**
> This harness therefore intercepts the GL calls directly, and it behaves the same on both builds.

## Important — the viewer uses `frameloop="demand"` (since 2026-11-21)

The scene has no animation, so it does not render while the picture is still. When idle it runs at **1.15 fps**
(the 1 Hz telemetry tick), and this is the normal behaviour.

**Measuring fps by counting rAF callbacks has therefore become meaningless** — it would report the
callback rate of an idle page as renderer performance. For that reason every script:

1. **switches to continuous rendering** with `window.__bimtwin.setFrameloop("always")`,
2. counts the `gl.clear` calls to tally the **frames that were actually rendered**, and
3. switches back to `demand` when it finishes

Calling `invalidate()` repeatedly is not used — the calls are coalesced, so
it would measure "how often a frame was requested", not performance.

> **Without this mechanism the values are silently wrong.** In the 2026-11-23 re-measurement, `drawcalls.mjs` and
> `fps2.mjs` were missing the `setFrameloop` switch (when demand was introduced, only `fps.mjs`
> was fixed). `drawcalls.mjs` reported **0 draw calls** and then printed the conclusion *"fewer calls than meshes —
> something is being batched"*. The page was idle and simply drew nothing, but
> from the output alone it **reads like good news.** Now a 0 discards the measurement and returns exit code 1
> — failing is better than silently emitting a wrong number.

> **Running with `always` in headless mode saturates the CPU again.** The software rasteriser
> takes every core and starves even the measuring tool itself. **Always** measure performance on a **real GPU (headed
> Edge)**.

## How to read the results

- **With vsync on, 60 fps is the ceiling.** A result of 60 tells you only "target met" and
  not the headroom. To see the headroom you need the vsync flags above.
- If `visibility` is not `visible`, **discard that measurement.** It means the window was occluded.
- The viewer uses `frameloop="demand"` (section above). The performance figures are the **capability of the renderer**,
  measured while the harness temporarily switched to `always`, and they are a different value from the normal idle render rate (1.15 fps).
  Do not mix the two when reading.
- The triangle count that `drawcalls.mjs` reports must match the viewer's own count (`__bimtwin.drawnTriangles`).
  If they disagree, suspect the instrument.

## Results measured on 2026-11-23 (3 models, 33 sets)

GTX 1660 SUPER (one class below the RTX 3060 targeted by the PRD) · Edge 157 / ANGLE D3D11
These are **capability figures measured with continuous rendering (`always`) forced** — `frameloop` changes only the
*frequency* of frames and not their *cost*, so these values remain valid after the change.

| Sets | Meshes | Draw calls | fps | Median frame |
|---|---|---|---|---|
| 3 (default — 1F × 3 disciplines) | 2,582 | 2,132 | **218** | 4.3 ms |
| 9 | 4,195 | 4,234 | 107 | 8.7 ms |
| 15 | 6,968 | 7,007 | **58.9** | 15.7 ms |
| 18 | 8,761 | 8,911 | **44.1** | 21.8 ms |
| 33 (all) | 12,252 | 12,513 | **29.1** | 33.0 ms |

**50 fps breaks at about 7,500 to 8,000 meshes** — about 5 levels of the 10 bands of the building.
The default load has a 4.6-fold margin over the target, and the full load is at 60% of the target.

**The bottleneck is draw calls** — on the full load, raising the pixels 3.06-fold (3.50 Mpx) leaves it at 30.8 fps,
unchanged, and the 12,513 draw calls are 1.02:1 to the 12,252 drawn meshes.

With `merge.mjs`, four ways of reducing them were **actually applied** and measured:

| Strategy | Draw calls | fps | Median frame | Object identification |
|---|---|---|---|---|
| Current — 1 call per mesh | 12,513 | 28.6 | 33.5 ms | Unchanged |
| Merge **within** an element | 11,670 | 30.3 | 32.0 ms | Unchanged |
| Instancing by `(geometry, material)` | 6,906 | 33.4 | 28.8 ms | `instanceId` |
| Merge by set + material | **188** | **272** | **3.5 ms** | **Broken** |

**Merging per element does not help** — of the 11,409 drawn elements, **11,308 have only
one mesh**. The stair with 105 meshes is the exception, not the rule.

`instancing.mjs` resolved the next step. Measured on the same 6,322 objects, instancing goes
**from 6,414 calls/17.8 ms to 914 calls/4.8 ms**, and the correct reading is that it is **3.7 times cheaper** per object
(it looks expensive per call, but that is because one call carries about 7 objects). The 33.4 fps in the table above was
not caused by instancing but by the **5,930 unique shapes that it cannot touch** (18.4 ms on their own).

**The answer is a hybrid** — instancing for what repeats, merging for what is unique:

| | Draw calls | fps | Median frame | Build |
|---|---|---|---|---|
| Current | 12,513 | 27.8 | 34.4 ms | — |
| **Hybrid** | **946** | **150** | **6.3 ms** | 187 ms |

And **selection does not break**: the raycaster of three does not look at the scene graph, so
passing the 12,249 detached originals as an array gives valid intersections in 3.8 ms.
The full analysis is in [docs/FRD.md §11.3](../../docs/FRD.md).

The initial display (FR-11.1), on the production build with no cache, takes **0.84 s** at 1 Gbps / **2.24 s**
at 100 Mbps with a default payload of 21.1 MB — within the 5-second budget.

### 2026-11-21 (1 MEP model, 11 sets) — for reference

| State | Triangles | fps | Median frame |
|---|---|---|---|
| 1F alone | 384,612 | 595 | 1.6 ms |
| All 11 sets | 1,988,717 | 99 | 10.0 ms |

What was written at the time, "headroom up to about 10,000 objects", was an **estimate** extrapolated linearly from a 2-fold margin, and
the measurement above is lower than that. It is kept as a record that the estimate was optimistic.

The full interpretation is in [docs/FRD.md §11.2](../../docs/FRD.md).
