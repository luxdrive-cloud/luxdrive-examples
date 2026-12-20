# Phase 0 results — building the Revit 2027 bridge and measuring the sample model

Written 2026-11-20 · Measured on `rvt\サンプル設備.rvt`

> **This document is history.** The conclusion of §4–§6 ("this sample cannot be used as the FAB demonstration target;
> a FAB mechanical room has to be generated separately") was **overturned on 2026-11-22.** The product target changed
> to an office building, so this model is not a surrogate but **the target itself**.
> The background is in the [§7 postscript](#7-postscript-2026-11-22--from-surrogate-to-target) below.
> The measurements in §1–§3 (element counts, connector distribution, absence of electrical topology) remain valid as they are.

---

## 1. Bridge built

| Item | Result |
|---|---|
| Status | **Working** — `connect to revit client failed` resolved |
| Deliverables | `luxdata-ai/revit-bridge/` (add-in, `install.ps1`, `test-bridge.ps1`, README) |
| MCP server configuration changes | **None** — the existing `npx mcp-server-for-revit` connects as is |
| Verification | All 6 checks of `test-bridge.ps1` pass; 25,419 elements counted successfully over the MCP path |

### Why it had to be new development

| | Revit 2026 | Revit 2027 |
|---|---|---|
| Runtime | .NET 8 | **.NET 10** |
| MCP add-in | Installed (`revit_mcp_plugin`) | There was none |

`RevitAPI.runtimeconfig.json` declares `"tfm": "net10.0"`. Both the major runtime version and `RevitAPI.dll` differ, so copying the 2026 build was impossible in principle.

### Protocol (confirmed from the npm package source, not guessed)

Based on `build/utils/SocketClient.js` · `ConnectionManager.js`:

- TCP `127.0.0.1:8080`, loopback only
- JSON-RPC 2.0
- **No framing** — the client accumulates bytes and repeatedly tries `JSON.parse` on the whole buffer. A **response must therefore be exactly one JSON value**; sending two in a row blocks the client buffer permanently
- One connection per request, serialised by a mutex, 2-minute timeout

### Implemented methods

`bridge_info` · `say_hello` · `get_current_view_info` · `get_current_view_elements` · `get_selected_elements` · `get_available_family_types` · `analyze_model_statistics` · **`bimtwin_export_model`**

All write commands and `send_code_to_revit` are **intentionally not implemented**. A transaction is never opened, so the bridge cannot modify the model (PRD §4.3 read-only boundary).

---

## 2. Measurement of the sample model — `サンプル設備.rvt`

### 2.1 Scale

| Item | Value |
|---|---|
| Element instances | 25,419 |
| Types / families | 1,743 / 475 |
| Views / sheets | 611 / 66 |
| Categories in use | 86 |
| Levels | PIT, 1F–7F, RF, PHF (11) |
| Model extent | 100.3 m × 100.8 m × 35.4 m |

### 2.2 Extraction result (`bimtwin_export_model`, all levels)

| Item | Value |
|---|---|
| Assets | **4,494** |
| Connection edges | **4,178** |
| MEP systems | **150** |
| Geometry coverage | boundingBox and location **4,494 / 4,494 (100%)** |

**Asset categories**: pipes 1,155 · pipe fittings 1,029 · ducts 795 · duct fittings 717 · mechanical equipment 451 · air terminals 153 · cable trays 47 · **pipe valves 34** · specialty equipment 22 · plumbing fixtures 21 · duct accessories 17 · electrical equipment 12 · sprinklers 4 · conduits 2

**System classification** (Revit Korean localisation):

| Classification | Systems | Members |
|---|---|---|
| `공급 공기` (Supply Air) | 49 | 77 |
| `위생` (Sanitary) | 41 | 75 |
| `배기` (Exhaust Air) | 27 | 31 |
| **`순환수 공급` (Hydronic Supply)** | 14 | 44 |
| `순환 공기` (Return Air) | 9 | 46 |
| `통기` (Vent) | 4 | 0 |
| `습식 화재 방지` (Fire Protection Wet) | 3 | 0 |
| `주택용 냉수` (Domestic Cold Water) | 2 | 2 |
| **`전력` (Power)** | **1** | **1** |

### 2.3 What this model is — what the equipment inventory tells us

| Family | Quantity | What it is |
|---|---|---|
| `07061_EHP_ビルマルチ室外機 45.0kW` | 10 | **VRF outdoor unit** |
| `07062_ACP-CID_室内機_天井埋込両ダクト形` | 67 | VRF ceiling-concealed ducted indoor unit |
| `09040_HEU_全熱交換器` | 40 | Heat recovery ventilator (ERV) |
| `チャンバボックスPAC` | 136 | Chamber box |
| `スリーブ` | 152 | **Pipe sleeve** (not equipment) |
| `11030_FAN_消音ボックス付送風機` | 20 | Fan with silencer box |
| `C0100_GV_仕切弁` | 24 | **Gate valve — isolation device** |
| `060_ダンパー_丸型/角型` | 17 | VD/FD/CD dampers |
| `20800_分電盤` | 8 | Distribution panel |
| `02040_PU_増圧給水ポンプユニット` | 1 | Booster water supply pump |
| `02080_PFU_消火ポンプユニット` | 1 | Fire pump |

> **Conclusion: this is the MEP model of an ordinary VRF-based office building.** It contains **not one** piece of semiconductor FAB central plant equipment — no chillers, no cooling towers, no FAB-scale MAU/AHU, no scrubbers, no UPW plant, no CDA compressors, no N₂.

### 2.4 1F — the floor we intended to use as the "mechanical room"

993 assets on 1F. Breakdown of the equipment other than pipes and ducts:

sleeves 21 · dampers 9 · gate valves 7 · VRF cassette indoor units 4 · chamber boxes 4 · fans 4 · drain sumps 11 · ERVs 2 · distribution panels 2 · equipment plinths 2

> **1F is not a mechanical room but the MEP branch distribution of an ordinary office floor.** There is no central plant on any floor of this model.

---

## 3. Topology graph quality — the part that bears directly on BimTwin

| Metric | Value | Interpretation |
|---|---|---|
| Connected components | **602** | The 4,494 assets are split into 602 islands |
| Largest component | 1,016 nodes | The largest network is usable |
| Isolated single nodes | **505 (11%)** | Assets with no connection at all |
| Open connectors | 966 | Unconnected ends |
| Assets with no system assigned | 546 | System membership unknown |
| Edge domains | Piping 2,399 · HVAC 1,714 · cable tray 65 | |

602 components are natural for a building model (independent per VRF branch and per drainage stack). But a FAB has a small number of very large connected networks, so **the topology of this model is different in nature from the topology of a FAB.**

### 3.1 Exporter defect found — the graph is not closed (fixed)

Measurement showed that **255 of the 4,178 edges (6.1%)** referenced **127 nodes** that are not in the asset list. This is because connectors lead to elements outside the collected categories (sleeves, link boundaries and so on).

Left as is, the graph is not closed over its own edges, so **traversal stops partway along a path and impact tracing silently under-reports.** It is the kind of defect that gives a wrong answer with confidence.

**Fix**: edge endpoints that are not in the asset set are taken in as assets with the flag `outsideFilter: true`. This can be verified through `quality.graphIsClosed`. The build is complete; **it takes effect when Revit is restarted**.

### 3.2 Electrical system — the PRD risk confirmed as written

**1 electrical circuit, 1 power system, 12 pieces of electrical equipment.** The risk noted in PRD §7 as "electrical system topology is not in the BIM — common" was confirmed by measurement.

Why this matters: as written in PRD §2.5, *the real cause of "chiller No. 2 tripped" is usually an upstream switchboard breaker operating*. Without electrical topology, **S2 impact tracing does not reach the root cause and stops at the symptom.** The electrical feeder relationships must be supplied in a separate table, not from the BIM.

---

## 4. Assessment — what can and cannot be done with this sample

| Can do | Cannot do |
|---|---|
| Verify the whole BIM import pipeline (real Revit data) | Demonstrate a FAB mechanical room |
| Verify topology extraction and graph algorithms (4,178 edges) | FAB equipment vocabulary (chiller/scrubber/UPW) |
| Verify the isolation planning algorithm (24 gate valves, 17 dampers) | A FAB-scale central plant configuration |
| Verify geometry → glTF → three.js performance (100m building) | Electrical cascade tracing |
| Verify the usefulness of the topology quality report | Process threshold scenarios of the PCW ±0.5°C class |

**In other words, the sample is valid as "a basis for verifying the pipeline and the algorithms" but cannot be used as "a demonstration target for FAB operating scenarios".**

---

## 5. D-2 asked again — a user decision is needed

The options are set out again on the basis of the measurements.

### (a) Use the sample topology + overlay FAB semantics
Map the Revit systems to analogous FAB systems (`순환수 공급` (Hydronic Supply) → PCW, `공급 공기` (Supply Air) → MAU, `배기` (Exhaust Air) → exhaust system).
**Advantages** Can proceed immediately; end-to-end verification with real BIM data.
**Disadvantages** What appears on screen is a VRF office building. It is not convincing as a FAB demonstration, and the mismatch in equipment vocabulary has to be explained continually.

### (b) Author FAB equipment in Revit
Requires implementing `send_code_to_revit` or `create_point_based_element` + obtaining FAB families.
**Advantages** A single Revit-native source.
**Disadvantages** Implementing write commands + creating/obtaining FAB families = a large effort. It also conflicts with the read-only boundary (PRD §4.3).

### (c) Procedurally generate a FAB mechanical room with blender-worker ★ recommended
Use the `script` job of the already working `blender-worker` to generate a FAB mechanical room to design criteria, and export it as glTF + `assets.json` with asset IDs, tags, systems, redundancy groups and isolation valves **planted as designed**.
**Advantages**
- 4 chillers (3 running + 1 standby), PCW secondary pumps, PHE, MAU, scrubbers, switchboards — FAB vocabulary as is
- The topology graph is **designed deliberately**, so the S2 and S3 algorithms can be verified properly (a FAB-type small number of large networks rather than 602 islands)
- Electrical feeders are defined as well → root-cause tracing in S2 actually holds
- 0 additional tool development (blender-worker is complete, 68 tests pass)
**Disadvantages** A representative model, not the detailed dimensions of real equipment.

### (d) A real FAB mechanical room .rvt is provided
The best option. If you have one, none of (a)–(c) is needed.

### Recommendation: **(c) + the Revit bridge in parallel**
- The **Revit bridge** is kept as it is — already verified as the intake path for real BIM (it can be put to use at once when a real FAB model appears)
- **FAB demonstration content** is generated by (c) — securing FAB vocabulary and a designed topology

This satisfies both requirements at once: "a pipeline that accepts real BIM" and "a demonstration of FAB operating scenarios". Neither is given up.

---

## 6. Next work (after the D-2 decision)

| Prerequisite | Work |
|---|---|
| — | Restart Revit → re-run `install.ps1` → the graph closure fix takes effect; check `quality.graphIsClosed` |
| D-2 | Finalise the FAB system mapping (PRD Phase 2) |
| D-2 | Write the FRD and ARCHITECTURE documents |

---

## 7. Postscript (2026-11-22) — from surrogate to target

In §5, D-2 was decided as **(a) sample topology + FAB semantics overlay**, and that decision produced
`fab_mapping.toml`. `주택용 냉수` (Domestic Cold Water) became **ultrapure water (UPW)**, `순환수 공급` (Hydronic Supply)
became **process cooling water (PCW)**, and the VRF outdoor units became **chiller surrogates**. Of the 4,424 assets,
4,148 (94%) carried `surrogate = true`, and that flag propagated all the way to a UI banner.

That premise has changed. **The product target is an office building.** That makes this model the target itself
rather than a surrogate, and the mapping a transcription of what Revit declares rather than an argument from
isomorphism. `office_mapping.toml` carries `systemClassification` over 1:1.

### Assessments that were overturned

| "Cannot do" in §4 | Now |
|---|---|
| Demonstrate a FAB mechanical room | **Not applicable** — the demonstration target is an office building |
| FAB equipment vocabulary | **Not applicable** — the vocabulary is VRF outdoor units, indoor units, heat recovery ventilators and indoor fire hydrants |
| A FAB-scale central plant configuration | **Not applicable** — the heat source of this building is distributed VRF, and that is the fact |
| Process thresholds of the PCW ±0.5 °C class | **Not applicable** — room temperature 22 °C ±2 K is the threshold of this building |
| Electrical cascade tracing | **Still not possible** — the measurement in §3.4 (1 circuit, 12 pieces of electrical equipment) remains valid as it is |

### What was not overturned

- **The electrical topology is still not in the BIM.** Being an office building does not change that. Root-cause
  tracing in S2 stops at the distribution panel, and the gap shows up in `unmatchedRules` as
  `PWR/distribution_panel`. On 2026-11-21 extraction of circuit member IDs was added to the
  bridge, but the model has only one circuit, so there is nothing to extract.
- **The 602 connected components** (505 singletons) are what the real model looks like, not a designed topology.
  This was the reason §5(c) set out to build "a FAB-type small number of large networks", and now this fragmentation is
  **a fact to report, not something to hide**.
- **The bridge remains valid as it is.** The assessment in §5 of it as "the intake path for real BIM" was right. If a real
  FAB model arrives, only the mapping TOML needs to be swapped — that is why the mapping is TOML and not code.

### Work that was dropped

The "procedural generation of a FAB mechanical room with blender-worker" of §5(c) **was never started and is dropped.**
blender-worker itself stays — it continues to be used as the geometry splitting and conversion pipeline
(together with `tools/` it produces the 11 GLB sets), and it is valid for that purpose.
| D-3, D-4 | Finalise the tag scheme and equipment capacities |
