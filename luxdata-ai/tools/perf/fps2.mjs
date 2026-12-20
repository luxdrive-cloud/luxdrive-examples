// Follow-up: measure at >= the PRD pixel count (1920x1080 = 2.0736 Mpx).
// The browser window is 1920x1080 but browser chrome + app layout leave the
// canvas 1912x795, so raise deviceScaleFactor until the drawing buffer meets
// or exceeds the target, then compare.
const CDP = "http://127.0.0.1:9222";
const TARGET_MPX = (1920 * 1080) / 1e6;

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
  const send = (method, params = {}) =>
    new Promise((resolve, reject) => {
      const id = ++_id;
      pending.set(id, { resolve, reject });
      ws.send(JSON.stringify({ id, method, params }));
    });
  return { ws, ready, send };
}
async function evalIn(cli, expression, timeoutMs = 120000) {
  const r = await cli.send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true, timeout: timeoutMs });
  if (r.exceptionDetails) throw new Error("page threw: " + JSON.stringify(r.exceptionDetails.exception?.description));
  return r.result.value;
}

const SURFACE = `(() => { const c = document.querySelector("canvas");
  return { dpr: window.devicePixelRatio, buf: c ? [c.width, c.height] : null,
           mpx: c ? +((c.width*c.height)/1e6).toFixed(3) : null }; })()`;

const FPS = (sec) => `
new Promise(resolve => {
  const DUR = ${sec}*1000; let frames = 0; const times = [];
  let last = performance.now(); const t0 = last;
  function tick(now){ frames++; times.push(now-last); last = now;
    if (now - t0 < DUR) requestAnimationFrame(tick);
    else { const el = now - t0; const s = times.slice(1).sort((a,b)=>a-b);
      const pct = p => s.length ? s[Math.min(s.length-1, Math.floor(s.length*p))] : null;
      resolve({ fps:+(frames/(el/1000)).toFixed(1), frames, elapsedMs:Math.round(el),
        medianFrameMs:+pct(0.50).toFixed(2), p95FrameMs:+pct(0.95).toFixed(2),
        worstFrameMs:+s[s.length-1].toFixed(2), visibility:document.visibilityState }); } }
  requestAnimationFrame(tick);
})`;

const STATE = `JSON.stringify({sets:window.__bimtwin.loadedSets.length, meshes:window.__bimtwin.drawnMeshes, triangles:window.__bimtwin.drawnTriangles})`;

(async () => {
  const page = (await (await fetch(CDP + "/json")).json()).find((t) => t.type === "page");
  const cli = connect(page.webSocketDebuggerUrl);
  await cli.ready;
  await cli.send("Runtime.enable");
  await cli.send("Emulation.enable").catch(() => {});

  const st = JSON.parse(await evalIn(cli, STATE));
  console.log("scene:", JSON.stringify(st));
  // No set-count literal here. This read "< 11" and the building is now 33
  // sets; a literal would either reject a valid scene or - worse - pass while
  // measuring a third of it. The caller loads the scene; this checks only
  // that SOMETHING is drawn, and every row records what that was.
  if (!st.meshes) throw new Error("nothing is drawn; load the scene first");

  // frameloop="demand" means an idle page renders nothing while rAF keeps
  // firing at vsync - so this would report a healthy fps for a blank frame.
  const forced = await evalIn(cli, `(() => { const h = window.__bimtwin;
    if (!h || !h.setFrameloop) return "no __bimtwin.setFrameloop - DEV build?";
    h.setFrameloop("always"); return "frameloop=always"; })()`);
  console.log(forced);
  await new Promise((r) => setTimeout(r, 500));

  const rows = [];
  const run = async (label, sec = 10) => {
    const surf = await evalIn(cli, SURFACE);
    const r = await evalIn(cli, FPS(sec), (sec + 20) * 1000);
    rows.push({ label, ...surf, ...r });
    console.log(
      `  ${label.padEnd(26)} ${String(r.fps).padStart(6)} fps   ` +
      `buf=${surf.buf[0]}x${surf.buf[1]} (${surf.mpx} Mpx, dpr ${surf.dpr})   ` +
      `median=${r.medianFrameMs}ms p95=${r.p95FrameMs}ms`);
    return { surf, r };
  };

  console.log("\n== at native canvas size ==");
  const base = await run("native");

  // Raise deviceScaleFactor so the drawing buffer meets/exceeds 1920x1080 pixels.
  const need = Math.sqrt(TARGET_MPX / base.surf.mpx);
  const dsf = Math.ceil(need * 100) / 100;
  console.log(`\n== scaling dpr to ${dsf} (need >= ${need.toFixed(3)} to reach ${TARGET_MPX} Mpx) ==`);
  await cli.send("Emulation.setDeviceMetricsOverride", {
    width: 0, height: 0, deviceScaleFactor: dsf, mobile: false,
  });
  await new Promise((r) => setTimeout(r, 4000));
  await run(`dpr ${dsf} (>=1920x1080 px)`);

  // And one clearly above the bar, to show the slope.
  await cli.send("Emulation.setDeviceMetricsOverride", {
    width: 0, height: 0, deviceScaleFactor: 1.75, mobile: false,
  });
  await new Promise((r) => setTimeout(r, 4000));
  await run("dpr 1.75 (app max)");

  await cli.send("Emulation.clearDeviceMetricsOverride").catch(() => {});
  await evalIn(cli, `(() => { const h = window.__bimtwin;
    if (h && h.setFrameloop) h.setFrameloop("demand"); return 0; })()`);
  console.log("\n== JSON ==");
  console.log(JSON.stringify({ scene: st, rows }, null, 1));
  cli.ws.close();
  process.exit(0);
})().catch((e) => { console.error("FAILED:", e.message); process.exit(1); });
