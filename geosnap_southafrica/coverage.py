"""Radius coverage: which areas (suburbs, sub-places, wards) fall inside a straight-line radius of each point.

Built for questions like "which suburbs lie fully within 5 km of each of our pickup points?".

* :func:`read_points`           - read a CSV / Excel / GIS file of points, finding the lat/lon columns itself.
* :func:`radius_circles`        - an exact circle of ``radius_m`` around each point.
* :func:`coverage_within_radius` - long table: one row per (point, area) with the share of the area inside.
* :func:`coverage_summary`      - one row per point: counts and names of areas fully / mostly inside.
* :func:`pickup_coverage`       - all of the above in one call, written to CSV, Excel and a GeoPackage.

Distances are straight-line (geodesic), not drive time. Each circle is drawn in an azimuthal
equidistant projection centred on its own point, so 5 km is 5 km anywhere in the country.
Area shares are measured in an equal-area projection (EPSG:6933).
"""
from __future__ import annotations

import logging
import re
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from pyproj import CRS, Geod, Transformer
from shapely.geometry import Polygon

log = logging.getLogger(__name__)

AREA_CRS = "EPSG:6933"
# lon/lat box around South Africa, Lesotho and eSwatini; used only to catch swapped or wrong coordinates.
SA_BOUNDS = (16.0, -35.5, 33.5, -22.0)
FULL_SHARE = 0.999  # "fully inside" allows for tiny digitising slivers on the boundary
STATUS_ORDER = ["fully inside", "mostly inside", "partly inside"]

_LAT = ("lat", "latitude", "y", "lat_dd", "gps_lat", "gps_latitude", "y_coord")
_LON = ("lon", "lng", "long", "longitude", "x", "lon_dd", "gps_lon", "gps_long", "gps_longitude", "x_coord")
_ID = ("point_id", "pickup_id", "pickup_point_id", "store_id", "site_id", "id", "code", "store_code", "site_code")
_NAME = ("point_name", "pickup_name", "pickup_point", "store_name", "site_name", "name", "store", "site", "description")
_PAIR = re.compile(r"^\s*\(?\s*(-?\d+(?:\.\d+)?)\s*[,;]\s*(-?\d+(?:\.\d+)?)\s*\)?\s*$")

# Area id / name columns tried in order (Census 2011 sub-places, wards, suburb layers).
_AREA_ID = ("sp_code", "mp_code", "geoid", "ward_code", "wardid", "suburb_id", "objectid", "id")
_AREA_NAME = ("sp_name", "suburb_name", "mp_name", "ward_name", "name")
# Extra columns carried into the results when the area layer has them.
DEFAULT_KEEP = ("mp_name", "mn_name", "pr_name", "ward_name", "population", "households",
                "median_hh_income", "pct_internet", "pct_car")


# ----------------------------------------------------------------------------------------------- points
def _norm(col: object) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(col).strip().lower()).strip("_")


def _find(columns, names: tuple[str, ...], given: str | None, what: str) -> str | None:
    if given:
        if given not in columns:
            raise ValueError(f"{what} column {given!r} not found. Columns: {list(columns)}")
        return given
    norm = {_norm(c): c for c in columns}
    for n in names:
        if n in norm:
            return norm[n]
    return None


def _to_number(s: pd.Series) -> pd.Series:
    if pd.api.types.is_numeric_dtype(s):
        return s.astype(float)
    # accept decimal commas ("-33,9249") as often exported by South African Excel settings
    return pd.to_numeric(s.astype(str).str.strip().str.replace(",", ".", regex=False), errors="coerce")


def _in_sa(lon: pd.Series, lat: pd.Series) -> pd.Series:
    x0, y0, x1, y1 = SA_BOUNDS
    return lon.between(x0, x1) & lat.between(y0, y1)


def _read_table(source, sheet=None) -> pd.DataFrame | gpd.GeoDataFrame:
    if isinstance(source, (pd.DataFrame, gpd.GeoDataFrame)):
        return source.copy()
    path = Path(source)
    if not path.exists():
        raise FileNotFoundError(f"Points file not found: {path}")
    suffix = path.suffix.lower()
    if suffix in (".csv", ".txt", ".tsv"):
        # sep=None sniffs commas, semicolons or tabs
        return pd.read_csv(path, sep=None, engine="python", encoding="utf-8-sig")
    if suffix in (".xlsx", ".xlsm", ".xls"):
        return pd.read_excel(path, sheet_name=sheet or 0)
    return gpd.read_file(path)


def read_points(source, *, lat: str | None = None, lon: str | None = None, id_col: str | None = None,
                name_col: str | None = None, sheet: str | None = None) -> gpd.GeoDataFrame:
    """Read points from a CSV, Excel sheet, GIS file, DataFrame or GeoDataFrame.

    Latitude / longitude columns are found by name (lat, latitude, y, lon, lng, longitude, x, ...), or from a
    single column holding "lat, lon" pairs as copied from Google Maps. Decimal commas are accepted. If the
    columns look swapped (the points only land in South Africa when swapped), they are swapped with a warning.
    Returns a GeoDataFrame in EPSG:4326 with ``point_id``, ``point_name`` (if found), ``lat``, ``lon``.
    """
    raw = _read_table(source, sheet)
    if raw.empty:
        raise ValueError("The points table is empty.")
    cols = list(raw.columns)

    if isinstance(raw, gpd.GeoDataFrame) and raw.geometry.notna().any() and not (lat or lon):
        g = raw.to_crs(4326) if raw.crs else raw.set_crs(4326)
        if not (g.geom_type == "Point").all():
            g = g.assign(geometry=g.geometry.representative_point())
        la, lo = g.geometry.y, g.geometry.x
    else:
        lat_c = _find(cols, _LAT, lat, "Latitude")
        lon_c = _find(cols, _LON, lon, "Longitude")
        if lat_c and lon_c:
            la, lo = _to_number(raw[lat_c]), _to_number(raw[lon_c])
        else:
            pair_c = next((c for c in cols if not pd.api.types.is_numeric_dtype(raw[c])
                           and raw[c].dropna().astype(str).str.match(_PAIR).mean() > 0.8), None)
            if pair_c is None:
                raise ValueError("Could not find latitude and longitude columns. Name them 'lat' and 'lon' "
                                 f"(or pass lat=..., lon=...). Columns found: {cols}")
            parts = raw[pair_c].astype(str).str.extract(_PAIR)
            la, lo = pd.to_numeric(parts[0], errors="coerce"), pd.to_numeric(parts[1], errors="coerce")
            log.info("Read coordinates from the %r column as 'lat, lon' pairs", pair_c)

    la = pd.Series(np.asarray(la, dtype=float), index=raw.index)
    lo = pd.Series(np.asarray(lo, dtype=float), index=raw.index)
    ok = la.notna() & lo.notna()
    if (~ok).any():
        log.warning("Skipping %d row(s) with missing or unreadable coordinates", int((~ok).sum()))
    if not ok.any():
        raise ValueError("No row has readable coordinates.")

    inside, swapped = _in_sa(lo[ok], la[ok]).mean(), _in_sa(la[ok], lo[ok]).mean()
    if swapped > inside and swapped > 0.5:
        log.warning("Latitude and longitude look swapped; swapping them.")
        la, lo = lo, la
    outside = ok & ~_in_sa(lo, la)
    if outside.any():
        log.warning("%d point(s) fall outside South Africa; check them: rows %s", int(outside.sum()),
                    list(raw.index[outside][:10]))

    id_c = _find(cols, _ID, id_col, "ID")
    name_c = _find(cols, _NAME, name_col, "Name")
    ids = raw[id_c].astype(str).str.strip() if id_c else pd.Series(np.arange(1, len(raw) + 1).astype(str), index=raw.index)
    if ids[ok].duplicated().any():
        log.warning("Point IDs are not unique; numbering repeats as ID_2, ID_3, ...")
        n = ids.groupby(ids).cumcount() + 1
        ids = ids.where(n == 1, ids + "_" + n.astype(str))

    out = pd.DataFrame({"point_id": ids})
    if name_c:
        out["point_name"] = raw[name_c].astype(str).str.strip()
    out["lat"], out["lon"] = la, lo
    out = out[ok].reset_index(drop=True)
    return gpd.GeoDataFrame(out, geometry=gpd.points_from_xy(out["lon"], out["lat"]), crs=4326)


def _as_points(points, **kwargs) -> gpd.GeoDataFrame:
    if isinstance(points, gpd.GeoDataFrame) and {"point_id", "lat", "lon"} <= set(points.columns):
        return points
    return read_points(points, **kwargs)


# ----------------------------------------------------------------------------------------------- circles
def _circle(lon: float, lat: float, radius_m: float, n: int) -> Polygon:
    aeqd = CRS.from_proj4(f"+proj=aeqd +lat_0={lat} +lon_0={lon} +x_0=0 +y_0=0 +datum=WGS84 +units=m +no_defs")
    to_ll = Transformer.from_crs(aeqd, 4326, always_xy=True)
    ang = np.linspace(0.0, 2.0 * np.pi, n, endpoint=False)
    xs, ys = to_ll.transform(radius_m * np.cos(ang), radius_m * np.sin(ang))
    return Polygon(zip(xs, ys))


def radius_circles(points, radius_m: float = 5000, *, vertices: int = 256, **read_kwargs) -> gpd.GeoDataFrame:
    """A geodesically exact circle of ``radius_m`` around each point (EPSG:4326).

    Vertices sit on the true circle, so the polygon never reaches beyond ``radius_m``
    (with 256 vertices it covers 99.99% of the circle's area).
    """
    if radius_m <= 0:
        raise ValueError("radius_m must be positive.")
    pts = _as_points(points, **read_kwargs)
    geoms = [_circle(x, y, radius_m, vertices) for x, y in zip(pts["lon"], pts["lat"])]
    cols = [c for c in ("point_id", "point_name", "lat", "lon") if c in pts.columns]
    out = gpd.GeoDataFrame(pts[cols].copy(), geometry=geoms, crs=4326)
    out["radius_m"] = radius_m
    return out


# ----------------------------------------------------------------------------------------------- areas
def _prepare_areas(areas, area_id: str | None, area_name: str | None) -> tuple[gpd.GeoDataFrame, str, str]:
    g = areas.copy() if isinstance(areas, gpd.GeoDataFrame) else gpd.read_file(areas)
    if g.empty:
        raise ValueError("The area layer is empty.")
    if "year" in g.columns and g["year"].nunique() > 1:  # long-form connector output: one year is enough
        g = g[g["year"] == g["year"].max()]
    g = g[g.geometry.notna() & ~g.geometry.is_empty]
    g = g[g.geom_type.isin(["Polygon", "MultiPolygon"])]
    if g.empty:
        raise ValueError("The area layer has no polygons (points or lines cannot be tested for 'inside').")
    g = g.to_crs(4326) if g.crs else g.set_crs(4326)
    bad = ~g.geometry.is_valid
    if bad.any():
        g.loc[bad, g.geometry.name] = g.loc[bad].geometry.make_valid()
    cols = [c for c in g.columns if c != g.geometry.name]
    id_c = _find(cols, _AREA_ID, area_id, "Area ID")
    name_c = _find(cols, _AREA_NAME, area_name, "Area name")
    if name_c is None:
        from .suburbs import _detect_name_field
        try:
            name_c = _detect_name_field(g)
        except ValueError:
            name_c = None
    g = g.reset_index(drop=True)
    if id_c is None or g[id_c].duplicated().any():
        id_c = "_row"
        g[id_c] = np.arange(len(g)).astype(str)
    if name_c is None:
        name_c = id_c
    return g, id_c, name_c


# ----------------------------------------------------------------------------------------------- core
def coverage_within_radius(points, areas, *, radius_m: float = 5000, min_share: float = 0.95,
                           area_id: str | None = None, area_name: str | None = None,
                           keep: list[str] | tuple[str, ...] | None = DEFAULT_KEEP, **read_kwargs) -> pd.DataFrame:
    """One row per (point, area) that the point's circle touches.

    ``share_inside`` is the fraction of the area's own surface that lies inside the circle, and
    ``status`` is "fully inside" (>= 99.9%), "mostly inside" (>= ``min_share``) or "partly inside".
    ``points`` is anything :func:`read_points` reads; ``areas`` is a polygon GeoDataFrame or file
    (Census 2011 sub-places from :func:`subplaces_2011`, wards from :func:`get_south_africa`, any suburb layer).
    """
    if not 0 < min_share <= 1:
        raise ValueError("min_share must be between 0 and 1.")
    pts = _as_points(points, **read_kwargs)
    circles = radius_circles(pts, radius_m)
    ar, id_c, name_c = _prepare_areas(areas, area_id, area_name)
    keep_cols = [c for c in (keep or []) if c in ar.columns and c not in (id_c, name_c)]

    pairs = gpd.sjoin(circles[["point_id", "geometry"]], ar[[id_c, ar.geometry.name]], predicate="intersects",
                      how="inner")
    base_cols = ["point_id"] + (["point_name"] if "point_name" in pts.columns else []) + [
        "area_id", "area_name", "status", "share_inside", "area_km2", "km_to_area_centre"]
    if pairs.empty:
        log.warning("No area touches any %g m circle.", radius_m)
        return pd.DataFrame(columns=base_cols + keep_cols)

    c_eq = circles.to_crs(AREA_CRS).geometry.values
    a_eq = ar.to_crs(AREA_CRS).geometry.values
    ci, ai = pairs.index.to_numpy(), pairs["index_right"].to_numpy()
    a_area = shapely.area(a_eq[ai])
    inter = shapely.area(shapely.intersection(c_eq[ci], a_eq[ai]))
    share = np.where(a_area > 0, inter / np.maximum(a_area, 1e-12), 0.0)

    centre = ar.geometry.representative_point().values[ai]
    _, _, dist = Geod(ellps="WGS84").inv(pts["lon"].to_numpy()[ci], pts["lat"].to_numpy()[ci],
                                         shapely.get_x(centre), shapely.get_y(centre))

    out = pd.DataFrame({"point_id": pts["point_id"].to_numpy()[ci]})
    if "point_name" in pts.columns:
        out["point_name"] = pts["point_name"].to_numpy()[ci]
    out["area_id"] = ar[id_c].astype(str).to_numpy()[ai]
    out["area_name"] = ar[name_c].astype(str).to_numpy()[ai]
    out["status"] = np.select([share >= FULL_SHARE, share >= min_share], STATUS_ORDER[:2], STATUS_ORDER[2])
    out["share_inside"] = np.round(share, 4)
    out["area_km2"] = np.round(a_area / 1e6, 3)
    out["km_to_area_centre"] = np.round(dist / 1000, 2)
    for c in keep_cols:
        out[c] = ar[c].to_numpy()[ai]

    out = out[out["share_inside"] > 0]
    out["status"] = pd.Categorical(out["status"], STATUS_ORDER, ordered=True)
    out = out.sort_values(["point_id", "status", "share_inside"], ascending=[True, True, False])
    out["status"] = out["status"].astype(str)
    return out.reset_index(drop=True)


def coverage_summary(detail: pd.DataFrame, points=None) -> pd.DataFrame:
    """One row per point: how many areas are fully / mostly / partly inside, their names, and (when the
    area layer carries them) the population and households of the fully + mostly inside areas.

    Pass ``points`` so points whose circle touches nothing still get a row.
    """
    ids = pd.Series(detail["point_id"].unique(), name="point_id")
    if points is not None:
        pts = _as_points(points)
        ids = pts["point_id"]
    out = pd.DataFrame({"point_id": ids.values})
    if points is not None and "point_name" in pts.columns:
        out["point_name"] = pts["point_name"].values
    elif "point_name" in detail.columns:
        out = out.merge(detail[["point_id", "point_name"]].drop_duplicates("point_id"), on="point_id", how="left")

    for status in STATUS_ORDER:
        key = status.split()[0]
        sub = detail[detail["status"] == status].groupby("point_id")["area_name"]
        out[f"n_{key}"] = out["point_id"].map(sub.size()).fillna(0).astype(int)
    for status in STATUS_ORDER[:2]:
        key = status.split()[0]
        sub = detail[detail["status"] == status].groupby("point_id")["area_name"]
        out[f"{key}_inside"] = out["point_id"].map(sub.agg("; ".join)).astype(object).fillna("")
    covered = detail[detail["status"].isin(STATUS_ORDER[:2])]
    for c in ("population", "households"):
        if c in detail.columns:
            out[f"{c}_fully_or_mostly"] = out["point_id"].map(covered.groupby("point_id")[c].sum()).fillna(0).round(0)
    return out


# ----------------------------------------------------------------------------------------------- one call
def _resolve_areas(areas, census2011, sal_geometry, data_dir):
    if isinstance(areas, str) and areas.lower() == "wards":
        from .connector import get_south_africa
        return get_south_africa(years=[2022], data_dir=data_dir)
    if areas is None:
        if census2011 is None or sal_geometry is None:
            raise ValueError("Give an area layer (areas=...), areas='wards', or census2011= and sal_geometry= "
                             "for Census 2011 sub-places (suburbs).")
        from .census2011 import subplaces_2011
        return subplaces_2011(census2011, sal_geometry)
    return areas


def pickup_coverage(points, areas=None, *, out: str | Path = "coverage_output", radius_m: float = 5000,
                    min_share: float = 0.95, census2011=None, sal_geometry=None, data_dir=None,
                    area_id: str | None = None, area_name: str | None = None, **read_kwargs) -> dict:
    """Everything in one call: read the points, test every area against a ``radius_m`` circle, write the results.

    Areas, in order of preference:
      * ``census2011=<DataFirst folder>, sal_geometry=<small-area shapefile>``: Census 2011 sub-places (suburbs);
      * ``areas="wards"``: the 4,468 wards with Census 2022 population (downloaded on first use);
      * ``areas=<file or GeoDataFrame>``: any polygon layer, e.g. a sub-place shapefile or a city's suburbs.

    Writes to ``out/``: ``coverage_by_point.csv``, ``coverage_detail.csv``, ``coverage.xlsx`` (both tables)
    and ``coverage_map.gpkg`` (layers: points, circles, coverage_detail) for QGIS.
    Returns ``{"points", "circles", "detail", "summary"}``.
    """
    pts = read_points(points, **read_kwargs)
    area_layer = _resolve_areas(areas, census2011, sal_geometry, data_dir)
    ar, id_c, name_c = _prepare_areas(area_layer, area_id, area_name)
    detail = coverage_within_radius(pts, ar, radius_m=radius_m, min_share=min_share, area_id=id_c, area_name=name_c)
    summary = coverage_summary(detail, pts)
    circles = radius_circles(pts, radius_m)

    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    summary.to_csv(out / "coverage_by_point.csv", index=False)
    detail.to_csv(out / "coverage_detail.csv", index=False)
    with pd.ExcelWriter(out / "coverage.xlsx") as xl:
        summary.to_excel(xl, sheet_name="by point", index=False)
        detail.to_excel(xl, sheet_name="detail", index=False)
        pd.DataFrame({"setting": ["radius_m", "min_share (mostly inside)", "fully inside", "points", "areas tested"],
                      "value": [radius_m, min_share, FULL_SHARE, len(pts), len(ar)]}).to_excel(
            xl, sheet_name="settings", index=False)
    gpkg = out / "coverage_map.gpkg"
    if gpkg.exists():
        gpkg.unlink()
    pts.to_file(gpkg, layer="points", driver="GPKG")
    circles.to_file(gpkg, layer="circles", driver="GPKG")
    if not detail.empty:
        geo = ar[[id_c, ar.geometry.name]].assign(area_id=ar[id_c].astype(str))[["area_id", ar.geometry.name]]
        gdetail = gpd.GeoDataFrame(detail.merge(geo, on="area_id", how="left"), geometry=ar.geometry.name, crs=4326)
        gdetail.to_file(gpkg, layer="coverage_detail", driver="GPKG")
    log.info("Wrote coverage for %d points to %s", len(pts), out.resolve())
    return {"points": pts, "circles": circles, "detail": detail, "summary": summary}
