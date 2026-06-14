"""
Phase 1 — Extract the real Delhi road network.

Strategy:
  1. Geocode the study area with OSMnx to get an accurate bounding box.
  2. Download raw OpenStreetMap XML for that bbox from the Overpass API,
     filtered to drivable roads. netconvert (Phase 2) consumes this directly,
     which is the canonical and most faithful OSM -> SUMO path (it recovers
     lane counts, one-ways, turn restrictions and traffic signals for us).

Falls back to a fixed central-Delhi bbox if geocoding is unavailable so the
pipeline still runs offline-ish.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from config import settings as C  # noqa: E402

OVERPASS_ENDPOINTS = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
)


def geocode_bbox() -> tuple[float, float, float, float]:
    """Return (south, west, north, east) for the study area, buffered.

    Tries a polygon geocode first; if the place only resolves to a point
    (common for 'Connaught Place'), buffers around that point; finally falls
    back to a fixed central-Delhi bbox so the pipeline never hard-fails.
    """
    b = C.AREA_BUFFER_DEG
    try:
        import osmnx as ox

        try:
            gdf = ox.geocode_to_gdf(C.AREA_PLACE)
            west, south, east, north = gdf.total_bounds  # minx, miny, maxx, maxy
            bbox = (south - b, west - b, north + b, east + b)
            print(f"[extract] geocoded polygon '{C.AREA_PLACE}' -> {tuple(round(v,4) for v in bbox)}")
            return bbox
        except Exception:
            lat, lon = ox.geocode(C.AREA_PLACE)  # point fallback
            bbox = (lat - b, lon - b, lat + b, lon + b)
            print(f"[extract] geocoded point '{C.AREA_PLACE}' ({lat:.4f},{lon:.4f}) -> {tuple(round(v,4) for v in bbox)}")
            return bbox
    except Exception as exc:  # pragma: no cover - network/geocode failure
        print(f"[extract] geocoding failed ({exc}); using fallback bbox")
        return C.AREA_FALLBACK_BBOX


def build_query(bbox: tuple[float, float, float, float]) -> str:
    south, west, north, east = bbox
    excl = C.OSM_HIGHWAY_EXCLUDE
    # Pull drivable ways + the nodes they reference (the `>;` recursion).
    return f"""
[out:xml][timeout:180];
(
  way["highway"]["highway"!~"{excl}"]({south},{west},{north},{east});
);
(._;>;);
out body;
""".strip()


def download_osm(bbox: tuple[float, float, float, float], out: Path) -> Path:
    query = build_query(bbox)
    last_err: Exception | None = None
    for endpoint in OVERPASS_ENDPOINTS:
        try:
            print(f"[extract] querying Overpass: {endpoint}")
            resp = requests.post(
                endpoint,
                data={"data": query},
                headers={"User-Agent": "SwiftRoute/1.0 (traffic-sim)"},
                timeout=200,
            )
            resp.raise_for_status()
            text = resp.text
            if "<osm" not in text:
                raise ValueError("response did not contain OSM XML")
            out.write_text(text, encoding="utf-8")
            ways = text.count("<way ")
            nodes = text.count("<node ")
            print(f"[extract] saved {out}  ({nodes} nodes, {ways} ways, {len(text)//1024} KB)")
            return out
        except Exception as exc:
            last_err = exc
            print(f"[extract] endpoint failed: {exc}; retrying...")
            time.sleep(2)
    raise RuntimeError(f"all Overpass endpoints failed: {last_err}")


def main() -> None:
    bbox = geocode_bbox()
    download_osm(bbox, C.OSM_FILE)
    print("[extract] done.")


if __name__ == "__main__":
    main()
