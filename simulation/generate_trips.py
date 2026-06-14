"""
Phase 3 — Generate a large vehicle population and route it.

  1. Read the SUMO net, restrict origins/destinations to the largest strongly
     connected component (so trips are actually drivable end-to-end).
  2. Sample N trips with departure times drawn from a morning-peak distribution
     (mixture of a Gaussian around 08:00 and a uniform base over 07:00-09:00).
  3. Run duarouter to turn trips into fully-routed vehicles. Because every
     vehicle then has an explicit edge list, the prediction engine can see the
     *future* demand on every road before the cars arrive.
"""
from __future__ import annotations

import argparse
import random
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from config import settings as C  # noqa: E402

C.ensure_sumo_home()
import sumolib  # noqa: E402

RNG = random.Random(42)

VTYPES = """    <vType id="car" vClass="passenger" length="4.8" minGap="2.0" accel="2.6"
           decel="4.5" sigma="0.5" maxSpeed="16.7" color="0.9,0.9,1.0"/>
    <vType id="auto" vClass="passenger" length="3.2" minGap="1.5" accel="2.0"
           decel="4.0" sigma="0.7" maxSpeed="11.1" color="1.0,0.8,0.2"/>"""


def routable_edges(net) -> list[str]:
    """Edge IDs inside the largest strongly connected component."""
    import networkx as nx

    g = nx.DiGraph()
    for edge in net.getEdges():
        if edge.isSpecial() or not edge.allows("passenger"):
            continue
        u = edge.getID()
        g.add_node(u)
        for out in edge.getOutgoing():
            if out.allows("passenger"):
                g.add_edge(u, out.getID())
    if g.number_of_nodes() == 0:
        return []
    scc = max(nx.strongly_connected_components(g), key=len)
    # Keep edges long enough to host a departure/arrival.
    keep = [e for e in scc if net.getEdge(e).getLength() >= 12.0]
    print(f"[trips] largest SCC: {len(scc)} edges; usable (>=12m): {len(keep)}")
    return keep


def sample_depart() -> float:
    if RNG.random() < C.DEPART_PEAK_SHARE:
        t = RNG.gauss(C.DEPART_PEAK, C.DEPART_PEAK_SIGMA)
    else:
        t = RNG.uniform(C.SIM_BEGIN, C.SIM_END)
    return min(max(t, C.SIM_BEGIN), C.SIM_END - 1)


def write_trips(edges: list[str], count: int, out: Path) -> int:
    departs = sorted(sample_depart() for _ in range(count))
    lines = ['<?xml version="1.0" encoding="UTF-8"?>', "<routes>", VTYPES]
    n = 0
    for i, depart in enumerate(departs):
        frm = RNG.choice(edges)
        to = RNG.choice(edges)
        if frm == to:
            continue
        vtype = "car" if RNG.random() < 0.78 else "auto"
        lines.append(
            f'    <trip id="veh{i}" type="{vtype}" depart="{depart:.1f}" '
            f'from="{frm}" to="{to}"/>'
        )
        n += 1
    lines.append("</routes>")
    out.write_text("\n".join(lines), encoding="utf-8")
    print(f"[trips] wrote {n} trips -> {out.name}")
    return n


def route_trips(trips: Path = C.TRIPS_FILE, rou: Path = C.ROU_FILE) -> None:
    duarouter = sumolib.checkBinary("duarouter")
    cmd = [
        duarouter,
        "--net-file", str(C.NET_FILE),
        "--route-files", str(trips),
        "-o", str(rou),
        "--ignore-errors", "true",
        "--repair", "true",
        "--remove-loops", "true",
        "--departlane", "best",
        "--departspeed", "max",
        "--routing-threads", "8",
        "--no-step-log", "true",
        "--no-warnings", "true",
    ]
    print("[trips] routing with duarouter (this can take a moment at scale)...")
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        sys.stderr.write(proc.stdout + "\n" + proc.stderr + "\n")
        raise RuntimeError("duarouter failed")
    # duarouter writes <rou>.alt.xml too; we only need the main file.
    routed = Path(str(rou)).read_text(encoding="utf-8").count("<vehicle ")
    print(f"[trips] routed {routed} vehicles -> {rou.name}")


def main() -> None:
    ap = argparse.ArgumentParser(description="Generate SwiftRoute vehicle demand")
    ap.add_argument("--count", type=int, default=C.VEHICLE_COUNT,
                    help=f"number of trips (default {C.VEHICLE_COUNT}, "
                         f"stress {C.VEHICLE_COUNT_STRESS})")
    ap.add_argument("--stress", action="store_true",
                    help=f"shortcut for --count {C.VEHICLE_COUNT_STRESS}")
    args = ap.parse_args()
    count = C.VEHICLE_COUNT_STRESS if args.stress else args.count

    net = sumolib.net.readNet(str(C.NET_FILE))
    edges = routable_edges(net)
    if len(edges) < 2:
        raise RuntimeError("network has no routable component — rebuild it")
    write_trips(edges, count, C.TRIPS_FILE)
    route_trips()
    print("[trips] done.")


if __name__ == "__main__":
    main()
