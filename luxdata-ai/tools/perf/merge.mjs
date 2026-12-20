// Does merging actually buy the draw calls back? Measure, do not project.
//
// FRD §11.2 established the cost model: ~2.0-2.6 us of CPU per draw call, no
// pixel sensitivity, so the frame budget is spent submitting objects. 20 ms
// (50 fps) lands at about 8,000 draws and the full building submits 12,513.
//
// The obvious lever is that 12,252 drawn meshes come from far fewer ELEMENTS -
// a Revit assembled stair is one element and up to 105 meshes - and every
// sibling mesh of an element carries the SAME material, because `resolveBase`
// resolves per element. Merging within an element is therefore material-safe
// and keeps picking, selection and colouring working on the same granularity
// the app already uses.
//
// This script does three things in order:
//   1. counts the ceiling from the live registry (no merging yet)
//   2. performs the merge for real and re-measures draw calls and fps
//   3. runs the aggressive variant (merge across elements, per set+material)
//      to show the floor - that one BREAKS picking and is not a proposal,
//      it is the number that says whether step 2 is worth doing.
//
// Nothing here is a code change to the viewer: it mutates a throwaway page and
// the page is reloaded afterwards.
const CDP = "http://127.0.0.1:9222";
const URL_TARGET = process.argv[2] ?? "http://localhost:5180";

let _id = 0;
function connect(wsUrl) {
  const ws = new WebSocket(wsUrl);
  const pending = new Map();
  const ready = new Promise((res, rej) => {
    ws.addEventListener("open", () => res());
    ws.addEventListener("error", () => rej(new Error("ws failed")));
  });
  ws.addEventListener("message", (ev) => {
    const m = JSON.parse(ev.data);
    if (m.id && pending.has(m.id)) {
      const { resolve, reject } = pending.get(m.id);
      pending.delete(m.id);
      m.error ? reject(new Error(JSON.stringify(m.error))) : resolve(m.result);
    }
  });
  return {
    ws, ready,
    send: (method, params = {}) => new Promise((resolve, reject) => {
      const id = ++_id; pending.set(id, { resolve, reject });
      ws.send(JSON.stringify({ id, method, params }));
    }),
  };
}
async function evalIn(cli, expression, timeoutMs = 180000) {
  const r = await cli.send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true, timeout: timeoutMs });
  if (r.exceptionDetails) throw new Error("page threw: " + JSON.stringify(r.exceptionDetails.exception?.description));
  return r.result.value;
}

const STATE = `JSON.stringify({ sets: window.__bimtwin.loadedSets.length,
  meshes: window.__bimtwin.drawnMeshes, triangles: window.__bimtwin.drawnTriangles })`;

const clickByText = (text) => `(() => {
  const b = [...document.querySelectorAll("button")].find(x => x.textContent.trim() === ${JSON.stringify(text)});
  if (!b) return "no button " + ${JSON.stringify(text)};
  b.click(); return "clicked";
})()`;

// ---------------------------------------------------------------- step 1
// What the graph would cost under each grouping, counted from the registry.
// Groups only VISIBLE meshes: a hidden duplicate issues no draw call, and
// counting it would overstate the win.
const CEILING = `(() => {
  const reg = window.__bimtwin.registry;
  if (!reg) return JSON.stringify({ error: "no registry - update Model.tsx DEV block" });

  let drawn = 0, elementsDrawn = 0;
  const perElement = new Set();          // one draw per element
  const perElementMaterial = new Set();  // one draw per element+material
  const perSetMaterial = new Set();      // one draw per set+material (breaks picking)
  const sizes = [];
  let multiMaterialElements = 0;

  for (const [key, entries] of reg) {
    const vis = entries.filter(e => e.mesh.visible);
    if (!vis.length) continue;
    drawn += vis.length;
    elementsDrawn += 1;
    sizes.push(vis.length);
    perElement.add(key);
    const mats = new Set();
    for (const e of vis) {
      const mid = e.mesh.material ? e.mesh.material.uuid : "none";
      mats.add(mid);
      perElementMaterial.add(key + "|" + mid);
      perSetMaterial.add(e.setId + "|" + mid);
    }
    if (mats.size > 1) multiMaterialElements += 1;
  }

  sizes.sort((a, b) => b - a);
  const histogram = {};
  for (const n of sizes) {
    const bucket = n === 1 ? "1" : n <= 5 ? "2-5" : n <= 20 ? "6-20" : n <= 100 ? "21-100" : "100+";
    histogram[bucket] = (histogram[bucket] || 0) + 1;
  }

  // The INSTANCING ceiling, which is a different question from merging.
  // Merging helps when one element owns many meshes; instancing helps when
  // many elements share one geometry (identical sprinkler heads, identical
  // fittings). Both reduce draw calls, only instancing keeps per-object
  // identity, so which one is the lever depends on these two numbers.
  const geomUses = new Map();
  for (const entries of reg.values()) {
    for (const e of entries) {
      if (!e.mesh.visible) continue;
      const u = e.mesh.geometry.uuid;
      geomUses.set(u, (geomUses.get(u) || 0) + 1);
    }
  }
  const reused = [...geomUses.values()].filter(n => n > 1);
  const geomMaterial = new Set();
  for (const entries of reg.values()) {
    for (const e of entries) {
      if (!e.mesh.visible) continue;
      geomMaterial.add(e.mesh.geometry.uuid + "|" + (e.mesh.material ? e.mesh.material.uuid : "none"));
    }
  }

  return JSON.stringify({
    drawnMeshes: drawn,
    elementsDrawn,
    perElement: perElement.size,
    perElementMaterial: perElementMaterial.size,
    perSetMaterial: perSetMaterial.size,
    multiMaterialElements,
    biggestElements: sizes.slice(0, 8),
    meshesPerElement: histogram,
    distinctGeometries: geomUses.size,
    geometriesUsedMoreThanOnce: reused.length,
    meshesOnReusedGeometries: reused.reduce((a, b) => a + b, 0),
    perGeometryMaterial: geomMaterial.size,
  });
})()`;

// ---------------------------------------------------------------- step 2 / 3
// Merge for real. Three has BufferGeometryUtils but it is not on `window`, so
// the concatenation is written out here - about 40 lines, and doing it by hand
// means the experiment cannot be flattered by a utility that silently drops
// attributes it does not understand.
//
// Each source mesh's matrixWorld is baked into its positions, because siblings
// of one element have different local transforms and the merged mesh carries
// none. Normals get the normal matrix, not the full one: scaling a normal by a
// non-uniform matrix tilts it and the shading goes wrong in a way that looks
// like a lighting bug rather than a merge bug.
const MERGE = (mode) => `
(() => {
  const t0 = performance.now();
  const reg = window.__bimtwin.registry;
  const root = window.__bimtwin.sceneRoot();
  if (!reg || !root) return JSON.stringify({ error: "no registry/sceneRoot" });
  const MODE = ${JSON.stringify(mode)};

  // Reach three's classes through an existing instance - nothing is on window.
  let sample = null;
  for (const entries of reg.values()) { if (entries[0]) { sample = entries[0].mesh; break; } }
  if (!sample) return JSON.stringify({ error: "no mesh" });
  const Mesh = sample.constructor;
  const Geometry = sample.geometry.constructor;

  // The BASE BufferAttribute, not whatever subclass this attribute happens to
  // be. A Float32BufferAttribute silently converts the Uint32Array of indices
  // to floats, and the triangles come out scrambled with no error anywhere -
  // so walk up to the class that respects the array type it is handed.
  const baseAttrClass = (attr) => {
    let c = attr.constructor;
    for (let i = 0; i < 8 && c && c.name !== "BufferAttribute"; i++) {
      const proto = Object.getPrototypeOf(c.prototype);
      if (!proto || !proto.constructor) break;
      c = proto.constructor;
    }
    return c && c.name === "BufferAttribute" ? c : attr.constructor;
  };
  const Attribute = baseAttrClass(sample.geometry.getAttribute("position"));
  if (Attribute.name !== "BufferAttribute") {
    return JSON.stringify({ error: "could not reach BufferAttribute, got " + Attribute.name });
  }

  const groups = new Map();
  let considered = 0;
  for (const [key, entries] of reg) {
    const vis = entries.filter(e => e.mesh.visible);
    if (!vis.length) continue;
    considered += vis.length;
    for (const e of vis) {
      const mid = e.mesh.material ? e.mesh.material.uuid : "none";
      const gkey = MODE === "element" ? key + "|" + mid : e.setId + "|" + mid;
      const list = groups.get(gkey);
      if (list) list.push(e.mesh); else groups.set(gkey, [e.mesh, ]);
    }
  }

  // Only position+normal are merged. Anything else is left alone and counted,
  // so a partial merge reports as partial instead of as a smaller win.
  const WANT = ["position", "normal"];
  const merged = [];
  const detached = [];
  let skippedGroups = 0, skippedMeshes = 0, mergedFrom = 0;

  for (const [gkey, meshes] of groups) {
    if (meshes.length < 2) { skippedGroups += 1; continue; }
    const usable = meshes.filter(m => {
      const names = Object.keys(m.geometry.attributes);
      return WANT.every(w => names.includes(w)) && m.geometry.getIndex();
    });
    if (usable.length < 2) { skippedGroups += 1; skippedMeshes += meshes.length; continue; }

    let vTotal = 0, iTotal = 0;
    for (const m of usable) {
      vTotal += m.geometry.getAttribute("position").count;
      iTotal += m.geometry.getIndex().count;
    }
    const pos = new Float32Array(vTotal * 3);
    const nrm = new Float32Array(vTotal * 3);
    // 32-bit always: a merged stair easily passes 65,535 vertices and a
    // 16-bit index array would wrap silently into scrambled triangles.
    const idx = new Uint32Array(iTotal);

    let vo = 0, io = 0;
    for (const m of usable) {
      m.updateWorldMatrix(true, false);
      const e = m.matrixWorld.elements;
      const p = m.geometry.getAttribute("position");
      const n = m.geometry.getAttribute("normal");
      const ix = m.geometry.getIndex();
      for (let i = 0; i < p.count; i++) {
        const x = p.getX(i), y = p.getY(i), z = p.getZ(i);
        const o = (vo + i) * 3;
        pos[o]     = e[0]*x + e[4]*y + e[8]*z  + e[12];
        pos[o + 1] = e[1]*x + e[5]*y + e[9]*z  + e[13];
        pos[o + 2] = e[2]*x + e[6]*y + e[10]*z + e[14];
        // Normals: rotation/scale part only, then renormalise. Skipping the
        // inverse-transpose is fine for the uniform-scale matrices a GLB
        // import produces here, and the renormalise hides uniform scale.
        const nx = n.getX(i), ny = n.getY(i), nz = n.getZ(i);
        let tx = e[0]*nx + e[4]*ny + e[8]*nz;
        let ty = e[1]*nx + e[5]*ny + e[9]*nz;
        let tz = e[2]*nx + e[6]*ny + e[10]*nz;
        const len = Math.hypot(tx, ty, tz) || 1;
        nrm[o] = tx/len; nrm[o + 1] = ty/len; nrm[o + 2] = tz/len;
      }
      for (let i = 0; i < ix.count; i++) idx[io + i] = ix.getX(i) + vo;
      vo += p.count; io += ix.count;
    }

    const g = new Geometry();
    g.setAttribute("position", new Attribute(pos, 3));
    g.setAttribute("normal", new Attribute(nrm, 3));
    g.setIndex(new Attribute(idx, 1));
    // Computed now, not lazily inside the first measured frame - otherwise the
    // merge cost lands in the fps sample and reads as the merge being slower.
    g.computeBoundingSphere();
    const mesh = new Mesh(g, usable[0].material);
    mesh.frustumCulled = true;
    mesh.name = "__merged__" + gkey;
    root.add(mesh);
    merged.push(mesh);
    mergedFrom += usable.length;

    // DETACH the originals, do not just hide them.
    //
    // The first version set \`m.visible = false\` and the measurement came back
    // saying the merge made things *worse* - 12,513 draws before, 12,688 after.
    // The tell was triangles: 6.0M -> 12.0M, exactly double, so both copies
    // were drawing. \`setFrameloop\` writes to the R3F store, that re-renders
    // Model.tsx, and its colouring effect assigns \`entry.mesh.visible\` for
    // every mesh from \`chooseDrawn\` - undoing the hide before the first frame
    // was sampled. Removing the node from its parent is not something that
    // effect can undo: it only writes \`.visible\` and \`.material\`.
    for (const m of usable) {
      detached.push([m, m.parent]);
      m.removeFromParent();
    }
  }

  window.__mergeExperiment = { merged, detached, mode: MODE };
  // Distinct geometries among what is still drawn - the instancing ceiling.
  // If a few hundred geometries account for thousands of meshes, instancing
  // beats merging because it also keeps per-object identity.
  const geoms = new Set();
  for (const entries of reg.values()) {
    for (const e of entries) if (e.mesh.visible && e.mesh.parent) geoms.add(e.mesh.geometry.uuid);
  }
  return JSON.stringify({
    mode: MODE, groups: groups.size, mergedMeshes: merged.length,
    replacedSourceMeshes: mergedFrom, skippedGroups, skippedMeshes,
    consideredVisible: considered, detachedMeshes: detached.length,
    distinctGeometriesStillDrawn: geoms.size,
    elapsedMs: Math.round(performance.now() - t0),
  });
})()`;

// ---------------------------------------------------------------- instancing
// The other way to cut draw calls, and the one that keeps identity for free.
//
// 849 geometries are reused by 6,373 meshes here, so grouping by
// (geometry, material) collapses 12,252 meshes to about 6,800 InstancedMeshes
// and singletons. three.js reports `instanceId` on a raycast and carries
// `instanceColor` per instance, so picking and per-element colouring keep
// working without a custom id buffer - which is exactly what merging costs.
// Whether that is ENOUGH is the thing to measure: 6,800 draws sits right on
// the 20 ms boundary, so an estimate cannot settle it.
const INSTANCE = `
(() => {
  const t0 = performance.now();
  const h = window.__bimtwin;
  const reg = h.registry, root = h.sceneRoot(), THREE = h.three;
  if (!reg || !root || !THREE || !THREE.InstancedMesh) {
    return JSON.stringify({ error: "need registry/sceneRoot/three in the DEV block" });
  }

  const groups = new Map();
  for (const entries of reg.values()) {
    for (const e of entries) {
      if (!e.mesh.visible || !e.mesh.parent) continue;
      const k = e.mesh.geometry.uuid + "|" + (e.mesh.material ? e.mesh.material.uuid : "none");
      const list = groups.get(k);
      if (list) list.push(e.mesh); else groups.set(k, [e.mesh]);
    }
  }

  const made = [], detached = [];
  let instanced = 0, singletons = 0;
  for (const meshes of groups.values()) {
    if (meshes.length < 2) { singletons += 1; continue; }   // nothing to gain
    const im = new THREE.InstancedMesh(meshes[0].geometry, meshes[0].material, meshes.length);
    for (let i = 0; i < meshes.length; i++) {
      meshes[i].updateWorldMatrix(true, false);
      im.setMatrixAt(i, meshes[i].matrixWorld);
    }
    im.instanceMatrix.needsUpdate = true;
    im.computeBoundingSphere();
    root.add(im);
    made.push(im);
    instanced += meshes.length;
    for (const m of meshes) { detached.push([m, m.parent]); m.removeFromParent(); }
  }

  window.__instanceExperiment = { made, detached };
  return JSON.stringify({
    groups: groups.size, instancedMeshes: made.length,
    sourceMeshesInstanced: instanced, singletonGroupsLeftAlone: singletons,
    expectedDraws: made.length + singletons,
    elapsedMs: Math.round(performance.now() - t0),
  });
})()`;

const FPS = (sec) => `
new Promise(resolve => {
  const DUR = ${sec}*1000; let frames = 0; const times = [];
  let last = performance.now(); const t0 = last;
  function tick(now){ frames++; times.push(now-last); last = now;
    if (now - t0 < DUR) requestAnimationFrame(tick);
    else { const el = now - t0; const s = times.slice(1).sort((a,b)=>a-b);
      const pct = p => s.length ? s[Math.min(s.length-1, Math.floor(s.length*p))] : null;
      resolve({ fps:+(frames/(el/1000)).toFixed(1),
        medianFrameMs:+pct(0.50).toFixed(2), p95FrameMs:+pct(0.95).toFixed(2),
        visibility: document.visibilityState }); } }
  requestAnimationFrame(tick);
})`;

const DRAWS = `
new Promise(resolve => {
  const P = WebGL2RenderingContext.prototype;
  if (!P.__patched) {
    P.__patched = true;
    window.__dc = { draws: 0, tris: 0 };
    for (const fn of ["drawElements", "drawArrays", "drawElementsInstanced", "drawArraysInstanced"]) {
      const orig = P[fn]; if (!orig) continue;
      // Instanced draws render count/3 * instanceCount triangles, not count/3.
      // Counting them once made instancing look like it had HALVED the
      // geometry (2.99M of 5.99M) - a number that reads as a win and is an
      // artifact of the counter. Signatures:
      //   drawElements(mode, count, type, offset)
      //   drawElementsInstanced(mode, count, type, offset, instanceCount)
      //   drawArrays(mode, first, count)
      //   drawArraysInstanced(mode, first, count, instanceCount)
      const isElements = fn.startsWith("drawElements");
      const countArg = isElements ? 1 : 2;
      const instArg = fn.endsWith("Instanced") ? (isElements ? 4 : 3) : -1;
      P[fn] = function (...a) { window.__dc.draws++;
        const c = a[countArg];
        if (typeof c === "number") {
          const inst = instArg >= 0 && typeof a[instArg] === "number" ? a[instArg] : 1;
          window.__dc.tris += (c / 3) * inst;
        }
        return orig.apply(this, a); };
    }
  }
  const d = []; const t = [];
  let pd = window.__dc.draws, pt = window.__dc.tris; let n = 0;
  function tick(){ d.push(window.__dc.draws - pd); t.push(window.__dc.tris - pt);
    pd = window.__dc.draws; pt = window.__dc.tris;
    if (++n < 50) requestAnimationFrame(tick);
    else { const med = a => { const s = a.slice(10).sort((x,y)=>x-y); return s[Math.floor(s.length/2)]; };
      resolve({ draws: med(d), triangles: Math.round(med(t)) }); } }
  requestAnimationFrame(tick);
})`;

async function settle(cli, stableFor = 3, gapMs = 1500, tries = 150) {
  let last = -1; let stable = 0;
  for (let i = 0; i < tries; i++) {
    const st = JSON.parse(await evalIn(cli, STATE));
    stable = st.meshes === last && st.meshes > 0 ? stable + 1 : 0;
    last = st.meshes;
    if (stable >= stableFor) return st;
    await new Promise((r) => setTimeout(r, gapMs));
  }
  throw new Error("mesh count never settled");
}

(async () => {
  const page = (await (await fetch(CDP + "/json")).json()).find((t) => t.type === "page");
  const cli = connect(page.webSocketDebuggerUrl);
  await cli.ready;
  await cli.send("Runtime.enable");

  const measure = async (label) => {
    await evalIn(cli, `(() => { window.__bimtwin.setFrameloop("always"); return 0; })()`);
    await new Promise((r) => setTimeout(r, 600));
    const f = await evalIn(cli, FPS(8));
    const d = await evalIn(cli, DRAWS);
    await evalIn(cli, `(() => { window.__bimtwin.setFrameloop("demand"); return 0; })()`);
    console.log(`  ${label.padEnd(30)} draws ${String(d.draws).padStart(6)}  ` +
      `${String(f.fps).padStart(6)} fps  median ${String(f.medianFrameMs).padStart(5)} ms  ` +
      `p95 ${String(f.p95FrameMs).padStart(5)} ms  tris ${d.triangles.toLocaleString()}`);
    if (f.visibility !== "visible") console.log("    WARNING: window not visible - discard");
    return { label, ...f, ...d };
  };

  const out = {};

  for (const target of [URL_TARGET]) {
    console.log(`loading ${target} and switching every set on...`);
    await evalIn(cli, `location.href = ${JSON.stringify(target)}; 0`);
    await new Promise((r) => setTimeout(r, 5000));
    await settle(cli);
    console.log(await evalIn(cli, clickByText("전체")));
  }
  const st = await settle(cli);
  console.log(`scene: ${st.sets} sets, ${st.meshes} meshes, ${st.triangles} triangles\n`);
  out.scene = st;

  console.log("== step 1: the ceiling, counted from the registry ==");
  const ceil = JSON.parse(await evalIn(cli, CEILING));
  if (ceil.error) throw new Error(ceil.error);
  console.log(JSON.stringify(ceil, null, 1));
  out.ceiling = ceil;

  console.log("\n== step 2: baseline, then merge within each element ==");
  out.baseline = await measure("baseline (per mesh)");
  const m1 = JSON.parse(await evalIn(cli, MERGE("element")));
  console.log(`  merged: ${JSON.stringify(m1)}`);
  out.mergeElement = { ...m1, after: await measure("after element merge") };

  console.log("\n== step 3: the floor - merge across elements (BREAKS picking) ==");
  console.log("  reloading to undo the element merge...");
  await evalIn(cli, `location.reload(); 0`);
  await new Promise((r) => setTimeout(r, 5000));
  await settle(cli);
  await evalIn(cli, clickByText("전체"));
  await settle(cli);
  const m2 = JSON.parse(await evalIn(cli, MERGE("set")));
  console.log(`  merged: ${JSON.stringify(m2)}`);
  out.mergeSet = { ...m2, after: await measure("after set+material merge") };

  console.log("\n== step 4: instancing by (geometry, material) - KEEPS picking ==");
  console.log("  reloading to undo the merge...");
  await evalIn(cli, `location.reload(); 0`);
  await new Promise((r) => setTimeout(r, 5000));
  await settle(cli);
  await evalIn(cli, clickByText("전체"));
  await settle(cli);
  out.instanceBaseline = await measure("baseline (per mesh)");
  const m3 = JSON.parse(await evalIn(cli, INSTANCE));
  if (m3.error) throw new Error(m3.error);
  console.log(`  instanced: ${JSON.stringify(m3)}`);
  out.instance = { ...m3, after: await measure("after instancing") };

  console.log("\n== JSON ==");
  console.log(JSON.stringify(out, null, 1));
  cli.ws.close();
  process.exit(0);
})().catch((e) => { console.error("FAILED:", e.message); process.exit(1); });
