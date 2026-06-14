"""
Phase 7 — Predict congestion before it forms.

This is SwiftRoute's signature capability. Because every vehicle was routed
up-front (Phase 3), we know each car's full path *and* a free-flow estimate of
when it will reach every edge on that path. So we can look forward over a
horizon and count how many vehicles are about to pour onto each road, compare
that demand against the road's capacity, and flag bottlenecks minutes early.

The deterministic demand signal is then blended with the online PyTorch
forecaster (ai/predictor.py) for a learned congestion estimate.
"""
from __future__ import annotations

import bisect
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from config import settings as C  # noqa: E402
from ai.predictor import CongestionForecaster  # noqa: E402

SAT_HEADWAY = 2.0  # seconds per vehicle per lane at saturation


class PredictionEngine:
    def __init__(self, conn, net, edge_ids: list[str], rou_file: Path = C.ROU_FILE):
        self.conn = conn
        self.net = net
        self.edge_ids = edge_ids
        self.edge_set = set(edge_ids)
        # Capacity (vehicles that can clear the edge over the horizon).
        self.capacity = {
            e: max(1.0, net.getEdge(e).getLaneNumber() * C.PREDICTION_HORIZON / SAT_HEADWAY)
            for e in edge_ids
        }
        self.forecaster = CongestionForecaster()
        self._ewma: dict[str, float] = {}
        self._load_future_events(rou_file)

    # ------------------------------------------------------------------ #
    def _load_future_events(self, rou_file: Path) -> None:
        """Build a time-sorted list of (edge_entry_time, edge) events from the
        routed vehicles, using accumulated free-flow travel times."""
        times: list[float] = []
        edges: list[str] = []
        free_tt = {e: self.net.getEdge(e).getLength() /
                   max(self.net.getEdge(e).getSpeed(), 1.0) for e in self.edge_ids}
        count = 0
        try:
            for _, veh in ET.iterparse(str(rou_file), events=("end",)):
                if veh.tag != "vehicle":
                    continue
                depart = float(veh.get("depart", 0))
                route = veh.find("route")
                if route is None:
                    veh.clear(); continue
                t = depart
                for e in route.get("edges", "").split():
                    if e in self.edge_set:
                        times.append(t)
                        edges.append(e)
                        t += free_tt.get(e, 5.0)
                count += 1
                veh.clear()
        except Exception as exc:  # pragma: no cover
            print(f"[predict] could not parse routes: {exc}")
        order = sorted(range(len(times)), key=times.__getitem__)
        self._ev_time = [times[i] for i in order]
        self._ev_edge = [edges[i] for i in order]
        print(f"[predict] indexed {len(self._ev_time)} future edge-arrivals "
              f"from {count} vehicles")

    def _future_demand(self, sim_time: float) -> dict[str, int]:
        lo = bisect.bisect_left(self._ev_time, sim_time)
        hi = bisect.bisect_left(self._ev_time, sim_time + C.PREDICTION_HORIZON)
        demand: dict[str, int] = {}
        for i in range(lo, hi):
            e = self._ev_edge[i]
            demand[e] = demand.get(e, 0) + 1
        return demand

    # ------------------------------------------------------------------ #
    def predict(self, sim_time: float, congestion: dict) -> dict:
        demand = self._future_demand(sim_time)

        # Only reason about edges that are occupied now or expecting demand soon
        # (everything else is implicitly free flow). Keeps work ~ live traffic.
        active = set(congestion.keys()) | set(demand.keys())

        features: dict[str, list[float]] = {}
        bottlenecks = []
        alpha = 0.3
        for e in active:
            score = congestion.get(e, {}).get("score", 0.0)
            occ = congestion.get(e, {}).get("occ", 0.0)
            prev = self._ewma.get(e, score)
            ewma = alpha * score + (1 - alpha) * prev
            self._ewma[e] = ewma
            trend = score - prev
            ratio = demand.get(e, 0) / self.capacity[e]
            features[e] = [score, trend, min(ratio, 2.0), occ]
            if ratio > C.PREDICTION_BOTTLENECK_FACTOR:
                bottlenecks.append({
                    "edge": e,
                    "demand": demand[e],
                    "capacity": round(self.capacity[e], 0),
                    "ratio": round(ratio, 2),
                    "current_score": score,
                })

        active_ids = list(active)
        forecast = self.forecaster.predict_batch(active_ids, features)
        self.forecaster.observe({e: congestion.get(e, {}).get("score", 0.0)
                                 for e in active_ids})

        bottlenecks.sort(key=lambda b: b["ratio"], reverse=True)
        return {
            "horizon_s": C.PREDICTION_HORIZON,
            "bottlenecks": bottlenecks[:40],
            "bottleneck_count": len(bottlenecks),
            "forecast": forecast,
            "demand": demand,
            "model": self.forecaster.status(),
        }
