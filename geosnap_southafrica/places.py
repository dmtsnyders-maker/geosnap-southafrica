"""National place layers: every suburb (sub-place) or town in South Africa as polygons, in one call.

Two sources, because they have different licences:

* **Census 2011 sub-places** (:func:`south_africa_subplaces`): about 22,000 official suburbs, townships and villages
  with Census 2011 indicators, built on your own machine from the DataFirst Census 2011 Community Profiles and the
  small-area (SAL) polygons. Stats SA / DataFirst terms apply, so the result is cached locally and NOT published.
* **OpenStreetMap place polygons** (:func:`osm_place_polygons`): suburbs, neighbourhoods, villages and towns that
  OSM mappers have drawn as areas. Coverage is uneven (good in the metros, patchy elsewhere), but it is open data
  (ODbL) and is published as a prebuilt asset, so it needs no login. Credit OpenStreetMap contributors.

:func:`export_places` writes either to GeoJSON, GeoPackage, Shapefile or GeoParquet for QGIS / ArcGIS.
"""
from __future__ import annotations

import logging
from pathlib import Path

import geopandas as gpd

log = logging.getLogger(__name__)

OSM_PLACES_TABLE = "osm_place_polygons.parquet"
OSM_PLACE_KINDS = ("city", "town", "suburb", "quarter", "neighbourhood", "village", "hamlet", "township")


def _places_dir(data_dir) -> Path:
    from .connector import _data_root
    d = _data_root(None, data_dir) / "south_africa" / "places"
    d.mkdir(parents=True, exist_ok=True)
    return d


def south_africa_places(level: str = "sub_place", *, census2011=None, sal_geometry=None, data_dir=None,
                        refresh: bool = False, sal_code_field: str | None = None) -> gpd.GeoDataFrame:
    """National Census 2011 place polygons with indicators: ``level`` = sub_place (suburb), main_place (town /
    township / village), municipality, district or province.

    The first call needs ``census2011`` (the DataFirst Community Profiles folder of .dta files) and ``sal_geometry``
    (the Census 2011 small-area polygons); the result is cached as GeoParquet, so later calls need neither.
    """
    from .census2011 import PLACE_LEVELS, places_2011

    if level not in PLACE_LEVELS:
        raise ValueError(f"level must be one of {list(PLACE_LEVELS)}")
    cache = _places_dir(data_dir) / f"census2011_{level}.parquet"
    if cache.exists() and not refresh:
        return gpd.read_parquet(cache)
    if census2011 is None or sal_geometry is None:
        raise FileNotFoundError(
            f"No cached Census 2011 {level} layer yet. Build it once with census2011=<folder of DataFirst Census 2011 "
            "Community Profiles .dta files> and sal_geometry=<Census 2011 small-area shapefile>. Both are free from "
            "DataFirst (UCT) with a login. For an open alternative with no login use osm_place_polygons().")
    g = places_2011(census2011, level, sal_geometry, sal_code_field=sal_code_field)
    g = g[g.geometry.notna()].to_crs(4326)
    g.to_parquet(cache)
    log.info("Built %d Census 2011 %s polygons (cached at %s)", len(g), level, cache)
    return g


def south_africa_subplaces(*, census2011=None, sal_geometry=None, data_dir=None, refresh: bool = False,
                           sal_code_field: str | None = None) -> gpd.GeoDataFrame:
    """Every Census 2011 sub-place (suburb) in South Africa with indicators. See :func:`south_africa_places`."""
    return south_africa_places("sub_place", census2011=census2011, sal_geometry=sal_geometry, data_dir=data_dir,
                               refresh=refresh, sal_code_field=sal_code_field)


def read_osm_place_polygons(pbf_path: str | Path, kinds=OSM_PLACE_KINDS) -> gpd.GeoDataFrame:
    """Named ``place=*`` areas (closed ways and multipolygon relations) from an OSM extract (.osm.pbf or .osm)."""
    try:
        import osmium
        from osmium.filter import KeyFilter
    except ImportError as exc:  # pragma: no cover
        raise ImportError("Reading OSM extracts needs osmium: pip install osmium") from exc
    from shapely import wkb

    fab = osmium.geom.WKBFactory()
    rows = []
    fp = osmium.FileProcessor(str(pbf_path)).with_areas(KeyFilter("place")).with_filter(KeyFilter("place"))
    for obj in fp:
        if not obj.is_area():
            continue
        tags = {t.k: t.v for t in obj.tags}
        kind, name = tags.get("place"), tags.get("name")
        if kind not in kinds or not name:
            continue
        try:
            geom = wkb.loads(fab.create_multipolygon(obj), hex=True)
        except Exception as exc:  # noqa: BLE001 - broken multipolygons are skipped
            log.debug("Skipping OSM place %s: %s", name, exc)
            continue
        rows.append({"osm_id": f"{'way' if obj.from_way() else 'relation'}/{obj.orig_id()}", "place": kind,
                     "name": name, "is_in": tags.get("is_in", ""), "geometry": geom})
    out = gpd.GeoDataFrame(rows, columns=["osm_id", "place", "name", "is_in", "geometry"], geometry="geometry",
                           crs=4326)
    log.info("Read %d OSM place polygons from %s", len(out), Path(pbf_path).name)
    return out


def build_osm_place_table(out_path: str | Path = OSM_PLACES_TABLE, *, pbf_path=None, raw_dir=None) -> Path:
    """Maintainers: build ``osm_place_polygons.parquet`` from the Geofabrik South Africa extract for a release."""
    from .osm_pbf import ensure_pbf

    pbf = Path(pbf_path) if pbf_path else ensure_pbf(Path(raw_dir or "."))
    g = read_osm_place_polygons(pbf)
    out_path = Path(out_path)
    g.to_parquet(out_path)
    return out_path


def osm_place_polygons(*, kinds=OSM_PLACE_KINDS, data_dir=None, pbf_path=None) -> gpd.GeoDataFrame:
    """OpenStreetMap suburb / neighbourhood / village / town polygons for the whole country.

    Uses the prebuilt table from the GitHub Release when available, otherwise ``pbf_path`` (a local
    south-africa .osm.pbf). (c) OpenStreetMap contributors, ODbL.
    """
    from .prebuilt import fetch_prebuilt

    if pbf_path is not None:
        g = read_osm_place_polygons(pbf_path, kinds)
    else:
        path = fetch_prebuilt(OSM_PLACES_TABLE, _places_dir(data_dir).parent)
        if path is None:
            raise FileNotFoundError("The prebuilt OSM place table is not available. Pass pbf_path= (download "
                                    "south-africa-latest.osm.pbf from Geofabrik) to build it locally.")
        g = gpd.read_parquet(path)
    return g[g["place"].isin(kinds)].reset_index(drop=True)


def export_places(gdf: gpd.GeoDataFrame, path: str | Path) -> Path:
    """Write a place layer to .geojson, .gpkg, .shp or .parquet (chosen from the file extension)."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".parquet":
        gdf.to_parquet(path)
    elif suffix in (".geojson", ".json"):
        gdf.to_file(path, driver="GeoJSON")
    elif suffix == ".gpkg":
        gdf.to_file(path, driver="GPKG")
    elif suffix == ".shp":
        gdf.to_file(path)
    else:
        raise ValueError("Use a .geojson, .gpkg, .shp or .parquet file name.")
    return path
