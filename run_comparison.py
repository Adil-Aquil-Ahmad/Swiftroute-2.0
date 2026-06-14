"""
Phase 12 — Baseline vs SwiftRoute comparison (the money shot).

Runs the full simulation twice, headless and at max speed:
  * baseline   -> fixed-time signals, no rerouting
  * swiftroute -> adaptive signals + predictive rerouting

Then reports the deltas (travel time, queues, congestion, throughput) and
writes data/comparison.json for the dashboard's comparison panel.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from config import settings as C  # noqa: E402
from simulation.traffic_controller import SwiftRouteSimulation  # noqa: E402


def run_mode(mode: str, end: int) -> dict:
    C.SIM_END = end  # allow a shortened window for quick runs
    print(f"\n[compare] running '{mode}' to {end}s ...")
    sim = SwiftRouteSimulation(mode=mode, speed=0.0, live=False)
    snap = sim.run_to_completion()
    print(f"[compare] '{mode}' done: arrived={snap.get('arrived')} "
          f"avg_tt={snap.get('avg_travel_time_min')}min "
          f"avg_queue={snap.get('avg_halting')} teleports={snap.get('teleports')}")
    return snap


def pct(base: float, new: float, lower_is_better: bool) -> float:
    if base == 0:
        return 0.0
    change = (new - base) / base * 100.0
    return round(-change if lower_is_better else change, 1)


METRICS = [
    # (key, label, lower_is_better, unit)
    ("avg_travel_time_min", "Avg travel time", True, "min"),
    ("avg_speed_overall_kmh", "Avg network speed", False, "km/h"),
    ("avg_halting", "Avg queue length", True, "veh"),
    ("peak_halting", "Peak queue length", True, "veh"),
    ("avg_congested", "Avg congested roads", True, ""),
    ("peak_congested", "Peak congested roads", True, ""),
    ("arrived", "Trips completed", False, ""),
    ("teleports", "Gridlock teleports", True, ""),
]


def build_report(base: dict, swift: dict) -> dict:
    rows = []
    for key, label, lower, unit in METRICS:
        b, s = base.get(key, 0), swift.get(key, 0)
        rows.append({
            "key": key, "label": label, "unit": unit,
            "baseline": b, "swiftroute": s,
            "improvement_pct": pct(b, s, lower),
        })
    return {
        "vehicles": max(base.get("departed", 0), swift.get("departed", 0)),
        "reroutes": swift.get("reroutes", 0),
        "rows": rows,
    }


def print_table(report: dict) -> None:
    print("\n" + "=" * 74)
    print(f"  SwiftRoute vs Baseline   ({report['vehicles']} vehicles, "
          f"{report['reroutes']} reroutes)")
    print("=" * 74)
    print(f"  {'Metric':<24}{'Baseline':>14}{'SwiftRoute':>14}{'Improvement':>16}")
    print("  " + "-" * 70)
    for r in report["rows"]:
        u = f" {r['unit']}" if r["unit"] else ""
        imp = r["improvement_pct"]
        arrow = "▲" if imp > 0 else ("▼" if imp < 0 else "·")
        print(f"  {r['label']:<24}{str(r['baseline'])+u:>14}"
              f"{str(r['swiftroute'])+u:>14}{arrow+' '+str(imp)+'%':>16}")
    print("=" * 74 + "\n")


def main() -> None:
    ap = argparse.ArgumentParser(description="SwiftRoute baseline vs adaptive")
    ap.add_argument("--end", type=int, default=C.SIM_END,
                    help="sim end time in seconds (default 09:00 = 32400)")
    args = ap.parse_args()

    base = run_mode("baseline", args.end)
    swift = run_mode("swiftroute", args.end)
    report = build_report(base, swift)
    C.COMPARISON_FILE.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print_table(report)
    print(f"[compare] wrote {C.COMPARISON_FILE}")


if __name__ == "__main__":
    main()
