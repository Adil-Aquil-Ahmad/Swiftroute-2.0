"""
Phases 4 & 5 + control loop — the SwiftRoute simulation runner.

Owns the SUMO connection (libsumo in-process, or traci as fallback) and is the
ONLY object that talks to it. Each step it advances the sim and runs the signal
controller; every CONTROL_INTERVAL steps it runs the congestion, prediction and
route-rebalancing engines, then publishes a snapshot to the shared STATE that
the FastAPI layer serves to the dashboard.

Two modes share one code path so they can be compared fairly:
  * baseline   -> fixed-time signals, no rerouting (cars keep duarouter paths).
  * swiftroute -> adaptive max-pressure signals + predictive route rebalancing.
"""
from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from config import settings as C  # noqa: E402

C.ensure_sumo_home()
import sumolib  # noqa: E402

from simulation.congestion_engine import CongestionEngine  # noqa: E402
from simulation.prediction_engine import PredictionEngine  # noqa: E402
from simulation.signal_controller import SignalController  # noqa: E402
from simulation.route_rebalancer import RouteRebalancer  # noqa: E402
from simulation.metrics import Metrics  # noqa: E402
from simulation.state import STATE  # noqa: E402


def _get_conn():
    if C.USE_LIBSUMO:
        try:
            import libsumo
            return libsumo, "libsumo"
        except Exception:
            pass
    import traci
    return traci, "traci"


# The parsed network is read once and reused across simulation instances so that
# restarting / resetting doesn't pay the multi-second readNet cost each time.
_NET_CACHE = None


def _load_net():
    global _NET_CACHE
    if _NET_CACHE is None:
        _NET_CACHE = sumolib.net.readNet(str(C.NET_FILE))
    return _NET_CACHE


class SwiftRouteSimulation:
    def __init__(self, mode: str = "swiftroute", speed: float = 15.0,
                 live: bool = True, scale: float | None = None):
        self.mode = mode if mode in ("baseline", "swiftroute") else "swiftroute"
        self.speed = speed                 # sim-seconds per wall-second (0 = max)
        self.live = live                   # push frontend payloads to STATE
        # Demand scaling: light for the live demo, full for the comparison.
        self.scale = scale if scale is not None else (C.LIVE_SCALE if live else 1.0)
        self.adaptive = self.mode == "swiftroute"
        self._stop = threading.Event()
        self._pause = threading.Event()
        self._thread: threading.Thread | None = None
        self.finished = False
        self.conn = None
        self.backend = None
        self.net = _load_net()
        self.edge_ids = [e.getID() for e in self.net.getEdges()
                         if not e.isSpecial()]
        self.metrics: Metrics | None = None
        self._incidents: dict[str, float] = {}  # edge_id -> restore sim_time
        self._incident_request: float | None = None  # duration requested by API

    # ------------------------------------------------------------------ #
    def _connect(self) -> None:
        self.conn, self.backend = _get_conn()
        args = [
            sumolib.checkBinary("sumo"),
            "-c", str(C.SUMOCFG_FILE),
            "--scale", str(self.scale),
            "--device.rerouting.probability", "0",
            "--time-to-teleport", "120",
            "--ignore-route-errors", "true",
            "--no-warnings", "true",
            "--no-step-log", "true",
        ]
        self.conn.start(args)
        self.congestion = CongestionEngine(self.conn, self.net, self.edge_ids)
        self.prediction = PredictionEngine(self.conn, self.net, self.edge_ids)
        self.signals = SignalController(self.conn, self.net, adaptive=self.adaptive)
        self.rebalancer = RouteRebalancer(self.conn, self.net, self.edge_ids)
        self.metrics = Metrics(self.conn, self.mode)

    # ------------------------------------------------------------------ #
    def _mean_speed(self, congestion: dict) -> float:
        tv = sum(d["veh"] for d in congestion.values())
        if not tv:
            return 0.0
        return sum(d["speed"] * d["veh"] for d in congestion.values()) / tv

    def _vehicle_sample(self) -> list:
        ids = list(self.conn.vehicle.getIDList())
        if not ids:
            return []
        if len(ids) > C.VEHICLE_SAMPLE:
            stride = len(ids) // C.VEHICLE_SAMPLE
            ids = ids[::stride][:C.VEHICLE_SAMPLE]
        out = []
        conv = self.net.convertXY2LonLat
        for v in ids:
            try:
                x, y = self.conn.vehicle.getPosition(v)
                spd = self.conn.vehicle.getSpeed(v) * 3.6
                lon, lat = conv(x, y)
            except Exception:
                continue
            lvl = 0 if spd < 8 else 1 if spd < 20 else 2 if spd < 40 else 3
            out.append([round(lon, 5), round(lat, 5), lvl])
        return out

    def _restore_incidents(self, now: float) -> None:
        done = [e for e, t in self._incidents.items() if now >= t]
        for e in done:
            try:
                self.conn.edge.setMaxSpeed(e, self.net.getEdge(e).getSpeed())
            except Exception:
                pass
            self._incidents.pop(e, None)

    def request_incident(self, duration: float = 240.0) -> None:
        """API-thread safe: ask the sim thread to stage an accident next tick."""
        self._incident_request = float(duration)

    def _apply_incident(self, duration: float) -> str | None:
        """Slow the busiest occupied edge to simulate an accident (sim thread)."""
        cong = STATE.congestion()
        if not cong:
            return None
        edge = max(cong, key=lambda e: cong[e]["veh"])
        try:
            now = self.conn.simulation.getTime()
            self.conn.edge.setMaxSpeed(edge, 0.5)
            self._incidents[edge] = now + duration
            print(f"[runner] incident staged on {edge} for {duration}s")
            return edge
        except Exception:
            return None

    # ------------------------------------------------------------------ #
    def _run(self) -> None:
        try:
            self._connect()
        except Exception as exc:
            STATE.update(status={"running": False, "phase": f"error: {exc}"})
            print(f"[runner] connection error: {exc}")
            return

        STATE.update(status={"running": True, "mode": self.mode, "phase": "running"})
        step = 0
        wall0 = time.time()
        congestion: dict = {}
        predictions: dict = {"bottlenecks": [], "forecast": {}, "model": {}}

        while not self._stop.is_set():
            if self._pause.is_set():
                time.sleep(0.1)
                continue
            if self.conn.simulation.getMinExpectedNumber() <= 0:
                break
            t = self.conn.simulation.getTime()
            if t >= C.SIM_END:
                break

            self.conn.simulationStep()
            step += 1
            t = self.conn.simulation.getTime()
            self.metrics.step(t)
            self._restore_incidents(t)
            self.signals.step()  # signal control every step

            if self._incident_request is not None:
                self._apply_incident(self._incident_request)
                self._incident_request = None

            if step % C.CONTROL_INTERVAL == 0:
                congestion = self.congestion.compute()
                # Prediction drives rerouting (SwiftRoute) and the dashboard.
                # In a headless baseline run it has no effect, so skip it for speed.
                if self.adaptive or self.live:
                    predictions = self.prediction.predict(t, congestion)
                if self.adaptive and C.REROUTE_ENABLED:
                    n = self.rebalancer.update(t, congestion, predictions)
                    self.metrics.add_reroutes(n)

                summary = CongestionEngine.summarize(congestion)
                mean_speed = self._mean_speed(congestion)
                snap = self.metrics.snapshot(t, summary, mean_speed)
                self.metrics.observe_tick(summary["total_halting"],
                                          summary["congested_edges"],
                                          mean_speed, snap["running"])
                snap.update(self.metrics.aggregates())
                snap["backend"] = self.backend
                snap["incidents"] = list(self._incidents.keys())

                if self.live:
                    compact = {e: [d["score"], d["veh"]]
                               for e, d in congestion.items() if d["veh"] > 0}
                    STATE.update(
                        metrics=snap,
                        congestion={e: d for e, d in congestion.items() if d["veh"] > 0},
                        signals=self.signals.snapshot(),
                        predictions={
                            "horizon_s": predictions["horizon_s"],
                            "bottlenecks": predictions["bottlenecks"],
                            "bottleneck_count": predictions["bottleneck_count"],
                            "model": predictions["model"],
                        },
                        vehicles=self._vehicle_sample(),
                        history_point={
                            "clock": snap["clock"],
                            "t": snap["sim_time"],
                            "avg_speed": snap["avg_speed_kmh"],
                            "halting": snap["total_halting"],
                            "congested": snap["congested_edges"],
                            "throughput": snap["throughput_per_min"],
                            "running": snap["running"],
                        },
                    )
                else:
                    self.last_snapshot = snap
                    if step % 1000 == 0:
                        print(f"[runner] {self.mode} step {step} t={t:.0f} "
                              f"running={snap['running']} arrived={snap['arrived']} "
                              f"avgspd={snap['avg_speed_kmh']}", flush=True)

                # pacing for the live dashboard; always yield the GIL a touch so
                # API requests stay snappy even when the sim is behind schedule.
                if self.speed > 0:
                    target = wall0 + (step * C.STEP_LENGTH) / self.speed
                    delay = target - time.time()
                    time.sleep(delay if delay > 0 else 0.003)

        self.finished = True
        try:
            self.conn.close()
        except Exception:
            pass
        STATE.update(status={"running": False, "phase": "finished"})
        print(f"[runner] {self.mode} finished at step {step}")

    # ------------------------------------------------------------------ #
    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def pause(self) -> None:
        self._pause.set()
        STATE.update(status={"phase": "paused"})

    def resume(self) -> None:
        self._pause.clear()
        STATE.update(status={"phase": "running"})

    def set_speed(self, speed: float) -> None:
        self.speed = max(0.0, float(speed))

    def set_adaptive(self, flag: bool) -> None:
        """Flip baseline <-> SwiftRoute control live, without restarting SUMO."""
        self.adaptive = bool(flag)
        self.mode = "swiftroute" if flag else "baseline"
        if getattr(self, "signals", None) is not None:
            self.signals.adaptive = self.adaptive
        if self.metrics is not None:
            self.metrics.mode = self.mode
        STATE.update(status={"mode": self.mode})

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=10)

    def run_to_completion(self) -> dict:
        """Headless: run the whole sim and return final metrics (Phase 12)."""
        self._run()
        summary = CongestionEngine.summarize(STATE.congestion()) if self.live else {}
        return getattr(self, "last_snapshot", {}) or self.metrics.snapshot(
            C.SIM_END, summary, 0.0)
