"""
Phase 9 — Congestion-aware route rebalancing (traffic load-balancing).

Instead of letting every car keep its original shortest path into a forming
jam, SwiftRoute does two things each control tick:

  1. Feeds *live* edge travel times back into SUMO's router, inflating the cost
     of congested and predicted-bottleneck edges (adaptTraveltime).
  2. Reroutes a bounded budget of vehicles that are about to enter those bad
     edges, spreading them across alternative corridors (rerouteTraveltime).

A per-vehicle cooldown stops the same car from being rerouted repeatedly.
Only runs in SwiftRoute mode; the baseline keeps the duarouter paths.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from config import settings as C  # noqa: E402

REROUTE_COOLDOWN = 120  # seconds before a vehicle may be rerouted again


class RouteRebalancer:
    def __init__(self, conn, net, edge_ids: list[str]):
        self.conn = conn
        self.net = net
        self.edge_ids = edge_ids
        self.free_tt = {
            e: net.getEdge(e).getLength() / max(net.getEdge(e).getSpeed(), 1.0)
            for e in edge_ids
        }
        self._incoming = {
            e: [i.getID() for i in net.getEdge(e).getIncoming()] for e in edge_ids
        }
        self._weighted: set[str] = set()
        self._cooldown: dict[str, float] = {}

    def update(self, sim_time: float, congestion: dict, predictions: dict) -> int:
        # 1) Push live travel-time weights into the router.
        new_weighted: set[str] = set()
        for e, d in congestion.items():
            if d["veh"] <= 0:
                continue
            speed = max(d["speed"] / 3.6, 0.3)  # km/h -> m/s
            tt = self.net.getEdge(e).getLength() / speed
            if d["score"] > C.REROUTE_CONGESTION_TRIGGER:
                tt *= 1.0 + C.REROUTE_PENALTY_FACTOR * d["score"]
            self.conn.edge.adaptTraveltime(e, tt)
            new_weighted.add(e)
        # Reset edges that recovered.
        for e in self._weighted - new_weighted:
            self.conn.edge.adaptTraveltime(e, self.free_tt[e])
        self._weighted = new_weighted

        # 2) Reroute vehicles about to enter congested / predicted-bad edges.
        bad = {e for e, d in congestion.items()
               if d["score"] > C.REROUTE_CONGESTION_TRIGGER}
        bad |= {b["edge"] for b in predictions.get("bottlenecks", [])}

        budget = C.REROUTE_BUDGET_PER_STEP
        rerouted = 0
        for e in bad:
            if rerouted >= budget:
                break
            for up in self._incoming.get(e, []):
                if rerouted >= budget:
                    break
                try:
                    veh_ids = self.conn.edge.getLastStepVehicleIDs(up)
                except Exception:
                    continue
                for v in veh_ids:
                    if rerouted >= budget:
                        break
                    last = self._cooldown.get(v, -1e9)
                    if sim_time - last < REROUTE_COOLDOWN:
                        continue
                    try:
                        self.conn.vehicle.rerouteTraveltime(v)
                        self._cooldown[v] = sim_time
                        rerouted += 1
                    except Exception:
                        pass
        return rerouted
