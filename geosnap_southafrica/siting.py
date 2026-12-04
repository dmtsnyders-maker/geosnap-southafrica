"""Where should the next points go, and which point serves which area?

* :func:`nearest_point_catchments` - assign every area to its closest point (straight line, or by travel time
  on a road network), e.g. "which pickup point serves this suburb".
* :func:`voronoi_catchments`      - Voronoi (Thiessen) polygons around the points, optionally clipped to a boundary.
* :func:`select_sites`            - choose ``n_sites`` new points from a list of candidates to cover the most
  people within a radius (the maximal covering location problem). ``method="greedy"`` is fast and always within
  63% of the best possible answer (in practice usually at or near it); ``method="mclp"`` solves it exactly with
  PuLP and the CBC solver (the formulation spopt's MCLP uses), which is slower on big problems.

Demand is counted at each area's centre (representative point): an area is "covered" when its centre is within
``radius_m`` of a chosen point.
"""
from __future__ import annotations

import logging

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from pyproj import CRS

from .coverage import _as_points, _prepare_areas

log = logging.getLogger(__name__)
EARTH_KM = 6371.0088


def _centres(areas, area_id=None, area_name=None):
    ar, id_c, name_c = _prepare_areas(areas, area_id, area_name)
    rp = ar.geometry.representative_point()
    return ar, id_c, name_c, rp.x.to_numpy(), rp.y.to_numpy()


def nearest_point_catchments(points, areas, *, graph=None, mode: str = "drive", area_id: str | None = None,
                             area_name: str | None = None, keep=("population", "households", "mp_name", "mn_name")
                             ) -> gpd.GeoDataFrame:
    """Each area with its nearest point: ``nearest_point`` and ``km_to_nearest_point`` (straight line) or, with a
    road ``graph``, ``minutes_to_nearest_point`` by travel time (one multi-source shortest-path run)."""
    from sklearn.neighbors import BallTree

    pts = _as_points(points)
    ar, id_c, name_c, ax, ay = _centres(areas, area_id, area_name)
    out = gpd.GeoDataFrame({"area_id": ar[id_c].astype(str).to_numpy(), "area_name": ar[name_c].astype(str).to_numpy()},
                           geometry=ar.geometry.values, crs=4326)
    tree = BallTree(np.radians(np.c_[pts["lat"], pts["lon"]]), metric="haversine")
    dist, idx = tree.query(np.radians(np.c_[ay, ax]), k=1)
    out["nearest_point"] = pts["point_id"].to_numpy()[idx[:, 0]]
    out["km_to_nearest_point"] = np.round(dist[:, 0] * EARTH_KM, 2)

    if graph is not None:
        import networkx as nx

        from .network import _node_table, add_travel_times
        if any("travel_time" not in d for _, _, d in graph.edges(data=True)):
            add_travel_times(graph, mode=mode)
        ids, nx_, ny_ = _node_table(graph)
        ntree = BallTree(np.radians(np.c_[ny_, nx_]), metric="haversine")
        _, p_node = ntree.query(np.radians(np.c_[pts["lat"], pts["lon"]]), k=1)
        _, a_node = ntree.query(np.radians(np.c_[ay, ax]), k=1)
        src = {ids[n]: pid for n, pid in zip(p_node[:, 0], pts["point_id"])}
        # on the reversed graph, one run from all points gives every node's travel time TO its closest point
        rev = graph.reverse(copy=False) if graph.is_directed() else graph
        times, paths = nx.multi_source_dijkstra(rev, set(src), weight="travel_time")
        t = np.array([times.get(ids[n], np.nan) for n in a_node[:, 0]])
        owner = [src[paths[ids[n]][0]] if ids[n] in paths else None for n in a_node[:, 0]]
        out["nearest_point_by_time"] = owner
        out["minutes_to_nearest_point"] = np.round(t / 60.0, 1)

    for c in keep or ():
        if c in ar.columns and c not in out.columns:
            out[c] = ar[c].to_numpy()
    cols = [c for c in out.columns if c != "geometry"] + ["geometry"]
    return out[cols]


def voronoi_catchments(points, *, clip=None) -> gpd.GeoDataFrame:
    """Voronoi polygons: the part of the map closer to each point than to any other.

    Built in an azimuthal equidistant projection centred on the points, so distances are close to true within a
    city or province. ``clip`` (a polygon GeoDataFrame, e.g. a municipality) trims the outer cells.
    """
    pts = _as_points(points)
    if len(pts) < 2:
        raise ValueError("Voronoi catchments need at least two points.")
    crs = CRS.from_proj4(f"+proj=aeqd +lat_0={pts['lat'].mean()} +lon_0={pts['lon'].mean()} +datum=WGS84 +units=m")
    p = pts.to_crs(crs)
    env = shapely.box(*p.total_bounds).buffer(max(p.total_bounds[2] - p.total_bounds[0],
                                                  p.total_bounds[3] - p.total_bounds[1], 10_000))
    cells = shapely.voronoi_polygons(shapely.MultiPoint(list(p.geometry)), extend_to=env)
    cells = gpd.GeoDataFrame(geometry=list(cells.geoms), crs=crs)
    joined = gpd.sjoin(cells, p[["point_id", "geometry"]], predicate="contains", how="inner")
    cols = [c for c in ("point_id", "point_name") if c in pts.columns]
    out = gpd.GeoDataFrame(joined[["point_id"]].merge(pd.DataFrame(pts[cols]), on="point_id"),
                           geometry=joined.geometry.values, crs=crs).to_crs(4326)
    if clip is not None:
        boundary = shapely.union_all((clip.to_crs(4326) if clip.crs else clip.set_crs(4326)).geometry.values)
        out["geometry"] = out.geometry.intersection(boundary)
    out["area_km2"] = np.round(out.to_crs("EPSG:6933").area / 1e6, 2)
    return out.sort_values("point_id").reset_index(drop=True)


def _coverage_sets(cand_lon, cand_lat, dem_lon, dem_lat, radius_m: float) -> list[np.ndarray]:
    from sklearn.neighbors import BallTree

    tree = BallTree(np.radians(np.c_[dem_lat, dem_lon]), metric="haversine")
    return list(tree.query_radius(np.radians(np.c_[cand_lat, cand_lon]), r=radius_m / 1000 / EARTH_KM))


def select_sites(candidates, demand, *, n_sites: int = 5, radius_m: float = 5000, weight: str | None = "population",
                 existing=None, method: str = "greedy", area_id: str | None = None, area_name: str | None = None
                 ) -> dict:
    """Pick ``n_sites`` of the ``candidates`` that together cover the most demand within ``radius_m``.

    ``demand`` is a polygon layer (areas, counted at their centres) or a point table; ``weight`` is the column to
    maximise (population by default; None counts areas). ``existing`` points are kept and their coverage counted
    first, so the new sites go where the gaps are. Returns ``{"sites", "demand", "summary"}``: the chosen sites in
    the order picked with the demand each adds, every demand unit with ``covered_by``, and a one-row summary.
    """
    cand = _as_points(candidates)
    if isinstance(demand, gpd.GeoDataFrame) and not (demand.geom_type == "Point").all() or isinstance(demand, str):
        ar, id_c, name_c, dx, dy = _centres(demand, area_id, area_name)
        dem = pd.DataFrame({"demand_id": ar[id_c].astype(str).to_numpy(),
                            "demand_name": ar[name_c].astype(str).to_numpy(), "lon": dx, "lat": dy})
        wsrc = ar
    else:
        dp = _as_points(demand)
        dem = pd.DataFrame({"demand_id": dp["point_id"], "demand_name": dp.get("point_name", dp["point_id"]),
                            "lon": dp["lon"], "lat": dp["lat"]})
        wsrc = demand if isinstance(demand, pd.DataFrame) else dp
    if weight and weight in wsrc.columns:
        w = pd.to_numeric(pd.Series(np.asarray(wsrc[weight])), errors="coerce").fillna(0).to_numpy(float)
    else:
        if weight:
            log.warning("Weight column %r not found; counting every demand unit as 1.", weight)
        w = np.ones(len(dem))
    dem["weight"] = w

    covered = np.zeros(len(dem), dtype=bool)
    covered_by = np.full(len(dem), None, dtype=object)
    if existing is not None:
        ex = _as_points(existing)
        for pid, s in zip(ex["point_id"], _coverage_sets(ex["lon"], ex["lat"], dem["lon"], dem["lat"], radius_m)):
            new = s[~covered[s]]
            covered[new] = True
            covered_by[new] = f"existing:{pid}"
    base = w[covered].sum()
    sets = _coverage_sets(cand["lon"].to_numpy(), cand["lat"].to_numpy(), dem["lon"], dem["lat"], radius_m)
    n_sites = min(int(n_sites), len(cand))

    if method == "greedy":
        order, gains = [], []
        available = np.ones(len(cand), dtype=bool)
        for _ in range(n_sites):
            g = np.array([w[s[~covered[s]]].sum() if available[i] else -1.0 for i, s in enumerate(sets)])
            best = int(np.argmax(g))
            if g[best] <= 0:
                break
            new = sets[best][~covered[sets[best]]]
            covered[new] = True
            covered_by[new] = cand["point_id"].iloc[best]
            available[best] = False
            order.append(best)
            gains.append(g[best])
    elif method == "mclp":
        order, gains = _solve_mclp(sets, w, covered, n_sites)
        for i in order:
            new = sets[i][~covered[sets[i]]]
            covered[new] = True
            covered_by[new] = cand["point_id"].iloc[i]
    else:
        raise ValueError("method must be 'greedy' or 'mclp'.")

    cols = [c for c in ("point_id", "point_name", "lat", "lon") if c in cand.columns]
    sites = pd.DataFrame(cand[cols]).iloc[order].reset_index(drop=True)
    sites.insert(0, "rank", np.arange(1, len(sites) + 1))
    sites["demand_added"] = np.round(gains, 0)
    total = w.sum()
    sites["pct_covered_after"] = np.round(100 * (base + np.cumsum(gains)) / total, 1) if total else 0.0
    dem["covered"] = covered
    dem["covered_by"] = covered_by
    summary = pd.DataFrame([{"method": method, "radius_m": radius_m, "sites_chosen": len(sites),
                             "demand_total": total, "covered_by_existing": base,
                             "covered_after": w[covered].sum(),
                             "pct_covered_before": round(100 * base / total, 1) if total else 0.0,
                             "pct_covered_after": round(100 * w[covered].sum() / total, 1) if total else 0.0}])
    return {"sites": sites, "demand": dem, "summary": summary}


def _solver(pulp):
    """The first available of CBC (COIN_CMD), HiGHS or PuLP's bundled CBC."""
    available = pulp.listSolvers(onlyAvailable=True)
    for name in ("COIN_CMD", "HiGHS_CMD", "HiGHS", "PULP_CBC_CMD"):
        if name in available:
            return pulp.getSolver(name, msg=False)
    raise RuntimeError("No MILP solver found for method='mclp'. pip install highspy (or pulp[cbc]), "
                       "or use method='greedy'.")


def _solve_mclp(sets, w, already, n_sites):
    """Exact maximal covering with PuLP/CBC (the formulation spopt's MCLP uses), on what is not yet covered."""
    try:
        import pulp
    except ImportError as exc:  # pragma: no cover
        raise ImportError("method='mclp' needs pulp (installed with spopt / geosnap): pip install pulp") from exc
    todo = np.flatnonzero(~already & (w > 0))
    pos = {d: k for k, d in enumerate(todo)}
    cover_lists = [[pos[d] for d in s if d in pos] for s in sets]
    prob = pulp.LpProblem("mclp", pulp.LpMaximize)

    def var(name, lo=None, hi=None, cat="Continuous"):  # PuLP 3.3+ prefers prob.add_variable
        if hasattr(prob, "add_variable"):
            return prob.add_variable(name, lo, hi, cat=cat)
        return pulp.LpVariable(name, lowBound=lo, upBound=hi, cat=cat)

    x = [var(f"x{i}", cat="Binary") for i in range(len(sets))]
    y = [var(f"y{k}", 0, 1) for k in range(len(todo))]
    prob += pulp.lpSum(w[d] * y[k] for k, d in enumerate(todo))
    prob += pulp.lpSum(x) == n_sites
    covers = [[] for _ in todo]
    for i, lst in enumerate(cover_lists):
        for k in lst:
            covers[k].append(x[i])
    for k in range(len(todo)):
        prob += y[k] <= pulp.lpSum(covers[k])
    prob.solve(_solver(pulp))
    chosen = [i for i in range(len(sets)) if x[i].value() and x[i].value() > 0.5]
    # report them in greedy order of what each adds, so the table reads like the greedy one
    covered = already.copy()
    order, gains = [], []
    while chosen:
        g = [w[sets[i][~covered[sets[i]]]].sum() for i in chosen]
        j = int(np.argmax(g))
        i = chosen.pop(j)
        covered[sets[i]] = True
        order.append(i)
        gains.append(g[j])
    return order, gains
