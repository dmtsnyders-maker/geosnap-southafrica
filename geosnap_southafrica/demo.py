"""A small, real Cape Town dataset for teaching and trying things out, with no logins and no big downloads.

``load_demo()`` returns wards (Census 2022, with the connector's derived shares), official suburbs, a few sample
points, candidate sites (shops and fuel stations from OpenStreetMap), drive and walk road networks, and a WorldPop
population raster, all for one area of central Cape Town (City Bowl to Claremont and Athlone). The files (about
30 MB) come from the ``demo-v1`` GitHub Release and are cached after the first call.

Point ``GEOSNAP_SA_DEMO_DIR`` at a folder holding the demo files to use a local copy (handy offline, in a lab).
Maintainers build the files with ``geosnap-southafrica build-demo`` and attach them to the ``demo-v1`` release.

Sources and licences: ward boundaries Municipal Demarcation Board, ward data Statistics South Africa (Census 2022,
used with acknowledgement); suburbs City of Cape Town Open Data Portal; roads and shops (c) OpenStreetMap
contributors, ODbL; population WorldPop Global2 R2025A, CC BY 4.0. The sample points are illustrative only.
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path

import geopandas as gpd
import pandas as pd
from shapely.geometry import box

log = logging.getLogger(__name__)

DEMO_RELEASE = "https://github.com/dmtsnyders-maker/geosnap-southafrica/releases/download/demo-v1/"
DEMO_GPKG = "demo_cape_town.gpkg"
DEMO_RASTER = "demo_cape_town_worldpop_2025.tif"
DEMO_META = "demo_cape_town.json"
DEMO_FILES = (DEMO_GPKG, DEMO_RASTER, DEMO_META)
DEMO_BBOX = (18.41, -34.00, 18.53, -33.90)  # lon/lat: City Bowl, Woodstock, Observatory, Pinelands, Rondebosch, Athlone
DEMO_YEAR = 2025

# Illustrative points at well-known places (not anyone's real sites), for the coverage exercises.
DEMO_POINTS = pd.DataFrame([
    ("D01", "Cape Town station", -33.9227, 18.4250),
    ("D02", "Gardens", -33.9340, 18.4113),
    ("D03", "Woodstock", -33.9282, 18.4480),
    ("D04", "Observatory", -33.9380, 18.4720),
    ("D05", "Pinelands", -33.9370, 18.5000),
    ("D06", "Rondebosch", -33.9600, 18.4730),
    ("D07", "Claremont", -33.9806, 18.4653),
    ("D08", "Athlone", -33.9650, 18.5050),
], columns=["point_id", "point_name", "lat", "lon"])


@dataclass
class Demo:
    """The demo dataset. Layers are GeoDataFrames in EPSG:4326; ``graph(mode)`` builds a road network."""
    folder: Path
    wards: gpd.GeoDataFrame
    suburbs: gpd.GeoDataFrame
    points: gpd.GeoDataFrame
    candidates: gpd.GeoDataFrame
    worldpop: Path
    about: dict = field(default_factory=dict)

    def graph(self, mode: str = "drive"):
        """The demo road network for ``mode`` ("drive" or "walk") as a networkx MultiDiGraph."""
        from .network import graph_from_tables

        if mode not in ("drive", "walk"):
            raise ValueError("The demo has 'drive' and 'walk' networks.")
        nodes = gpd.read_file(self.folder / DEMO_GPKG, layer=f"{mode}_nodes")
        edges = gpd.read_file(self.folder / DEMO_GPKG, layer=f"{mode}_edges")
        return graph_from_tables(pd.DataFrame(nodes.drop(columns="geometry")), edges)

    @property
    def boundary(self) -> gpd.GeoDataFrame:
        return gpd.GeoDataFrame(geometry=[box(*self.about.get("bbox", DEMO_BBOX))], crs=4326)

    def __repr__(self) -> str:
        return (f"Demo({self.folder}): {len(self.wards)} ward rows, {len(self.suburbs)} suburbs, "
                f"{len(self.points)} points, {len(self.candidates)} candidate sites, networks: drive, walk")


def _demo_dir(data_dir) -> Path:
    env = os.environ.get("GEOSNAP_SA_DEMO_DIR")
    if env:
        return Path(env).expanduser()
    from .connector import _data_root
    return _data_root(None, data_dir) / "south_africa" / "demo"


def load_demo(*, data_dir=None, refresh: bool = False) -> Demo:
    """Load (downloading once) the Cape Town demo dataset. See the module notes for what is inside."""
    from .downloads import download_file

    folder = _demo_dir(data_dir)
    for name in DEMO_FILES:
        path = folder / name
        if refresh and path.exists() and not os.environ.get("GEOSNAP_SA_DEMO_DIR"):
            path.unlink()
        if not path.exists():
            if os.environ.get("GEOSNAP_SA_DEMO_DIR"):
                raise FileNotFoundError(f"{path} is missing (GEOSNAP_SA_DEMO_DIR points at {folder}).")
            log.info("Downloading demo file %s ...", name)
            try:
                download_file(DEMO_RELEASE + name, path, timeout=300)
            except Exception as exc:
                raise RuntimeError(f"Could not download the demo data ({exc}). If you are offline, ask for the demo "
                                   "files and set GEOSNAP_SA_DEMO_DIR to their folder.") from exc
    gpkg = folder / DEMO_GPKG
    about = json.loads((folder / DEMO_META).read_text(encoding="utf-8"))
    return Demo(folder=folder,
                wards=gpd.read_file(gpkg, layer="wards"),
                suburbs=gpd.read_file(gpkg, layer="suburbs"),
                points=gpd.read_file(gpkg, layer="points"),
                candidates=gpd.read_file(gpkg, layer="candidates"),
                worldpop=folder / DEMO_RASTER, about=about)


# ----------------------------------------------------------------------------------------------- building
def _crop_raster(src_path: Path, bbox, out_path: Path) -> Path:
    import rasterio
    from rasterio.windows import from_bounds

    with rasterio.open(src_path) as src:
        win = from_bounds(*bbox, transform=src.transform).round_offsets().round_lengths()
        data = src.read(1, window=win)
        prof = src.profile.copy()
        prof.update(width=data.shape[1], height=data.shape[0], transform=src.window_transform(win),
                    compress="deflate", tiled=False)
        prof.pop("blockxsize", None)
        prof.pop("blockysize", None)
        with rasterio.open(out_path, "w", **prof) as dst:
            dst.write(data, 1)
    return out_path


def _osm_candidates(bbox, limit: int = 400) -> gpd.GeoDataFrame:
    import osmnx as ox

    tags = {"shop": ["supermarket", "convenience"], "amenity": ["fuel", "pharmacy"]}
    f = ox.features.features_from_bbox(bbox, tags=tags)
    f = f[f.geometry.notna()].copy()
    f["geometry"] = f.geometry.representative_point()
    f["kind"] = f.get("shop").fillna(f.get("amenity")) if "shop" in f.columns else f.get("amenity")
    f["point_name"] = f.get("name", pd.Series(index=f.index, dtype=object)).fillna(f["kind"]).astype(str)
    f = f.reset_index()
    f["point_id"] = [f"C{i:03d}" for i in range(1, len(f) + 1)]
    out = gpd.GeoDataFrame(f[["point_id", "point_name", "kind"]], geometry=f.geometry, crs=4326).head(limit)
    out["lat"], out["lon"] = out.geometry.y, out.geometry.x
    return out


def build_demo(out_dir: str | Path = "demo_assets", *, bbox=DEMO_BBOX, year: int = DEMO_YEAR, data_dir=None) -> Path:
    """Maintainers: build the demo files from live sources (needs internet and osmnx), then attach the three files
    in ``out_dir`` to a GitHub Release tagged ``demo-v1``."""
    import osmnx as ox

    from .annual import worldpop_raster
    from .config import load_config
    from .connector import _data_root, get_south_africa
    from .network import DRIVE_DEFAULT_KPH, DRIVE_KPH, add_travel_times, graph_to_tables
    from .suburbs import load_suburbs

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    root = _data_root(None, data_dir)
    area = gpd.GeoDataFrame(geometry=[box(*bbox)], crs=4326)
    gpkg = out / DEMO_GPKG
    if gpkg.exists():
        gpkg.unlink()

    wards = get_south_africa(years=[2022], municipality="CPT", data_dir=data_dir)
    wards = wards[wards.intersects(area.geometry.iloc[0])].reset_index(drop=True)
    wards.to_file(gpkg, layer="wards", driver="GPKG")

    url = load_config(Path(__file__).with_name("default_config.yaml")).get("suburb_service_url")
    sub = load_suburbs(url, cache_dir=root / "south_africa" / "cache")
    sub = sub[sub.intersects(area.geometry.iloc[0])].reset_index(drop=True)
    sub.to_file(gpkg, layer="suburbs", driver="GPKG")

    pts = gpd.GeoDataFrame(DEMO_POINTS, geometry=gpd.points_from_xy(DEMO_POINTS["lon"], DEMO_POINTS["lat"]), crs=4326)
    pts.to_file(gpkg, layer="points", driver="GPKG")
    _osm_candidates(bbox).to_file(gpkg, layer="candidates", driver="GPKG")

    for mode in ("drive", "walk"):
        g = ox.graph_from_bbox(bbox, network_type=mode, simplify=True, truncate_by_edge=True)
        if mode == "drive":
            g = ox.routing.add_edge_speeds(g, hwy_speeds=DRIVE_KPH, fallback=DRIVE_DEFAULT_KPH)
            g = ox.routing.add_edge_travel_times(g)
        else:
            add_travel_times(g, mode="walk")
        nodes, edges = graph_to_tables(g)
        gpd.GeoDataFrame(nodes, geometry=gpd.points_from_xy(nodes["x"], nodes["y"]), crs=4326).to_file(
            gpkg, layer=f"{mode}_nodes", driver="GPKG")
        edges.to_file(gpkg, layer=f"{mode}_edges", driver="GPKG")

    _crop_raster(worldpop_raster(year, root / "south_africa" / "raw"), bbox, out / DEMO_RASTER)
    about = {"name": "geosnap-southafrica Cape Town demo", "bbox": list(bbox), "worldpop_year": year,
             "built": pd.Timestamp.now().strftime("%Y-%m-%d"),
             "sources": {"wards": "Municipal Demarcation Board 2020 wards; Statistics South Africa Census 2022 ward "
                                  "product (acknowledged as the source)",
                         "suburbs": "City of Cape Town Open Data Portal, Official Planning Suburbs",
                         "roads_and_candidates": "(c) OpenStreetMap contributors, ODbL",
                         "worldpop": "WorldPop Global2 R2025A, CC BY 4.0, (c) WorldPop, University of Southampton",
                         "points": "illustrative sample points, not real sites"}}
    (out / DEMO_META).write_text(json.dumps(about, indent=2), encoding="utf-8")
    log.info("Demo files written to %s", out.resolve())
    return out
