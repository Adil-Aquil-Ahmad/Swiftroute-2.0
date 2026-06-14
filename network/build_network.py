"""
Orchestrates Phase 1 + 2 and exports map-ready geometry.

  build_network()  ==  extract_delhi  ->  convert_to_sumo  ->  export GeoJSON/TLS

The export step reads the SUMO network with sumolib and converts every edge
shape and traffic-light location from SUMO's metric XY back into lon/lat, so
the Leaflet frontend can draw the real road geometry and we can colour each
edge live by congestion.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from config import settings as C  # noqa: E402

C.ensure_sumo_home()
import sumolib  # noqa: E402


def _xy_to_lonlat(net, shape):
    return [list(net.convertXY2LonLat(x, y)) for (x, y) in shape]


def export_geometry(net_file: Path = C.NET_FILE) -> dict:
    """Write network.geojson (edges) and tls.json (traffic lights)."""
    net = sumolib.net.readNet(str(net_file), withInternal=False)

    features = []
    for edge in net.getEdges():
        if edge.isSpecial():  # internal junction edges
            continue
        coords = _xy_to_lonlat(net, edge.getShape())
        if len(coords) < 2:
            continue
        features.append({
            "type": "Feature",
            "geometry": {"type": "LineString", "coordinates": coords},
            "properties": {
                "id": edge.getID(),
                "lanes": edge.getLaneNumber(),
                "speed": round(edge.getSpeed(), 2),
                "length": round(edge.getLength(), 1),
                "name": edge.getName() or "",
                "from": edge.getFromNode().getID(),
                "to": edge.getToNode().getID(),
            },
        })
    geojson = {"type": "FeatureCollection", "features": features}
    C.GEOJSON_FILE.write_text(json.dumps(geojson), encoding="utf-8")

    # Traffic lights: place a marker at the centroid of the junctions they control.
    tls_meta = []
    for tls in net.getTrafficLights():
        node_xy = []
        for conn in tls.getConnections():
            # conn = (incoming_lane, outgoing_lane, linkIndex)
            try:
                node_xy.append(conn[0].getShape()[-1])
            except Exception:
                pass
        if not node_xy:
            continue
        cx = sum(p[0] for p in node_xy) / len(node_xy)
        cy = sum(p[1] for p in node_xy) / len(node_xy)
        lon, lat = net.convertXY2LonLat(cx, cy)
        tls_meta.append({
            "id": tls.getID(),
            "lon": lon,
            "lat": lat,
            "links": len(tls.getConnections()),
        })
    C.TLS_FILE.write_text(json.dumps(tls_meta), encoding="utf-8")

    stats = {
        "edges": len(features),
        "traffic_lights": len(tls_meta),
        "nodes": len(net.getNodes()),
    }
    print(f"[geometry] edges={stats['edges']} nodes={stats['nodes']} "
          f"tls={stats['traffic_lights']}")
    print(f"[geometry] wrote {C.GEOJSON_FILE.name}, {C.TLS_FILE.name}")
    return stats


def write_sumocfg() -> Path:
    """Phase 4 — the run configuration tying the net + routes together."""
    cfg = f"""<configuration>
    <input>
        <net-file value="{C.NET_FILE.name}"/>
        <route-files value="{C.ROU_FILE.name}"/>
    </input>
    <time>
        <begin value="{C.SIM_BEGIN}"/>
        <end value="{C.SIM_END}"/>
        <step-length value="{C.STEP_LENGTH}"/>
    </time>
    <processing>
        <time-to-teleport value="180"/>
        <max-depart-delay value="600"/>
        <ignore-route-errors value="true"/>
    </processing>
    <report>
        <no-step-log value="true"/>
        <duration-log.disable value="true"/>
    </report>
</configuration>
"""
    C.SUMOCFG_FILE.write_text(cfg, encoding="utf-8")
    print(f"[geometry] wrote {C.SUMOCFG_FILE.name}")
    return C.SUMOCFG_FILE


def build_network(skip_download: bool = False) -> dict:
    from network import extract_delhi, convert_to_sumo

    if not skip_download or not C.OSM_FILE.exists():
        extract_delhi.main()
    convert_to_sumo.convert()
    stats = export_geometry()
    write_sumocfg()
    return stats


if __name__ == "__main__":
    skip = "--skip-download" in sys.argv
    build_network(skip_download=skip)
