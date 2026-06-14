"""
Phase 8 — Adaptive traffic-signal control (simplified max-pressure).

Both modes drive the signals through the *same* phase order, so the comparison
is fair and isolates the algorithm:

  * baseline   -> every green phase gets a fixed split (dumb fixed-time signals).
  * swiftroute -> each green phase's duration is set from the live "pressure"
                  (upstream queue minus downstream queue) on the approaches it
                  serves, within [MIN_GREEN, MAX_GREEN]. Busy approaches get
                  more green; empty ones get cut short so the cycle reaches the
                  congested movement sooner.

It also watches for oversaturated junctions (queues that never clear) and flags
them as anomalies needing attention — a nod to signal-health monitoring.
"""
from __future__ import annotations

import sys
from pathlib import Path

import traci.constants as tc

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from config import settings as C  # noqa: E402

FIXED_GREEN = (C.SIGNAL_MIN_GREEN + C.SIGNAL_MAX_GREEN) // 2  # baseline split
PRESSURE_SCALE = 2.5
ANOMALY_QUEUE = 25       # sustained halting across a junction
ANOMALY_TICKS = 30       # ... for this many control ticks -> flag


class SignalController:
    def __init__(self, conn, net, adaptive: bool):
        self.conn = conn
        self.net = net
        self.adaptive = adaptive
        self.tls_ids = list(conn.trafficlight.getIDList())
        self.green_moves: dict[str, dict[int, list[tuple[str, str]]]] = {}
        self.green_phases: dict[str, set[int]] = {}
        self.in_lanes: set[str] = set()
        self._last_phase: dict[str, int] = {}
        self._anomaly_counter: dict[str, int] = {}
        self._last_pressure: dict[str, float] = {}
        self._last_queue: dict[str, int] = {}
        self._init_programs()

    def _init_programs(self) -> None:
        for tls in self.tls_ids:
            links = self.conn.trafficlight.getControlledLinks(tls)
            logic = self.conn.trafficlight.getAllProgramLogics(tls)[0]
            self.green_moves[tls] = {}
            self.green_phases[tls] = set()
            for p_idx, phase in enumerate(logic.phases):
                state = phase.state
                if "y" in state.lower() and "g" not in state.lower():
                    continue  # pure yellow/transition phase
                moves = []
                is_green = False
                for i, ch in enumerate(state):
                    if ch in "Gg" and i < len(links) and links[i]:
                        is_green = True
                        for conn_tuple in links[i]:
                            moves.append((conn_tuple[0], conn_tuple[1]))
                if is_green:
                    self.green_phases[tls].add(p_idx)
                    self.green_moves[tls][p_idx] = moves
                    for in_lane, out_lane in moves:
                        if in_lane:
                            self.in_lanes.add(in_lane)
                        if out_lane:
                            self.in_lanes.add(out_lane)
            self._anomaly_counter[tls] = 0
        # Bulk-subscribe the controlled lanes for queue readings.
        for lane in self.in_lanes:
            self.conn.lane.subscribe(lane, [tc.LAST_STEP_VEHICLE_HALTING_NUMBER])

    def _lane_queues(self) -> dict:
        res = self.conn.lane.getAllSubscriptionResults()
        return {ln: r.get(tc.LAST_STEP_VEHICLE_HALTING_NUMBER, 0)
                for ln, r in res.items()}

    def _phase_pressure(self, tls: str, phase: int, queues: dict) -> float:
        moves = self.green_moves[tls].get(phase, [])
        pressure = 0.0
        for in_lane, out_lane in moves:
            pressure += queues.get(in_lane, 0) - 0.5 * queues.get(out_lane, 0)
        return pressure

    def step(self) -> None:
        """Run every simulation step (cheap; only ~tens of junctions)."""
        queues = self._lane_queues()
        for tls in self.tls_ids:
            phase = self.conn.trafficlight.getPhase(tls)
            # Total junction queue (for anomaly detection + UI).
            jq = 0
            for moves in self.green_moves[tls].values():
                for in_lane, _ in moves:
                    jq += queues.get(in_lane, 0)
            self._last_queue[tls] = jq
            self._anomaly_counter[tls] = (
                self._anomaly_counter[tls] + 1 if jq > ANOMALY_QUEUE else 0
            )

            # Only act when a *green* phase has just begun.
            if phase not in self.green_phases[tls]:
                continue
            if self._last_phase.get(tls) == phase:
                # still inside the same green; keep recorded pressure for UI
                continue
            self._last_phase[tls] = phase

            pressure = self._phase_pressure(tls, phase, queues)
            self._last_pressure[tls] = pressure
            if self.adaptive:
                dur = C.SIGNAL_MIN_GREEN + PRESSURE_SCALE * max(0.0, pressure)
                dur = max(C.SIGNAL_MIN_GREEN, min(C.SIGNAL_MAX_GREEN, dur))
            else:
                dur = FIXED_GREEN
            self.conn.trafficlight.setPhaseDuration(tls, float(dur))

    def snapshot(self) -> list:
        out = []
        for tls in self.tls_ids:
            out.append({
                "id": tls,
                "phase": self.conn.trafficlight.getPhase(tls),
                "state": self.conn.trafficlight.getRedYellowGreenState(tls),
                "queue": self._last_queue.get(tls, 0),
                "pressure": round(self._last_pressure.get(tls, 0.0), 1),
                "adaptive": self.adaptive,
                "anomaly": self._anomaly_counter.get(tls, 0) >= ANOMALY_TICKS,
            })
        return out
