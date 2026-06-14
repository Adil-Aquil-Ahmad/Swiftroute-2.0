"""
AI layer — short-horizon congestion forecaster.

A small PyTorch MLP that learns, online, to map a per-edge feature vector
[current_score, recent_trend, future_demand_ratio, occupancy] onto the
congestion score one horizon ahead. It trains on its own observations as the
simulation runs (the label for features seen `lag` steps ago is the score now).

Everything degrades gracefully: if torch is missing or the model hasn't seen
enough data yet, `predict_batch` returns a transparent heuristic blend instead.
"""
from __future__ import annotations

import sys
from collections import deque
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from config import settings as C  # noqa: E402

N_FEATURES = 4

try:
    import torch
    import torch.nn as nn
    _TORCH = True
except Exception:  # pragma: no cover
    _TORCH = False


if _TORCH:
    class _Net(nn.Module):
        def __init__(self) -> None:
            super().__init__()
            self.net = nn.Sequential(
                nn.Linear(N_FEATURES, 32), nn.ReLU(),
                nn.Linear(32, 16), nn.ReLU(),
                nn.Linear(16, 1), nn.Sigmoid(),
            )

        def forward(self, x):
            return self.net(x).squeeze(-1)


class CongestionForecaster:
    def __init__(self, lag_ticks: int = 6) -> None:
        self.enabled = _TORCH and C.USE_TORCH_FORECAST
        self.lag = lag_ticks
        self.trained_batches = 0
        self._pending: deque = deque(maxlen=lag_ticks + 1)  # (edge_ids, features)
        self._buffer: deque = deque(maxlen=4000)            # (feature, label)
        if self.enabled:
            self.model = _Net()
            self.opt = torch.optim.Adam(self.model.parameters(), lr=5e-3)
            self.loss_fn = torch.nn.MSELoss()

    @property
    def ready(self) -> bool:
        return self.enabled and self.trained_batches >= 5

    def predict_batch(self, edge_ids: list[str], features: dict) -> dict:
        """features: edge_id -> [score, trend, demand_ratio, occ]. -> edge_id->score."""
        # Heuristic baseline used until the model is warmed up.
        heuristic = {
            e: min(1.0, max(0.0,
                   0.55 * f[0] + 0.30 * f[2] + 0.15 * max(0.0, f[1]) + f[0] * 0.0))
            for e, f in features.items()
        }
        if not self.ready:
            out = heuristic
        else:
            xs = torch.tensor([features[e] for e in edge_ids], dtype=torch.float32)
            with torch.no_grad():
                pred = self.model(xs).clamp(0, 1).tolist()
            out = {e: round(0.5 * p + 0.5 * heuristic[e], 3)
                   for e, p in zip(edge_ids, pred)}
        # Stash current features so we can label them once the future arrives.
        self._pending.append((edge_ids, {e: features[e] for e in edge_ids}))
        return out

    def observe(self, current_scores: dict) -> None:
        """Pair features from `lag` ticks ago with the score realised now."""
        if not self.enabled or len(self._pending) <= self.lag:
            return
        edge_ids, feats = self._pending[0]
        for e in edge_ids:
            label = current_scores.get(e)
            if label is not None:
                self._buffer.append((feats[e], float(label)))
        self._train_step()

    def _train_step(self) -> None:
        if len(self._buffer) < 128:
            return
        idx = torch.randint(0, len(self._buffer), (128,))
        batch = [self._buffer[i] for i in idx.tolist()]
        x = torch.tensor([b[0] for b in batch], dtype=torch.float32)
        y = torch.tensor([b[1] for b in batch], dtype=torch.float32)
        self.opt.zero_grad()
        loss = self.loss_fn(self.model(x), y)
        loss.backward()
        self.opt.step()
        self.trained_batches += 1

    def status(self) -> dict:
        return {
            "enabled": self.enabled,
            "ready": self.ready,
            "trained_batches": self.trained_batches,
            "buffer": len(self._buffer) if self.enabled else 0,
        }
