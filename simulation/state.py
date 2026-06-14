"""
Thread-safe snapshot shared between the simulation thread and the API.

The simulation runs in a background thread and is the *only* thing that touches
libsumo. Every control tick it writes a plain-dict snapshot here; FastAPI
endpoints read copies. No SUMO calls ever happen on the request thread.
"""
from __future__ import annotations

import copy
import threading
from collections import deque


class SimulationState:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        with self._lock:
            self._metrics: dict = {}
            self._congestion: dict = {}     # edge_id -> {score, level, speed, veh}
            self._signals: list = []        # per-tls live state
            self._predictions: dict = {}    # {bottlenecks: [...], forecast: {...}}
            self._vehicles: list = []       # sampled [lon, lat, speed_level]
            self._history: deque = deque(maxlen=600)
            self._status = {"running": False, "mode": "swiftroute", "phase": "idle"}

    # -- writers (simulation thread) --------------------------------------- #
    def update(self, *, metrics=None, congestion=None, signals=None,
               predictions=None, vehicles=None, status=None,
               history_point=None) -> None:
        with self._lock:
            if metrics is not None:
                self._metrics = metrics
            if congestion is not None:
                self._congestion = congestion
            if signals is not None:
                self._signals = signals
            if predictions is not None:
                self._predictions = predictions
            if vehicles is not None:
                self._vehicles = vehicles
            if status is not None:
                self._status.update(status)
            if history_point is not None:
                self._history.append(history_point)

    # -- readers (API thread) ---------------------------------------------- #
    def metrics(self) -> dict:
        with self._lock:
            return dict(self._metrics)

    def congestion(self) -> dict:
        with self._lock:
            return dict(self._congestion)

    def signals(self) -> list:
        with self._lock:
            return copy.deepcopy(self._signals)

    def predictions(self) -> dict:
        with self._lock:
            return copy.deepcopy(self._predictions)

    def vehicles(self) -> list:
        with self._lock:
            return list(self._vehicles)

    def status(self) -> dict:
        with self._lock:
            return dict(self._status)

    def history(self) -> list:
        with self._lock:
            return list(self._history)


# Module-level singleton shared across the process.
STATE = SimulationState()
