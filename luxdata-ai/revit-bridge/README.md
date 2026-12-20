# BimTwin Revit Bridge

A Revit **2027** add-in that exposes the open model over TCP, speaking the
JSON-RPC dialect that the already-configured `mcp-server-for-revit` (npm) client
expects. Install it, restart Revit, and the existing MCP tools work — no change
to `~/.claude.json`.

Built for [BimTwin](../docs/PRD.md) Phase 0.

---

## Why a new add-in was necessary

The machine already had `revit_mcp_plugin` installed, but only for **Revit 2026**:

```
%APPDATA%\Autodesk\Revit\Addins\2026\revit_mcp_plugin\   <- exists
%APPDATA%\Autodesk\Revit\Addins\2027\                    <- no MCP add-in
```

Copying the 2026 build into the 2027 folder cannot work, and the reason is not
a manifest detail:

| | Revit 2026 | Revit 2027 |
|---|---|---|
| Runtime | .NET 8 | **.NET 10** |

`D:\Program Files\Autodesk\Revit 2027\RevitAPI.runtimeconfig.json` declares
`"tfm": "net10.0"` with `Microsoft.NETCore.App 10.0.0`. A plugin compiled
against the 2026 API and .NET 8 targets a different major runtime and a
different `RevitAPI.dll`, so it does not load. Hence this project, which targets
`net10.0-windows` and references the 2027 assemblies directly.

---

## Install

```powershell
.\install.ps1                                      # build + install for the current user
.\install.ps1 -RevitDir "C:\Program Files\Autodesk\Revit 2027\"
.\install.ps1 -Port 18080                          # when something else uses 8080
.\install.ps1 -Uninstall
```

With another port, pass it to `test-bridge.ps1 -Port` too. The npm MCP server always calls 8080. When the port is
taken, the add-in says so at startup and does not load.

Then **restart Revit 2027** — add-ins are only read at startup. Confirm it
loaded in any of three ways:

1. A **BimTwin** tab appears on the ribbon, with a *Bridge Status* button.
2. `Test-NetConnection 127.0.0.1 -Port 8080` succeeds.
3. `.\test-bridge.ps1` passes.

The installer refuses to overwrite a DLL that a running Revit holds open,
rather than failing halfway with an access error.

---

## Verify

```powershell
.\test-bridge.ps1                                  # smoke-test the read-only surface
.\test-bridge.ps1 -Method analyze_model_statistics
.\test-bridge.ps1 -Method bimtwin_export_model `
    -ParamsJson '{"limit":2000,"includeParameters":false}' -OutFile model.json
```

`test-bridge.ps1` talks straight to the socket, bypassing MCP. When something
breaks, that tells you which side of the boundary the fault is on.

---

## The wire protocol

Not invented here — read out of the npm package's `build/utils/SocketClient.js`
and `ConnectionManager.js` so the two sides agree:

- **Transport**: plain TCP, `127.0.0.1:8080` (loopback only).
- **Request**: JSON-RPC 2.0.
  ```json
  {"jsonrpc":"2.0","method":"get_current_view_info","params":{},"id":"1763..."}
  ```
- **Response**: `{"jsonrpc":"2.0","id":"…","result":…}` or
  `{"jsonrpc":"2.0","id":"…","error":{"code":-32000,"message":"…"}}`
- **Framing**: none. The client appends bytes and retries `JSON.parse` on the
  whole buffer until it succeeds. **The response must therefore be exactly one
  JSON value** — emitting two objects back to back would wedge the client's
  buffer permanently.
- **Lifecycle**: one request per connection. The client connects, sends, reads,
  disconnects, and serialises all of this behind a mutex.
- **Timeout**: the client gives up after 2 minutes.

---

## Implemented methods

| Method | Notes |
|---|---|
| `bridge_info` | Version plus the implemented/unimplemented method lists |
| `say_hello` | Connection check. See the deviation note below |
| `get_current_view_info` | Active view and document facts |
| `get_current_view_elements` | Category-filtered, `includeHidden`, `limit`, optional `includeParameters` |
| `get_selected_elements` | Current selection |
| `get_available_family_types` | `categoryList`, `familyNameFilter`, `limit` |
| `analyze_model_statistics` | Totals, per-category (with family/type breakdown), per-level |
| `bimtwin_export_model` | **Assets + MEP connectivity graph + topology quality.** The one BimTwin needs |
| `bimtwin_export_geometry` | A 3D view to FBX, plus a `.stamp.json` naming the document revision |

**Not implemented** — every write operation (`create_*`, `delete_element`,
`operate_element`, `tag_*`, `color_splash`) plus `send_code_to_revit`,
`ai_element_filter`, `export_room_data`, `get_material_quantities`. Calling one
returns a JSON-RPC `MethodNotFound` listing what *is* available, so the failure
is never mysterious. The omission is deliberate: BimTwin is a read-only
monitoring product ([PRD §4.3](../docs/PRD.md)), and `send_code_to_revit` needs
Roslyn bundled into the add-in, which is deferred to a later phase.

### `say_hello` deviates on purpose

The npm tool describes it as "display a greeting dialog". A modal `TaskDialog`
blocks Revit's UI thread — the very thread that services bridge requests — so
the caller would hang until a human clicked OK, and every queued request would
hang behind it. This bridge returns connection facts instead and makes the
dialog opt-in with `{"showDialog": true}`.

---

## The Export dialog (ribbon)

**BimTwin → Export** runs the whole geometry pipeline from inside Revit, so nobody
has to drive `convert_floor.ps1` by hand:

```
FBX export  →  blender-worker converts to GLB  →  UniqueId + chosen BIM
                                                   parameters baked into node
                                                   extras  →  _ids.json sidecar
```

It also writes the model extract (`<name>.extract.json`) by default (elements, systems, connections, levels, and for
each door the rooms Revit puts on either side of it), and that
default is load-bearing. The GLB records which document revision its uniqueIds
came from; a later twin build refuses the pairing if its extract says anything
else. Taking both from one session is the only way to guarantee they agree —
`numberOfSaves` alone does **not** prove it, because the document version GUID is
reissued when the file is merely reopened (measured: two artefacts both at save
#141 with different GUIDs were correctly refused).

Needs blender-worker running on `http://127.0.0.1:8777`. Settings persist to
`%APPDATA%\BimTwin\export-settings.json` — deliberately not in the add-in folder,
which `install.ps1 -Uninstall` deletes wholesale.

**Two phases, and the split is the design.** Phase A (FBX export, identity and
parameter collection, model extract) needs the Revit API and therefore the UI
thread, so Revit is frozen for its duration — unavoidable, and the dialog says so.
Phase B (HTTP convert, GLB rewrite, sidecar) touches no Revit API and runs on a
background thread, so Revit and this bridge both stay alive while a 29 MB GLB is
rewritten.

The dialog is **modeless** for the same reason `say_hello` does not pop a dialog
by default: a modal window means Revit never goes idle, `ExternalEvent` never
fires, and every bridge request queues until it times out.

> The ribbon path never calls the JSON-RPC commands. A ribbon handler is already
> on the UI thread, so awaiting `RevitTask.Run` there would deadlock — the only
> thread that can drain the queue is the one that is blocked waiting. Both paths
> share `Export/GeometryExport.cs` and `Glb/GlbStamper.cs` instead.

### Parameter baking

The picker lists parameter names found by sampling up to 8 elements per category
in the chosen view, with a hit count and an example value. It is a sample, so a
parameter used by one unusual element may not be listed.

Values are read **by name** (`ParameterCatalog.Read`), not through
`RevitFacts.AllParameters` — that one walks parameters in arbitrary order and
stops at a cap (120 in the extract), so a chosen parameter could be silently
dropped for being 121st.

Written into each node's `extras` alongside `elementId`/`uniqueId`, with those two
names reserved so a BIM parameter cannot overwrite the identity everything joins
on. An element without a given parameter gets **no key**, not an empty one.
`asset.extras.bimtwin.bakedParameters` lists what was requested, which is what
distinguishes "absent" from "never asked for". This is `stampVersion` 2.

### Two stampers

`Glb/GlbStamper.cs` is a port of `tools/glb_stamp.py`; the Python one still drives
the batch pipeline (ten floor sets, spatial split). Two implementations of one
file format drift silently, so `tools/glb-conformance/run.ps1` runs both over one
input and diffs every node's `extras` and the whole stamp block. It needs no Revit:
nothing under `Glb/` or `Worker/` references a Revit type.

## Architecture

```
 socket thread                  Revit UI thread
 ─────────────                  ───────────────
 BridgeServer
   accept
   read one JSON value
   dispatch ──> RevitTask.Run(work)
                  enqueue + ExternalEvent.Raise()
                       │
                       └──────> RevitTask.Execute(UIApplication)
                                  drain queue, run work, complete tasks
   await completion <────────────────────┘
   write one JSON value
   close
```

| File | Role |
|---|---|
| `App.cs` | `IExternalApplication`; wires the registry, starts the listener, builds the ribbon, logs |
| `Execution/RevitTask.cs` | Marshals socket-thread work onto Revit's UI thread |
| `Server/BridgeServer.cs` | TCP accept loop, unframed JSON read, dispatch |
| `Server/JsonRpc.cs` | Request/response shapes and error codes |
| `Commands/CommandRegistry.cs` | Method lookup, `RevitCommand` base, tolerant `Params` reader |
| `Commands/RevitFacts.cs` | Defensive element/parameter readers, feet→mm conversion |
| `Commands/BasicCommands.cs` | `say_hello`, `bridge_info`, view info, selection |
| `Commands/ElementCommands.cs` | View elements, family types, model statistics |
| `Commands/ExportMepModelCommand.cs` | Assets + connectivity graph + quality report |
| `Commands/ExportGeometryCommand.cs` | 3D view to FBX + the revision stamp sidecar |

### Two things that decide whether this works

**1. UI-thread marshalling.** Nearly every Revit API member must be touched
from the thread owning the `Document`; calling from a TCP handler thread throws
or corrupts state. `ExternalEvent` is the only sanctioned route in, and
`ExternalEvent.Raise()` is one of the very few API calls that is safe off-thread.
`RevitTask` enqueues work, raises the event, and awaits a
`TaskCompletionSource` that Revit's idle callback completes.

A consequence worth knowing: **external events only fire when Revit is idle.**
If a dialog is open in Revit, every request blocks. `RevitTask` therefore
applies its own timeout and returns a message saying exactly that, instead of
letting the caller sit for the client's full two minutes.

**2. Defensive reads.** `RevitFacts` guards every property access. Revit's API
shifts between releases (`ElementId.IntegerValue` gave way to `ElementId.Value`),
`MEPModel` is null on most elements, and parameter storage varies by category.
One unguarded property on one odd element would otherwise abort an export of
tens of thousands.

### Units

Revit's internal length unit is decimal feet. Everything this bridge emits is
**millimetres** (feet × 304.8), so the pipeline downstream is metric end to end.
Mixing units between exporter and viewer is a classic source of silent 304.8×
errors.

---

## `bimtwin_export_model`

The command BimTwin's import stage actually calls.

```powershell
.\test-bridge.ps1 -Method bimtwin_export_model -OutFile model.json -ParamsJson @'
{
  "levelName": "1",
  "includeCurves": true,
  "includeParameters": true,
  "limit": 100000
}
'@
```

| Parameter | Default | Meaning |
|---|---|---|
| `categoryList` | the built-in MEP set | Override which categories to collect |
| `levelName` | all levels | Substring match on the level name |
| `includeCurves` | `true` | Pipes/ducts as assets. When `false` they still contribute edges |
| `includeParameters` | `true` | Instance parameters per asset |
| `limit` | `100000` | Asset cap |

Returns `assets[]`, `edges[]`, `systems[]` and a `quality` block.

**Why the quality block matters.** Impact tracing and isolation planning are
graph problems, and an incomplete graph yields confident wrong answers. The
report surfaces:

- `isolatedElementCount` — elements that have connectors but connect to nothing
- `openConnectors` — unconnected ends
- `assetsWithoutSystemName` — elements with no MEP system assigned

Open ends and isolated elements are *normal* at model boundaries (terminal
units, future tie-ins), but they bound how far propagation can be trusted. Read
this before believing an impact analysis.

**Known gap: electrical topology.** Revit stores electrical circuits
differently from piping/duct connectors, and real models frequently carry little
or no circuit data. Feeder relationships (`switchgear → MCC → pump`) generally
must be supplied from a separate table. Since power is the root of the
dependency tree for every other system, this gap is tracked as a PRD risk
rather than assumed away.

---

## `bimtwin_export_geometry`, and why the FBX cannot carry UniqueId

```powershell
.\test-bridge.ps1 -Method bimtwin_export_geometry -ParamsJson @'
{"folder":"data\\geometry",
 "name":"fab2f","viewName":"2F - Integration - 3DView"}
'@
```

Exports whatever is visible in the chosen 3D view. Scope is a modelling
decision — set it with Revit view filters and re-run; building a filtered view
here would need a `Transaction`, which this bridge never opens.

**The identity problem.** Revit's FBX exporter appends the ElementId to every
object name and exposes no hook for anything else:

```
011_エルボ Common [17293320]
C0100_GV_仕切弁 [17295881]
```

`FBXExportOptions` has no field for a custom identifier, and the add-in cannot
write UniqueId into a shared parameter first because that needs a write
transaction. So the FBX carries **ElementId only** — and ElementIds are
reassigned when a model is reworked. Joining geometry from one revision to an
asset extract from another resolves every id, draws every mesh, and attributes
some of them to the wrong asset.

**What this command does about it.** Alongside `<name>.fbx` it writes
`<name>.stamp.json`:

```json
{
  "title": "0_サンプル設備",
  "projectInfoUniqueId": "e0a0…-00000cb7",
  "versionGuid": "1f3c…",
  "numberOfSaves": 42,
  "isModified": false,
  "export": { "kind": "fbx", "view": { "name": "2F - Integration - 3DView" } }
}
```

`versionGuid` + `numberOfSaves` come from `Document.GetDocumentVersion`, and
`bimtwin_export_model` stamps its extract the same way. Downstream,
`tools/glb_stamp.py` translates the GLB's ElementIds into UniqueIds using that
extract and **refuses the job if the two stamps name different revisions**; the
importer re-checks it and `--strict-revision` makes it fatal. The result is
geometry whose asset ids survive model rework, and a pairing that cannot be
stale without someone being told.

Read `isModified` first: `true` means the model had unsaved edits, so
`versionGuid` names the previous save and the stamp describes something slightly
different from what was exported. Save before exporting if the pairing has to be
provable.

---

## Security

The listener binds **loopback only**. It is still a socket that can read the
entire open model, so do not port-forward or tunnel it to an untrusted network.
There is no authentication — the same posture as the add-in it replaces.

Today every implemented method is read-only and no `Transaction` is ever opened,
so the bridge cannot modify the model. If write commands are added later, that
property disappears and the threat model needs revisiting.
