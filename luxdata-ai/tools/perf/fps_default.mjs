// FR-11.2 at the DEFAULT load, which is what the requirement is about.
//
// fps.mjs measures the full 33-set building - the worst case a user can reach
// by ticking every box. That is the right number to know, but it is not the
// state the viewer opens in. The default is one floor x three disciplines
// (App.tsx), so this reloads the page, lets it settle, and measures THAT.
//
// Reported together, the pair says what the renderer can and cannot do:
// default is comfortable, everything-at-once is not.
const CDP = "http://127.0.0.1:9222";
const URL_TARGET = process.argv[2] ?? "http://localhost:5180";

let _id = 0;
function connect(wsUrl) {
  const ws = new WebSocket(wsUrl);
  const pending = new Map();
  const ready = new Promise((res, rej) => {
    ws.addEventListener("open", () => res());
    ws.addEventListener("error", (e) => rej(new Error("ws " + e.message)));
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
  sets: h.loadedSets.length, meshes: h.drawnMeshes, triangles: h.drawnTriangles,
  loaded: h.loadedSets }) : null; })()`;

const FPS = (sec) => `
new Promise(resolve => {
  const DUR = ${sec}*1000; let frames = 0; const times = [];
  let last = performance.now(); const t0 = last;
  function tick(now){ frames++; times.push(now-last); last = now;
    if (now - t0 < DUR) requestAnimationFrame(tick);
    else { const el = now - t0; const s = times.slice(1).sort((a,b)=>a-b);
      const pct = p => s.length ? s[Math.min(s.length-1, Math.floor(s.length*p))] : null;
      resolve({ fps:+(frames/(el/1000)).toFixed(1), frames,
        medianFrameMs:+pct(0.50).toFixed(2), p95FrameMs:+pct(0.95).toFixed(2),
        worstFrameMs:+s[s.length-1].toFixed(2), visibility:document.visibilityState }); } }
  requestAnimationFrame(tick);
})`;

// Count real draw calls, so the default state gets the same evidence the full
// load got. Patches the GL prototype once per page; a reload clears it.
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
    if (++n < 50) requestAnimationFrame(tick);
    else { const s = samples.slice(10).sort((a,b)=>a-b);
      resolve(s[Math.floor(s.length/2)]); } }
  requestAnimationFrame(tick);
})`;

/** Wait until the loaded-set count stops moving. No literal: the default is a product decision. */
async function waitForSettled(cli, stableFor = 3, gapMs = 1500, tries = 120) {
  let last = -1; let stable = 0;
  for (let i = 0; i < tries; i++) {
    const raw = await evalIn(cli, STATE);
    const n = raw ? JSON.parse(raw).sets : -1;
    stable = n === last && n > 0 ? stable + 1 : 0;
    last = n;
    if (stable >= stableFor) return JSON.parse(raw);
    await new Promise((r) => setTimeout(r, gapMs));
  }
  throw new Error("set count never settled - is the DEV server running?");
}

(async () => {
  const page = (await (await fetch(CDP + "/json")).json()).find((t) => t.type === "page");
  const cli = connect(page.webSocketDebuggerUrl);
  await cli.ready;
  await cli.send("Runtime.enable");
  await cli.send("Page.enable");

  console.log(`reloading ${URL_TARGET} to get back to the default load...`);
  await evalIn(cli, `location.href = ${JSON.stringify(URL_TARGET)}; 0`);
  await new Promise((r) => setTimeout(r, 4000));

  const st = await waitForSettled(cli);
  console.log(`default state: ${st.sets} sets, ${st.meshes} meshes, ${st.triangles} triangles`);
  console.log(`  sets: ${st.loaded.join(", ")}`);

  const forced = await evalIn(cli, `(() => { const h = window.__bimtwin;
    if (!h || !h.setFrameloop) return "no setFrameloop - not a DEV build?";
    h.setFrameloop("always"); return "frameloop=always"; })()`);
  console.log(forced);
  await new Promise((r) => setTimeout(r, 500));

  const r = await evalIn(cli, FPS(10));
  const draws = await evalIn(cli, DRAWS);
  await evalIn(cli, `(() => { const h = window.__bimtwin;
    if (h && h.setFrameloop) h.setFrameloop("demand"); return 0; })()`);

  console.log(`\n  ${String(r.fps).padStart(6)} fps   median ${r.medianFrameMs} ms   ` +
    `p95 ${r.p95FrameMs} ms   worst ${r.worstFrameMs} ms   visibility ${r.visibility}`);
  console.log(`  draw calls/frame ${draws}  (meshes ${st.meshes}, ratio ` +
    `${(draws / st.meshes).toFixed(2)})`);
  console.log(`\n  FR-11.2 target >= 50 fps: ${r.fps >= 50 ? "PASS" : "FAIL"} at the default load`);
  console.log("\n== JSON ==");
  console.log(JSON.stringify({ state: st, fps: r, drawCallsPerFrame: draws }, null, 1));
  cli.ws.close();
  process.exit(0);
})().catch((e) => { console.error("FAILED:", e.message); process.exit(1); });
