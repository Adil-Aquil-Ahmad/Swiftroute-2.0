"""
Phase 6 — Congestion estimation.

Turns raw per-edge measurements (speed, occupancy, queue) into a single [0,1]
congestion score and a human label. Uses libsumo/traci *subscriptions* so the
whole network is read in one bulk call per tick instead of thousands of RPCs.
"""
from __future__ import annotations

import sys
from pathlib import Path

import traci.constants as tc

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from config import settings as C  # noqa: E402

EDGE_VARS = [
    tc.LAST_STEP_VEHICLE_NUMBER,      # 0x10
    tc.LAST_STEP_MEAN_SPEED,          # 0x11
    tc.LAST_STEP_OCCUPANCY,           # 0x13
    tc.LAST_STEP_VEHICLE_HALTING_NUMBER,  # 0x14
]


class CongestionEngine:
    def __init__(self, conn, net, edge_ids: list[str]):
        self.conn = conn
        self.net = net
        self.edge_ids = edge_ids
        # Free-flow speed per edge (m/s), guarded against zero.
        self.free_speed = {e: max(net.getEdge(e).getSpeed(), 1.0) for e in edge_ids}
        for e in edge_ids:
            conn.edge.subscribe(e, EDGE_VARS)

    def compute(self) -> dict:
        """Return edge_id -> dict(score, level, ...) for *occupied* edges only.

        Empty roads are omitted (implicitly free flow), which keeps the payload
        and every downstream loop proportional to live traffic, not the full
        13k-edge network."""
        results = self.conn.edge.getAllSubscriptionResults()
        out: dict = {}
        ws, wo = C.CONGESTION_SPEED_WEIGHT, C.CONGESTION_OCCUPANCY_WEIGHT
        for e in self.edge_ids:
            r = results.get(e)
            if not r:
                continue
            veh = r.get(tc.LAST_STEP_VEHICLE_NUMBER, 0)
            if veh <= 0:
                continue
            speed = r.get(tc.LAST_STEP_MEAN_SPEED, 0.0)
            occ = r.get(tc.LAST_STEP_OCCUPANCY, 0.0) / 100.0  # SUMO returns %
            halting = r.get(tc.LAST_STEP_VEHICLE_HALTING_NUMBER, 0)
            deficit = max(0.0, 1.0 - speed / self.free_speed[e])
            score = min(1.0, ws * deficit + wo * min(occ, 1.0))
            out[e] = {
                "score": round(score, 3),
                "level": C.level_for_score(score),
                "speed": round(speed * 3.6, 1),   # km/h
                "veh": int(veh),
                "halting": int(halting),
                "occ": round(occ, 3),
            }
        return out

    @staticmethod
    def summarize(congestion: dict) -> dict:
        counts = {"free": 0, "moderate": 0, "heavy": 0, "critical": 0}
        total_halting = 0
        for d in congestion.values():
            counts[d["level"]] += 1
            total_halting += d["halting"]
        return {
            "level_counts": counts,
            "congested_edges": counts["heavy"] + counts["critical"],
            "critical_edges": counts["critical"],
            "total_halting": total_halting,
        }
