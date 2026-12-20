// FR-11.1: time from navigation start until the model is first on screen.
// PRD §1.4 says "<= 5s, local network, no cache", so the cache is disabled on
// every run and the network is emulated at LAN rates as well as unthrottled.
//
// "First displayed" is defined as the first animation frame on which the
// renderer actually draws geometry (__bimtwin.drawnMeshes > 0). Using the
// load event instead would report a number that is true and useless: the HTML
// is up long before any pipe is visible.
//
// Run against the PRODUCTION build (vite preview), not the dev server - dev
// transforms modules on demand and measures the toolchain, not the product.
const CDP = "http://127.0.0.1:9222";
const URL_TARGET = process.argv[2] ?? "http://127.0.0.1:4173";
const RUNS = Number(process.argv[3] ?? 3);

const CONDITIONS = [
  { name: "localhost (unthrottled)", throughput: -1, latency: 0 },
  { name: "LAN 1 Gbps", throughput: (1000 * 1e6) / 8, latency: 1 },
  { name: "LAN 100 Mbps", throughput: (100 * 1e6) / 8, latency: 2 },
];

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

// Installed before any page script runs, so the clock starts at navigation.
//
// The signal is the first WebGL draw call, NOT window.__bimtwin: that hook is
// behind `import.meta.env.DEV` and simply does not exist in the production
// build this measurement has to target. Nothing else on the page uses WebGL,
// so the first drawElements IS the moment geometry reaches the screen, and it
// works identically in dev and prod.
// MODEL_DRAW_THRESHOLD: the scene draws a grid and a couple of helpers from the
// first frame, long before any geometry has downloaded. Timing the first draw
// call therefore measures the grid appearing - on a throttled link it fired
// while the GLB was still in flight. The smallest floor set is ~1,000 meshes at
// one draw call each, so a frame issuing >= 100 draws can only be the model.
const MODEL_DRAW_THRESHOLD = 100;

const WATCHER = `
(() => {
  window.__load = { firstDrawMs: null, firstModelMs: null, peakDrawsPerFrame: 0 };
  let draws = 0;
  for (const Proto of [window.WebGL2RenderingContext && WebGL2RenderingContext.prototype,
                       window.WebGLRenderingContext && WebGLRenderingContext.prototype]) {
    if (!Proto) continue;
    for (const fn of ["drawElements", "drawArrays", "drawElementsInstanced"]) {
      const orig = Proto[fn];
      if (!orig) continue;
      Proto[fn] = function (...a) {
        if (window.__load.firstDrawMs === null) window.__load.firstDrawMs = performance.now();
        draws++;
        return orig.apply(this, a);
      };
    }
  }
  let prev = 0;
  function frame() {
    const perFrame = draws - prev;
    prev = draws;
    if (perFrame > window.__load.peakDrawsPerFrame) window.__load.peakDrawsPerFrame = perFrame;
    if (window.__load.firstModelMs === null && perFrame >= ${MODEL_DRAW_THRESHOLD}) {
      window.__load.firstModelMs = performance.now();
      window.__load.drawsOnFirstModelFrame = perFrame;
      // Let it settle, then record what the app itself thinks is on screen.
      setTimeout(() => {
        const s = window.__bimtwin;                       // DEV only; null in prod
        window.__load.meshes = s ? s.drawnMeshes : null;
        const el = [...document.querySelectorAll("*")].find(
          n => n.children.length === 0 && /^[\\d,]+$/.test((n.textContent||"").trim()) &&
               (n.nextElementSibling||{}).textContent === "메시");
        window.__load.meshesFromDom = el ? +el.textContent.replace(/,/g, "") : null;
        window.__load.ready = true;
      }, 1200);
    }
    requestAnimationFrame(frame);
  }
  requestAnimationFrame(frame);
})()`;

const REPORT = `
new Promise(resolve => {
  const done = () => {
    const nav = performance.getEntriesByType("navigation")[0] || {};
    const res = performance.getEntriesByType("resource");
    const pick = (frag) => {
      const e = res.find(r => r.name.includes(frag));
      return e ? { ms: +e.responseEnd.toFixed(0), kb: Math.round((e.transferSize||e.encodedBodySize||0)/1024) } : null;
    };
    resolve({
      firstPaintedMs: window.__load.firstModelMs != null ? Math.round(window.__load.firstModelMs) : null,
      firstDrawMs: window.__load.firstDrawMs != null ? Math.round(window.__load.firstDrawMs) : null,
      meshes: window.__load.meshes ?? window.__load.meshesFromDom ?? null,
      drawsOnFirstModelFrame: window.__load.drawsOnFirstModelFrame ?? null,
      domContentLoadedMs: Math.round(nav.domContentLoadedEventEnd || 0),
      loadEventMs: Math.round(nav.loadEventEnd || 0),
      js: pick("/assets/index-"),
      bundle: pick("viewer_model.json"),
      glb: pick(".glb"),
      transferredKb: Math.round(res.reduce((n,r) => n + (r.transferSize || r.encodedBodySize || 0), 0)/1024),
    });
  };
  let waited = 0;
  const wait = () => {
    if (window.__load && window.__load.ready) return done();
    if ((waited += 100) > 120000) return done();     // never hang; report nulls instead
    setTimeout(wait, 100);
  };
  wait();
})`;

(async () => {
  const page = (await (await fetch(CDP + "/json")).json()).find((t) => t.type === "page");
  const cli = connect(page.webSocketDebuggerUrl);
  await cli.ready;
  await cli.send("Page.enable");
  await cli.send("Runtime.enable");
  await cli.send("Network.enable");
  await cli.send("Network.setCacheDisabled", { cacheDisabled: true });   // PRD: "no cache"
  await cli.send("Page.addScriptToEvaluateOnNewDocument", { source: WATCHER });

  const all = [];
  for (const cond of CONDITIONS) {
    await cli.send("Network.emulateNetworkConditions", {
      offline: false,
      latency: cond.latency,
      downloadThroughput: cond.throughput,
      uploadThroughput: cond.throughput,
    });
    const samples = [];
    for (let i = 0; i < RUNS; i++) {
      await cli.send("Page.navigate", { url: "about:blank" });
      await new Promise((r) => setTimeout(r, 700));
      await cli.send("Page.navigate", { url: URL_TARGET });
      const r = await evalIn(cli, REPORT, 180000);
      samples.push(r);
      console.log(
        `  ${cond.name.padEnd(24)} run${i + 1}  model-on-screen ${String(r.firstPaintedMs).padStart(5)} ms  ` +
        `(grid ${r.firstDrawMs} / js ${r.js?.ms ?? "-"} / bundle ${r.bundle?.ms ?? "-"} / glb ${r.glb?.ms ?? "-"})  ` +
        `${r.transferredKb} KB  ${r.meshes ?? "?"} meshes  ${r.drawsOnFirstModelFrame ?? "?"} draws`);
    }
    const med = samples.map((s) => s.firstPaintedMs).sort((a, b) => a - b)[Math.floor(samples.length / 2)];
    console.log(`  ${cond.name.padEnd(24)} MEDIAN  ${med} ms   ${med <= 5000 ? "PASS (<=5s)" : "FAIL (>5s)"}\n`);
    all.push({ condition: cond.name, medianMs: med, samples });
  }

  await cli.send("Network.emulateNetworkConditions", { offline: false, latency: 0, downloadThroughput: -1, uploadThroughput: -1 });
  await cli.send("Network.setCacheDisabled", { cacheDisabled: false });
  console.log("== JSON ==");
  console.log(JSON.stringify(all, null, 1));
  cli.ws.close();
  process.exit(0);
})().catch((e) => { console.error("FAILED:", e.message); process.exit(1); });
