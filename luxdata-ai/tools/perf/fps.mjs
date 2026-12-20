// Measure real-GPU fps for the BimTwin viewer over CDP (no dependencies, Node 24).
// Usage: node fps.mjs [url]
const URL_TARGET = process.argv[2] ?? "http://localhost:5180";
const CDP = "http://127.0.0.1:9222";

let _id = 0;
function connect(wsUrl) {
  const ws = new WebSocket(wsUrl);
  const pending = new Map();
  const ready = new Promise((res, rej) => {
    ws.addEventListener("open", () => res());
    ws.addEventListener("error", (e) => rej(new Error("ws error " + e.message)));
  });
  ws.addEventListener("message", (ev) => {
    const msg = JSON.parse(ev.data);
    if (msg.id && pending.has(msg.id)) {
      const { resolve, reject } = pending.get(msg.id);
      pending.delete(msg.id);
      msg.error ? reject(new Error(JSON.stringify(msg.error))) : resolve(msg.result);
    }
  });
  const send = (method, params = {}) =>
    new Promise((resolve, reject) => {
      const id = ++_id;
      pending.set(id, { resolve, reject });
      ws.send(JSON.stringify({ id, method, params }));
    });
  return { ws, ready, send };
}

// Evaluate an expression in the page, awaiting promises, and return its value.
async function evalIn(cli, expression, timeoutMs = 120000) {
  const r = await cli.send("Runtime.evaluate", {
    expression,
    awaitPromise: true,
    returnByValue: true,
    timeout: timeoutMs,
  });
  if (r.exceptionDetails) {
    throw new Error("page threw: " + JSON.stringify(r.exceptionDetails.exception?.description ?? r.exceptionDetails));
  }
  return r.result.value;
}

// Counts RENDERED frames, and drives them.
//
// The canvas runs `frameloop="demand"`, so a plain requestAnimationFrame loop
// measures the browser's callback rate on an idle page - about 1 fps, the
// telemetry tick - and reports it as the renderer's speed. So the probe asks
// for a frame each time (`__bimtwin.invalidate`) and counts actual renders by
// hooking `gl.clear`, which three.js issues once per render.
const FPS_PROBE = (seconds) => `
new Promise(resolve => {
  const DUR = ${seconds} * 1000;
  if (!window.__renders) {
    window.__renders = 0;
    const P = WebGL2RenderingContext.prototype;
    const origClear = P.clear;
    P.clear = function (...a) { window.__renders++; return origClear.apply(this, a); };
  }
  // Switch to continuous rendering for the benchmark. invalidate() coalesces,
  // so driving it would measure how often frames were ASKED for, not how fast
  // they can be drawn. Restored at the end.
  const setFrameloop = window.__bimtwin && window.__bimtwin.setFrameloop;
  if (!setFrameloop) { resolve({ error: "no __bimtwin.setFrameloop - is this a DEV build?" }); return; }
  setFrameloop("always");
  const startRenders = window.__renders;
  let frames = 0;
  const times = [];
  let last = performance.now();
  const t0 = last;
  function tick(now) {
    frames++;
    times.push(now - last);
    last = now;
    if (now - t0 < DUR) requestAnimationFrame(tick);
    else {
      const elapsed = now - t0;
      const sorted = times.slice(1).sort((a,b) => a-b);          // drop first (warm)
      const pct = p => sorted.length ? sorted[Math.min(sorted.length-1, Math.floor(sorted.length*p))] : null;
      const rendered = window.__renders - startRenders;
      setFrameloop("demand");
      resolve({
        // Rendered frames, not callbacks: in demand mode the two differ.
        fps: +(rendered / (elapsed/1000)).toFixed(1),
        rafFps: +(frames / (elapsed/1000)).toFixed(1),
        frames: rendered,
        elapsedMs: Math.round(elapsed),
        medianFrameMs: pct(0.50) != null ? +pct(0.50).toFixed(2) : null,
        p95FrameMs:    pct(0.95) != null ? +pct(0.95).toFixed(2) : null,
        worstFrameMs:  sorted.length ? +sorted[sorted.length-1].toFixed(2) : null,
        visibility: document.visibilityState,
        hidden: document.hidden,
      });
    }
  }
  requestAnimationFrame(tick);
})`;

const GPU_PROBE = `
(() => {
  const c = document.createElement("canvas");
  const gl = c.getContext("webgl2") || c.getContext("webgl");
  if (!gl) return { webgl: false };
  const dbg = gl.getExtension("WEBGL_debug_renderer_info");
  return {
    webgl: true,
    version: gl.getParameter(gl.VERSION),
    vendor:   dbg ? gl.getParameter(dbg.UNMASKED_VENDOR_WEBGL)   : gl.getParameter(gl.VENDOR),
    renderer: dbg ? gl.getParameter(dbg.UNMASKED_RENDERER_WEBGL) : gl.getParameter(gl.RENDERER),
    maxTexture: gl.getParameter(gl.MAX_TEXTURE_SIZE),
    devicePixelRatio: window.devicePixelRatio,
    cssSize: [window.innerWidth, window.innerHeight],
    drawingBuffer: (() => { const c = document.querySelector("canvas");
      return c ? [c.width, c.height] : null; })(),
  };
})()`;

const STATE = `JSON.stringify(window.__bimtwin ? {
  sets: window.__bimtwin.loadedSets.length,
  meshes: window.__bimtwin.drawnMeshes,
  triangles: window.__bimtwin.drawnTriangles,
  dup: window.__bimtwin.duplicateElements
} : null)`;

const clickByText = (text) => `
(() => {
  const b = [...document.querySelectorAll("button")].find(x => x.textContent.trim() === ${JSON.stringify(text)});
  if (!b) return "NOT FOUND: " + ${JSON.stringify(text)};
  b.click();
  return "clicked";
})()`;

/**
 * Wait until the loaded-set count holds steady.
 *
 * Counting up to a hardcoded total is how this measured a third of the
 * building after the model count went from one document to three.
 */
async function waitForSettled(cli, stableFor = 3, gapMs = 2000, tries = 180) {
  let last = -1;
  let stable = 0;
  for (let i = 0; i < tries; i++) {
    const st = JSON.parse(await evalIn(cli, STATE));
    const n = st ? st.sets : -1;
    stable = n === last && n > 0 ? stable + 1 : 0;
    last = n;
    if (stable >= stableFor) {
      console.log(`  settled at ${n} sets, ${st.meshes.toLocaleString()} meshes`);
      return n;
    }
    await new Promise((r) => setTimeout(r, gapMs));
  }
  throw new Error("set count never settled");
}

async function waitFor(cli, expr, label, tries = 90, gapMs = 2000) {
  for (let i = 0; i < tries; i++) {
    const v = await evalIn(cli, expr);
    if (v) return v;
    await new Promise((r) => setTimeout(r, gapMs));
  }
  throw new Error("timed out waiting for " + label);
}

(async () => {
  const targets = await (await fetch(CDP + "/json")).json();
  let page = targets.find((t) => t.type === "page");
  if (!page) {
    await fetch(CDP + "/json/new?about:blank");
    page = (await (await fetch(CDP + "/json")).json()).find((t) => t.type === "page");
  }

  const cli = connect(page.webSocketDebuggerUrl);
  await cli.ready;
  await cli.send("Page.enable");
  await cli.send("Runtime.enable");

  console.log("== GPU ==");
  await cli.send("Page.navigate", { url: URL_TARGET });
  await new Promise((r) => setTimeout(r, 6000));
  const gpu = await evalIn(cli, GPU_PROBE);
  console.log(JSON.stringify(gpu, null, 1));
  if (!gpu.webgl) throw new Error("no WebGL context");
  if (/swiftshader|llvmpipe|software/i.test(gpu.renderer)) {
    throw new Error("SOFTWARE RENDERER (" + gpu.renderer + ") - measurement would be meaningless");
  }

  console.log("\n== waiting for first set ==");
  let st = JSON.parse(await waitFor(cli, STATE, "model load"));
  console.log(" ", JSON.stringify(st));

  const results = [];
  const measure = async (label, seconds = 6) => {
    const state = JSON.parse(await evalIn(cli, STATE));
    const r = await evalIn(cli, FPS_PROBE(seconds), (seconds + 20) * 1000);
    const row = { label, ...state, ...r };
    results.push(row);
    console.log(
      `  ${label.padEnd(22)} ${String(r.fps).padStart(5)} fps  ` +
        `tri=${state.triangles.toLocaleString().padStart(9)}  ` +
        `median=${r.medianFrameMs}ms p95=${r.p95FrameMs}ms worst=${r.worstFrameMs}ms  ` +
        `[${r.visibility}]`,
    );
    return row;
  };

  console.log("\n== measuring ==");
  await measure("1F only (default)");

  console.log(await evalIn(cli, clickByText("전체")));
  console.log("  loading all sets...");
  // Wait for the count to STOP GROWING rather than for a fixed number.
  // This said `>= 11` and the building is three documents now - 33 sets - so
  // it returned after a third of the model had arrived and measured a load
  // that was never on screen. A settle check needs no magic number and does
  // not go stale the next time a model is added.
  await waitForSettled(cli);
  await new Promise((r) => setTimeout(r, 3000));
  const loaded = JSON.parse(await evalIn(cli, STATE));
  await measure(`all ${loaded.sets} sets (full)`, 8);

  // Sustained run at full load - catches thermal/GC drift a short sample misses.
  await measure(`all ${loaded.sets} sets (20s)`, 20);

  console.log("\n== JSON ==");
  console.log(JSON.stringify({ gpu, results }, null, 1));
  cli.ws.close();
  process.exit(0);
})().catch((e) => {
  console.error("FAILED:", e.message);
  process.exit(1);
});
