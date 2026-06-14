"""
Phase 12 — Live performance metrics.

Accumulates the numbers that prove SwiftRoute is doing something: average trip
time of completed journeys, throughput, network speed, total queue length,
reroutes performed and teleports (a proxy for gridlock).
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from config import settings as C  # noqa: E402


def _clock(sim_time: float) -> str:
    t = int(sim_time)
    return f"{(t // 3600) % 24:02d}:{(t % 3600) // 60:02d}:{t % 60:02d}"


class Metrics:
    def __init__(self, conn, mode: str):
        self.conn = conn
        self.mode = mode
        self.depart_time: dict[str, float] = {}
        self.arrived = 0
        self.departed = 0
        self.travel_time_sum = 0.0
        self.reroutes = 0
        self.teleports = 0
        self._recent_arrivals: list[tuple[float, int]] = []  # (sim_time, cumulative)
        # Time-averaged / peak aggregates (for the fair baseline-vs-SwiftRoute run)
        self._ticks = 0
        self._halt_sum = 0.0
        self._halt_peak = 0
        self._cong_sum = 0.0
        self._cong_peak = 0
        self._speed_sum = 0.0
        self._run_sum = 0.0
        self._run_peak = 0

    def step(self, sim_time: float) -> None:
        conn = self.conn
        for vid in conn.simulation.getDepartedIDList():
            self.depart_time[vid] = sim_time
            self.departed += 1
        for vid in conn.simulation.getArrivedIDList():
            t0 = self.depart_time.pop(vid, None)
            if t0 is not None:
                self.travel_time_sum += (sim_time - t0)
                self.arrived += 1
        self.teleports += conn.simulation.getStartingTeleportNumber()
        self._recent_arrivals.append((sim_time, self.arrived))
        # keep ~5 min window for throughput rate
        cutoff = sim_time - 300
        self._recent_arrivals = [p for p in self._recent_arrivals if p[0] >= cutoff]

    def add_reroutes(self, n: int) -> None:
        self.reroutes += n

    def observe_tick(self, halting: int, congested: int, mean_speed: float,
                     running: int) -> None:
        """Accumulate per-control-tick aggregates for run-level reporting."""
        self._ticks += 1
        self._halt_sum += halting
        self._halt_peak = max(self._halt_peak, halting)
        self._cong_sum += congested
        self._cong_peak = max(self._cong_peak, congested)
        self._speed_sum += mean_speed
        self._run_sum += running
        self._run_peak = max(self._run_peak, running)

    def aggregates(self) -> dict:
        n = max(self._ticks, 1)
        return {
            "avg_halting": round(self._halt_sum / n, 1),
            "peak_halting": self._halt_peak,
            "avg_congested": round(self._cong_sum / n, 1),
            "peak_congested": self._cong_peak,
            "avg_speed_overall_kmh": round(self._speed_sum / n, 1),
            "avg_running": round(self._run_sum / n, 1),
            "peak_running": self._run_peak,
        }

    def throughput_per_min(self, sim_time: float) -> float:
        if len(self._recent_arrivals) < 2:
            return 0.0
        (t0, a0), (t1, a1) = self._recent_arrivals[0], self._recent_arrivals[-1]
        dt = max(t1 - t0, 1.0)
        return round((a1 - a0) / dt * 60.0, 1)

    def snapshot(self, sim_time: float, congestion_summary: dict,
                 mean_speed_kmh: float) -> dict:
        running = self.conn.vehicle.getIDCount()
        avg_tt = (self.travel_time_sum / self.arrived) if self.arrived else 0.0
        return {
            "mode": self.mode,
            "sim_time": round(sim_time, 1),
            "clock": _clock(sim_time),
            "running": running,
            "departed": self.departed,
            "arrived": self.arrived,
            "throughput_per_min": self.throughput_per_min(sim_time),
            "avg_travel_time_s": round(avg_tt, 1),
            "avg_travel_time_min": round(avg_tt / 60.0, 2),
            "avg_speed_kmh": round(mean_speed_kmh, 1),
            "total_halting": congestion_summary.get("total_halting", 0),
            "congested_edges": congestion_summary.get("congested_edges", 0),
            "critical_edges": congestion_summary.get("critical_edges", 0),
            "reroutes": self.reroutes,
            "teleports": self.teleports,
        }
