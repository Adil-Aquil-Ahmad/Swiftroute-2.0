"""
SwiftRoute central configuration.

Every module imports from here so the whole system shares one source of truth
for paths, the study area, vehicle generation, simulation timing, and the
thresholds used by the congestion / prediction / signal-control engines.
"""
from __future__ import annotations

import os
from pathlib import Path

# --------------------------------------------------------------------------- #
# Paths
# --------------------------------------------------------------------------- #
ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
FRONTEND = ROOT / "frontend"
DATA.mkdir(exist_ok=True)

# Generated artifacts (the pipeline fills these in, in order).
OSM_FILE = DATA / "delhi.osm"            # raw OpenStreetMap XML (Phase 1)
NET_FILE = DATA / "delhi.net.xml"        # SUMO network (Phase 2)
TRIPS_FILE = DATA / "delhi.trips.xml"    # raw origin/destination trips (Phase 3)
ROU_FILE = DATA / "delhi.rou.xml"        # routed vehicles, full edge lists (Phase 3)
SUMOCFG_FILE = DATA / "delhi.sumocfg"    # SUMO run configuration (Phase 4)
GEOJSON_FILE = DATA / "network.geojson"  # edges as lon/lat for Leaflet
TLS_FILE = DATA / "tls.json"             # traffic-light metadata for Leaflet
COMPARISON_FILE = DATA / "comparison.json"  # baseline vs SwiftRoute (Phase 12)

# --------------------------------------------------------------------------- #
# Study area (Phase 1) — real Delhi roads.
# We geocode the place, then buffer the bounding box so the network is large
# enough to host a meaningful vehicle population (CP core alone is too small).
# --------------------------------------------------------------------------- #
AREA_PLACE = "Connaught Place, New Delhi, India"
# Degrees of padding added around the geocoded bbox (~0.032 deg ≈ 3.5 km).
# Sized so the headline 30k-vehicle scenario produces heavy-but-flowing
# congestion (the regime where signal control + rerouting visibly help) rather
# than total gridlock.
AREA_BUFFER_DEG = 0.032
# Fallback bbox (south, west, north, east) centred on Connaught Place if
# geocoding is unavailable, so the pipeline never hard-fails offline.
AREA_FALLBACK_BBOX = (28.5995, 77.1877, 28.6635, 77.2517)

# Drivable highway classes to keep (everything else is filtered out of the OSM).
OSM_HIGHWAY_EXCLUDE = (
    "footway|cycleway|path|steps|pedestrian|track|corridor|construction|"
    "bridleway|proposed|raceway|service|services|bus_guideway|escape|platform"
)

# --------------------------------------------------------------------------- #
# Vehicle generation (Phase 3)
# The area size governs how many vehicles look realistic. DEFAULT is tuned for
# the buffered-CP network; STRESS is the headline 30k scenario for the metrics
# run. Override with the --count flag on generate_trips.
# --------------------------------------------------------------------------- #
VEHICLE_COUNT = 8000
VEHICLE_COUNT_STRESS = 30000

# Departure window: 07:00 -> 09:00 expressed in seconds-of-day.
SIM_BEGIN = 7 * 3600          # 25200  (07:00)
SIM_END = 9 * 3600            # 32400  (09:00)
DEPART_PEAK = 8 * 3600        # 28800  (08:00 morning peak)
DEPART_PEAK_SIGMA = 1800      # spread of the peak (30 min)
DEPART_PEAK_SHARE = 0.65      # fraction of trips drawn from the peak vs uniform

# --------------------------------------------------------------------------- #
# Simulation (Phases 4-9)
# --------------------------------------------------------------------------- #
STEP_LENGTH = 1.0             # seconds of sim time per step
CONTROL_INTERVAL = 5          # run engines (congestion/predict/signal/route) every N steps
VEHICLE_SAMPLE = 600          # max vehicle positions streamed to the dashboard
USE_LIBSUMO = True            # in-process binding (fast). Falls back to traci.
# Scale live-dashboard demand for a smooth, free-flowing demo on modest RAM.
# The 30k route file is kept intact; SUMO's --scale emits this fraction of it.
# The baseline-vs-SwiftRoute comparison always runs the full demand (scale 1.0).
LIVE_SCALE = 0.5

# --------------------------------------------------------------------------- #
# Congestion engine (Phase 6)
# Score in [0,1]; blends speed deficit vs free flow with lane occupancy.
# --------------------------------------------------------------------------- #
CONGESTION_SPEED_WEIGHT = 0.6
CONGESTION_OCCUPANCY_WEIGHT = 0.4
CONGESTION_LEVELS = (         # (label, upper-bound score)
    ("free", 0.30),
    ("moderate", 0.55),
    ("heavy", 0.78),
    ("critical", 1.01),
)

# --------------------------------------------------------------------------- #
# Prediction engine (Phase 7)
# --------------------------------------------------------------------------- #
PREDICTION_HORIZON = 300      # look-ahead window in seconds (5 min)
PREDICTION_BOTTLENECK_FACTOR = 0.9  # predicted_load / capacity above this == bottleneck
USE_TORCH_FORECAST = True     # blend the PyTorch forecaster (ai/predictor.py)

# --------------------------------------------------------------------------- #
# Signal controller (Phase 8) — simplified max-pressure control.
# --------------------------------------------------------------------------- #
SIGNAL_MIN_GREEN = 8          # seconds a phase must hold before switching
SIGNAL_MAX_GREEN = 55         # cap on a single green phase
SIGNAL_PRESSURE_MARGIN = 2    # switch only if a rival phase beats current by this

# --------------------------------------------------------------------------- #
# Route rebalancer (Phase 9)
# --------------------------------------------------------------------------- #
REROUTE_ENABLED = True
REROUTE_CONGESTION_TRIGGER = 0.72   # edge score above which we penalise it
REROUTE_PENALTY_FACTOR = 4.0        # travel-time multiplier applied to bad edges
REROUTE_BUDGET_PER_STEP = 60        # max vehicles rerouted per control tick


def ensure_sumo_home() -> str:
    """Make sure SUMO_HOME and the SUMO tools dir are importable.

    The eclipse-sumo wheel ships the binaries and tools inside the installed
    `sumo` package, so we derive SUMO_HOME from it when the env var is unset.
    """
    home = os.environ.get("SUMO_HOME")
    if not home:
        try:
            import sumo  # provided by the eclipse-sumo wheel

            home = os.path.dirname(sumo.__file__)
            os.environ["SUMO_HOME"] = home
        except Exception:  # pragma: no cover - only when SUMO missing
            return ""
    tools = os.path.join(home, "tools")
    import sys

    if os.path.isdir(tools) and tools not in sys.path:
        sys.path.append(tools)
    return home


def level_for_score(score: float) -> str:
    """Map a [0,1] congestion score onto a human label."""
    for label, upper in CONGESTION_LEVELS:
        if score < upper:
            return label
    return "critical"
