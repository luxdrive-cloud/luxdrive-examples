// Where does 50 fps break? FR-11.2 as a curve, not a verdict.
//
// fps_default.mjs measures the state the viewer opens in (3 sets, 218 fps) and
// fps.mjs measures everything ticked (33 sets, 30 fps). Both are true and
// neither answers the question an operator actually has: how much of the
// building can I put on screen before it stops being smooth?
//
// So: start from the default, click "층 전체" one band at a time - which adds
// all three disciplines for that band, the way a user browsing floors does -
// and measure after each. The output is a table of (meshes, draw calls, fps),
// and the crossing point is read off it rather than guessed.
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
async function evalIn(cli, expression, timeoutMs = 120000) {
  const r = await cli.send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true, timeout: timeoutMs });
  if (r.exceptionDetails) throw new Error("page threw: " + JSON.stringify(r.exceptionDetails.exception?.description));
  return r.result.value;
}

const STATE = `(() => { const h = window.__bimtwin; return h ? JSON.stringify({
  sets: h.loadedSets.length, meshes: h.drawnMeshes, triangles: h.drawnTriangles }) : null; })()`;

/**
 * Tick the next N unchecked floor rows.
 *
 * The row CHECKBOX is the additive control. "층 전체" is not: it selects a
 * band EXCLUSIVELY across the three disciplines, so clicking it repeatedly
 * measures one floor at a time and the mesh count goes DOWN - which is how
 * the first version of this script produced a curve that never crossed 50 fps
 * while the full load sits at 30.
 *
 * Only unchecked boxes are clicked, because clicking a checked one unticks it.
 */
const tickNext = (n) => `(() => {
  const boxes = [...document.querySelectorAll('input[type="checkbox"]')].filter(b => !b.checked);
  const take = boxes.slice(0, ${n});
  take.forEach(b => b.click());
  return JSON.stringify({ clicked: take.length, remaining: boxes.length - take.length });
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
        medianFrameMs:+pct(0.50).toFixed(2), p95FrameMs:+pct(0.95).toFixed(2) }); } }
  requestAnimationFrame(tick);
})`;

const DRAWS = `
new Promise(resolve => {
  const P = WebGL2RenderingContext.prototype;
  if (!P.__patched) {
    P.__patched = true;
    window.__dc = { draws: 0 };
    for (const fn of ["drawElements", "drawArrays", "drawElementsInstanced", "drawArraysInstanced"]) {
      const orig = P[fn]; if (!orig) continue;
      P[fn] = function (...a) { window.__dc.draws++; return orig.apply(this, a); };
    }
  }
  const samples = []; let prev = window.__dc.draws; let n = 0;
  function tick(){ const cur = window.__dc.draws; samples.push(cur - prev); prev = cur;
    if (++n < 40) requestAnimationFrame(tick);
    else { const s = samples.slice(8).sort((a,b)=>a-b); resolve(s[Math.floor(s.length/2)]); } }
  requestAnimationFrame(tick);
})`;

/** Wait for the mesh count to stop moving - GLB fetches are async. */
async function settle(cli, stableFor = 3, gapMs = 1200, tries = 100) {
  let last = -1; let stable = 0;
  for (let i = 0; i < tries; i++) {
    const raw = await evalIn(cli, STATE);
    const st = raw ? JSON.parse(raw) : null;
    const n = st ? st.meshes : -1;
    stable = n === last && n > 0 ? stable + 1 : 0;
    last = n;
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

  console.log(`reloading ${URL_TARGET} for a clean default...`);
  await evalIn(cli, `location.href = ${JSON.stringify(URL_TARGET)}; 0`);
  await new Promise((r) => setTimeout(r, 4000));
  await settle(cli);

  const boxes = Number(await evalIn(cli,
    `document.querySelectorAll('input[type="checkbox"]').length`));
  console.log(`${boxes} floor-row checkboxes, 3 ticked by default\n`);

  const rows = [];
  const measure = async (label) => {
    const st = await settle(cli);
    await evalIn(cli, `(() => { const h = window.__bimtwin;
      if (h && h.setFrameloop) h.setFrameloop("always"); return 0; })()`);
    await new Promise((r) => setTimeout(r, 400));
    const r = await evalIn(cli, FPS(6));
    const draws = await evalIn(cli, DRAWS);
    await evalIn(cli, `(() => { const h = window.__bimtwin;
      if (h && h.setFrameloop) h.setFrameloop("demand"); return 0; })()`);
    const row = { label, ...st, drawCallsPerFrame: draws, ...r };
    rows.push(row);
    console.log(
      `  ${label.padEnd(16)} sets ${String(st.sets).padStart(2)}  ` +
      `meshes ${String(st.meshes).padStart(6)}  draws ${String(draws).padStart(6)}  ` +
      `${String(r.fps).padStart(6)} fps  median ${String(r.medianFrameMs).padStart(5)} ms  ` +
      `p95 ${String(r.p95FrameMs).padStart(5)} ms  ${r.fps >= 50 ? "ok" : "BELOW 50"}`);
    return row;
  };

  await measure("default (1F x3)");
  const STEP = 3;                                // one more floor's worth per row
  for (let i = 0; ; i++) {
    const r = JSON.parse(await evalIn(cli, tickNext(STEP)));
    if (!r.clicked) break;
    await measure(`+${(i + 1) * STEP} sets`);
    if (!r.remaining) break;
  }

  // The crossing, read off the table rather than extrapolated.
  const below = rows.find((r) => r.fps < 50);
  const above = below ? rows[rows.indexOf(below) - 1] : rows[rows.length - 1];
  console.log("");
  if (below && above) {
    console.log(`50 fps is crossed between ${above.meshes} meshes (${above.fps} fps) and ` +
      `${below.meshes} meshes (${below.fps} fps).`);
  } else if (!below) {
    console.log(`Never dropped below 50 fps - worst row ${rows[rows.length - 1].fps} fps at ` +
      `${rows[rows.length - 1].meshes} meshes.`);
  }
  console.log("\n== JSON ==");
  console.log(JSON.stringify({ rows }, null, 1));
  cli.ws.close();
  process.exit(0);
})().catch((e) => { console.error("FAILED:", e.message); process.exit(1); });
