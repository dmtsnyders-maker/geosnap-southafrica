"""Travel-time catchments: the area you can reach from each point in N minutes by car, on foot or by bike.

The road network comes from OpenStreetMap through ``osmnx`` (``pip install osmnx``, downloaded once per area and
cached), or from any graph you pass in: a networkx (Multi)DiGraph whose nodes carry ``x`` / ``y`` in lon/lat and
whose edges carry ``length`` in metres (and optionally ``travel_time`` in seconds, ``geometry``, ``highway``).

How a catchment is drawn:

1. the point snaps to its nearest network node;
2. Dijkstra's shortest paths by travel time, up to the time budget (one-way streets respected when driving);
3. every road reached is kept, and the last road on each path is cut where the time runs out;
4. those roads are buffered (50 m driving, 25 m walking) and merged, and holes smaller than ``fill_holes_km2``
   (city blocks) are filled, so the polygon shows the reachable area rather than a web of lines.

Driving speeds come from OSM ``maxspeed`` tags with fallbacks by road type. Speed limits overstate real urban
speeds, so ``speed_factor`` (e.g. 0.7) slows every road down. This is free-flow travel, not peak-hour traffic.
OpenStreetMap data are (c) OpenStreetMap contributors, ODbL.
"""
from __future__ import annotations

import hashlib
import logging
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from pyproj import CRS, Transformer
from shapely.geometry import LineString, Polygon
from shapely.ops import substring

log = logging.getLogger(__name__)

MODES = {"drive": "drive", "walk": "walk", "bike": "bike"}
DEFAULT_SPEED_KPH = {"walk": 4.8, "bike": 15.0}
# Fallback driving speeds (km/h) by OSM highway type, for roads without a maxspeed tag.
DRIVE_KPH = {"motorway": 100, "motorway_link": 60, "trunk": 80, "trunk_link": 50, "primary": 60, "primary_link": 40,
             "secondary": 50, "secondary_link": 40, "tertiary": 40, "tertiary_link": 30, "unclassified": 30,
             "residential": 30, "living_street": 15, "service": 15, "road": 30}
DRIVE_DEFAULT_KPH = 30
EDGE_BUFFER_M = {"drive": 50.0, "walk": 25.0, "bike": 35.0}
MAX_KPH = {"drive": 100.0, "walk": 6.0, "bike": 25.0}


# ----------------------------------------------------------------------------------------------- graph helpers
def _first(v):
    return v[0] if isinstance(v, (list, tuple)) and v else v


def _edge_kph(data: dict, mode: str, speed_kph: float | None) -> float:
    if speed_kph:
        return float(speed_kph)
    if mode in DEFAULT_SPEED_KPH:
        return DEFAULT_SPEED_KPH[mode]
    for key in ("speed_kph", "maxspeed"):
        v = _first(data.get(key))
        try:
            if v is not None and float(str(v).split()[0]) > 0:
                return float(str(v).split()[0])
        except ValueError:
            pass
    return float(DRIVE_KPH.get(_first(data.get("highway")), DRIVE_DEFAULT_KPH))


def add_travel_times(graph, *, mode: str = "drive", speed_kph: float | None = None, overwrite: bool = False):
    """Set ``travel_time`` (seconds) on every edge from ``length`` and a speed: ``speed_kph`` if given, the walking /
    cycling speed for those modes, otherwise the edge's ``speed_kph`` / ``maxspeed`` or a fallback by road type."""
    for _, _, data in graph.edges(data=True):
        if "travel_time" in data and not overwrite and speed_kph is None:
            continue
        length = float(data.get("length", 0.0))
        data["travel_time"] = length / (_edge_kph(data, mode, speed_kph) / 3.6)
    return graph


def graph_to_tables(graph) -> tuple[pd.DataFrame, gpd.GeoDataFrame]:
    """A road graph as two plain tables (nodes: id, x, y; edges: u, v, key, length, travel_time, highway, geometry),
    e.g. to save as Parquet / GeoPackage without osmnx."""
    nodes = pd.DataFrame([{"node": n, "x": float(d["x"]), "y": float(d["y"])} for n, d in graph.nodes(data=True)])
    rows = []
    multi = graph.is_multigraph()
    it = graph.edges(keys=True, data=True) if multi else ((u, v, 0, d) for u, v, d in graph.edges(data=True))
    for u, v, k, d in it:
        geom = d.get("geometry") or LineString([(graph.nodes[u]["x"], graph.nodes[u]["y"]),
                                                (graph.nodes[v]["x"], graph.nodes[v]["y"])])
        rows.append({"u": u, "v": v, "key": k, "length": float(d.get("length", 0.0)),
                     "travel_time": float(d["travel_time"]) if "travel_time" in d else np.nan,
                     "highway": str(_first(d.get("highway")) or ""), "geometry": geom})
    edges = gpd.GeoDataFrame(rows, columns=["u", "v", "key", "length", "travel_time", "highway", "geometry"],
                             geometry="geometry", crs=4326)
    return nodes, edges


def graph_from_tables(nodes: pd.DataFrame, edges: gpd.GeoDataFrame):
    """Rebuild a networkx MultiDiGraph from :func:`graph_to_tables` output (no osmnx needed)."""
    import networkx as nx

    g = nx.MultiDiGraph(crs="EPSG:4326")
    for n, x, y in zip(nodes["node"], nodes["x"], nodes["y"]):
        g.add_node(n, x=float(x), y=float(y))
    geoms = edges.geometry.values if isinstance(edges, gpd.GeoDataFrame) else [None] * len(edges)
    for (u, v, k, length, tt, hw), geom in zip(edges[["u", "v", "key", "length", "travel_time", "highway"]].itertuples(
            index=False, name=None), geoms):
        data = {"length": float(length), "highway": hw}
        if pd.notna(tt):
            data["travel_time"] = float(tt)
        if geom is not None:
            data["geometry"] = geom
        g.add_edge(u, v, key=k, **data)
    return g


# ----------------------------------------------------------------------------------------------- download
def _data_dir(data_dir) -> Path:
    from .connector import _data_root
    return _data_root(None, data_dir) / "south_africa" / "networks"


def _aeqd(lon: float, lat: float) -> CRS:
    return CRS.from_proj4(f"+proj=aeqd +lat_0={lat} +lon_0={lon} +x_0=0 +y_0=0 +datum=WGS84 +units=m +no_defs")


def download_network(points, *, mode: str = "drive", minutes: float = 5, data_dir=None, margin: float = 1.25):
    """Download (once, then cached as GraphML) the OSM road network around the points, big enough for ``minutes``
    of travel by ``mode``. Points far apart get separate small downloads, not one country-sized one."""
    try:
        import networkx as nx
        import osmnx as ox
    except ImportError as exc:
        raise ImportError("Drive / walk catchments need osmnx to download the road network: pip install osmnx "
                          "(or pass graph= with your own network)") from exc
    from .coverage import _as_points, radius_circles

    if mode not in MODES:
        raise ValueError(f"mode must be one of {list(MODES)}")
    pts = _as_points(points)
    reach_m = MAX_KPH[mode] / 3.6 * minutes * 60 * margin
    zones = shapely.union_all(radius_circles(pts, reach_m, vertices=64).geometry.values)
    cache = _data_dir(data_dir)
    cache.mkdir(parents=True, exist_ok=True)
    graphs = []
    for zone in getattr(zones, "geoms", [zones]):
        key = hashlib.sha256(f"{mode}|{zone.simplify(0.001).wkt}".encode()).hexdigest()[:16]
        path = cache / f"osm_{mode}_{key}.graphml"
        if path.exists():
            g = ox.load_graphml(path)
        else:
            log.info("Downloading the OSM %s network (%.0f km2) ...", mode,
                     gpd.GeoSeries([zone], crs=4326).to_crs("EPSG:6933").area.iloc[0] / 1e6)
            g = ox.graph_from_polygon(zone, network_type=MODES[mode], simplify=True, truncate_by_edge=True)
            if mode == "drive":
                g = ox.routing.add_edge_speeds(g, hwy_speeds=DRIVE_KPH, fallback=DRIVE_DEFAULT_KPH)
                g = ox.routing.add_edge_travel_times(g)
            ox.save_graphml(g, path)
        graphs.append(g)
    g = graphs[0] if len(graphs) == 1 else nx.compose_all(graphs)
    g.graph.setdefault("crs", "EPSG:4326")
    return g


# ----------------------------------------------------------------------------------------------- catchments
def _node_table(graph) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    ids, xs, ys = [], [], []
    for n, d in graph.nodes(data=True):
        ids.append(n)
        xs.append(float(d["x"]))
        ys.append(float(d["y"]))
    xs, ys = np.asarray(xs), np.asarray(ys)
    crs = graph.graph.get("crs")
    if crs and CRS.from_user_input(crs).to_epsg() != 4326:
        xs, ys = Transformer.from_crs(crs, 4326, always_xy=True).transform(xs, ys)
    return np.asarray(ids, dtype=object), np.asarray(xs), np.asarray(ys)


def _fill_small_holes(geom, max_hole_m2: float):
    def fix(poly: Polygon) -> Polygon:
        keep = [r for r in poly.interiors if Polygon(r).area > max_hole_m2]
        return Polygon(poly.exterior, keep)
    if geom.is_empty:
        return geom
    polys = [fix(p) for p in getattr(geom, "geoms", [geom])]
    return shapely.union_all(polys)


def _reachable_lines(graph, times: dict, budget: float, edge_iter) -> list[LineString]:
    lines = []
    for u, v, d in edge_iter:
        tu = times.get(u)
        if tu is None or tu > budget:
            continue
        w = d.get("travel_time")
        if w is None or w <= 0:
            continue
        geom = d.get("geometry") or LineString([(graph.nodes[u]["x"], graph.nodes[u]["y"]),
                                                (graph.nodes[v]["x"], graph.nodes[v]["y"])])
        # stored geometries run u -> v in osmnx; make sure we cut from the u end
        if geom.coords[0] != (graph.nodes[u]["x"], graph.nodes[u]["y"]) and \
                geom.coords[-1] == (graph.nodes[u]["x"], graph.nodes[u]["y"]):
            geom = LineString(list(geom.coords)[::-1])
        if tu + w <= budget:
            lines.append(geom)
        else:
            frac = (budget - tu) / w
            if frac > 0:
                lines.append(substring(geom, 0.0, frac, normalized=True))
    return lines


def travel_time_catchments(points, *, minutes: float = 5, mode: str = "drive", graph=None, data_dir=None,
                           speed_kph: float | None = None, speed_factor: float = 1.0,
                           edge_buffer_m: float | None = None, fill_holes_km2: float = 1.0,
                           max_snap_m: float = 1000.0) -> gpd.GeoDataFrame:
    """Polygon of the area reachable from each point within ``minutes`` by ``mode`` ("drive", "walk", "bike").

    Pass ``graph`` to use your own network (or the demo one); otherwise the OSM network is downloaded with osmnx.
    ``speed_factor`` scales every speed (0.7 = 30% slower than the limits). Points more than ``max_snap_m`` from
    any road get an empty catchment and a warning. Returns a GeoDataFrame with ``point_id``, ``point_name``,
    ``lat``, ``lon``, ``mode``, ``minutes``, ``snap_m``, ``roads_reached`` and the polygon (EPSG:4326).
    """
    import networkx as nx
    from sklearn.neighbors import BallTree

    from .coverage import _as_points

    if mode not in MODES:
        raise ValueError(f"mode must be one of {list(MODES)}")
    if minutes <= 0 or speed_factor <= 0:
        raise ValueError("minutes and speed_factor must be positive.")
    pts = _as_points(points)
    g = graph if graph is not None else download_network(pts, mode=mode, minutes=minutes, data_dir=data_dir)
    if speed_kph is not None or any("travel_time" not in d for _, _, d in g.edges(data=True)):
        add_travel_times(g, mode=mode, speed_kph=speed_kph)
    weight = "travel_time" if speed_factor == 1.0 else (lambda u, v, d: min(e.get("travel_time", np.inf) for e in (
        d.values() if g.is_multigraph() else [d])) / speed_factor)
    ids, nx_, ny_ = _node_table(g)
    tree = BallTree(np.radians(np.c_[ny_, nx_]), metric="haversine")
    dist, idx = tree.query(np.radians(np.c_[pts["lat"].to_numpy(), pts["lon"].to_numpy()]), k=1)
    snap_m = dist[:, 0] * 6_371_008.8
    budget = minutes * 60.0
    buf = edge_buffer_m if edge_buffer_m is not None else EDGE_BUFFER_M[mode]
    edges = list(g.edges(data=True))
    if speed_factor != 1.0:
        edges = [(u, v, {**d, "travel_time": d.get("travel_time", np.inf) / speed_factor}) for u, v, d in edges]

    geoms, reached = [], []
    for i, (lon, lat) in enumerate(zip(pts["lon"], pts["lat"])):
        if snap_m[i] > max_snap_m:
            log.warning("Point %s is %.0f m from the nearest road; leaving its catchment empty.",
                        pts["point_id"].iloc[i], snap_m[i])
            geoms.append(Polygon())
            reached.append(0)
            continue
        times = nx.single_source_dijkstra_path_length(g, ids[idx[i, 0]], cutoff=budget, weight=weight)
        lines = _reachable_lines(g, times, budget, edges)
        reached.append(len(lines))
        if not lines:
            geoms.append(Polygon())
            continue
        to_m = Transformer.from_crs(4326, _aeqd(lon, lat), always_xy=True)
        to_ll = Transformer.from_crs(_aeqd(lon, lat), 4326, always_xy=True)
        merged = shapely.union_all(shapely.buffer(
            shapely.transform(np.asarray(lines, dtype=object), lambda c, t=to_m: np.c_[t.transform(c[:, 0], c[:, 1])]),
            buf, quad_segs=4))
        merged = _fill_small_holes(merged, fill_holes_km2 * 1e6)
        geoms.append(shapely.transform(merged, lambda c, t=to_ll: np.c_[t.transform(c[:, 0], c[:, 1])]))

    cols = [c for c in ("point_id", "point_name", "lat", "lon") if c in pts.columns]
    out = gpd.GeoDataFrame(pd.DataFrame(pts[cols]).reset_index(drop=True), geometry=geoms, crs=4326)
    out["mode"], out["minutes"] = mode, minutes
    out["snap_m"] = np.round(snap_m, 0)
    out["roads_reached"] = reached
    return out
