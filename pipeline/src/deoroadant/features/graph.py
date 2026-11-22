"""Road graph of Olomouc from OpenStreetMap.

Ways with a `highway` tag that touch the city boundary (+ a margin for entry roads)
are split into segments at intersections. Each segment becomes one row of
`graph_edges.parquet` (undirected; direction is handled by `oneway` and the per-direction
lane counts). Node attributes (signals, crossings, …) go to `graph_nodes.parquet`.

Canonical key: edge_id = osm_way_id * 1000 + segment index within the way.

Run: uv run python -I -m deoroadant.features.graph
"""

from __future__ import annotations

import json
import re
import time
from collections import Counter

import geopandas as gpd
import numpy as np
import osmium
import pandas as pd
import shapely
from shapely.geometry import LineString, Point
from shapely.ops import transform
from shapely.prepared import prep

from ..config import CRS_WGS84, CRS_WORK, processed_dir, raw_dir

PBF = "olomoucky-latest.osm.pbf"
CITY_RELATION_ID = 437057  # Olomouc municipality, ref CZ0712500496
MARGIN_M = 1500  # keep roads up to this far outside the boundary (entry roads, gateways)

CAR_CLASSES = {
    "motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link",
    "secondary", "secondary_link", "tertiary", "tertiary_link", "unclassified",
    "residential", "living_street", "service", "road",
}
NON_CAR_CLASSES = {"pedestrian", "footway", "cycleway", "path", "steps", "track", "bridleway"}
KEEP_CLASSES = CAR_CLASSES | NON_CAR_CLASSES

# Capacity per lane (veh/h), urban values incl. intersection losses, a starting point for calibration.
CAP_PER_LANE = {
    "motorway": 1800, "motorway_link": 1400, "trunk": 1600, "trunk_link": 1200,
    "primary": 1100, "primary_link": 1000, "secondary": 950, "secondary_link": 900,
    "tertiary": 850, "tertiary_link": 800, "unclassified": 650, "residential": 550,
    "living_street": 250, "service": 300, "road": 500,
}
DEFAULT_SPEED_URBAN = {
    "motorway": 130, "motorway_link": 80, "trunk": 80, "trunk_link": 60, "living_street": 20,
    "service": 20, "track": 20,
}
DEFAULT_SPEED_RURAL = {
    "motorway": 130, "motorway_link": 80, "trunk": 110, "trunk_link": 70, "primary": 90,
    "secondary": 90, "tertiary": 90, "unclassified": 70, "living_street": 20, "service": 20,
}
MAXSPEED_ZONES = {
    "cz:urban": 50, "cz:rural": 90, "cz:trunk": 110, "cz:motorway": 130,
    "cz:living_street": 20, "walk": 6, "none": 130,
}
ROAD_ADMIN_HINT = re.compile(r"^(D\d+|\d+)$")

NODE_KEYS = ("highway", "railway", "crossing", "traffic_calming", "barrier", "traffic_signals")


# --------------------------------------------------------------------------- parsing helpers


def _num(value: str | None) -> float | None:
    if value is None:
        return None
    m = re.search(r"\d+(?:[.,]\d+)?", value)
    return float(m.group().replace(",", ".")) if m else None


def parse_maxspeed(value: str | None) -> float | None:
    if value is None:
        return None
    v = value.strip().lower()
    if v in MAXSPEED_ZONES:
        return float(MAXSPEED_ZONES[v])
    if "mph" in v:
        n = _num(v)
        return n * 1.609 if n else None
    return _num(v)


def parse_lanes(value: str | None) -> int | None:
    if value is None:
        return None
    parts = [_num(p) for p in value.split(";")]
    parts = [int(p) for p in parts if p]
    return max(parts) if parts else None


def parse_oneway(tags: dict[str, str]) -> int:
    v = tags.get("oneway", "").lower()
    if v in ("yes", "1", "true"):
        return 1
    if v in ("-1", "reverse"):
        return -1
    if v == "no":
        return 0
    if tags.get("junction") in ("roundabout", "circular"):
        return 1
    if tags.get("highway") in ("motorway", "motorway_link"):
        return 1
    return 0


def _denied(value: str | None) -> bool:
    # "permit": a special permit, e.g. the bus-only street in front of the main station
    # (motorcar=no, motor_vehicle=permit). "destination" and "delivery" stay open: residents use them.
    return value in ("no", "private", "agricultural", "forestry", "military", "emergency", "permit")


def _first(tags: dict[str, str], *keys: str) -> str | None:
    """The most specific access tag present (OSM: motorcar overrides motor_vehicle, then vehicle, then access)."""
    return next((tags[k] for k in keys if k in tags), None)


def mode_access(tags: dict[str, str], hw: str) -> dict[str, object]:
    access = tags.get("access")
    car_ok = hw in CAR_CLASSES and not _denied(_first(tags, "motorcar", "motor_vehicle", "vehicle", "access"))
    if tags.get("service") in ("emergency_access",):
        car_ok = False

    maxweight = _num(tags.get("maxweight"))
    hgv = tags.get("hgv")
    truck_ok = car_ok and not _denied(hgv) and not (maxweight is not None and maxweight < 12)
    truck_destination_only = truck_ok and (hgv == "destination" or tags.get("hgv:conditional") is not None)

    bicycle = tags.get("bicycle")
    if hw in ("motorway", "motorway_link", "trunk", "trunk_link"):
        bike_ok = bicycle in ("yes", "designated")  # CZ: motorways and expressways closed to bikes
    elif hw in ("footway", "pedestrian", "steps"):
        bike_ok = bicycle in ("yes", "designated", "permissive")
    else:
        bike_ok = not _denied(bicycle) and not (access in ("no", "private") and bicycle is None)

    foot = tags.get("foot")
    if hw in ("motorway", "motorway_link", "trunk", "trunk_link"):
        walk_ok = foot in ("yes", "designated")
    else:
        walk_ok = not _denied(foot) and not (access in ("no", "private") and foot is None)
    if tags.get("sidewalk") == "separate":
        walk_ok = False  # pedestrians use the separately mapped sidewalk

    return {
        "car_ok": car_ok,
        "truck_ok": truck_ok,
        "truck_destination_only": truck_destination_only,
        "bike_ok": bike_ok,
        "walk_ok": walk_ok,
        "maxweight_t": maxweight,
    }


# --------------------------------------------------------------------------- OSM passes


def load_boundary(pbf: str) -> shapely.Geometry:
    wkb = osmium.geom.WKBFactory()
    fp = (
        osmium.FileProcessor(pbf)
        .with_areas(osmium.filter.TagFilter(("boundary", "administrative")))
        .with_filter(osmium.filter.EntityFilter(osmium.osm.AREA))
    )
    for area in fp:
        if not area.from_way() and area.orig_id() == CITY_RELATION_ID:
            return shapely.from_wkb(wkb.create_multipolygon(area))
    raise RuntimeError("Olomouc boundary relation not found in the extract")


def read_osm(pbf: str, area_wgs: shapely.Geometry):
    minx, miny, maxx, maxy = area_wgs.bounds
    area_p = prep(area_wgs)
    ways: list[dict] = []
    node_tags: dict[int, dict[str, str]] = {}

    fp = osmium.FileProcessor(pbf).with_locations().with_filter(osmium.filter.KeyFilter(*NODE_KEYS))
    for obj in fp:
        if obj.is_node():
            loc = obj.location
            if not loc.valid() or not (minx <= loc.lon <= maxx and miny <= loc.lat <= maxy):
                continue
            tags = {k: v for k, v in obj.tags if k in NODE_KEYS or k.startswith("crossing")}
            if tags:
                node_tags[obj.id] = tags
        elif obj.is_way():
            hw = obj.tags.get("highway")
            if hw not in KEEP_CLASSES or obj.tags.get("area") == "yes":
                continue
            ids, coords = [], []
            ok = True
            for n in obj.nodes:
                if not n.location.valid():
                    ok = False
                    break
                ids.append(n.ref)
                coords.append((n.location.lon, n.location.lat))
            if not ok or len(ids) < 2:
                continue
            xs = [c[0] for c in coords]
            ys = [c[1] for c in coords]
            if max(xs) < minx or min(xs) > maxx or max(ys) < miny or min(ys) > maxy:
                continue
            if not any(area_p.contains(Point(c)) for c in coords[:: max(1, len(coords) // 8)] + [coords[-1]]):
                continue
            ways.append({"way_id": obj.id, "ids": ids, "coords": coords, "tags": dict(obj.tags)})
    return ways, node_tags


def split_segments(ways: list[dict]) -> list[dict]:
    usage: Counter[int] = Counter()
    for w in ways:
        usage.update(w["ids"])
    segments = []
    for w in ways:
        ids, coords = w["ids"], w["coords"]
        cut = [0] + [i for i in range(1, len(ids) - 1) if usage[ids[i]] > 1] + [len(ids) - 1]
        for seq, (a, b) in enumerate(zip(cut[:-1], cut[1:])):
            if seq >= 1000:
                raise RuntimeError(f"way {w['way_id']} has more than 1000 segments")
            segments.append(
                {
                    "edge_id": w["way_id"] * 1000 + seq,
                    "osm_way_id": w["way_id"],
                    "seq": seq,
                    "u": ids[a],
                    "v": ids[b],
                    "interior_nodes": ids[a + 1 : b],
                    "geometry": LineString(coords[a : b + 1]),
                    "tags": w["tags"],
                }
            )
    return segments


# --------------------------------------------------------------------------- build


def edge_attributes(seg: dict, in_city: bool, node_tags: dict[int, dict[str, str]]) -> dict:
    t = seg["tags"]
    hw = t.get("highway")
    oneway = parse_oneway(t)

    lanes = parse_lanes(t.get("lanes"))
    lanes_fwd = parse_lanes(t.get("lanes:forward"))
    lanes_bwd = parse_lanes(t.get("lanes:backward"))
    lanes_source = "tag" if lanes else "default"
    if oneway != 0:
        n = lanes or (2 if hw in ("motorway", "trunk") else 1)
        lanes_fwd, lanes_bwd = (n, 0) if oneway == 1 else (0, n)
    else:
        if lanes_fwd is None and lanes_bwd is None:
            per_dir = max(1, (lanes or 2) // 2)
            lanes_fwd = lanes_bwd = per_dir
        lanes_fwd = lanes_fwd or max(1, (lanes or 2) - (lanes_bwd or 0))
        lanes_bwd = lanes_bwd or max(1, (lanes or 2) - lanes_fwd)

    maxspeed = parse_maxspeed(t.get("maxspeed"))
    speed_source = "tag"
    if maxspeed is None:
        speed_source = "default"
        table = DEFAULT_SPEED_URBAN if in_city else DEFAULT_SPEED_RURAL
        maxspeed = float(table.get(hw, 50 if in_city else 90))

    interior = seg["interior_nodes"]
    n_signals = sum(1 for n in interior if node_tags.get(n, {}).get("highway") == "traffic_signals")
    n_crossings = sum(1 for n in interior if node_tags.get(n, {}).get("highway") == "crossing")
    n_calming = sum(1 for n in interior if "traffic_calming" in node_tags.get(n, {}))

    access = mode_access(t, hw)
    ref = t.get("ref")
    return {
        "edge_id": seg["edge_id"],
        "osm_way_id": seg["osm_way_id"],
        "seq": seg["seq"],
        "u": seg["u"],
        "v": seg["v"],
        "highway": hw,
        "name": t.get("name"),
        "ref": ref,
        "oneway": oneway,
        "lanes_total": lanes,
        "lanes_fwd": lanes_fwd,
        "lanes_bwd": lanes_bwd,
        "lanes_source": lanes_source,
        "maxspeed_kmh": maxspeed,
        "maxspeed_source": speed_source,
        "cap_per_lane_vph": CAP_PER_LANE.get(hw),
        "surface": t.get("surface"),
        "smoothness": t.get("smoothness"),
        "lit": t.get("lit"),
        "width_m": _num(t.get("width")),
        "sidewalk": t.get("sidewalk") or t.get("sidewalk:both"),
        "cycleway": t.get("cycleway") or t.get("cycleway:both") or t.get("cycleway:right") or t.get("cycleway:left"),
        "hgv": t.get("hgv"),
        "maxheight_m": _num(t.get("maxheight")),
        "junction": t.get("junction"),
        "bridge": t.get("bridge") not in (None, "no"),
        "tunnel": t.get("tunnel") not in (None, "no"),
        "service": t.get("service"),
        "parking_tags": json.dumps(
            {k: v for k, v in t.items() if k.startswith("parking")}, ensure_ascii=False
        ) if any(k.startswith("parking") for k in t) else None,
        "n_interior_signals": n_signals,
        "n_interior_crossings": n_crossings,
        "n_traffic_calming": n_calming,
        "in_city": in_city,
        "tags_json": json.dumps(t, ensure_ascii=False),
        **access,
    }


def build() -> dict[str, int]:
    t0 = time.time()
    pbf = str(raw_dir("osm") / PBF)
    city = load_boundary(pbf)
    to_work = gpd.GeoSeries([city], crs=CRS_WGS84).to_crs(CRS_WORK)
    area = gpd.GeoSeries([to_work.iloc[0].buffer(MARGIN_M)], crs=CRS_WORK).to_crs(CRS_WGS84).iloc[0]

    ways, node_tags = read_osm(pbf, area)
    segments = split_segments(ways)

    geoms = gpd.GeoSeries([s["geometry"] for s in segments], crs=CRS_WGS84)
    city_work_p = prep(to_work.iloc[0])
    mids = geoms.to_crs(CRS_WORK).interpolate(0.5, normalized=True)
    in_city = np.array([city_work_p.contains(p) for p in mids])

    rows = [edge_attributes(s, bool(ic), node_tags) for s, ic in zip(segments, in_city)]
    edges = gpd.GeoDataFrame(rows, geometry=list(geoms), crs=CRS_WGS84)
    edges["length_m"] = geoms.to_crs(CRS_WORK).length.round(2).values

    # nodes = segment endpoints
    endpoint_ids = pd.unique(np.concatenate([edges["u"].values, edges["v"].values]))
    coords: dict[int, tuple[float, float]] = {}
    for s in segments:
        c = s["geometry"].coords
        coords[s["u"]] = c[0]
        coords[s["v"]] = c[-1]
    deg = Counter(edges["u"].tolist() + edges["v"].tolist())
    car_deg = Counter(edges.loc[edges.car_ok, "u"].tolist() + edges.loc[edges.car_ok, "v"].tolist())
    nodes = pd.DataFrame({"node_id": endpoint_ids})
    nodes["lon"] = [coords[n][0] for n in endpoint_ids]
    nodes["lat"] = [coords[n][1] for n in endpoint_ids]
    nodes["degree"] = [deg[n] for n in endpoint_ids]
    nodes["car_degree"] = [car_deg[n] for n in endpoint_ids]
    for key, val, col in [
        ("highway", "traffic_signals", "traffic_signals"),
        ("highway", "crossing", "crossing"),
        ("highway", "stop", "stop_sign"),
        ("highway", "give_way", "give_way"),
        ("highway", "mini_roundabout", "mini_roundabout"),
        ("railway", "level_crossing", "level_crossing"),
    ]:
        nodes[col] = [node_tags.get(n, {}).get(key) == val for n in endpoint_ids]
    nodes["traffic_calming"] = [node_tags.get(n, {}).get("traffic_calming") for n in endpoint_ids]
    nodes = gpd.GeoDataFrame(nodes, geometry=gpd.points_from_xy(nodes.lon, nodes.lat), crs=CRS_WGS84)

    out = processed_dir()
    edges.to_parquet(out / "graph_edges.parquet", index=False)
    nodes.to_parquet(out / "graph_nodes.parquet", index=False)
    gpd.GeoDataFrame({"name": ["Olomouc"], "ref": ["CZ0712500496"]}, geometry=[city], crs=CRS_WGS84).to_parquet(
        out / "city_boundary.parquet", index=False
    )

    stats = {
        "ways": len(ways),
        "edges": len(edges),
        "edges_in_city": int(edges.in_city.sum()),
        "car_edges": int(edges.car_ok.sum()),
        "nodes": len(nodes),
        "signal_nodes": int(nodes.traffic_signals.sum()),
        "seconds": round(time.time() - t0, 1),
    }
    return stats


def main() -> None:
    stats = build()
    print(json.dumps(stats, indent=1))


if __name__ == "__main__":
    main()
