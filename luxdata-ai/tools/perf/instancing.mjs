// Why does an instanced draw cost more than a plain one? It does not.
//
// ANSWER (2026-11-23): there was no anomaly, only a bad comparison. merge.mjs
// read 6,906 draws / 28.8 ms against the §11.2 curve's 15.7 ms at ~7,000
// draws - but that curve point was 15 SETS loaded, i.e. half the triangles and
// a different scene. The like-for-like A/B on the SAME 6,322 objects:
//
//   X. drawn plainly    6,414 calls -> 17.8 ms   (2.78 us/call)
//   Y. instanced          914 calls ->  4.8 ms   (5.25 us/call, 0.76 us/object)
//
// Instancing is 3.7x faster on what it covers. An instanced CALL does cost
// more than a plain call - it carries ~7 objects - and per OBJECT it is 3.7x
// cheaper. The 28.8 ms was the 5,930 meshes instancing cannot touch, each a
// unique geometry: they cost 18.4 ms on their own.
//
// Eliminated along the way: instanceMatrix re-upload (needsUpdate stays 0,
// usage is StaticDrawUsage), program thrash (4 programs -> 7), frustum culling
// (no effect), object sorting (saves 15%, but on the PLAIN scene too, so it
// explains nothing about instancing).
//
// Steps 5 and 6 follow the answer where it leads: instance what repeats, merge
// what does not, and check whether picking survives.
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

// Group visible meshes the way instancing would, and remember the split so
// each population can be measured on its own.
const PLAN = `(() => {
  const h = window.__bimtwin;
  const reg = h.registry;
  if (!reg || !h.renderer) return JSON.stringify({ error: "need registry + renderer in the DEV block" });

  const groups = new Map();
  for (const entries of reg.values()) {
    for (const e of entries) {
      if (!e.mesh.visible || !e.mesh.parent) continue;
      const k = e.mesh.geometry.uuid + "|" + (e.mesh.material ? e.mesh.material.uuid : "none");
      const list = groups.get(k);
      if (list) list.push(e.mesh); else groups.set(k, [e.mesh]);
    }
  }

  const instanceable = [], singletons = [];
  for (const meshes of groups.values()) {
    if (meshes.length >= 2) instanceable.push(meshes); else singletons.push(meshes[0]);
  }
  const instanceableMeshes = instanceable.flat();

  // Captured NOW, while every mesh is still attached. sceneRoot() walks up to
  // an ancestor that isScene, and once meshes are detached there may be no
  // attached mesh left to walk up from.
  // (No backticks in this comment: the whole block is a template literal.)
  const root = h.sceneRoot();
  if (!root || !root.isScene) return JSON.stringify({ error: "could not reach the Scene" });

  window.__plan = { groups, instanceable, singletons, instanceableMeshes, parked: [], root };
  return JSON.stringify({
    sceneReached: root.type,
    groups: groups.size,
    instanceableGroups: instanceable.length,
    instanceableMeshes: instanceableMeshes.length,
    singletonMeshes: singletons.length,
    biggestGroups: instanceable.map(g => g.length).sort((a,b)=>b-a).slice(0, 8),
  });
})()`;

/** Detach one population so the other can be measured alone. `which`: "singletons" | "instanceable" | "none" */
const KEEP_ONLY = (which) => `(() => {
  const p = window.__plan;
  // Any InstancedMesh from a previous step has to go first. Restoring the
  // source meshes while its instanced copy is still in the scene draws both,
  // which inflates the triangle count and reads as a slower baseline.
  for (const im of (window.__made || [])) im.removeFromParent();
  window.__made = [];
  // Put everything back, so these calls compose in any order.
  for (const [m, parent] of p.parked) if (parent) parent.add(m);
  p.parked = [];
  const drop = ${JSON.stringify(which)} === "instanceable" ? p.singletons
             : ${JSON.stringify(which)} === "singletons" ? p.instanceableMeshes
             : [];
  for (const m of drop) { p.parked.push([m, m.parent]); m.removeFromParent(); }
  return JSON.stringify({ kept: ${JSON.stringify(which)}, detached: p.parked.length });
})()`;

const INSTANCE = `(() => {
  const h = window.__bimtwin;
  const p = window.__plan, root = p.root, THREE = h.three;
  if (!root || !root.isScene) return JSON.stringify({ error: "plan has no Scene" });
  const made = [];
  for (const meshes of p.instanceable) {
    const im = new THREE.InstancedMesh(meshes[0].geometry, meshes[0].material, meshes.length);
    for (let i = 0; i < meshes.length; i++) {
      meshes[i].updateWorldMatrix(true, false);
      im.setMatrixAt(i, meshes[i].matrixWorld);
    }
    im.instanceMatrix.needsUpdate = true;
    im.computeBoundingSphere();
    root.add(im);
    made.push(im);
    for (const m of meshes) { p.parked.push([m, m.parent]); m.removeFromParent(); }
  }
  window.__made = made;
  return JSON.stringify({ instancedMeshes: made.length });
})()`;

/**
 * Is three re-uploading the instance matrices every frame?
 *
 * A prototype that leaves `needsUpdate` true pays 878 buffer uploads per
 * frame, which would look exactly like "instanced calls are expensive".
 */
const UPLOAD_CHECK = `
new Promise(resolve => {
  let n = 0;
  function tick() {
    if (++n < 5) return requestAnimationFrame(tick);
    const made = window.__made || [];
    resolve(JSON.stringify({
      instancedMeshes: made.length,
      stillFlaggedForUpload: made.filter(m => m.instanceMatrix.needsUpdate).length,
      usage: made[0] ? made[0].instanceMatrix.usage : null,
      staticDrawUsage: window.__bimtwin.three.StaticDrawUsage,
    }));
  }
  requestAnimationFrame(tick);
})`;


// ---------------------------------------------------------------- step 5
// The hybrid. Instancing collapses the 6,322 meshes that share a geometry to
// 914 calls; it cannot touch the 5,930 that are each a unique shape, and those
// cost 20.2 ms on their own - which is the whole of what merge.mjs mistook for
// "instanced draws are expensive". Merging is the only thing that reduces a
// population of unique shapes, so: instance what repeats, merge what does not.
const MERGE_SINGLETONS = `(() => {
  const t0 = performance.now();
  const h = window.__bimtwin;
  const p = window.__plan, root = p.root;
  if (!root || !root.isScene) return JSON.stringify({ error: "plan has no Scene" });

  let sample = null;
  for (const entries of h.registry.values()) { if (entries[0]) { sample = entries[0].mesh; break; } }
  const Mesh = sample.constructor, Geometry = sample.geometry.constructor;
  const baseAttrClass = (attr) => {
    let c = attr.constructor;
    for (let i = 0; i < 8 && c && c.name !== "BufferAttribute"; i++) {
      const proto = Object.getPrototypeOf(c.prototype);
      if (!proto || !proto.constructor) break;
      c = proto.constructor;
    }
    return c;
  };
  const Attribute = baseAttrClass(sample.geometry.getAttribute("position"));
  if (Attribute.name !== "BufferAttribute") return JSON.stringify({ error: "no BufferAttribute" });

  // Group the unique-geometry meshes by MATERIAL only. They share no geometry
  // by definition, so geometry cannot be part of the key.
  const byMaterial = new Map();
  for (const m of p.singletons) {
    if (!m.parent) continue;
    const k = m.material ? m.material.uuid : "none";
    const l = byMaterial.get(k);
    if (l) l.push(m); else byMaterial.set(k, [m]);
  }

  const made = [], ranges = [];
  let skipped = 0;
  for (const [, meshes] of byMaterial) {
    const usable = meshes.filter(m => m.geometry.getIndex() &&
      m.geometry.getAttribute("position") && m.geometry.getAttribute("normal"));
    if (usable.length < 2) { skipped += meshes.length; continue; }
    let vT = 0, iT = 0;
    for (const m of usable) { vT += m.geometry.getAttribute("position").count; iT += m.geometry.getIndex().count; }
    const pos = new Float32Array(vT * 3), nrm = new Float32Array(vT * 3), idx = new Uint32Array(iT);
    let vo = 0, io = 0;
    for (const m of usable) {
      m.updateWorldMatrix(true, false);
      const e = m.matrixWorld.elements;
      const a = m.geometry.getAttribute("position"), n = m.geometry.getAttribute("normal");
      const ix = m.geometry.getIndex();
      // Which triangles came from which source mesh. This is the table that
      // gives identity back after a merge, and building it here means its cost
      // is inside the measured 'elapsedMs' rather than left for later.
      ranges.push({ mesh: m, start: io, count: ix.count });
      for (let i = 0; i < a.count; i++) {
        const x = a.getX(i), y = a.getY(i), z = a.getZ(i), o = (vo + i) * 3;
        pos[o]     = e[0]*x + e[4]*y + e[8]*z  + e[12];
        pos[o + 1] = e[1]*x + e[5]*y + e[9]*z  + e[13];
        pos[o + 2] = e[2]*x + e[6]*y + e[10]*z + e[14];
        const bx = n.getX(i), by = n.getY(i), bz = n.getZ(i);
        const tx = e[0]*bx + e[4]*by + e[8]*bz;
        const ty = e[1]*bx + e[5]*by + e[9]*bz;
        const tz = e[2]*bx + e[6]*by + e[10]*bz;
        const len = Math.hypot(tx, ty, tz) || 1;
        nrm[o] = tx/len; nrm[o + 1] = ty/len; nrm[o + 2] = tz/len;
      }
      for (let i = 0; i < ix.count; i++) idx[io + i] = ix.getX(i) + vo;
      vo += a.count; io += ix.count;
    }
    const g = new Geometry();
    g.setAttribute("position", new Attribute(pos, 3));
    g.setAttribute("normal", new Attribute(nrm, 3));
    g.setIndex(new Attribute(idx, 1));
    g.computeBoundingSphere();
    const mesh = new Mesh(g, usable[0].material);
    mesh.name = "__mergedSingletons__";
    root.add(mesh);
    made.push(mesh);
    for (const m of usable) { p.parked.push([m, m.parent]); m.removeFromParent(); }
  }
  window.__mergedSingles = made;
  window.__ranges = ranges;
  return JSON.stringify({
    materialGroups: byMaterial.size, mergedMeshes: made.length,
    sourceMeshes: p.singletons.length, skippedMeshes: skipped,
    triangleRanges: ranges.length, elapsedMs: Math.round(performance.now() - t0),
  });
})()`;

// ---------------------------------------------------------------- step 6
// Can a click still find an element once its mesh is out of the scene?
//
// The textbook answer to "merging breaks picking" is a triangle-range table
// plus a faceIndex lookup. There is a cheaper one worth checking first:
// three's raycaster takes an explicit array of objects and never consults the
// scene graph. If raycasting the DETACHED originals returns hits, merging
// costs no picking machinery at all - only CPU on click, which is a budget
// nothing else is competing for.
const RAYCAST = `(() => {
  const h = window.__bimtwin;
  const THREE = h.three, p = window.__plan;
  const detached = p.parked.map(([m]) => m).filter(m => !m.parent);
  if (!detached.length) return JSON.stringify({ error: "nothing detached to test" });

  const box = new THREE.Box3();
  for (const m of detached) box.expandByObject(m);
  const centre = box.getCenter(new THREE.Vector3());
  const size = box.getSize(new THREE.Vector3());

  // Straight down through the middle of the building: guaranteed to cross
  // floors and slabs, so zero hits means the mechanism is broken rather than
  // that the ray missed.
  const rc = new THREE.Raycaster();
  const origin = centre.clone();
  origin.y += size.y + 10;
  rc.set(origin, new THREE.Vector3(0, -1, 0));

  const t0 = performance.now();
  const hits = rc.intersectObjects(detached, false);
  const ms = performance.now() - t0;

  return JSON.stringify({
    detachedTested: detached.length,
    hits: hits.length,
    firstHitHasObject: hits.length ? Boolean(hits[0].object) : false,
    firstHitFaceIndex: hits.length ? hits[0].faceIndex : null,
    msPerRaycast: +ms.toFixed(1),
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

// three's own per-frame numbers, which the GL hook cannot see: how many
// programs the frame needed, and how many triangles three thinks it drew.
const INFO = `
new Promise(resolve => {
  const gl = window.__bimtwin.renderer;
  const P = WebGL2RenderingContext.prototype;
  if (!P.__patched2) {
    P.__patched2 = true;
    window.__dc2 = { draws: 0, tris: 0 };
    for (const fn of ["drawElements", "drawArrays", "drawElementsInstanced", "drawArraysInstanced"]) {
      const orig = P[fn]; if (!orig) continue;
      const isEl = fn.startsWith("drawElements");
      const cArg = isEl ? 1 : 2;
      const iArg = fn.endsWith("Instanced") ? (isEl ? 4 : 3) : -1;
      P[fn] = function (...a) { window.__dc2.draws++;
        const c = a[cArg];
        if (typeof c === "number") {
          const inst = iArg >= 0 && typeof a[iArg] === "number" ? a[iArg] : 1;
          window.__dc2.tris += (c / 3) * inst;
        }
        return orig.apply(this, a); };
    }
  }
  const samples = []; let prev = { ...window.__dc2 }; let n = 0;
  function tick() {
    const cur = { ...window.__dc2 };
    samples.push({ d: cur.draws - prev.draws, t: cur.tris - prev.tris,
                   tc: gl.info.render.calls, tt: gl.info.render.triangles });
    prev = cur;
    if (++n < 40) return requestAnimationFrame(tick);
    const mid = samples.slice(8);
    const med = (f) => { const s = mid.map(f).sort((a,b)=>a-b); return s[Math.floor(s.length/2)]; };
    resolve(JSON.stringify({
      glDraws: med(x => x.d),
      glTriangles: Math.round(med(x => x.t)),
      threeCalls: med(x => x.tc),
      threeTriangles: Math.round(med(x => x.tt)),
      programs: gl.info.programs ? gl.info.programs.length : null,
      shadowsEnabled: gl.shadowMap.enabled,
      sortObjects: gl.sortObjects,
    }));
  }
  requestAnimationFrame(tick);
})`;

const SET_FLAG = (expr) => `(() => { ${expr}; return "ok"; })()`;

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

  const rows = [];
  const measure = async (label) => {
    await evalIn(cli, `(() => { window.__bimtwin.setFrameloop("always"); return 0; })()`);
    await new Promise((r) => setTimeout(r, 600));
    const f = await evalIn(cli, FPS(8));
    const info = JSON.parse(await evalIn(cli, INFO));
    await evalIn(cli, `(() => { window.__bimtwin.setFrameloop("demand"); return 0; })()`);
    const usPerCall = info.glDraws ? (f.medianFrameMs * 1000) / info.glDraws : null;
    const row = { label, ...f, ...info, usPerCall: usPerCall ? +usPerCall.toFixed(2) : null };
    rows.push(row);
    if (info.glTriangles < 100000) {
      console.log(`  ${label.padEnd(34)} ONLY ${info.glTriangles} TRIANGLES - the screen is empty, measurement void`);
      throw new Error("empty scene: " + label + " drew " + info.glDraws + " calls / " + info.glTriangles + " triangles");
    }
    console.log(
      `  ${label.padEnd(34)} gl ${String(info.glDraws).padStart(6)}  three ${String(info.threeCalls).padStart(6)}  ` +
      `${String(f.fps).padStart(7)} fps  ${String(f.medianFrameMs).padStart(6)} ms  ` +
      `${String(row.usPerCall).padStart(6)} us/call  prog ${String(info.programs).padStart(3)}  ` +
      `tris ${info.glTriangles.toLocaleString()}`);
    if (f.visibility !== "visible") console.log("    WARNING: window not visible - discard");
    return row;
  };

  const load = async () => {
    await evalIn(cli, `location.href = ${JSON.stringify(URL_TARGET)}; 0`);
    await new Promise((r) => setTimeout(r, 5000));
    await settle(cli);
    await evalIn(cli, clickByText("전체"));
    const st = await settle(cli);
    const plan = JSON.parse(await evalIn(cli, PLAN));
    if (plan.error) throw new Error(plan.error);
    return { st, plan };
  };

  console.log(`loading ${URL_TARGET}, all sets on...`);
  const { st, plan } = await load();
  console.log(`scene: ${st.sets} sets, ${st.meshes} meshes, ${st.triangles} triangles`);
  console.log(`plan:  ${JSON.stringify(plan)}\n`);

  console.log("== the A/B that merge.mjs did not do: same objects, plain vs instanced ==");
  await evalIn(cli, KEEP_ONLY("none"));
  const all = await measure("everything, plain (baseline)");

  await evalIn(cli, KEEP_ONLY("singletons"));
  const onlySingles = await measure("only the 5,930 singletons");

  await evalIn(cli, KEEP_ONLY("instanceable"));
  const plainX = await measure("X: the 6,322, plain");

  const made = JSON.parse(await evalIn(cli, INSTANCE));
  console.log(`  instanced: ${JSON.stringify(made)}`);
  const instY = await measure("Y: the same 6,322, instanced");
  console.log(`  upload check: ${await evalIn(cli, UPLOAD_CHECK)}`);

  console.log("\n== attribution ==");
  const perPlain = plainX.medianFrameMs * 1000 / plainX.glDraws;
  const perInst = instY.medianFrameMs * 1000 / instY.glDraws;
  console.log(`  X  ${plainX.glDraws} plain calls  -> ${plainX.medianFrameMs} ms  (${perPlain.toFixed(2)} us/call)`);
  console.log(`  Y  ${instY.glDraws} instanced     -> ${instY.medianFrameMs} ms  (${perInst.toFixed(2)} us/call)`);
  console.log(`  frame time change: ${plainX.medianFrameMs} -> ${instY.medianFrameMs} ms ` +
    `(${(instY.medianFrameMs - plainX.medianFrameMs > 0 ? "+" : "")}` +
    `${(instY.medianFrameMs - plainX.medianFrameMs).toFixed(2)} ms)`);
  console.log(`  additivity check: singles ${onlySingles.medianFrameMs} + X ${plainX.medianFrameMs} ` +
    `= ${(onlySingles.medianFrameMs + plainX.medianFrameMs).toFixed(2)} vs all ${all.medianFrameMs} ms`);

  console.log("\n== switches, to attribute what is left ==");
  await evalIn(cli, SET_FLAG(`window.__bimtwin.renderer.sortObjects = false`));
  await measure("Y + sortObjects off");
  await evalIn(cli, SET_FLAG(`window.__bimtwin.renderer.sortObjects = true`));
  await evalIn(cli, SET_FLAG(`(window.__made||[]).forEach(m => m.frustumCulled = false)`));
  await measure("Y + frustumCulled off");
  await evalIn(cli, SET_FLAG(`(window.__made||[]).forEach(m => m.frustumCulled = true)`));

  console.log("\n== and the same two switches on the plain baseline, for comparison ==");
  await evalIn(cli, `location.reload(); 0`);
  await new Promise((r) => setTimeout(r, 5000));
  await settle(cli);
  await evalIn(cli, clickByText("전체"));
  await settle(cli);
  await evalIn(cli, PLAN);
  await evalIn(cli, KEEP_ONLY("instanceable"));
  await measure("X again (plain, control)");
  await evalIn(cli, SET_FLAG(`window.__bimtwin.renderer.sortObjects = false`));
  await measure("X + sortObjects off");
  await evalIn(cli, SET_FLAG(`window.__bimtwin.renderer.sortObjects = true`));

  console.log("\n== step 5: the hybrid - instance what repeats, merge what does not ==");
  await evalIn(cli, `location.reload(); 0`);
  await new Promise((r) => setTimeout(r, 5000));
  await settle(cli);
  await evalIn(cli, clickByText("전체"));
  await settle(cli);
  await evalIn(cli, PLAN);
  await measure("baseline, everything plain");
  console.log("  instanced: " + (await evalIn(cli, INSTANCE)));
  const msr = JSON.parse(await evalIn(cli, MERGE_SINGLETONS));
  if (msr.error) throw new Error(msr.error);
  console.log("  merged singletons: " + JSON.stringify(msr));
  const hybrid = await measure("HYBRID: instanced + merged");

  console.log("\n== step 6: does picking survive on the detached originals? ==");
  console.log("  " + (await evalIn(cli, RAYCAST)));

  console.log("\n== verdict ==");
  console.log("  50 fps needs <= 20 ms per frame. Hybrid: " + hybrid.medianFrameMs +
    " ms at " + hybrid.glDraws + " draws -> " +
    (hybrid.medianFrameMs <= 20 ? "PASSES" : "still short"));

  console.log("\n== JSON ==");
  console.log(JSON.stringify({ scene: st, plan, rows }, null, 1));
  cli.ws.close();
  process.exit(0);
})().catch((e) => { console.error("FAILED:", e.message); process.exit(1); });
