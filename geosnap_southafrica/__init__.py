"""South Africa connector for geosnap."""

from .census2011 import places_2011, read_sal_counts, subplaces_2011, wards_2011
from .connector import get_south_africa, get_south_africa_population_surface, store_south_africa
from .coverage import (
    coverage_gaps,
    coverage_of_catchments,
    coverage_summary,
    coverage_within_radius,
    gap_totals,
    make_catchments,
    pickup_coverage,
    radius_circles,
    read_points,
)
from .demo import load_demo
from .environment import add_point_counts, add_polygon_layer, add_raster_stats, layer_overlap_table, load_layer
from .extras import add_ward_table
from .geocode import geocode_addresses
from .legacy import community_from_south_africa
from .network import travel_time_catchments
from .places import export_places, osm_place_polygons, south_africa_places, south_africa_subplaces
from .population import population_in_catchments
from .siting import nearest_point_catchments, select_sites, voronoi_catchments
from .suburbs import interpolate_to_suburbs, load_suburbs, ward_suburb_overlap

__all__ = [
    "add_point_counts",
    "add_polygon_layer",
    "add_raster_stats",
    "add_ward_table",
    "community_from_south_africa",
    "coverage_gaps",
    "coverage_of_catchments",
    "coverage_summary",
    "coverage_within_radius",
    "explore_coverage",
    "export_places",
    "gap_totals",
    "geocode_addresses",
    "get_south_africa",
    "get_south_africa_population_surface",
    "interpolate_to_suburbs",
    "layer_overlap_table",
    "load_demo",
    "load_layer",
    "load_suburbs",
    "make_catchments",
    "nearest_point_catchments",
    "osm_place_polygons",
    "pickup_coverage",
    "places_2011",
    "population_in_catchments",
    "radius_circles",
    "read_points",
    "read_sal_counts",
    "select_sites",
    "south_africa_places",
    "south_africa_subplaces",
    "store_south_africa",
    "subplaces_2011",
    "travel_time_catchments",
    "voronoi_catchments",
    "ward_suburb_overlap",
    "wards_2011",
]



def explore_coverage(*args, **kwargs):
    """Interactive HTML map of a coverage result (needs folium). See :func:`geosnap_southafrica.maps.explore_coverage`."""
    from .maps import explore_coverage as _explore
    return _explore(*args, **kwargs)


try:
    from importlib.metadata import version
    __version__ = version("geosnap-southafrica")
except Exception:
    __version__ = "0.12.0"
