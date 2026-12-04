"""Radius coverage: which areas (suburbs, sub-places, wards) fall inside a straight-line radius of each point.

Built for questions like "which suburbs lie fully within 5 km of each of our pickup points?".

* :func:`read_points`            - read a CSV / Excel / GIS file of points, finding the lat/lon columns itself.
* :func:`radius_circles`         - an exact circle of ``radius_m`` around each point.
* :func:`make_catchments`        - circles, or drive / walk time catchments (see :mod:`.network`).
* :func:`coverage_of_catchments` - long table: one row per (point, area) with the share of the area inside.
* :func:`coverage_within_radius` - the same for straight-line circles, from points.
* :func:`coverage_summary`       - one row per point: counts and names of areas fully / mostly inside.
* :func:`coverage_gaps`          - every area near your points with how much of it ANY catchment covers.
* :func:`pickup_coverage`        - all of the above in one call, written to Excel, CSV, GeoPackage and HTML.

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
_ID = ("point_id", "pickup_id", "pickup_point_id", "store_id", "site_id", "id", "store_code", "site_code")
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
                name_col: str | None = None, sheet: str | None = None, geocode: bool = False,
                address_col: str | None = None, geocoder=None) -> gpd.GeoDataFrame:
    """Read points from a CSV, Excel sheet, GIS file, DataFrame or GeoDataFrame.

    Latitude / longitude columns are found by name (lat, latitude, y, lon, lng, longitude, x, ...), or from a
    single column holding "lat, lon" pairs as copied from Google Maps. Decimal commas are accepted. If the
    columns look swapped (the points only land in South Africa when swapped), they are swapped with a warning.
    With ``geocode=True`` a table with addresses but no coordinates is geocoded first (see :mod:`.geocode`).
    Returns a GeoDataFrame in EPSG:4326 with ``point_id``, ``point_name`` (if found), ``lat``, ``lon``.
    """
    raw = _read_table(source, sheet)
    if raw.empty:
        raise ValueError("The points table is empty.")
    cols = list(raw.columns)
    if geocode and not (lat or lon) and not (_find(cols, _LAT, None, "") and _find(cols, _LON, None, "")):
        from .geocode import geocode_addresses
        raw = geocode_addresses(raw, address_col=address_col, geocoder=geocoder)
        bad = raw["geocode_status"] != "ok"
        if bad.any():
            log.warning("%d address(es) could not be geocoded and are skipped: %s", int(bad.sum()),
                        list(raw.index[bad][:10]))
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
def _distance_km(lon1, lat1, lon2, lat2) -> np.ndarray:
    _, _, d = Geod(ellps="WGS84").inv(np.asarray(lon1, float), np.asarray(lat1, float),
                                      np.asarray(lon2, float), np.asarray(lat2, float))
    return np.asarray(d) / 1000.0


def coverage_of_catchments(catchments: gpd.GeoDataFrame, areas, *, min_share: float = 0.95,
                           area_id: str | None = None, area_name: str | None = None,
                           keep: list[str] | tuple[str, ...] | None = DEFAULT_KEEP) -> pd.DataFrame:
    """One row per (catchment, area) that touch: the share of the area's own surface inside the catchment.

    ``catchments`` is a polygon GeoDataFrame with a ``point_id`` column (and ``point_name``, ``lat``, ``lon`` if
    known), such as :func:`radius_circles` or :func:`~geosnap_southafrica.network.travel_time_catchments` return.
    ``status`` is "fully inside" (>= 99.9%), "mostly inside" (>= ``min_share``) or "partly inside".
    """
    if not 0 < min_share <= 1:
        raise ValueError("min_share must be between 0 and 1.")
    if "point_id" not in catchments.columns:
        raise ValueError("catchments need a point_id column.")
    cat = catchments.reset_index(drop=True)
    cat = cat.to_crs(4326) if cat.crs else cat.set_crs(4326)
    ar, id_c, name_c = _prepare_areas(areas, area_id, area_name)
    keep_cols = [c for c in (keep or []) if c in ar.columns and c not in (id_c, name_c)]

    has_name = "point_name" in cat.columns
    base_cols = ["point_id"] + (["point_name"] if has_name else []) + [
        "area_id", "area_name", "status", "share_inside", "area_km2", "km_to_area_centre"]
    pairs = gpd.sjoin(cat[["point_id", cat.geometry.name]], ar[[id_c, ar.geometry.name]], predicate="intersects",
                      how="inner")
    if pairs.empty:
        log.warning("No area touches any catchment.")
        return pd.DataFrame(columns=base_cols + keep_cols)

    c_eq = cat.to_crs(AREA_CRS).geometry.values
    a_eq = ar.to_crs(AREA_CRS).geometry.values
    ci, ai = pairs.index.to_numpy(), pairs["index_right"].to_numpy()
    a_area = shapely.area(a_eq[ai])
    inter = shapely.area(shapely.intersection(c_eq[ci], a_eq[ai]))
    share = np.where(a_area > 0, inter / np.maximum(a_area, 1e-12), 0.0)

    out = pd.DataFrame({"point_id": cat["point_id"].to_numpy()[ci]})
    if has_name:
        out["point_name"] = cat["point_name"].to_numpy()[ci]
    out["area_id"] = ar[id_c].astype(str).to_numpy()[ai]
    out["area_name"] = ar[name_c].astype(str).to_numpy()[ai]
    out["status"] = np.select([share >= FULL_SHARE, share >= min_share], STATUS_ORDER[:2], STATUS_ORDER[2])
    out["share_inside"] = np.round(share, 4)
    out["area_km2"] = np.round(a_area / 1e6, 3)
    if {"lat", "lon"} <= set(cat.columns):
        centre = ar.geometry.representative_point().values[ai]
        out["km_to_area_centre"] = np.round(_distance_km(cat["lon"].to_numpy()[ci], cat["lat"].to_numpy()[ci],
                                                         shapely.get_x(centre), shapely.get_y(centre)), 2)
    else:
        out["km_to_area_centre"] = np.nan
    for c in keep_cols:
        out[c] = ar[c].to_numpy()[ai]

    out = out[out["share_inside"] > 0]
    out["status"] = pd.Categorical(out["status"], STATUS_ORDER, ordered=True)
    out = out.sort_values(["point_id", "status", "share_inside"], ascending=[True, True, False])
    out["status"] = out["status"].astype(str)
    return out.reset_index(drop=True)


def coverage_within_radius(points, areas, *, radius_m: float = 5000, min_share: float = 0.95,
                           area_id: str | None = None, area_name: str | None = None,
                           keep: list[str] | tuple[str, ...] | None = DEFAULT_KEEP, **read_kwargs) -> pd.DataFrame:
    """One row per (point, area) that the point's circle touches.

    ``share_inside`` is the fraction of the area's own surface that lies inside the circle, and
    ``status`` is "fully inside" (>= 99.9%), "mostly inside" (>= ``min_share``) or "partly inside".
    ``points`` is anything :func:`read_points` reads; ``areas`` is a polygon GeoDataFrame or file
    (Census 2011 sub-places from :func:`subplaces_2011`, wards from :func:`get_south_africa`, any suburb layer).
    """
    pts = _as_points(points, **read_kwargs)
    return coverage_of_catchments(radius_circles(pts, radius_m), areas, min_share=min_share, area_id=area_id,
                                  area_name=area_name, keep=keep)


def coverage_summary(detail: pd.DataFrame, points=None) -> pd.DataFrame:
    """One row per point: how many areas are fully / mostly / partly inside, their names, and (when the
    area layer carries them) the population and households of the fully + mostly inside areas.

    Pass ``points`` so points whose catchment touches nothing still get a row.
    """
    ids = pd.Series(detail["point_id"].unique(), name="point_id")
    pts = None
    if points is not None:
        pts = _as_points(points)
        ids = pts["point_id"]
    out = pd.DataFrame({"point_id": ids.values})
    if pts is not None and "point_name" in pts.columns:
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


# ----------------------------------------------------------------------------------------------- gaps
GAP_ORDER = ["fully covered", "mostly covered", "partly covered", "not covered"]


def _nearest_points(lon, lat, pts: gpd.GeoDataFrame) -> tuple[np.ndarray, np.ndarray]:
    """Index of and great-circle km to the nearest point, for each (lon, lat)."""
    from sklearn.neighbors import BallTree

    tree = BallTree(np.radians(np.c_[pts["lat"].to_numpy(), pts["lon"].to_numpy()]), metric="haversine")
    dist, idx = tree.query(np.radians(np.c_[np.asarray(lat, float), np.asarray(lon, float)]), k=1)
    return idx[:, 0], dist[:, 0] * 6371.0088


def coverage_gaps(catchments: gpd.GeoDataFrame, areas, *, min_share: float = 0.95, within_km: float | None = None,
                  area_id: str | None = None, area_name: str | None = None,
                  keep: list[str] | tuple[str, ...] | None = DEFAULT_KEEP) -> gpd.GeoDataFrame:
    """Every area with how much of it is covered by ANY catchment, so the uncovered ones stand out.

    ``share_covered`` uses the union of all catchments, so overlapping catchments are not double counted.
    ``status`` is "fully covered", "mostly covered" (>= ``min_share``), "partly covered" or "not covered", and
    ``nearest_point`` / ``km_to_nearest_point`` say which point is closest (straight line, from the area's centre).
    ``within_km`` limits the table to areas whose centre is within that distance of a point (your service region);
    leave it as None to test every area you pass in.
    """
    cat = catchments.reset_index(drop=True)
    cat = cat.to_crs(4326) if cat.crs else cat.set_crs(4326)
    ar, id_c, name_c = _prepare_areas(areas, area_id, area_name)
    keep_cols = [c for c in (keep or []) if c in ar.columns and c not in (id_c, name_c)]
    centre = ar.geometry.representative_point()
    if {"lat", "lon"} <= set(cat.columns):
        pts = cat
    else:
        rp = cat.geometry.representative_point()
        pts = cat.assign(lat=rp.y, lon=rp.x)
    near_i, near_km = _nearest_points(centre.x, centre.y, pts)
    if within_km is not None:
        mask = near_km <= within_km
        ar, centre, near_i, near_km = ar[mask].reset_index(drop=True), centre[mask], near_i[mask], near_km[mask]

    union = shapely.union_all(cat.to_crs(AREA_CRS).geometry.values)
    a_eq = ar.to_crs(AREA_CRS).geometry.values
    a_area = shapely.area(a_eq)
    hit = shapely.intersects(a_eq, union)
    inter = np.zeros(len(ar))
    if hit.any():
        inter[hit] = shapely.area(shapely.intersection(a_eq[hit], union))
    share = np.where(a_area > 0, inter / np.maximum(a_area, 1e-12), 0.0)

    out = gpd.GeoDataFrame({"area_id": ar[id_c].astype(str).to_numpy(), "area_name": ar[name_c].astype(str).to_numpy()},
                           geometry=ar.geometry.values, crs=4326)
    out["status"] = np.select([share >= FULL_SHARE, share >= min_share, share > 1e-6], GAP_ORDER[:3], GAP_ORDER[3])
    out["share_covered"] = np.round(share, 4)
    out["area_km2"] = np.round(a_area / 1e6, 3)
    out["nearest_point"] = pts["point_id"].to_numpy()[near_i]
    out["km_to_nearest_point"] = np.round(near_km, 2)
    for c in keep_cols:
        out[c] = ar[c].to_numpy()
    out["status"] = pd.Categorical(out["status"], GAP_ORDER, ordered=True)
    out = out.sort_values(["status", "km_to_nearest_point"], ascending=[False, True])
    out["status"] = out["status"].astype(str)
    cols = [c for c in out.columns if c != "geometry"] + ["geometry"]
    return out[cols].reset_index(drop=True)


def gap_totals(gaps: pd.DataFrame) -> pd.DataFrame:
    """How many areas (and people / households, where known) fall in each coverage status."""
    agg = {"areas": ("area_id", "size"), "area_km2": ("area_km2", "sum")}
    for c in ("population", "households"):
        if c in gaps.columns:
            agg[c] = (c, "sum")
    t = pd.DataFrame(gaps).groupby("status").agg(**agg).reindex(GAP_ORDER).fillna(0).reset_index()
    for c in ("population", "households"):
        if c in t.columns:
            total = t[c].sum()
            t[f"pct_{c}"] = np.round(100 * t[c] / total, 1) if total else 0.0
    return t


# ----------------------------------------------------------------------------------------------- catchments
def make_catchments(points, *, mode: str = "radius", radius_m: float = 5000, minutes: float = 5,
                    graph=None, data_dir=None, **kwargs) -> gpd.GeoDataFrame:
    """Catchment polygons per point: ``mode="radius"`` (straight line), ``"drive"`` or ``"walk"`` (travel time
    on the OpenStreetMap road network, see :mod:`geosnap_southafrica.network`)."""
    pts = _as_points(points)
    mode = mode.lower()
    if mode == "radius":
        return radius_circles(pts, radius_m)
    if mode in ("drive", "walk", "bike"):
        from .network import travel_time_catchments
        return travel_time_catchments(pts, minutes=minutes, mode=mode, graph=graph, data_dir=data_dir, **kwargs)
    raise ValueError("mode must be 'radius', 'drive', 'walk' or 'bike'.")


# ----------------------------------------------------------------------------------------------- one call
def _resolve_areas(areas, census2011, sal_geometry, data_dir):
    if isinstance(areas, str) and areas.lower() == "wards":
        from .connector import get_south_africa
        return get_south_africa(years=[2022], data_dir=data_dir)
    if isinstance(areas, str) and areas.lower() in ("subplaces", "suburbs"):
        from .places import south_africa_subplaces
        return south_africa_subplaces(census2011=census2011, sal_geometry=sal_geometry, data_dir=data_dir)
    if areas is None:
        if census2011 is None or sal_geometry is None:
            raise ValueError("Give an area layer (areas=...), areas='wards', or census2011= and sal_geometry= "
                             "for Census 2011 sub-places (suburbs).")
        from .places import south_africa_subplaces
        return south_africa_subplaces(census2011=census2011, sal_geometry=sal_geometry, data_dir=data_dir)
    return areas


def _write_gpkg(path: Path, layers: dict[str, gpd.GeoDataFrame]) -> None:
    if path.exists():
        path.unlink()
    for name, g in layers.items():
        if g is not None and not g.empty:
            g.to_file(path, layer=name, driver="GPKG")


def pickup_coverage(points, areas=None, *, out: str | Path = "coverage_output", radius_m: float = 5000,
                    min_share: float = 0.95, mode: str = "radius", minutes: float = 5, graph=None,
                    census2011=None, sal_geometry=None, data_dir=None, population_year: int | None = None,
                    worldpop=None, gaps: bool = True, gap_within_km: float | None = None, html_map: bool = True,
                    area_id: str | None = None, area_name: str | None = None, **read_kwargs) -> dict:
    """Everything in one call: read the points, build a catchment around each, test every area, write the results.

    Catchments: ``mode="radius"`` with ``radius_m`` (straight line, the default), or ``mode="drive"`` / ``"walk"``
    with ``minutes`` (travel time on the OpenStreetMap road network; needs ``pip install osmnx`` unless you pass
    ``graph``).

    Areas, in order of preference:
      * ``census2011=<DataFirst folder>, sal_geometry=<small-area shapefile>``: Census 2011 sub-places (suburbs);
      * ``areas="wards"``: the 4,468 wards with Census 2022 population (downloaded on first use);
      * ``areas=<file or GeoDataFrame>``: any polygon layer, e.g. a sub-place shapefile or a city's suburbs.

    ``population_year`` (2015-2030) adds WorldPop population inside each catchment and the unique total across all
    of them (``worldpop=`` a local raster to skip the download). ``gaps`` adds the areas near your points that no
    catchment covers (within ``gap_within_km``, default twice the reach). ``html_map`` writes an interactive map
    (needs folium).

    Writes to ``out/``: ``coverage.xlsx``, ``coverage_by_point.csv``, ``coverage_detail.csv``, ``coverage_gaps.csv``,
    ``coverage_map.gpkg`` (points, catchments, coverage_detail, coverage_gaps) and ``coverage_map.html``.
    Returns a dict with ``points``, ``catchments``, ``detail``, ``summary`` and, when asked, ``gaps``,
    ``gap_totals`` and ``population``.
    """
    pts = read_points(points, **read_kwargs)
    area_layer = _resolve_areas(areas, census2011, sal_geometry, data_dir)
    ar, id_c, name_c = _prepare_areas(area_layer, area_id, area_name)
    catchments = make_catchments(pts, mode=mode, radius_m=radius_m, minutes=minutes, graph=graph, data_dir=data_dir)
    detail = coverage_of_catchments(catchments, ar, min_share=min_share, area_id=id_c, area_name=name_c)
    summary = coverage_summary(detail, pts)
    res = {"points": pts, "catchments": catchments, "circles": catchments, "detail": detail, "summary": summary}

    if population_year is not None or worldpop is not None:
        from .population import population_in_catchments
        pop = population_in_catchments(catchments, year=population_year or 2025, raster=worldpop, data_dir=data_dir)
        summary = summary.merge(pop["by_point"][["point_id", "worldpop"]], on="point_id", how="left")
        res.update(summary=summary, population=pop)

    if gaps:
        reach_km = radius_m / 1000 if mode == "radius" else minutes * {"walk": 4.8, "bike": 15}.get(mode, 40) / 60
        g = coverage_gaps(catchments, ar, min_share=min_share, within_km=gap_within_km or 2 * reach_km,
                          area_id=id_c, area_name=name_c)
        res.update(gaps=g, gap_totals=gap_totals(g))

    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    summary.to_csv(out / "coverage_by_point.csv", index=False)
    detail.to_csv(out / "coverage_detail.csv", index=False)
    if gaps:
        pd.DataFrame(res["gaps"].drop(columns="geometry")).to_csv(out / "coverage_gaps.csv", index=False)
    settings = {"catchment": mode, "radius_m" if mode == "radius" else "minutes": radius_m if mode == "radius" else minutes,
                "min_share (mostly inside)": min_share, "fully inside": FULL_SHARE, "points": len(pts),
                "areas tested": len(ar)}
    if "population" in res:
        settings.update({"worldpop year": res["population"]["year"],
                         "worldpop unique total": round(res["population"]["unique_total"])})
    with pd.ExcelWriter(out / "coverage.xlsx") as xl:
        summary.to_excel(xl, sheet_name="by point", index=False)
        detail.to_excel(xl, sheet_name="detail", index=False)
        if gaps:
            res["gap_totals"].to_excel(xl, sheet_name="gap totals", index=False)
            pd.DataFrame(res["gaps"].drop(columns="geometry")).to_excel(xl, sheet_name="gaps", index=False)
        pd.DataFrame({"setting": list(settings), "value": list(settings.values())}).to_excel(
            xl, sheet_name="settings", index=False)

    gdetail = None
    if not detail.empty:
        geo = ar[[id_c, ar.geometry.name]].assign(area_id=ar[id_c].astype(str))[["area_id", ar.geometry.name]]
        gdetail = gpd.GeoDataFrame(detail.merge(geo, on="area_id", how="left"), geometry=ar.geometry.name, crs=4326)
    _write_gpkg(out / "coverage_map.gpkg", {"points": pts, "catchments": catchments, "coverage_detail": gdetail,
                                            "coverage_gaps": res.get("gaps")})
    if html_map:
        try:
            from .maps import explore_coverage
            explore_coverage(res, path=out / "coverage_map.html", areas=ar.rename(columns={id_c: "area_id"}))
        except ImportError:
            log.info("Skipping the HTML map (pip install folium to get it).")
    log.info("Wrote coverage for %d points to %s", len(pts), out.resolve())
    return res
