# SwiftRoute — Delhi Smart‑City Traffic Control Center

> A predictive urban‑traffic optimization platform. SwiftRoute models a real
> Delhi road network, simulates **30,000 vehicle journeys**, estimates present
> **and future** congestion from the movement of those vehicles, dynamically
> **reroutes** traffic, and runs **adaptive traffic signals** — then proves the
> impact with a baseline‑vs‑SwiftRoute comparison.

It is not a navigation app and not just a traffic simulator. It is an integrated
**digital traffic brain** for a city zone: a live control center that sees jams
*before they form* and acts on them.

---

## Why it's different

A normal traffic system is **reactive** — it detects a jam after it exists.
SwiftRoute is **predictive**. Because every vehicle is routed up front, the
system knows each car's full path and a free‑flow estimate of when it will reach
every road on the way. So it can look 5 minutes ahead, count the demand about to
land on each corridor, and act *before* the queue builds:

- **Predict** the bottleneck → flag it on the map minutes early.
- **Rebalance** routes → divert a share of approaching cars onto alternatives.
- **Re‑time** signals → give green to the approaches under real pressure.

---

## Results — SwiftRoute vs Baseline

Same 30k‑vehicle Delhi demand, same road network, same signal phase order — the
only difference is SwiftRoute's adaptive signals + predictive rerouting. Measured
over the 07:00–08:00 morning build‑up (`run_comparison.py --end 28800`):

| Metric | Baseline | SwiftRoute | Improvement |
|---|---:|---:|---:|
| Avg travel time | 9.22 min | 8.34 min | **9.5% faster** |
| Avg network speed | 24.8 km/h | 29.4 km/h | **+18.5%** |
| Avg queue length | 1,373 veh | 1,030 veh | **−25.0%** |
| Peak queue length | 4,351 veh | 3,631 veh | **−16.5%** |
| Avg congested roads | 172 | 141 | **−17.8%** |
| Peak congested roads | 474 | 416 | **−12.2%** |
| Trips completed | 8,275 | 9,029 | **+9.1%** |
| Gridlock teleports | 2,101 | 1,561 | **−25.7%** |

SwiftRoute improves **every** metric: a quarter less queueing, a fifth faster
network speed, a quarter fewer gridlock events, and ~9% more journeys completed
in the same window. (Numbers are reproducible; live values vary slightly run to
run with traffic randomness.)

## Architecture

```
        Real Delhi roads (OpenStreetMap via OSMnx + Overpass)
                              │
                     netconvert  →  delhi.net.xml          [Phase 1-2]
                              │
            ┌─────────────────┴──────────────────┐
            │                                     │
   30k vehicle generator                  sumolib geo‑export
   (duarouter routes)  [Phase 3]          network.geojson / tls.json
            │                                     │
            └───────────────┬─────────────────────┘
                            │
                  SUMO simulation (libsumo, in‑process)   [Phase 4]
                            │  TraCI control loop          [Phase 5]
        ┌──────────┬────────┼─────────┬───────────────┐
        ▼          ▼        ▼         ▼               ▼
  Congestion   Prediction  Signal   Route          Metrics
  engine       engine      control  rebalancer     (A/B)
  [Phase 6]    [Phase 7]   [Phase 8] [Phase 9]      [Phase 12]
        └──────────┴────────┼─────────┴───────────────┘
                            │ thread‑safe snapshot
                     FastAPI backend                       [Phase 10]
                            │ /api/*
                   Leaflet + Chart.js dashboard            [Phase 11]
```

The simulation runs in a background thread and is the **only** thing that touches
SUMO. It publishes a plain‑dict snapshot to shared state; FastAPI handlers only
read that snapshot, so the API never makes cross‑thread SUMO calls.

---

## The 12 phases → where they live

| # | Phase | File(s) |
|---|-------|---------|
| 1 | Extract Delhi roads | [network/extract_delhi.py](network/extract_delhi.py) |
| 2 | Convert to SUMO | [network/convert_to_sumo.py](network/convert_to_sumo.py), [network/build_network.py](network/build_network.py) |
| 3 | Generate 30k vehicles | [simulation/generate_trips.py](simulation/generate_trips.py) |
| 4 | Run SUMO | [data/delhi.sumocfg](data/delhi.sumocfg), [simulation/traffic_controller.py](simulation/traffic_controller.py) |
| 5 | TraCI live interface | [simulation/traffic_controller.py](simulation/traffic_controller.py) |
| 6 | Congestion engine | [simulation/congestion_engine.py](simulation/congestion_engine.py) |
| 7 | Future‑journey prediction | [simulation/prediction_engine.py](simulation/prediction_engine.py), [ai/predictor.py](ai/predictor.py) |
| 8 | Adaptive signal control | [simulation/signal_controller.py](simulation/signal_controller.py) |
| 9 | Route rebalancing | [simulation/route_rebalancer.py](simulation/route_rebalancer.py) |
| 10 | FastAPI backend | [backend/main.py](backend/main.py) |
| 11 | Dashboard | [frontend/](frontend/) |
| 12 | Baseline vs SwiftRoute | [run_comparison.py](run_comparison.py), [simulation/metrics.py](simulation/metrics.py) |

Everything is configured from one place: [config/settings.py](config/settings.py).

---

## Quick start

```bash
# 1. install (SUMO binaries come bundled in the eclipse-sumo wheel — no brew needed)
./run.sh setup

# 2. build the real Delhi network + 30k routed vehicles  (~1-2 min, needs internet)
./run.sh pipeline

# 3. launch the control center
./run.sh serve
#    → open http://127.0.0.1:8000
```

The dashboard **auto‑starts** the SwiftRoute simulation, so the map is live on
first load. Use the header controls to switch **Baseline ⇄ SwiftRoute**, pause,
change speed, or inject an **incident** (accident) and watch the system reroute
around it.

Generate the A/B numbers shown in the comparison panel:

```bash
./run.sh compare            # full 07:00-09:00
./run.sh compare --end 30600  # faster: 07:00-08:30 peak window
```

---

## What each engine actually does

**Congestion (Phase 6).** Per occupied edge, blends the speed deficit vs free
flow with lane occupancy into a `[0,1]` score → *free / moderate / heavy /
critical*. Read in one bulk subscription call per tick, not thousands of RPCs.

**Prediction (Phase 7).** The signature feature. From the routed vehicles it
builds a time‑sorted index of ~1.4M future "edge arrival" events. A binary
search over the next 5 minutes yields the demand about to hit each road; demand ÷
capacity > threshold ⇒ a flagged bottleneck. An online **PyTorch** MLP
([ai/predictor.py](ai/predictor.py)) learns to forecast each edge's near‑future
score and is blended with the deterministic signal.

**Signals (Phase 8).** Simplified **max‑pressure** control: each green phase's
duration is set from the live pressure (upstream queue − downstream queue) on the
approaches it serves, within `[MIN_GREEN, MAX_GREEN]`. The baseline drives the
same phases with a fixed split, so the comparison isolates the algorithm. It also
flags oversaturated junctions as anomalies (signal‑health monitoring).

**Rebalancing (Phase 9).** Live edge travel times are fed back into SUMO's
router (congested/predicted edges get inflated cost), and a bounded budget of
vehicles about to enter bad edges is rerouted onto alternatives — traffic
load‑balancing, with a per‑vehicle cooldown to avoid thrashing.

---

## Tech stack

SUMO · TraCI / libsumo · OSMnx · OpenStreetMap · FastAPI · NetworkX · NumPy ·
pandas · PyTorch · Leaflet · Chart.js — exactly the planned stack, no React.

## Project layout

```
config/      central settings
network/     OSM extraction + SUMO conversion + geo export
simulation/  congestion, prediction, signals, rebalancer, metrics, runner, state
ai/          PyTorch congestion forecaster
backend/     FastAPI app
frontend/    Leaflet + Chart.js dashboard
data/        generated artifacts (net, routes, geojson, comparison)
tests/       integration smoke test
run_comparison.py   baseline vs SwiftRoute
```

## Configuration knobs ([config/settings.py](config/settings.py))

- `AREA_PLACE` / `AREA_BUFFER_DEG` — the Delhi zone and its size.
- `VEHICLE_COUNT` (8k default) / `VEHICLE_COUNT_STRESS` (30k headline).
- `PREDICTION_HORIZON` — look‑ahead window (default 300 s).
- `SIGNAL_MIN_GREEN` / `MAX_GREEN`, `REROUTE_*` — control aggressiveness.

> **Area ↔ vehicle count:** 30k needs a network with room to flow. The default
> ~3.5 km zone around Connaught Place (~13k edges) keeps 30k in a heavy‑but‑
> flowing regime — the regime where signal control and rerouting visibly help,
> rather than total gridlock in a tiny area.

## Notes

- Uses **libsumo** (in‑process) for speed, falling back to **traci** automatically.
- Vehicle demand is simulated, but the GPS/journey model is built so real GPS
  streams could feed the same pipeline later.
