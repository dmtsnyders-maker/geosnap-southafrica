"""How many people live inside each catchment, from the WorldPop 100 m population rasters (2015-2030).

Census sub-places are from 2011; WorldPop gives a current estimate for any catchment shape, so
"how many people live within 5 km (or a 5 minute drive) of this point in 2025" has an answer.
WorldPop Global2 R2025A, CC BY 4.0, (c) WorldPop, University of Southampton: credit it wherever the numbers appear.

Cells count when their centre falls inside the catchment. Years after the latest WorldPop observations are
WorldPop's own projections.
"""
from __future__ import annotations

import logging
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

log = logging.getLogger(__name__)


def _raster_path(year: int, raster, data_dir) -> Path:
    if raster is not None:
        return Path(raster)
    from .annual import worldpop_raster
    from .connector import _data_root
    return worldpop_raster(int(year), _data_root(None, data_dir) / "south_africa" / "raw")


def _sum_inside(src, geom) -> float:
    from rasterio.mask import mask

    try:
        data, _ = mask(src, [geom], crop=True, all_touched=False, filled=False, indexes=1)
    except ValueError:  # shape does not overlap the raster
        return 0.0
    vals = np.ma.masked_invalid(data.astype("float64"))
    vals = np.ma.masked_less(vals, 0)
    return float(vals.sum()) if vals.count() else 0.0


def population_in_catchments(catchments: gpd.GeoDataFrame, *, year: int = 2025, raster=None,
                             data_dir=None) -> dict:
    """WorldPop population inside each catchment, and the total inside ANY catchment (no double counting).

    ``raster`` is a local WorldPop GeoTIFF; without it the national raster for ``year`` is downloaded once
    (about 100 MB) to the connector's data folder. Returns ``{"year", "by_point", "unique_total", "raster"}``.
    """
    try:
        import rasterio
    except ImportError as exc:  # pragma: no cover
        raise ImportError("Population counts need rasterio: pip install rasterio") from exc
    if "point_id" not in catchments.columns:
        raise ValueError("catchments need a point_id column.")
    path = _raster_path(year, raster, data_dir)
    with rasterio.open(path) as src:
        cat = catchments.to_crs(src.crs) if catchments.crs else catchments.set_crs(4326).to_crs(src.crs)
        sums = [_sum_inside(src, g) for g in cat.geometry]
        union = shapely.union_all(cat.geometry.values)
        parts = list(getattr(union, "geoms", [union]))
        unique = sum(_sum_inside(src, p) for p in parts if not p.is_empty)
    cols = [c for c in ("point_id", "point_name") if c in catchments.columns]
    by_point = pd.DataFrame(catchments[cols]).reset_index(drop=True)
    by_point["worldpop"] = np.round(sums, 0)
    log.info("WorldPop %s: %.0f people inside at least one catchment", year, unique)
    return {"year": int(year), "by_point": by_point, "unique_total": float(unique), "raster": str(path)}
