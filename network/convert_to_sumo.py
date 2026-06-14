"""
Phase 2 — Convert the raw OSM into a SUMO network with netconvert.

netconvert does the heavy lifting: it builds intersections, infers lane counts
and one-ways, guesses traffic signals, joins clustered junctions, and projects
everything into a metric coordinate system (with the offset needed to convert
back to lon/lat for the map).
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from config import settings as C  # noqa: E402

C.ensure_sumo_home()
import sumolib  # noqa: E402


NETCONVERT_OPTS = [
    "--proj.utm",                       # metric UTM projection (correct distances)
    "--geometry.remove",                # simplify chains of nodes
    "--roundabouts.guess",
    "--ramps.guess",
    "--junctions.join",                 # merge clustered intersections
    "--junctions.corner-detail", "5",
    "--tls.guess-signals",              # recover signalised junctions
    "--tls.discard-simple",             # drop trivial 1-approach signals
    "--tls.join",                       # join adjacent signals into one program
    "--tls.default-type", "actuated",
    "--keep-edges.by-vclass", "passenger",
    "--remove-edges.isolated",
    "--no-turnarounds.tls", "true",
    "--no-turnarounds", "true",
    "--default.lanenumber", "1",
    "--default.speed", "13.9",          # ~50 km/h default where OSM is silent
    "--junctions.limit-turn-speed", "5.5",
]


def convert(osm: Path = C.OSM_FILE, net: Path = C.NET_FILE) -> Path:
    if not osm.exists():
        raise FileNotFoundError(f"{osm} missing — run network.extract_delhi first")
    netconvert = sumolib.checkBinary("netconvert")
    cmd = [netconvert, "--osm-files", str(osm), "-o", str(net), *NETCONVERT_OPTS]
    print(f"[convert] running netconvert -> {net.name}")
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        sys.stderr.write(proc.stdout + "\n" + proc.stderr + "\n")
        raise RuntimeError("netconvert failed")
    # Surface the useful summary lines (edge/node/tls counts).
    for line in (proc.stderr + proc.stdout).splitlines():
        if any(k in line for k in ("Success", "edges", "nodes", "traffic light")):
            print("   ", line.strip())
    print(f"[convert] wrote {net}")
    return net


def main() -> None:
    convert()


if __name__ == "__main__":
    main()
