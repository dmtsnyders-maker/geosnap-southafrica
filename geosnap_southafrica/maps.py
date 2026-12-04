"""Interactive HTML maps (Leaflet, through folium) that open in any browser and can be emailed or shared.

Needs ``pip install folium``. Background tiles (c) OpenStreetMap contributors.
"""
from __future__ import annotations

from pathlib import Path

import geopandas as gpd
import pandas as pd

STATUS_COLOURS = {"fully inside": "#1a9641", "mostly inside": "#a6d96a", "partly inside": "#fdae61",
                  "fully covered": "#1a9641", "mostly covered": "#a6d96a", "partly covered": "#fdae61",
                  "not covered": "#d7191c"}


def _gdf(obj) -> gpd.GeoDataFrame | None:
    if obj is None or not isinstance(obj, gpd.GeoDataFrame) or obj.empty:
        return None
    return obj.to_crs(4326)


def _tooltip(g: gpd.GeoDataFrame, wanted) -> list[str]:
    return [c for c in wanted if c in g.columns]


def explore_coverage(result: dict, *, path: str | Path | None = "coverage_map.html", areas=None,
                     tiles: str = "OpenStreetMap"):
    """One map with the points, their catchments and the areas coloured by status.

    ``result`` is the dict :func:`pickup_coverage` returns (or any dict with ``points``, ``catchments`` and
    ``detail`` / ``gaps``). Pass ``areas`` (with an ``area_id`` column) when ``detail`` has no geometry.
    Saves to ``path`` (set None to skip saving) and returns the folium Map, which also shows inline in Jupyter.
    """
    try:
        import folium
    except ImportError as exc:
        raise ImportError("HTML maps need folium: pip install folium") from exc

    pts = _gdf(result.get("points"))
    cat = _gdf(result.get("catchments", result.get("circles")))
    detail = result.get("detail")
    gaps = _gdf(result.get("gaps"))
    if detail is not None and not isinstance(detail, gpd.GeoDataFrame) and areas is not None and len(detail):
        geo = areas.to_crs(4326)[["area_id", areas.geometry.name]].assign(area_id=lambda d: d["area_id"].astype(str))
        detail = gpd.GeoDataFrame(pd.DataFrame(detail).merge(geo, on="area_id", how="left"),
                                  geometry=areas.geometry.name, crs=4326)
    detail = _gdf(detail)

    first = next((g for g in (cat, pts, detail, gaps) if g is not None), None)
    if first is None:
        raise ValueError("Nothing to map.")
    minx, miny, maxx, maxy = first.total_bounds
    m = folium.Map(location=[(miny + maxy) / 2, (minx + maxx) / 2], tiles=tiles, control_scale=True)

    def styled(g, name, status_col, show=True):
        tip = _tooltip(g, ["area_name", "point_id", "status", "share_inside", "share_covered", "population",
                           "nearest_point", "km_to_nearest_point"])
        folium.GeoJson(
            g[tip + [g.geometry.name]].to_json(), name=name, show=show,
            style_function=lambda f: {"fillColor": STATUS_COLOURS.get(f["properties"].get(status_col), "#999999"),
                                      "color": "#555555", "weight": 0.6, "fillOpacity": 0.55},
            tooltip=folium.GeoJsonTooltip(fields=tip) if tip else None).add_to(m)

    if gaps is not None:
        styled(gaps, "Coverage of every nearby area", "status", show=detail is None)
    if detail is not None:
        best = detail.sort_values("share_inside", ascending=False).drop_duplicates("area_id")
        styled(best, "Areas by status (best point)", "status")
    if cat is not None:
        tip = _tooltip(cat, ["point_id", "point_name", "mode", "minutes", "radius_m"])
        folium.GeoJson(cat[tip + [cat.geometry.name]].to_json(), name="Catchments",
                       style_function=lambda f: {"fill": False, "color": "#2b5fad", "weight": 2},
                       tooltip=folium.GeoJsonTooltip(fields=tip) if tip else None).add_to(m)
    if pts is not None:
        layer = folium.FeatureGroup(name="Points")
        for _, r in pts.iterrows():
            label = f"{r['point_id']}" + (f": {r['point_name']}" if "point_name" in pts.columns else "")
            folium.CircleMarker([r.geometry.y, r.geometry.x], radius=5, color="#000000", fill=True,
                                fill_color="#ffffff", fill_opacity=1, weight=2, tooltip=label).add_to(layer)
        layer.add_to(m)
    folium.LayerControl(collapsed=False).add_to(m)
    m.fit_bounds([[miny, minx], [maxy, maxx]])
    if path is not None:
        m.save(str(path))
    return m
