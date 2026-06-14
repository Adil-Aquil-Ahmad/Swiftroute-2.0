"""
Phase 10 — FastAPI backend.

Owns the lifecycle of a single SwiftRouteSimulation (which runs in its own
thread) and exposes its live state to the dashboard. Request handlers only ever
read the shared STATE snapshot or set thread-safe flags — they never call SUMO
directly, so there's no cross-thread access to libsumo.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from config import settings as C  # noqa: E402
from simulation.state import STATE  # noqa: E402
from simulation.traffic_controller import SwiftRouteSimulation  # noqa: E402

app = FastAPI(title="SwiftRoute", version="1.0")

# Single active simulation instance (None until started).
SIM: SwiftRouteSimulation | None = None


def _data_ready() -> bool:
    return C.NET_FILE.exists() and C.ROU_FILE.exists() and C.GEOJSON_FILE.exists()


# --------------------------------------------------------------------------- #
# Control
# --------------------------------------------------------------------------- #
class ControlRequest(BaseModel):
    action: str
    mode: str | None = None
    speed: float | None = None
    duration: float | None = None


@app.post("/api/control")
def control(req: ControlRequest):
    global SIM
    action = req.action

    # Live mode toggle: flip control behaviour without restarting SUMO (instant).
    if action == "set_mode" and SIM is not None and STATE.status().get("running"):
        SIM.set_adaptive((req.mode or "swiftroute") == "swiftroute")
        return {"ok": True, "status": STATE.status()}

    if action in ("start", "set_mode", "reset"):
        if not _data_ready():
            return JSONResponse(
                {"error": "data not built. Run: python -m network.build_network "
                          "&& python -m simulation.generate_trips --stress"},
                status_code=400)
        if SIM is not None:
            SIM.stop()
        STATE.reset()
        if action == "reset":
            SIM = None
            return {"ok": True, "status": STATE.status()}
        mode = req.mode or (SIM.mode if SIM else "swiftroute")
        speed = req.speed if req.speed is not None else 15.0
        SIM = SwiftRouteSimulation(mode=mode, speed=speed, live=True)
        SIM.start()
        return {"ok": True, "status": STATE.status()}

    if SIM is None:
        return JSONResponse({"error": "no simulation running"}, status_code=400)

    if action == "pause":
        SIM.pause()
    elif action == "resume":
        SIM.resume()
    elif action == "stop":
        SIM.stop()
    elif action == "set_speed" and req.speed is not None:
        SIM.set_speed(req.speed)
    elif action == "incident":
        SIM.request_incident(req.duration or 240.0)
    else:
        return JSONResponse({"error": f"unknown action '{action}'"}, status_code=400)
    return {"ok": True, "status": STATE.status()}


# --------------------------------------------------------------------------- #
# Static geometry (built once by the pipeline)
# --------------------------------------------------------------------------- #
@app.get("/api/network")
def network():
    if not C.GEOJSON_FILE.exists():
        return JSONResponse({"error": "network not built"}, status_code=404)
    return FileResponse(C.GEOJSON_FILE, media_type="application/json")


@app.get("/api/tls")
def tls():
    if not C.TLS_FILE.exists():
        return JSONResponse([], status_code=200)
    return FileResponse(C.TLS_FILE, media_type="application/json")


@app.get("/api/comparison")
def comparison():
    if not C.COMPARISON_FILE.exists():
        return JSONResponse({}, status_code=200)
    return JSONResponse(json.loads(C.COMPARISON_FILE.read_text()))


# --------------------------------------------------------------------------- #
# Live state
# --------------------------------------------------------------------------- #
@app.get("/api/snapshot")
def snapshot():
    """Everything the dashboard needs in one poll (compacted for payload size)."""
    cong = STATE.congestion()
    return {
        "status": STATE.status(),
        "metrics": STATE.metrics(),
        # only the score is needed to colour the map -> {edge: score}
        "congestion": {e: d["score"] for e, d in cong.items()},
        "signals": STATE.signals(),
        "predictions": STATE.predictions(),
        "vehicles": STATE.vehicles(),
        "history": STATE.history()[-150:],
    }


@app.get("/api/metrics")
def metrics():
    return {"metrics": STATE.metrics(), "status": STATE.status(),
            "history": STATE.history()}


@app.get("/api/congestion")
def congestion():
    return STATE.congestion()


@app.get("/api/signals")
def signals():
    return STATE.signals()


@app.get("/api/predictions")
def predictions():
    return STATE.predictions()


@app.get("/api/vehicles")
def vehicles():
    return STATE.vehicles()


# --------------------------------------------------------------------------- #
# Startup: auto-run SwiftRoute so the dashboard is live on first load.
# --------------------------------------------------------------------------- #
@app.on_event("startup")
def _autostart():
    global SIM
    if _data_ready():
        SIM = SwiftRouteSimulation(mode="swiftroute", speed=15.0, live=True)
        SIM.start()
        print("[backend] auto-started SwiftRoute simulation")
    else:
        print("[backend] data not built — start the sim from the UI after "
              "running the pipeline")


@app.on_event("shutdown")
def _shutdown():
    if SIM is not None:
        SIM.stop()


# Serve the dashboard (mounted last so /api/* wins).
app.mount("/", StaticFiles(directory=str(C.FRONTEND), html=True), name="frontend")
