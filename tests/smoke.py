"""Quick integration smoke test: run the engine stack for a few wall-seconds."""
import sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from simulation.traffic_controller import SwiftRouteSimulation
from simulation.state import STATE

mode = sys.argv[1] if len(sys.argv) > 1 else "swiftroute"
secs = float(sys.argv[2]) if len(sys.argv) > 2 else 8.0

sim = SwiftRouteSimulation(mode=mode, speed=0.0, live=True)
sim.start()
time.sleep(secs)
sim.stop()

m = STATE.metrics()
print("\n===== SMOKE RESULT (%s) =====" % mode)
for k in ("backend", "clock", "running", "departed", "arrived", "avg_speed_kmh",
          "total_halting", "congested_edges", "critical_edges", "reroutes",
          "teleports", "throughput_per_min"):
    print(f"  {k:20} {m.get(k)}")
print("  signals tracked     ", len(STATE.signals()))
print("  bottlenecks         ", STATE.predictions().get("bottleneck_count"))
print("  vehicle sample      ", len(STATE.vehicles()))
print("  forecaster          ", STATE.predictions().get("model"))
