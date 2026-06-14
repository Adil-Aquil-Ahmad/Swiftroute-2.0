# SwiftRoute — Technical Architecture

This document goes a level deeper than the README: the data flow, the algorithms,
the threading/concurrency model, performance choices, and the HTTP API.

---

## 1. Data flow

```
Overpass OSM ──netconvert──▶ delhi.net.xml ──sumolib──▶ network.geojson + tls.json
                                   │
trips (peaked departures) ──duarouter──▶ delhi.rou.xml (explicit edge lists)
                                   │
                       ┌───────────┴───────────┐
                       │  SwiftRouteSimulation  │  (background thread)
                       │  step → engines → STATE │
                       └───────────┬───────────┘
                                   │ snapshot dict (under lock)
                              FastAPI /api/*  ◀── dashboard polls /api/snapshot
```

Two pre‑computed artifacts decouple the heavy build from runtime:

- `network.geojson` / `tls.json` — edges and signals already converted to
  **lon/lat** (via `sumolib.net.convertXY2LonLat`) so Leaflet draws the true road
  geometry, and the backend never re‑projects at request time.
- `delhi.rou.xml` — every vehicle with an **explicit edge list**. This is what
  makes prediction possible (see §3).

---

## 2. Concurrency model

SUMO (libsumo) is single‑instance and not thread‑safe, so the design has exactly
one writer:

- The **simulation thread** owns the SUMO connection. It is the only code that
  calls `simulationStep`, reads edges/lanes/vehicles, and issues control commands.
- Each control tick it writes a plain‑dict **snapshot** into `simulation/state.py`
  under a lock.
- **FastAPI request handlers** only read snapshot copies. They never call SUMO.
- Side‑effecting requests (start/stop/pause/speed) manipulate the thread; the one
  that *would* touch SUMO — injecting an incident — instead sets a flag the sim
  thread applies at the top of its next tick (`request_incident` → `_apply_incident`).

Mode switches (baseline ⇄ SwiftRoute) stop the current thread and start a fresh
simulation, guaranteeing a clean A/B with no shared state.

---

## 3. Prediction: "we know the future"

Because `delhi.rou.xml` contains each vehicle's full route and departure time, we
expand it once at startup into a list of **edge‑arrival events**
`(entry_time, edge)`, where `entry_time` accumulates free‑flow travel times along
the route. The list (~1.4M events for 30k vehicles) is sorted by time.

Querying the next horizon is then two binary searches:

```
lo = bisect_left(times, now)
hi = bisect_left(times, now + HORIZON)
demand[edge] += 1   for each event in [lo, hi)
```

`demand / capacity > PREDICTION_BOTTLENECK_FACTOR` ⇒ a predicted bottleneck,
where `capacity = lanes · HORIZON / saturation_headway`. These are surfaced on
the map (magenta dashed) and in the sidebar *before* the cars arrive.

**Learned layer.** `ai/predictor.py` is a small PyTorch MLP fed
`[score, trend, demand_ratio, occupancy]` per edge. It trains **online**: the
label for features seen `lag` ticks ago is the score realised now. Until it has
enough data it returns a transparent heuristic; once warm it blends 50/50 with it.
Everything degrades gracefully if torch is unavailable.

---

## 4. Signal control: simplified max‑pressure

For each traffic light we cache, per green phase, the `(incoming_lane,
outgoing_lane)` movements it serves (from `getControlledLinks` + the phase state
string). Each step we read all controlled‑lane queues in one bulk subscription.

The **pressure** of a phase is `Σ (queue(in) − ½·queue(out))` over its movements.
When a green phase begins:

- *SwiftRoute*: duration = `clamp(MIN_GREEN + k·pressure, MIN_GREEN, MAX_GREEN)`.
  Busy approaches hold green longer; empty ones are cut to minimum so the cycle
  reaches the congested movement sooner.
- *Baseline*: a fixed split — identical phase order, dumb timing.

Junctions whose total queue stays above a threshold for many ticks are flagged as
**anomalies** (oversaturation / signal‑health), shown with a red ring on the map.

---

## 5. Route rebalancing (load balancing)

Each control tick (SwiftRoute mode only):

1. **Feed reality to the router.** For every occupied edge, set
   `adaptTraveltime = length / live_speed`, multiplied up for congested or
   predicted‑bad edges. Recovered edges are reset to free‑flow.
2. **Divert approaching traffic.** Collect vehicles on edges immediately
   upstream of bad edges and call `rerouteTraveltime` on up to
   `REROUTE_BUDGET_PER_STEP` of them, skipping any rerouted within the cooldown.

The result is flow spread across alternative corridors instead of all cars
pouring into the same forming jam. The baseline keeps its duarouter paths.

---

## 6. Performance

- **libsumo** in‑process binding (no socket round‑trips); auto‑falls back to traci.
- **Subscriptions** — edges and controlled lanes are subscribed once; each tick
  reads everything in a single `getAllSubscriptionResults` call.
- **Active‑set work** — the congestion engine returns only *occupied* edges, and
  prediction/forecasting iterate `occupied ∪ has‑future‑demand`, so per‑tick cost
  scales with live traffic (hundreds–few thousand), not the full 13k‑edge network.
- Engines run every `CONTROL_INTERVAL` steps; signal control runs every step
  (cheap — only tens of junctions).
- The live runner is **paced** (`speed` = sim‑seconds per wall‑second) so the
  dashboard is watchable; the comparison runs unthrottled.

---

## 7. HTTP API

| Method | Path | Returns |
|--------|------|---------|
| GET | `/api/snapshot` | everything: status, metrics, congestion, signals, predictions, vehicles, history |
| GET | `/api/network` | edges as GeoJSON (lon/lat) |
| GET | `/api/tls` | traffic‑light positions |
| GET | `/api/metrics` | metrics + history |
| GET | `/api/congestion` | `{edge: {score, level, …}}` for occupied edges |
| GET | `/api/signals` | per‑junction phase, queue, pressure, anomaly |
| GET | `/api/predictions` | predicted bottlenecks + forecaster status |
| GET | `/api/vehicles` | sampled `[lon, lat, speed_level]` |
| GET | `/api/comparison` | baseline vs SwiftRoute table |
| POST | `/api/control` | `{action: start\|pause\|resume\|stop\|set_mode\|set_speed\|incident\|reset, …}` |

---

## 8. Extending to real GPS

The runtime contract is "vehicles with positions and planned destinations."
Today those come from SUMO, but the same pipeline accepts real input: snap GPS
fixes to the nearest edge (`sumolib` spatial index), treat a user's entered
destination as a planned trip (feeding the prediction index exactly as routed
vehicles do), and keep the congestion/prediction/signal/rebalancing engines
unchanged. The simulation is the development harness for a system that could run
on live data.
