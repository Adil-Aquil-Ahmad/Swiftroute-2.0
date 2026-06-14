#!/usr/bin/env bash
# SwiftRoute one-stop runner.
#
#   ./run.sh setup      install Python dependencies
#   ./run.sh network    extract Delhi roads + build the SUMO network (Phases 1-2)
#   ./run.sh trips       generate 30k routed vehicles (Phase 3)
#   ./run.sh pipeline   network + trips (everything the sim needs)
#   ./run.sh serve      launch the dashboard at http://127.0.0.1:8000 (Phases 10-11)
#   ./run.sh compare    run baseline vs SwiftRoute and print the A/B table (Phase 12)
#   ./run.sh demo       build data if missing, then serve  (default)
set -e
cd "$(dirname "$0")"
CMD="${1:-demo}"

case "$CMD" in
  setup)    pip3 install -r requirements.txt ;;
  network)  python3 -m network.build_network ;;
  trips)    python3 -m simulation.generate_trips --stress ;;
  pipeline) python3 -m network.build_network && python3 -m simulation.generate_trips --stress ;;
  serve)    python3 -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 ;;
  compare)  python3 run_comparison.py "${@:2}" ;;
  demo)
    [ -f data/delhi.net.xml ] || python3 -m network.build_network
    [ -f data/delhi.rou.xml ] || python3 -m simulation.generate_trips --stress
    echo "Opening dashboard at http://127.0.0.1:8000 ..."
    python3 -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 ;;
  *) echo "unknown command: $CMD"; grep '^#' "$0" | sed 's/^# \{0,1\}//'; exit 1 ;;
esac
