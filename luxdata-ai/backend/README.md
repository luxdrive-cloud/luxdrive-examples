# BimTwin Backend — real-time telemetry and alarms (S1)

The backend binds measurement points to the assets of the twin model, generates
their values from physics, and raises alarms after thresholds, priorities and flood suppression.

> **It is read-only.** There are no transactions and no control signals. The reason is
> exactly what PRD §4.3 says: a malfunction of building equipment leads directly to
> occupant safety problems and to interruption of the tenants' work, and fire protection
> in particular is life-safety equipment, so control authority must belong to certified
> fire alarm panels, PLCs and hard-wired interlocks.

```powershell
cd backend
uv venv .venv; uv pip install --python .venv\Scripts\python.exe -e ".[dev]"
.\.venv\Scripts\python.exe -m bimtwin_backend --speedup 6
# http://127.0.0.1:8800  (the viewer reaches it from 5180 through CORS)
```

`--speedup` is the simulation time multiplier. Faults develop over minutes, so
a factor of about 6 is convenient for demos and tests.

---

## The measurement points are not invented

Tags are bound to the **role** of an asset: a pump has status, frequency, discharge
pressure and power, because that is what a pump has. Ratings are read from the places
where the model states them:

```
07061_EHP_ビルマルチ室外機 :: 45.0kW      → PHF-CH-002-JT  rated 45kW, 29.25kW at 65% load
11030_FAN_消音ボックス付送風機 :: #1 1/4_650m3/h → 1F-FAN-xxx-FT  rated 650 m³/h
```

It runs on the real equipment sizes of this building. A 22.4kW unit never draws
45kW.

**810 tags / 347 pieces of equipment** — heat sources 14, heat recovery ventilators 40, fans 33, load terminals 74,
supply and exhaust air terminals 123, isolation valves 24, dampers 12, distribution panels 8, drain pans 17, pumps 2.

### What this model cannot measure (`GET /meta` returns it explicitly)

These are items that an operator naturally expects but for which this model has no basis. Leaving them
out silently would amount to the dashboard saying "the room temperature is normal".

| Measurement | Reason |
|---|---|
| Per-room temperature and occupancy | Rooms are outside the scope of the MEP extract. The supply air temperature of the indoor units is the proxy |
| Outdoor air temperature and humidity | There is no outdoor air measurement point — weather correction of consumption by period is not possible |
| Zone CO₂ | The design has no demand-controlled ventilation (DCV) sensors |
| Domestic hot water | The model has no domestic hot water system |
| Lighting and receptacle circuit metering | Only down to the distribution panel level. The 461 lighting fixtures are not even in the extraction categories |
| Incoming power factor, UPS, emergency generator | The power receiving equipment is outside the model scope. There is also only 1 electrical circuit |
| Elevators | The MEP model has no elevator system |

---

## The simulator — it is not a random walk

Each value is derived from the state of the equipment it belongs to.

- When a pump stops, **discharge pressure and flow go to 0 together**, because they have the same cause.
- Pressure is proportional to the **square** of the speed (affinity laws). Flow is linear.
- When a condenser is blocked, the condensing temperature rises **over minutes**, and the alarms
  come up in the order high → high-high, as real equipment does.

This coupling is what makes flood suppression **testable**. If one fault does not raise several
correlated alarms, there is nothing to suppress.

### Two false alarms that were fixed — both of the same kind

A false P1 in the normal state is the worst defect, because it destroys trust in the panel.

1. **Fire pump pressure.** Applying the affinity laws to the speed of a stopped pump to calculate the pipe pressure
   gave a constant 457 kPa (limit 550). Fire protection piping is pressurised by a jockey pump
   and the water main pressure, and it does not depend on the pump speed. A pressure with `driven_by_status=False`
   is treated as a constant pressure.
2. **Fan speed drift.** The random walk of the speed had no restoring force and wandered between 25 and 58Hz,
   and in the low-speed range flow and static pressure fell below their limits, which raised a P1 on equipment
   that nobody had touched. A fan under control holds its setpoint, so this was changed to mean reversion.

A 90-second soak test confirms 0 alarms in the normal state.

### Fault injection

| Scenario | Description |
|---|---|
| `heat-source-trip` | One VRF outdoor unit trips. There is no spare, so the zone it serves simply loses cooling |
| `condenser-block` | The condensing temperature rises slowly — the best scenario for watching alarms develop in steps |
| `exhaust-fan-fail` | An exhaust fan stops. Static pressure and air flow collapse together — in an office this is a ventilation outage, so it is P2 |
| `pump-degrade` | The discharge pressure of the water supply booster pump drops slowly |
| `sensor-fail` | Measurement quality bad — not an equipment fault but a "cannot see" state |

`heat-source-trip` trips **one unit only**. This building has no declared spare, so the concept of
"number of spares + 1" does not exist at all, and the outdoor units have separate refrigerant circuits and cannot
stand in for each other. Writing "redundancy is lost" in the description would amount to claiming
a redundancy that does not exist.

---

## Alarm engine

**Debounce** — a value that crosses the limit for one tick is noise. The condition must persist before the alarm is raised,
and the value must retreat by the deadband before the alarm clears. Without this, a value sitting on the limit line chatters forever.

**Priority comes from the consequence, not from the magnitude** — loss of exhaust is P1 not because the number moved a lot
but because **people get hurt** (PRD §2.3). The consequence class is attached to the measurement point definition.

| | |
|---|---|
| **P1** | Process impact or safety — loss of exhaust, high-high/low-low on a process point, trip of a safety point |
| **P2** | Loss of redundancy, high/low on a process point, bad measurement on a safety point |
| **P3** | Advisory |

**Flood suppression** — active alarms of the same system and the same connected component are grouped, and the root cause is
chosen as the **equipment status alarm** (trip, stop). The rest are consequences.

```
[P1] 1F-FAN-002 stopped                                         (+2 derived)
[P1] 1F-FAN-002 air flow below low-low — 0.0m³/h            <- root A00005
[P1] 1F-FAN-002 duct static pressure below low-low — 0.0Pa  <- root A00005
```

### Alarms look at the whole current state, not at deltas

At first only the changed tags were evaluated. As a result, **the trip alarm never came up at all** —
the source sends only changes, and after the status changes once from 1 to 2 it stays at 2 and is no longer
reported, so the debounce, which counts ticks, never reached 3. Every latched condition was missed,
and the trip is precisely the alarm that must never be missed.

Now the whole state is evaluated on every tick. SSE still sends only changes.

---

## API

| | |
|---|---|
| `GET /healthz` | Tick statistics |
| `GET /meta` | Document, mapping source, tag count + **items that cannot be measured** |
| `GET /tags` | Tag catalogue (filters: `system`, `role`, `level`, `kind`, `withGeometry`) |
| `GET /tags/{id}/history` | Time series for trends (all tags sampled per tick, 600 points) |
| `GET /values` | All current values |
| `GET /alarms` | Active alarms + totals + worst priority per elementId |
| `POST /alarms/{id}/ack` | Acknowledge |
| `GET /groups` | Redundancy groups and their current margin |
| `GET /scenarios` · `POST /scenarios/{name}` | Fault injection |
| `GET /faults` · `DELETE /faults` | Injected faults / clear all |
| `GET /events` | **SSE** — a snapshot on connect, deltas afterwards |

---

## Adapter boundary

The `TelemetrySource` protocol in `sources.py` is the boundary. The alarm engine, the API and the viewer
consume only `Reading` and do not import the simulator. Connecting OPC-UA means
writing one class here, not touching the rest.

A reading whose `quality` is `bad` **never raises a process alarm.** A dead sensor must not
pretend to be a process fault.

---

## Tests

```powershell
.\.venv\Scripts\python.exe -m pytest -q     # 21 tests
```

Debounce, escalation, consequence-based priority, bad measurement taking precedence over the limit check,
a stopped fire pump not being an alarm, flood suppression grouping, the redundancy boundary (before/after the spares run out),
acknowledging only once — these are verified on hand-built states for which the correct answer is known.

---

## Limitations

- The redundancy configuration is **an estimate, because there is no design basis** (pools of the same role and system, an assumed spare ratio).
  `GET /groups` says so explicitly. If a real design basis exists, it must replace this.
- The 14 heat sources **have no geometry** (all are on the PHF penthouse, outside the 1F view). Their alarms are raised but
  they are not visible in 3D.
- History is kept only in memory and is lost on restart. It covers 10 minutes.
- There is no authentication. Use it on loopback only.
