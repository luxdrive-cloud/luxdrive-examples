# BimTwin — Digital Twin Operations Management Platform for Office Building Services

**PRD (Product Requirements Document) v0.2**
Written 2026-11-20 · Revised 2026-11-22 (target building type changed) ·
2026-11-23 (architectural extraction scope widened, figures updated) · Status: implementation in progress

---

## 0. Before reading this document — settled premises and open items

### 0.1 Scope agreed with the user

| Item | Decision |
|---|---|
| Geometry source | **Bridge dedicated to Revit 2027** (our own add-in, read-only) |
| Target building | A seven-storey office building with VRF air conditioning. Not a surrogate but **the target itself** |
| Target models | **Three .rvt files** — `0_サンプル設備` (MEP) · `1_サンプル構造` (structural) · `2_サンプル意匠` (architectural). Real buildings are designed split by discipline in this way |
| Utility systems | **All nine systems declared by Revit** — supply air, return air, exhaust, chilled/hot water, water supply, sanitary drainage, vent, fire protection, power |
| Operating scenarios | **All four** — real-time monitoring and alarms / failure impact tracing / maintenance and isolation planning / energy efficiency |
| Telemetry | **Simulator + adapter interface** (a real BAS/BEMS can be swapped in through the adapter) |

### 0.2 Reason for the v0.1 → v0.2 revision

v0.1 was written for the first-floor mechanical room of a semiconductor FAB. The only .rvt available was
a VRF office building, so the system mapping was treated as a **surrogate**: `주택용 냉수` (Domestic Cold Water) was
called ultrapure water (UPW) and `순환수 공급` (Hydronic Supply) was called process cooling water (PCW). Of the
4,424 assets, 4,148 carried the `surrogate` flag.

**On 2026-11-22 the product target was fixed as an office building.** That makes this model the target
rather than a surrogate, and the mapping a transcription of what Revit declares rather than an argument from isomorphism.
The `surrogate` mechanism was removed entirely — every asset is real, so the flag would always be
false and a meaningless field would flow all the way to the UI.
For the background, see [PHASE0-FINDINGS.md §7](PHASE0-FINDINGS.md#7-postscript-2026-11-22--from-surrogate-to-target).

What did not change: the pipeline, the algorithms, the performance budget and the read-only boundary. What changed is
**the vocabulary and the threshold classification**.

### 0.3 Environment survey results (measured 2026-11-20, reconfirmed 2026-11-22)

| Checked item | Fact |
|---|---|
| Revit 2027 | .NET 10 runtime. There was no MCP add-in for 2027, so a new bridge was written in-house (D-1(b) adopted) |
| Target models | Three .rvt files in `rvt\` — MEP 92 MB · structural 51 MB · architectural 68 MB |
| Extraction result (MEP) | 4,424 assets · 4,178 edges · 150 Revit MEP systems · 44 isolation devices |
| Extraction result (architectural, structural) | 8,407 reference elements (architectural 6,327 + structural 2,080) · 113 rooms, 6,015.87 m² |
| Coordinate alignment | The three models use **the same origin and the same vertical extent** (measured). No transform is needed |
| ElementId | STR 4.4–4.8M · MEP 17.3–19.3M · ARC 52.6–56.2M — **0 overlaps**. A guard checks this on every build |
| Topology quality | 602 connected components (largest 1,016 / 505 singletons). This is what the real model looks like: a fact to report, not something to hide |
| Electrical topology | **1 electrical circuit, 12 pieces of electrical equipment** — electrical cascade tracing is not possible (§7 risks) |
| Geometry pipeline | `blender-worker` + `tools/` — for each model, FBX → GLB → spatial split by shared bands → UniqueId stamping. **33 sets** (3 models × 10 bands + 3 whole-model sets) |

### 0.4 Open items

| ID | Question | Status |
|---|---|---|
| D-1 | How to obtain a Revit 2027 bridge | **Resolved** — (b) new add-in. 9 commands working |
| D-2 | Source of the target geometry | **Resolved** — this model is the target. The surrogate mapping was discarded |
| D-3 | Whether a naming convention for real operating tags exists | **Open** — the generation rule in §5.3 is used as a proposed value |
| D-4 | Equipment nameplate capacities and manufacturer performance curves | **Open** — `capacities.py` publishes assumed values together with `basis`, and the UI marks them as "derived from assumptions" |
| D-5 | ~~List of FAB-floor process tools affected~~ | **Moot** — impact propagation ends at the VRF indoor units, which are in the model (§3 S2) |
| D-6 | ~~Whether to include rooms and areas in the extraction scope~~ | **Resolved** — `bimtwin_export_rooms` gives 113 rooms and 6,015.87 m². The denominator for EUI now exists; what remains is one year of metered consumption (§2.7) |

---

## 1. Product overview

### 1.1 One-sentence definition

BimTwin is an operations management platform that displays the BIM model of an office building in 3D in a web browser,
overlays the real-time state of the building services systems on it, and answers **"if this equipment stops now, which
zone on which floor leaves the comfort range, and when?"** and **"to maintain this equipment, what must be shut off,
and in what order?"**

### 1.2 Why it has to be a 3D twin — the difference from an existing BAS

Equipment monitoring in an office building is handled by BAS (Building Automation System) graphic screens,
and those alone are enough to know "what is in alarm". BimTwin additionally solves three things.

1. **Combining spatial context.** It shows at once on which floor and in which zone's ceiling void the alarming fan sits,
   and which valves, dampers and distribution panels are attached around it. On a night or weekend shift worked alone, or
   when responding to a tenant complaint, the "time spent finding the place on site" goes down. BAS graphics are system
   diagrams, and a system diagram has no "where in the ceiling".
2. **Topology-based propagation calculation.** With BAS graphics a person follows the drawings and infers the impact.
   BimTwin calculates it automatically along the connectivity graph extracted from the BIM (4,178 edges).
   This is the point that separates a Digital Twin from a plain 3D viewer.
3. **Automatic derivation of the isolation plan.** It derives the combination of valves and dampers subject to LOTO by a
   graph cut, and also presents the equipment that is cut off as a side effect. This reduces the risk of omissions in a
   manually written isolation procedure.

### 1.3 Target users

| Persona | Role | Main scenario | Core need |
|---|---|---|---|
| **Control room duty operator** (shift work) | Stationed in the disaster-prevention control centre, first response to alarms | S1 monitoring and alarms | Grasp location, system and impact within 3 seconds of an alarm appearing |
| **Facility management engineer** | Equipment reliability, failure cause analysis | S2 impact tracing, S4 energy | Tracing shutdown cascades, performance trends |
| **Maintenance technician** (including contractors) | Carrying out PM and BM work | S3 isolation and maintenance | An accurate list and order of isolation valves |
| **Building operations manager** | Decisions on equipment investment and energy cost | S4 energy | kW per system, abnormal consumption |
| **Tenant liaison** | Receiving and answering complaints | S1, S2 | An immediate answer to "which zone on which floor is affected" |
| **BIM manager** | Keeping the model current | Import | The path by which Revit changes reach the twin |

### 1.4 Success criteria (v1 release decision)

| Metric | Target |
|---|---|
| Model load time | Initial display of the whole-building model **≤ 5 s** (local, no cache) |
| Render performance | Whole view **≥ 50 fps** (RTX 3060 class, 1920×1080) |
| Asset selection response | Click → property and tag panel shown **≤ 200 ms** |
| Telemetry latency | Adapter receipt → 3D colour update **≤ 1 s** |
| Impact calculation | Propagation computed from any equipment **≤ 500 ms** |
| Isolation plan calculation | Isolation device set computed **≤ 1 s**, **agreement ≥ 90%** with a manually written procedure |
| Import reproducibility | Asset IDs **100% stable** when the same .rvt is re-imported (if IDs move, the history is broken) |

> **What "whole-building model" and "whole view" mean.** When these criteria were written there was one model.
> Now there are three documents (MEP, architectural, structural) and 33 geometry sets, so both can be read two ways —
> the state the viewer **opens in** (1F × 3 disciplines), or the state where the user has **switched on every** checkbox.
> The criterion applies to the **opening state**. Switching everything on is a user action, not the initial load;
> progress is shown (FR-5.10), and performance diverges at that point: 218 fps by default / 29 fps with everything on
> ([FRD §11.2](FRD.md)). Raising the everything-on state to 50 fps is not a v1 release criterion but
> the next work item.

---

## 2. Domain — what this building is

Every figure in this section is measured from `mep_all_v5.json`. None is an estimate, and none is
borrowed from another building type.

### 2.1 Vertical layout of the building

```
 ┌────────────────────────────────────────────────────────────────────────────┐
 │ RF   Roof        Exhaust fans, vent terminals, pipe risers             308 │
 ├────────────────────────────────────────────────────────────────────────────┤
 │ PHF  Penthouse   ★ All 14 VRF outdoor units ★                           38 │
 ├────────────────────────────────────────────────────────────────────────────┤
 │ 7F               Office floor — 11 indoor units, 6 HRVs                322 │
 │ 6F               Office floor — 11 indoor units, 6 HRVs                 66 │
 │ 5F               Office floor — 11 indoor units, 3 distribution panels 574 │
 │ 4F               Office floor — 11 indoor units                         67 │
 │ 3F               Office floor — 11 indoor units                         71 │
 │ 2F               Densest floor — 869 pipes, 11 indoor units           1834 │
 │ 1F               Main entrance floor — water supply pump, fire pump    949 │
 ├────────────────────────────────────────────────────────────────────────────┤
 │ PIT  Underground pit  17 drain sumps, horizontal runs                   68 │
 └────────────────────────────────────────────────────────────────────────────┘
                                                        No level assigned 127
```

There are two decisive differences from a FAB.

**No floor concentrates a single point of failure.** The heat source is distributed across the 14 VRF outdoor
units in the penthouse, and each outdoor unit feeds only the indoor units of its own zone. One outdoor unit stopping
loses **only its own zone**, not the whole building.

**That is why there is no redundancy.** Outdoor units cannot stand in for each other — their refrigerant circuits are
physically separate. The central operating question changes from the FAB's *"is the redundancy alive right now?"*
to *"if this stops, which zone holds out, and for how long?"* This difference is why
`model._POOLED` is empty and why isolation admissibility returns "redundancy cannot be assessed"
(§3 S3).

### 2.2 System classification — exactly as Revit declares it

| Code | Label | Revit `systemClassification` | Assets | Medium |
|---|---|---|---|---|
| `SA` | Supply air | `공급 공기` (Supply Air) | 1,137 | SA |
| `SAN` | Sanitary drainage | `위생` (Sanitary) | 976 | DRAIN |
| `HYD` | Chilled/hot water | `순환수 공급` (Hydronic Supply) | 830 | HYD |
| `EA` | Exhaust | `배기` (Exhaust Air) | 561 | EA |
| `DCW` | Water supply | `주택용 냉수` (Domestic Cold Water) | 367 | DCW |
| `VENT` | Vent | `통기` (Vent) | 126 | VENT |
| `RA` | Return air | `순환 공기` (Return Air) | 100 | RA |
| `FP` | Fire protection | `습식 화재 방지` (Fire Protection Wet) | 72 | FP |
| `PWR` | Power | `전력` (Power) · `케이블 트레이 전선관` (Cable Tray Conduit) | 43 | PWR 8 / TRAY 35 |
| — | Unmapped | (empty) 197 · `정의되지 않음` (Undefined) 15 | 212 | — |

Only `PWR` takes two Revit classifications under one code. Both are power and operationally the same system, and
the distinction is kept in `medium` (`PWR` distribution panels / `TRAY` trays and conduits). The **one label per
code** principle exists to stop the legend from quietly splitting.

The 212 assets whose `systemClassification` is empty are not mapped; they are **left unmapped and
reported.** Fitting them in by guesswork would make impact tracing follow edges that have no basis.

### 2.3 System 1 — HVAC (SA · RA · EA · HYD)

```
 [PHF penthouse]      VRF outdoor units ×14  (22.4 / 45 / 50 / 67 / 73 kW)
                             │  Refrigerant circuits — separate per outdoor unit, not interchangeable
                             ▼
 [Each office floor]  VRF indoor units ×74  (11 per floor, 8 on 1F)
                             │
                             └── Indoor unit supply air temperature TE ──> the only measuring point for comfort
 [Each office floor]  Heat recovery ventilators ×40  outdoor air intake + exhaust heat recovery (supply air 23 °C / efficiency 68%)
 [Each floor, roof]   Fans ×33      21 fans with silencer box + 12 ceiling ventilation fans
 [Each office floor]  61 supply air outlets · 62 return air inlets · 139 chambers/plenums
```

**Main equipment and operating parameters** (actual settings in `backend/tags.py`)

| Equipment | Key measured tags | Normal range | Alarm limits |
|---|---|---|---|
| VRF outdoor unit | Run status, load factor %, power consumption, condensing temperature | Condensing 45 °C, load 65% | Condensing hi 58 / hi-hi 63 °C, load hi 98 / hi-hi 105% |
| VRF indoor unit | Run status, **supply air temperature**, setpoint temperature | **22 °C**, setpoint 22 (16–28) | lo-lo 18 / lo 20 / **hi 24** / hi-hi 26 °C |
| Heat recovery ventilator | Run, supply air temperature, air flow, heat recovery efficiency | 23 °C, 68% | Supply air 20.5–25.5 °C, efficiency lo 52% |
| Fan | Run, operating frequency, air flow, duct static pressure | Static pressure 250 Pa | Air flow lo 55% / lo-lo 30%, static pressure lo 140 / lo-lo 80 Pa |
| Outlets and inlets | Air flow | 420 m³/h | lo 220 m³/h |

> **Why the indoor unit supply air temperature is the centre of the thresholds** — this model has **no room temperature
> sensors.** Room objects are outside the MEP extraction scope, and there are no occupancy sensors either. So
> the measuring point closest to the occupied space is the indoor unit supply air temperature, and it stands in for
> "is this floor comfortable right now?" `forecast.ride_through` reads this tag's `hi` (24 °C) as
> the end condition of the time limit — that is, **this one value determines every impact time limit.**
> Room temperature and occupancy are declared as unmeasurable items and are returned by `GET /meta` together with the reason.

> **Why a fan stopping is not P1** — the previous edition classified loss of exhaust as a personnel safety
> event (based on FAB acid exhaust). That would make all 33 fans in this building P1 and also
> **non-shelvable**, so during a filter change a P1 alarm would appear that nobody could silence. The
> fans in this model are only fans with silencer boxes and ceiling ventilation fans — there is no smoke exhaust fan, no
> stairwell pressurisation fan and no car park CO exhaust fan. Loss of ventilation is **a service event, and P2**. In a
> building that has smoke control or pressurisation equipment, raising only that equipment to `safety` is the right approach.

### 2.4 System 2 — water supply, sanitary drainage and vent (DCW · SAN · VENT)

```
 Incoming main → [direct mains / boosted] ──> [1F booster water supply pump ×1] ──> sanitary fixtures on each floor
                                      discharge pressure 350 kPa (lo 240 / lo-lo 160)
 Sanitary fixtures on each floor ──> horizontal drain runs ──> [PIT drain sumps ×17] ──> outlet
 Each floor ──────────> vent pipes ──────────> RF vent terminals (atmosphere)
```

| Equipment | Key tags | Normal range | Alarm limits |
|---|---|---|---|
| Booster water supply pump | Run, operating frequency, **discharge pressure**, flow, power consumption | 350 kPa, 45 Hz | Pressure lo 240 / lo-lo 160 kPa |
| Drain sump | Level % | 35% | hi 80 / hi-hi 92% |

The 17 drain sumps are 12 waste water · 4 storm water · 1 soil water. The level high limit is the only
leading indicator of flooding and, unlike a pump stop, it is **not tied to run status**
(`driven_by_status=False`) — the level keeps rising even when the equipment has stopped.

The 126 assets of the vent system have **no measuring points.** Venting exists for pressure equalisation and no
sensors are fitted. It exists in the twin only as topology, and appears in an isolation plan as a collateral
effect of isolating sanitary drainage.

### 2.5 System 3 — fire protection (FP)

| Equipment | Quantity | Key tags | Normal | Alarm limits |
|---|---|---|---|---|
| Fire pump | 1 | Run status, **pipe pressure** | Stopped, 700 kPa | Pressure lo 550 / lo-lo 450 kPa |
| Indoor fire hydrant | 4 | — | — | — |
| Fire damper | 3 | — (no measuring point) | — | — |

**This is the only system in this building classified as `safety`.** The fire protection piping is normally kept
pressurised, and losing that pressure is the alarm — the pressure is monitored even while the pump is
stopped (`driven_by_status=False`). A fire pump start is a fire event, so
stopped is normal and running is abnormal.

In the previous edition the four indoor fire hydrants (one each on 1F, 2F, 5F and 7F) **matched no rule and were
left without a role.** They were recovered by adding the rule `屋内消火栓 → fire_hydrant` to `office_mapping.toml`.
There are no sprinklers in this model.

### 2.6 System 4 — power (PWR)

```
 (outside the model) incoming supply, transformer ──> [distribution panels ×8]  1F 2 · 2F 3 · 5F 3
                                                         │  bus voltage 220 V · load current 62 A · active power 21 kW
                                                         └──> 2 terminal boards · 1 control panel · 32 trays and conduits
```

| Equipment | Key tags | Normal | Alarm limits |
|---|---|---|---|
| Distribution panel | Bus voltage V, load current A, active power kW | 220 V, 62 A, 21 kW | Voltage lo 198 / lo-lo 176 / hi 242, current hi 120 / hi-hi 145 A |

> **The electrical topology is not in the BIM — this is the largest gap in this twin.**
> Measurement shows only 1 electrical circuit and 12 pieces of electrical equipment. On 2026-11-21 extraction of circuit
> member IDs was added to the bridge, but the model has one circuit, so there is nothing to extract.
>
> The result: **when the real cause of "the fan stopped" is an upstream breaker operating, impact tracing does not
> reach the root cause and stops at the symptom.** The eight distribution panels have an empty
> `systemClassification` and are among the 212 unmapped assets, and in the energy summary
> **170 kW (54% of the 313 kW total) is counted as "unmapped — electrical system gap".** It is not
> hidden; it is shown under that name.
>
> The `[[source]]` rule `PWR/distribution_panel` is left in place on purpose so that every import
> exposes this gap as an `unmatchedRules` warning. Closing it requires supplying the electrical feeder relationships
> in a separate table, not from the BIM.

One interesting measurement: **8 of the 33 fans are in the `PWR` system**
(two each on 3F–6F). These eight have the `systemClassification` `정의되지 않음,전력` (Undefined, Power) and
a **connection degree of 0** — their ducts are not connected, so there is no basis for placing them in an air system,
and power is the only declared classification left. This is not a wrong classification; it is **a connectivity gap in
the model showing up as a system classification**, and impact and isolation calculations do not hold for these eight.

### 2.7 What this building does not have

These are things an operator would naturally expect but this twin cannot produce. They are not hidden; they are
published with reasons in `unsupportedMeasurements` of `GET /meta`.

| Missing | Reason |
|---|---|
| Per-room temperature and occupancy | Room objects were obtained from the architectural model, but **there are no temperature or occupancy sensors**. The indoor unit supply air temperature stands in for comfort |
| Outdoor air temperature and humidity | No outdoor air measuring point in the model. Consumption cannot be weather-corrected when comparing periods |
| Zone CO₂ | Demand controlled ventilation (DCV) sensors are not in the design |
| Hot water supply | No hot water system in the model |
| Lighting and socket metering | Only active power per distribution panel. There is no sub-metering per circuit |
| Incoming power factor, UPS, emergency generator | The incoming power equipment is outside the model scope |
| Lifts | No lift system in the MEP model |
| **Measured** annual EUI (kWh/m²·yr) | The gross floor area is available (architectural model, 6,015.87 m²) but **there is no year of metered consumption**. Only the current power density in W/m² and an annualised **upper bound** are provided |
| Pump efficiency | Only discharge pressure is measured and there is no suction-side measurement, so the head is unknown. There is also only one pump |
| Redundancy margin | No standby units are declared in the design (§2.1) |

---

### 2.8 Three models — one building, three documents

Buildings are usually designed split by discipline, and so is this one. Each of the three `.rvt` files has
its own revisions, its own level names and its own ElementId space. The only thing they share is **coordinates**
— enough to draw them on one screen, and far short of what is needed to merge the data.

| | Document | Role | Assets/elements | ElementId range |
|---|---|---|---|---|
| MEP | `0_サンプル設備` | **Registry** | 4,424 assets | 17,293,308 … 19,291,491 |
| ARC | `2_サンプル意匠` | Reference | 6,327 elements + 113 rooms | 52,624,784 … 56,244,099 |
| STR | `1_サンプル構造` | Reference | 2,080 elements | 4,378,121 … 4,801,457 |

**There is only one registry, and the build refuses more than one.** This is structural, not aesthetic:
tag numbers are assigned in uid sort order (`build.py`), so if even one more asset entered the registry,
**every tag number after it would shift**, and the alarm history and the tags operators have memorised would all
be misaligned. Architectural and structural elements **can be selected, identified and filtered** but do not take part
in impact, isolation, energy or alarms — a wall has no connectors, no system and no measuring points.

**Level names differ from model to model.** `1F` in the MEP model is `1FL` in the architectural model, and the pit is
`PIT` and `ピット`. The only thing that can be matched is **elevation**, and that is `data/geometry/_bands.json`
— a building-wide shared band table derived from the median of the per-level bounding boxes of the MEP assets; all
three models are cut with the same table.

**An ElementId is unique only within a document.** Measurement shows the three ranges do not overlap, but that is
a coincidence of these models and not a guarantee by design, so every build computes the intersection and **refuses**
if it is not empty. Merging with an overlap would turn different elements of two documents into one entry in the
registry, and since the viewer draws only **one set** per element, the geometry of one model would silently
disappear — with nothing wrong visible on screen.

**Geometry is not merged into one file.** The viewer loads several GLBs into one scene, so the scene
graph is the merge. Each model outputs its own GLB and the viewer combines them.

---

## 3. Operations management scenarios

Each scenario is described in the order **trigger → screen flow → what the system calculates → the conclusion the
operator reaches**. The examples below are all **responses from the backend that is actually running**.

### S1. Real-time monitoring and alarms

**Trigger** — Always on. Permanently displayed on the control room monitor.

**Screen flow**
1. At start-up: 3D view of the whole building + level and system filters on the left + alarm panel on the right.
2. Equipment is shown in status colours: normal (neutral grey) / running (blue) / alarm (yellow) / trip (red) /
   under maintenance (hatch pattern) / bad measurement quality (dashed outline).
3. An alarm occurs → it is inserted at the top of the right panel + the equipment pulses in 3D +
   a button offers to move the camera.
4. Click an alarm → the camera flies to the equipment + a tag trend chart at the bottom + the property panel.
5. Operator: acknowledge (Ack) / shelve temporarily (Shelve, reason required) / create a work order.

**What the system calculates**
- Tag value → threshold comparison → alarm state machine (normal → raised → acknowledged → cleared)
- Automatic alarm priority classification:
  - **P1** — service interruption or safety. The low pressure limit of a `safety` consequence (fire protection piping),
    and **hi-hi / lo-lo** of a `service` consequence (indoor unit supply air 26 °C / 18 °C, condensing 63 °C,
    distribution panel voltage 176 V, drain sump level 92%)
  - **P2** — degraded performance, caution. hi / lo of a `service` consequence, and equipment stop or trip
    (fan stopped = loss of ventilation, low air flow or static pressure, distribution panel voltage 198 V)
  - **P3** — advisory. Everything with an `advisory` consequence (falling heat recovery efficiency, rising power
    consumption trend), and bad measurement quality on non-safety tags
- **Deadband** — an alarm does not clear merely by coming back across the threshold; the value must come a further 2% of
  span inside. This stops a value sitting on the threshold from making the alarm flicker.
- **Alarm flood suppression** — alarms derived from one root cause are grouped and shown as 1 representative alarm +
  N derived alarms. When one fan stops, run status, air flow and duct static pressure alarms are raised at
  the same time, and without suppression the panel becomes useless.
- **Shelving restriction** — tags with a `safety` consequence (fire protection system) cannot be shelved. Shelving
  requires a reason and an expiry time and follows the ISA-18.2 shelving model.

**The conclusion the operator reaches** — "the single most urgent thing right now" is at the top of the panel, and the
operator knows which floor it is on and where.

### S2. Failure impact tracing ★ the key differentiating feature

**Trigger** — automatic when an alarm occurs, or the operator selects any equipment and runs "impact analysis"
(including what-if scenarios).

**Real example: VRF outdoor unit `PHF-ODU-003` trips** (`GET /forecast` response)

```
 [Cause] PHF-ODU-003 trip — penthouse, nameplate 45.0 kW, current output 29.9 kW
   │
   ├─ Direct impact: the 4 indoor units it serves lose their cooling supply
   │
   ├─ Redundancy state: 0 standby units — this building declares no standby units
   │    └─ Restart time 180 s (anti-short-cycle + oil pressure build-up) [assumed value D-4]
   │
   ├─ Estimated served zone: 29.9 kW ÷ 0.10 kW/m² = 450 m²  [assumed value D-4]
   │    └─ Effective heat capacity 450 m² × 150 kJ/m²K = 67,500 kJ/K  [assumed value D-4]
   │
   └─ Time limit: the terminal with the least margin = 2F-IDU-008-TE
        now 22.1 °C  →  limit 24.0 °C  →  margin 1.9 K    [measured]
        67,500 kJ/K × 1.9 K ÷ 29.9 kW = 4,288 s

   Verdict: "There is no standby unit. If it is not restored within 71.5 minutes, the limit is exceeded."
```

**What the system calculates**
1. **Topology graph traversal** — BFS from the failed asset. Edges are extracted from Revit connectors.
   Direction is used only where `Connector.Direction` declares it (25.9% overall, with large variation between systems)
   and is **never guessed.** In a system with 0% direction data the downstream/upstream buttons are
   disabled — a button that does nothing is worse than no button.
2. **Redundancy assessment** — no standby group is declared, so the answer is **always "0 standby units"**.
   That is the fact, and inventing margin would be wrong in the direction where the falsehood reassures.
3. **Ride-through time calculation** — heat capacity × temperature margin ÷ lost output. The output in the denominator
   and the temperature margin in the numerator are **measured**; the heat capacity and the served area are **assumed (D-4)**.
   The API returns `basis: "assumed"` together with the basis of each assumption, and the UI shows them as they are.
4. **Prediction of the time the threshold is reached** — first-order extrapolation of the trend. If the coefficient of
   determination R² < 0.5, **no time limit is reported** — that would be extracting a time limit from noise.
5. **Classification of affected assets** — severe / caution / minor.

**The conclusion the operator reaches** — "if this outdoor unit is not restored within 71.5 minutes, the east side of
the second floor leaves the comfort range." In other words, **an action and a time limit** come out. That it is
"71.5 minutes" and not the FAB's "3 minutes 30 seconds" is not because the vocabulary was changed but **because the
indoor unit tolerance is ±2 K, not ±0.5 K**. This building really does hold out that much longer.

### S3. Maintenance and isolation planning (LOTO)

**Trigger** — the maintenance technician selects the target equipment and chooses "generate isolation plan".

**Real example: maintenance of booster water supply pump `1F-P-001`** (`POST /isolation` response)

```
 Target: 1F-P-001  booster water supply pump · DCW water supply · 1F
 Method: boundary_walk (boundary search)

 ■ Isolation set
   Fluid shut-off  1. 1F-V-002  gate valve  close (normally open)
                   2. 1F-V-003  gate valve  close (normally open)

 ■ Collateral loss (collateral)
   14 assets — 0 of them have measured tags

 ■ Admissibility verdict: conditional (conditional)
   ⚠ Source not designated — no source is designated for this system, so 'what from' it is to be
     separated is undefined. All the nearest shut-off devices are listed, and there is no guarantee
     that this is the minimum set — more may be closed than necessary.
   ⚠ Redundancy cannot be assessed — no standby units are declared in the design of this building.
     There is no basis for judging whether this isolation reduces standby margin. This does not
     mean there is no impact.
   ⚠ Includes running equipment — 1F-P-001 is running.

 ■ Restoration in reverse order
   1. Open 1F-V-003  →  2. Open 1F-V-002
```

**What the system calculates**
1. **Isolation set** — for a system with a designated source, a **minimum cut** (device-restricted vertex-split
   max-flow/min-cut) is used; for a system without a source, a **boundary search**. Which
   method was used is returned in `method`, and for a boundary search "no minimum guarantee" is shown
   with it. If both were presented with the same face, the operator would read an over-isolation as a minimum isolation.
2. **Collateral loss calculation** — the list of assets cut off along with the isolation. Assets with measured tags
   and assets without are counted separately — the difference is whether what gets cut off is visible.
3. **Admissibility check** — whether a source is designated, redundancy margin, run status, active alarms, schedule
   conflicts. **The redundancy check returns "cannot be assessed", not "pass"** — returning a pass when the standby
   group is empty would be saying that margin exists when it does not.
4. **Sequence generation** — energy isolation → fluid isolation → residual pressure release. Restoration is in reverse order.

**The conclusion the operator reaches** — the isolation list and order, and an answer to "can it be done now?"
If the answer comes with caveats, the caveats too.

> **Safety boundary (important)** — BimTwin's isolation plan is **a decision-support tool and does not replace the
> legally required LOTO procedure.** The results must always be verified on site by a qualified worker,
> and the system does not control equipment directly (§4.3).

### S4. Energy efficiency management

**Trigger** — monthly reporting, or when abnormal consumption is detected.

**Screen flow** — stacked kW chart per system, kW and kWh ranking per equipment, list of degradation against baseline,
list of unmeasurable items.

**Real example** (`GET /energy`, 96 metered pieces of equipment)

```
 Total 312.7 kW
   Unmapped (electrical system gap)  169.7 kW  54%   8 distribution panels
   HYD chilled/hot water             122.0 kW  39%   14 VRF outdoor units
   EA  exhaust                         9.2 kW   3%   40 heat recovery ventilators + 21 fans
   PWR power                           4.9 kW   2%   8 fans (not connected, §2.6)
   SA  supply air                      3.5 kW   1%   4 fans
   DCW water supply                    3.4 kW   1%   1 booster water supply pump
```

**What the system calculates**
- kW and kWh per system and per equipment
- VRF outdoor unit COP = cooling output ÷ power consumption. The nameplate is the **cooling capacity**, not the power
  consumption — reading the nameplate as power consumption gives a COP of 1.0, i.e. an electric heater. That is what
  actually came out the first time S4 was run, which is why input power is derived as output ÷ COP.
- **Degradation assessment** — an 8% deviation from **each piece of equipment's own exponential baseline**, not the
  manufacturer's design curve. That is, it answers "is it getting steadily worse?" and does not answer "is it worse than
  it originally was?" (the design curve is open item D-4). Baseline learning stops while in a fault state, which prevents
  an old fault from setting into the new normal.
- **Energy intensity** — the power density in W/m² is measured. Annual EUI is given only as a `measured: false` upper bound
- **Declaration of unmeasurable items** — measured annual EUI, outdoor air correction, pump efficiency (§2.7)

**The conclusion the operator reaches** — "the power consumption of outdoor unit No. 3 has worsened by 11% against
baseline → consider cleaning the condenser", and the structural fact that **"54% of the power is counted as unmapped →
without an electrical feeder table, half of the energy analysis is a black box"**.

---

## 4. Scope

### 4.1 Included in v1

| Area | Content |
|---|---|
| Import | Revit 2027 → extraction of elements, parameters and MEP system topology through the bridge, GLB conversion (via blender-worker), generation of the asset registry |
| Processing | Building the asset and topology graph, mapping Revit `systemClassification` → system codes, tag binding |
| 3D | GLB loading, asset selection and highlighting, status colours, filters by level and system, section and see-through views, camera fly-to |
| Dashboard | Alarm panel, tag trends, system tree, property panel, system schematic (2D) |
| Telemetry | Physics-based simulator (9 systems), adapter interface, SSE push |
| Scenarios | S1 monitoring and alarms, S2 impact tracing, S3 isolation planning, S4 energy |

### 4.2 Excluded from v1 (explicit non-scope)

- **Equipment control, start and stop commands** — read-only. (§4.3)
- Integration with a real BAS/BEMS — only the adapter interface is provided; the actual connection is a separate task
- Detailed CFD or 1D fluid analysis — impact prediction is a first-order balance approximation
- Mobile and AR/VR clients
- Multiple buildings and tenant separation
- User permission scheme — v1 has a single role. A mandatory addition before going into operation
- Two-way integration with a CMMS (maintenance history system) — only as far as creating a work order
- Occupancy — occupancy sensors are not in the design. Rooms and areas were **obtained from the architectural model** (§2.7)
- Electrical feeder topology — not in the BIM (§2.6). Supplying a separate table is a precondition

### 4.3 Safety and liability boundary (non-negotiable)

> BimTwin is a **read-only monitoring and analysis system**. It does not write control signals to equipment.
>
> Rationale: malfunction of building equipment leads directly to occupant safety problems and interruption of tenants' business. The fire protection system in particular is life-safety equipment; control authority must rest with verified fire alarm control panels, PLCs and hard-wired interlocks, and a web application must not insert itself into that path. The isolation plans and impact analyses of this system are **information that supports human judgement** and are not classified as a safety function (SIF).
>
> If control functions are required in the future, a separate safety-rated design and verification (IEC 61511 and similar) must come first, and that is beyond the scope of this PRD.

---

## 5. Technical direction

### 5.1 Overall pipeline

```
 ① Import                    ② Processing                          ③ Presentation
 ┌────────────────┐          ┌────────────────────────────────┐    ┌────────────────────┐
 │ Revit 2027     │          │ FastAPI backend                │    │ React + three.js   │
 │  ├ TCP bridge  │─────────>│  ├ Asset registry              │<──>│  ├ 3D viewer       │
 │  │ elem./param.│   JSON   │  ├ Topology graph              │ WS │  ├ Alarm panel     │
 │  │ system topo.│          │  ├ Tag binding                 │ SSE│  ├ Trend chart     │
 │  └ FBX/glTF    │─────────>│  ├ Alarm engine                │    │  ├ Impact panel    │
 └────────────────┘ geometry │  ├ Impact/isolation algorithms │    │  └ Isolation panel │
         │                   │  └ Telemetry simulator         │    └────────────────────┘
         ▼                   └────────────────────────────────┘
 ┌────────────────┐                          ▲
 │ blender-worker │                          │ adapter (future OPC-UA/MQTT)
 │ convert/QA/LOD │───> glTF ────────────────┘
 └────────────────┘    (Draco/meshopt)
```

**Reuse of blender-worker** — the headless Blender batch service already built in this repository is used as is for the geometry processing stage. `convert` performs FBX→glTF, `inspect` performs geometry QA (non-manifold geometry, missing materials, excessive polygons), and `script` performs LOD generation, instancing preparation and coordinate system normalisation. It is an asset that can be reused without new development.

### 5.2 WebGL technology selection

| Candidate | Advantages | Disadvantages | Verdict |
|---|---|---|---|
| **three.js + react-three-fiber** | Largest ecosystem, mature glTF/Draco/KTX2 loaders, freedom in instancing and post-processing, declarative coupling with React state | Engine features have to be assembled by hand | **Adopted** |
| Babylon.js | Rich built-in engine features (inspector, physics), TS-friendly | Relatively thin React ecosystem, cost of coupling with the dashboard | Not adopted |
| Autodesk APS Viewer | Revit-native, no conversion needed, properties automatic | Cloud dependency and licence cost, limited freedom in overlays and render control, conflicts with an isolated building operations network | Not adopted |
| Cesium | Strong in geospatial | Excessive for the interior of a single building | Not adopted |

**Rationale for adopting three.js** — the value of this system lies not in 3D itself but in **the combination of 3D and operating data**. The status colours of thousands of assets have to be updated every second, and selection, highlighting and sections have to be synchronised with the dashboard state. This requires fine control over the render loop, and r3f's declarative model meshes most naturally with a React dashboard. In addition, a building operations network (the BAS network) is normally run separately from external networks, so a cloud viewer (APS) is structurally unsuitable.

**Performance strategy** (MEP model → GLB with **5,375 nodes / 4,933 elements / 4,297 matched to assets**.
The node count and the element count are **not the same** — an assembled stair or railing has tens to a hundred
meshes under one ElementId, and all of them have to be drawn for the stair to look like a stair)
- glTF + **meshopt/Draco** compression, textures in **KTX2/BasisU**
- **InstancedMesh** for repeated elements such as pipes, ducts and hangers
- Distance-based **LOD** (pre-generated by a blender-worker `script` job)
- **Per-level split loading** — the GLB of each model is split into 11 per-level sets (10 bands + 1 whole), **33 sets** across the three models. A riser pipe appears in the set of every level it passes through, and this is intended — set membership follows the level band the element physically occupies, not Revit's level property. De-duplication happens only **between sets**
- Status colours are handled by **instance attribute/texture updates** (re-creating materials is forbidden)
- Asset selection uses GPU picking or BVH raycasting (`three-mesh-bvh`)

### 5.3 Asset ID and tag rules (proposed values while D-3 is undecided)

**Asset ID** — Revit's **UniqueId (GUID)** is used as the persistent key. ElementId is not used because it changes when the model is reworked. This is the only way to satisfy the "IDs 100% stable on re-import" requirement of §1.4.

**Asset tag** — `{level}-{equipment code}-{number}`. A measuring point appends a suffix to it:
`{asset tag}-{measurement type}`. A system segment is **not included** — one asset can belong to several
systems (the 40 heat recovery ventilators declare both supply air and exhaust), and in that case
a tag that asserted a system would be false. The system is in `system` on the asset record.

```
 PHF-ODU-003        Penthouse VRF outdoor unit No. 3
 PHF-ODU-003-TE     ↳ condensing temperature
 2F-IDU-008-TE      2F VRF indoor unit No. 8, supply air temperature
 1F-P-001-PT        1F booster water supply pump, discharge pressure
 1F-PF-001-PT       1F fire pump, pipe pressure
 5F-PNL-003-EV      5F distribution panel No. 3, bus voltage
 1F-V-002-ZS        1F gate valve No. 2, opening
```

Equipment codes (measured distribution, 25 codes in total): `CB` chamber/plenum 139 · `AT` outlets and inlets 123 ·
`IDU` VRF indoor unit 74 · `HRV` heat recovery ventilator 40 · `FAN` fan 33 · `V` gate valve 24 ·
`PIT` drain sump 17 · `ODU` VRF outdoor unit 14 · `VD` volume damper 12 · `PNL` distribution panel 8 ·
`FH` indoor fire hydrant 4 · `FJ` ball joint 4 · `FD` fire damper 3 · `CV` check valve 2 ·
`CD` backdraft damper 2 · `CO` cleanout 2 · `TB` terminal board 2 · `P` water supply pump 1 ·
`PF` fire pump 1 · `CP` control panel 1. Assets that match no rule receive the fallback `PIPE` (pipe and duct
curve elements) / `EQ` (other equipment) / `XX`.

Measurement types: `XS` run status · `TE` temperature · `PT` pressure · `FT` flow · `SI` operating frequency ·
`YQ` efficiency / load factor · `JT` power · `EV` voltage · `EI` current · `ZS` opening · `LT` level ·
`SP` setpoint

> **If an equipment code changes, every tag changes.** In the switch to the office building, `CH` (chiller) became
> `ODU` and `TU` became `IDU`, and as a result `PHF-CH-014` became `PHF-ODU-014`.
> A tag is the join key of the operating history, so once a real operating tag scheme (D-3) is available, **it takes
> precedence** and this rule is discarded.

### 5.4 Data model summary

The detailed schema is described in `ARCHITECTURE.md`. In summary, the core entities are:

- **Asset** — `uid`(Revit UniqueId), `tag`, `system` / `systemLabel` / `systemCodes[]`,
  `medium`, `discipline`, `role` / `roleLabel`, `equipmentCode`, `level`, `location`,
  `boundingBox`, `geometrySets[]`, `degree`, `component`, `isSource`, `sourceCount`
- **TopologyEdge** — `from`, `to`, `medium`(SA/RA/EA/HYD/DCW/DRAIN/VENT/FP/PWR/TRAY),
  `directed`, `source`(Revit connector / heat recovery ventilator propagation / inferred)
- **IsolationDevice** — the 44 valve and damper assets that can isolate. `normallyOpen`
- **TagBinding** — `tag` → `assetUid`, `unit`, `range`, `thresholds{hi_hi, hi, lo, lo_lo}`,
  `consequence`(service / safety / redundancy / advisory), `drivenByStatus`
- **Alarm** — `tag`, `state`, `priority`, `raisedAt`, `ackBy`, `shelve{reason, until}`,
  `rootCauseAlarmId`

**This building has no RedundancyGroup.** The entity and the API (`GET /groups`) remain
but are empty, and the response states explicitly that an empty list means **"redundancy does not
exist"**, not "redundancy is healthy". When a model with declared standby units arrives, it is filled in as is.

**There is no Buffer (tank volume) either.** Ride-through is calculated from **zone
heat capacity**, not storage tank volume (§3 S2) — this building has neither a thermal storage tank nor a UPW tank,
and what holds out is the structure, not water.

---

## 6. Phased roadmap

| Phase | Content | Status |
|---|---|---|
| **0** | Obtain a Revit 2027 bridge | **Done** — own add-in, 9 commands, `test-bridge.ps1` passes |
| **1** | Import pipeline | **Done** — asset registry + topology graph, FBX→GLB, level split into **33 sets** (3 models), quality report |
| **2** | Domain model + tag binding | **Done** — `office_mapping.toml` with 9 systems, tag generation, thresholds. Redundancy groups are **empty** (§5.4) |
| **3** | Backend + telemetry simulator | **Done** — FastAPI, 810 tags, SSE, alarm engine (including deadband and shelving) |
| **4** | 3D viewer | **Done** — three.js/r3f, selection, status colours, level and system filters |
| **5** | Dashboard — S1 monitoring and alarms | **Done** — alarm panel, trends, system tree, property panel, correlation suppression |
| **6** | S2 impact tracing | **Done** — graph traversal, ride-through, threshold-reach prediction. The redundancy assessment returns "cannot be assessed" |
| **7** | S3 isolation planning | **Done** — minimum cut + boundary search, collateral loss, admissibility check, sequence generation |
| **8** | S4 energy | **Done** — kW aggregation per system, degradation against own baseline, declaration of unmeasurable items |
| **9** | Integration verification | **In progress** — measuring the §1.4 success criteria and scenario rehearsals |

The single source for implementation status is [STATUS.md](STATUS.md), and the degree to which each requirement is met
is in [FRD.md](FRD.md). This table shows only the phase boundaries.

---

## 7. Main risks

| Risk | Impact | Status and response |
|---|---|---|
| **Electrical system topology is not in the BIM** | S2 root-cause tracing is not possible. 54% of energy is unmapped | **Present, unresolved.** 1 circuit measured. Extraction of circuit member IDs was added to the bridge, but there are no circuits to extract. The electrical feeder relationships must be supplied in a separate table (§2.6) |
| **Redundancy is not declared** | Isolation admissibility and ride-through verdicts stay at "cannot be assessed" | **Present.** Inserting fake standby units would be wrong in the direction where the falsehood reassures. `_POOLED` is left empty on purpose and the response states that fact (§5.4) |
| ~~Rooms and areas are outside the extraction scope~~ | — | **Resolved.** The architectural model was added to the pipeline, giving 113 rooms and 6,015.87 m² (§2.7) |
| **Revit MEP topology is incomplete** (unconnected connectors, no system assigned) | Lower accuracy of impact tracing | **Mitigated.** A quality report on every import — 602 connected components, 505 singletons, 212 unmapped assets and 8 unconnected fans are all exposed as numbers |
| **Equipment nameplates and performance curves not available (D-4)** | No absolute reference for ride-through and degradation assessment | **Mitigated.** Assumed values are published with `basis` and the UI marks them as "derived from assumptions". Degradation is assessed against the equipment's own baseline, not a design curve |
| Model performance falls short | Performance criteria not met | **Mitigated.** Per-level split loading (33 sets); the default is one level × three disciplines. Instancing and distance LOD have not been started |
| Simulator is unrealistic | Scenario verification is meaningless | **Mitigated.** Constrained by a first-order physical model of each system + the thresholds in the §2 tables. The UI states, however, that it is a simulator and not real measurement |
| ~~The sample model is unrelated to a FAB~~ | — | **Moot** — the target was fixed as an office building (§0.2) |

---

## 8. Summary of open questions

| ID | Question | Decision owner | Blocking |
|---|---|---|---|
| ~~D-1~~ | How to obtain a Revit 2027 bridge | — | **Resolved** — (b) new add-in |
| ~~D-2~~ | Source of the target geometry | — | **Resolved** — this model is the target |
| D-3 | Whether a naming convention for real operating tags exists | User | When going into operation. The §5.3 generation rule is used for now |
| D-4 | Equipment nameplate capacities and manufacturer performance curves | User | The **absolute reference** for ride-through and degradation assessment. It works without them, but an assumption marker is attached |
| ~~D-5~~ | List of affected process tools | — | **Moot** — impact propagation ends at the VRF indoor units, which are in the model |
| ~~D-6~~ | Whether to include rooms and areas in the extraction scope | — | **Resolved** — `bimtwin_export_rooms` gives 113 rooms · 6,015.87 m² |

---

## Appendix A. Glossary

**System codes** (the nine this twin uses — 1:1 from Revit `systemClassification`)

| Code | Original term | Description |
|---|---|---|
| SA | Supply Air | Supply air |
| RA | Return Air | Return air (recirculated air) |
| EA | Exhaust Air | Exhaust |
| HYD | Hydronic | Chilled/hot water (including VRF refrigerant piping) |
| DCW | Domestic Cold Water | Water supply (domestic water) |
| SAN | Sanitary | Sanitary drainage |
| VENT | Vent | Vent |
| FP | Fire Protection | Fire protection (wet) |
| PWR | Power | Power (distribution panels · cable trays and conduits) |

**Equipment and operations terms**

| Abbreviation | Original term | Description |
|---|---|---|
| VRF | Variable Refrigerant Flow | Variable refrigerant flow air conditioning — the heat source type of this building |
| ODU / IDU | Outdoor / Indoor Unit | 14 VRF outdoor units / 74 indoor units |
| HRV | Heat Recovery Ventilator | 40 heat recovery ventilators — outdoor air intake + exhaust heat recovery |
| BAS | Building Automation System | Building automatic control. The existing monitoring layer that this twin complements |
| BEMS | Building Energy Management System | Building energy management |
| EUI | Energy Use Intensity | Energy intensity in kWh/m²·yr. The gross floor area is available (6,015.87 m²); a **measured** annual value needs one year of metered consumption (§2.7) |
| DCV | Demand Controlled Ventilation | Demand controlled ventilation (CO₂-based) — not in this design |
| LOTO | Lock-Out Tag-Out | Energy isolation procedure |
| Ride-through | — | The time the building holds out after loss of supply until a limit is reached |
| COP | Coefficient of Performance | Coefficient of performance |
| DP | Differential Pressure | Differential pressure |
| SIF | Safety Instrumented Function | Safety instrumented function — this system is **not one** (§4.3) |
| ISA-18.2 | — | Alarm management standard. The basis for the shelving and priority model |

**Measurement type suffixes** — `XS` run status · `TE` temperature · `PT` pressure · `FT` flow ·
`SI` operating frequency · `YQ` efficiency / load factor · `JT` power · `EV` voltage · `EI` current ·
`ZS` opening · `LT` level · `SP` setpoint
