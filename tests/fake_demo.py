"""A SYNTHETIC stand-in for the Cape Town demo files, so tests and notebooks run offline.

Everything here is made up (grid wards, grid roads, a flat population raster). It only has the same layers and
columns as the real demo built by ``geosnap-southafrica build-demo``.
"""
from __future__ import annotations

import json
from pathlib import Path

import geopandas as gpd
import networkx as nx
import numpy as np
import pandas as pd
from shapely.geometry import box

from geosnap_southafrica.demo import DEMO_BBOX, DEMO_GPKG, DEMO_META, DEMO_POINTS, DEMO_RASTER
from geosnap_southafrica.network import add_travel_times, graph_to_tables

GRID_DEG = 0.002  # about 200 m


def grid_graph(bbox=DEMO_BBOX, step=GRID_DEG, highway="residential"):
    from pyproj import Geod

    geod = Geod(ellps="WGS84")
    xs = np.arange(bbox[0], bbox[2] + 1e-9, step)
    ys = np.arange(bbox[1], bbox[3] + 1e-9, step)
    g = nx.MultiDiGraph(crs="EPSG:4326")
    for i, x in enumerate(xs):
        for j, y in enumerate(ys):
            g.add_node(i * 10_000 + j, x=float(x), y=float(y))
    for i, x in enumerate(xs):
        for j, y in enumerate(ys):
            for di, dj in ((1, 0), (0, 1)):
                if i + di < len(xs) and j + dj < len(ys):
                    u, v = i * 10_000 + j, (i + di) * 10_000 + j + dj
                    length = geod.inv(x, y, xs[i + di], ys[j + dj])[2]
                    g.add_edge(u, v, length=length, highway=highway)
                    g.add_edge(v, u, length=length, highway=highway)
    return g


def make_fake_demo(folder: str | Path) -> Path:
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    gpkg = folder / DEMO_GPKG
    if gpkg.exists():
        gpkg.unlink()
    rng = np.random.default_rng(1)
    x0, y0, x1, y1 = DEMO_BBOX
    nx_, ny_ = 4, 4
    dx, dy = (x1 - x0) / nx_, (y1 - y0) / ny_
    rows = []
    for i in range(nx_):
        for j in range(ny_):
            shares = rng.dirichlet([2, 2, 0.5, 1])
            age = rng.dirichlet([3, 6, 1.5])
            rows.append({"geoid": f"1990{i}{j:03d}", "year": 2022, "ward_name": f"Fake Ward {i * ny_ + j + 1}",
                         "population": float(rng.integers(8_000, 30_000)),
                         "pct_black_african": shares[0], "pct_coloured": shares[1], "pct_indian_asian": shares[2],
                         "pct_white": shares[3], "youth_share": age[0], "working_age_share": age[1],
                         "older_share": age[2],
                         "geometry": box(x0 + i * dx, y0 + j * dy, x0 + (i + 1) * dx, y0 + (j + 1) * dy)})
    wards = gpd.GeoDataFrame(rows, geometry="geometry", crs=4326)
    wards.to_file(gpkg, layer="wards", driver="GPKG")

    sx, sy = (x1 - x0) / 8, (y1 - y0) / 8
    subs = [{"suburb_name": f"Fake Suburb {i * 8 + j + 1}", "geometry": box(x0 + i * sx, y0 + j * sy,
                                                                            x0 + (i + 1) * sx, y0 + (j + 1) * sy)}
            for i in range(8) for j in range(8)]
    gpd.GeoDataFrame(subs, geometry="geometry", crs=4326).to_file(gpkg, layer="suburbs", driver="GPKG")

    gpd.GeoDataFrame(DEMO_POINTS, geometry=gpd.points_from_xy(DEMO_POINTS["lon"], DEMO_POINTS["lat"]),
                     crs=4326).to_file(gpkg, layer="points", driver="GPKG")
    cx = rng.uniform(x0 + 0.005, x1 - 0.005, 40)
    cy = rng.uniform(y0 + 0.005, y1 - 0.005, 40)
    cand = pd.DataFrame({"point_id": [f"C{i:03d}" for i in range(1, 41)],
                         "point_name": [f"Fake shop {i}" for i in range(1, 41)], "kind": "supermarket",
                         "lat": cy, "lon": cx})
    gpd.GeoDataFrame(cand, geometry=gpd.points_from_xy(cx, cy), crs=4326).to_file(gpkg, layer="candidates",
                                                                                  driver="GPKG")
    for mode, step in (("drive", GRID_DEG * 2), ("walk", GRID_DEG)):
        g = add_travel_times(grid_graph(step=step), mode=mode)
        nodes, edges = graph_to_tables(g)
        gpd.GeoDataFrame(nodes, geometry=gpd.points_from_xy(nodes["x"], nodes["y"]), crs=4326).to_file(
            gpkg, layer=f"{mode}_nodes", driver="GPKG")
        edges.to_file(gpkg, layer=f"{mode}_edges", driver="GPKG")

    write_flat_raster(folder / DEMO_RASTER, DEMO_BBOX, value=1.5)
    (folder / DEMO_META).write_text(json.dumps({"name": "SYNTHETIC test demo", "bbox": list(DEMO_BBOX),
                                                "worldpop_year": 2025}), encoding="utf-8")
    return folder


def write_flat_raster(path, bbox, value=1.0, res=0.001):
    import rasterio
    from rasterio.transform import from_origin

    w = round((bbox[2] - bbox[0]) / res)
    h = round((bbox[3] - bbox[1]) / res)
    data = np.full((h, w), value, dtype="float32")
    with rasterio.open(path, "w", driver="GTiff", width=w, height=h, count=1, dtype="float32", crs="EPSG:4326",
                       transform=from_origin(bbox[0], bbox[3], res, res), nodata=-99999.0) as dst:
        dst.write(data, 1)
    return path
