// Count real WebGL draw calls per frame, to test whether the renderer is
// draw-call bound (pixel count made almost no difference, which points there).
const CDP = "http://127.0.0.1:9222";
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
async function evalIn(cli, expression, timeoutMs = 90000) {
  const r = await cli.send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true, timeout: timeoutMs });
  if (r.exceptionDetails) throw new Error("page threw: " + JSON.stringify(r.exceptionDetails.exception?.description));
  return r.result.value;
}

// Patch the GL context once, then sample per-frame counts over a window.
const PROBE = `
new Promise(resolve => {
  const P = WebGL2RenderingContext.prototype;
  if (!P.__patched) {
    P.__patched = true;
    window.__dc = { draws: 0, tris: 0 };
    for (const fn of ["drawElements", "drawArrays", "drawElementsInstanced", "drawArraysInstanced"]) {
      const orig = P[fn];
      if (!orig) continue;
      P[fn] = function (...a) {
        window.__dc.draws++;
        const count = fn.startsWith("drawElements") ? a[1] : a[2];
        if (typeof count === "number") window.__dc.tris += count / 3;
        return orig.apply(this, a);
      };
    }
  }
  const samples = [];
  let prev = { ...window.__dc };
  let n = 0;
  function tick() {
    const cur = { ...window.__dc };
    samples.push({ d: cur.draws - prev.draws, t: cur.tris - prev.tris });
    prev = cur;
    if (++n < 60) requestAnimationFrame(tick);
    else {
      const mid = samples.slice(10);                       // drop warm-up frames
      const med = arr => { const s = arr.slice().sort((a,b)=>a-b); return s[Math.floor(s.length/2)]; };
      resolve({
        framesSampled: mid.length,
        drawCallsPerFrame: med(mid.map(x => x.d)),
        trianglesPerFrame: Math.round(med(mid.map(x => x.t))),
        drawnMeshes: window.__bimtwin.drawnMeshes,
        drawnTriangles: window.__bimtwin.drawnTriangles,
        sets: window.__bimtwin.loadedSets.length,
      });
    }
  }
  requestAnimationFrame(tick);
})`;

(async () => {
  const page = (await (await fetch(CDP + "/json")).json()).find((t) => t.type === "page");
  const cli = connect(page.webSocketDebuggerUrl);
  await cli.ready;
  await cli.send("Runtime.enable");
  // The viewer is frameloop="demand" (2026-11-21), so an idle page draws
  // nothing and this reported 0 calls per frame - which then read as
  // "something is batching". fps.mjs was taught to force continuous render
  // and this was not; it has to do the same.
  const forced = await evalIn(cli, `(() => {
    const h = window.__bimtwin;
    if (!h || !h.setFrameloop) return "no __bimtwin.setFrameloop - DEV build?";
    h.setFrameloop("always");
    return "frameloop=always";
  })()`);
  console.log(forced);
  await new Promise((r) => setTimeout(r, 500));

  const r = await evalIn(cli, PROBE);
  await evalIn(cli, `(() => { const h = window.__bimtwin;
    if (h && h.setFrameloop) h.setFrameloop("demand"); return "frameloop=demand"; })()`);
  console.log(JSON.stringify(r, null, 1));
  if (!r.drawCallsPerFrame) {
    console.log("\nNo draw calls sampled - the page never rendered. Measurement discarded.");
    cli.ws.close();
    process.exit(1);
  }
  const perMesh = r.drawCallsPerFrame / r.drawnMeshes;
  console.log(`\ndraw calls / drawn mesh = ${perMesh.toFixed(2)}`);
  console.log(r.drawCallsPerFrame >= r.drawnMeshes * 0.9
    ? "=> one draw call per mesh: DRAW-CALL BOUND. Instancing/merging is the lever."
    : "=> fewer calls than meshes; something is batching.");
  cli.ws.close();
  process.exit(0);
})().catch((e) => { console.error("FAILED:", e.message); process.exit(1); });
