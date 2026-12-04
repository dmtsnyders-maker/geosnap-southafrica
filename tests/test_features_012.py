"""Tests for the 0.12.0 tools: gaps, population, travel time, siting, geocoding, places, maps and the demo."""
import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from fake_demo import grid_graph, make_fake_demo, write_flat_raster
from shapely.geometry import Point, box

from geosnap_southafrica import (
    coverage_gaps,
    coverage_of_catchments,
    gap_totals,
    geocode_addresses,
    load_demo,
    nearest_point_catchments,
    pickup_coverage,
    population_in_catchments,
    radius_circles,
    read_points,
    select_sites,
    travel_time_catchments,
    voronoi_catchments,
)
from geosnap_southafrica.cli import main
from geosnap_southafrica.network import add_travel_times, graph_from_tables, graph_to_tables

LAT, LON = -33.95, 18.47
BBOX = (18.40, -34.02, 18.54, -33.88)


def _pt(lat=LAT, lon=LON, pid="P1"):
    return pd.DataFrame({"point_id": [pid], "lat": [lat], "lon": [lon]})


def _grid_areas(n=6):
    x0, y0, x1, y1 = BBOX
    dx, dy = (x1 - x0) / n, (y1 - y0) / n
    rows = [{"sp_code": f"{i}{j}", "sp_name": f"A{i}{j}", "population": 1000.0,
             "geometry": box(x0 + i * dx, y0 + j * dy, x0 + (i + 1) * dx, y0 + (j + 1) * dy)}
            for i in range(n) for j in range(n)]
    return gpd.GeoDataFrame(rows, geometry="geometry", crs=4326)


# ------------------------------------------------------------------ gaps
def test_gaps_union_and_statuses():
    areas = _grid_areas()
    circles = radius_circles(pd.DataFrame({"point_id": ["P1", "P2"], "lat": [LAT, LAT], "lon": [18.44, 18.50]}), 3000)
    g = coverage_gaps(circles, areas)
    assert set(g["status"]) <= {"fully covered", "mostly covered", "partly covered", "not covered"}
    assert (g["status"] == "not covered").any() and (g["status"] != "not covered").any()
    assert g["share_covered"].between(0, 1).all()
    t = gap_totals(g)
    assert t["areas"].sum() == len(areas) and t["population"].sum() == 1000.0 * len(areas)
    near = coverage_gaps(circles, areas, within_km=4)
    assert len(near) < len(areas) and near["km_to_nearest_point"].max() <= 4


def test_overlapping_catchments_not_double_counted():
    area = gpd.GeoDataFrame({"sp_code": ["1"], "sp_name": ["X"]}, geometry=[box(18.46, -33.96, 18.48, -33.94)], crs=4326)
    two = radius_circles(pd.DataFrame({"point_id": ["a", "b"], "lat": [LAT, LAT], "lon": [LON, LON]}), 5000)
    assert coverage_gaps(two, area)["share_covered"].iloc[0] == pytest.approx(1.0, abs=1e-3)


# ------------------------------------------------------------------ population
def test_population_in_catchments(tmp_path):
    tif = write_flat_raster(tmp_path / "pop.tif", BBOX, value=1.0, res=0.001)
    circles = radius_circles(pd.DataFrame({"point_id": ["a", "b"], "lat": [LAT, LAT], "lon": [LON, LON + 0.005]}), 1000)
    res = population_in_catchments(circles, raster=tif)
    cell_m2 = (0.001 * 110_900) * (0.001 * 111_300 * np.cos(np.radians(LAT)))
    expected = np.pi * 1000 ** 2 / cell_m2
    assert res["by_point"]["worldpop"].iloc[0] == pytest.approx(expected, rel=0.05)
    # two heavily overlapping circles: the unique total is far less than the sum
    assert res["unique_total"] < res["by_point"]["worldpop"].sum() * 0.8


# ------------------------------------------------------------------ network
def test_walk_catchment_on_grid():
    g = add_travel_times(grid_graph(bbox=(18.45, -33.97, 18.49, -33.93), step=0.001), mode="walk")
    cat = travel_time_catchments(_pt(), minutes=5, mode="walk", graph=g)
    poly = cat.geometry.iloc[0]
    assert not poly.is_empty and cat["roads_reached"].iloc[0] > 10
    # 5 min at 4.8 km/h = 400 m along the streets; 300 m east is reachable, 700 m east is not
    east = lambda m: Point(LON + m / (111_300 * np.cos(np.radians(LAT))), LAT)
    assert poly.contains(east(300)) and not poly.contains(east(700))
    assert cat["snap_m"].iloc[0] < 100


def test_drive_further_than_walk_and_speed_factor():
    g = grid_graph(bbox=(18.42, -33.99, 18.52, -33.91), step=0.002)
    walk = travel_time_catchments(_pt(), minutes=5, mode="walk", graph=g.copy())
    drive = travel_time_catchments(_pt(), minutes=5, mode="drive", graph=g.copy())
    slow = travel_time_catchments(_pt(), minutes=5, mode="drive", graph=g.copy(), speed_factor=0.5)
    a = lambda d: d.to_crs("EPSG:6933").area.iloc[0]
    assert a(drive) > a(slow) > a(walk)


def test_far_point_gets_empty_catchment():
    g = grid_graph(bbox=(18.45, -33.97, 18.47, -33.95), step=0.002)
    cat = travel_time_catchments(_pt(lat=-33.5, lon=18.9), minutes=5, mode="walk", graph=g)
    assert cat.geometry.iloc[0].is_empty


def test_graph_tables_round_trip():
    g = add_travel_times(grid_graph(bbox=(18.45, -33.96, 18.46, -33.95), step=0.002), mode="drive")
    nodes, edges = graph_to_tables(g)
    g2 = graph_from_tables(nodes, edges)
    assert g2.number_of_nodes() == g.number_of_nodes() and g2.number_of_edges() == g.number_of_edges()


def test_travel_catchments_feed_coverage():
    g = grid_graph(bbox=(18.42, -33.99, 18.52, -33.91), step=0.002)
    cat = travel_time_catchments(_pt(), minutes=3, mode="drive", graph=g)
    d = coverage_of_catchments(cat, _grid_areas(12))
    assert len(d) > 0 and d["km_to_area_centre"].notna().all()


# ------------------------------------------------------------------ siting
def test_select_sites_greedy_and_exact_agree_on_easy_case():
    areas = _grid_areas(6)
    rp = areas.representative_point()
    cands = pd.DataFrame({"point_id": [f"c{i}" for i in range(len(areas))], "lat": rp.y, "lon": rp.x})
    g = select_sites(cands, areas, n_sites=3, radius_m=3000)
    e = select_sites(cands, areas, n_sites=3, radius_m=3000, method="mclp")
    assert len(g["sites"]) == 3 and len(e["sites"]) == 3
    assert e["summary"]["covered_after"].iloc[0] >= g["summary"]["covered_after"].iloc[0]
    assert g["sites"]["pct_covered_after"].is_monotonic_increasing


def test_select_sites_respects_existing():
    areas = _grid_areas(6)
    rp = areas.representative_point()
    cands = pd.DataFrame({"point_id": [f"c{i}" for i in range(len(areas))], "lat": rp.y, "lon": rp.x})
    existing = cands.iloc[[0]].rename(columns={"point_id": "point_id"})
    r = select_sites(cands, areas, n_sites=2, radius_m=3000, existing=existing)
    assert r["summary"]["covered_by_existing"].iloc[0] > 0
    assert "c0" not in r["sites"]["point_id"].tolist()


def test_nearest_and_voronoi():
    areas = _grid_areas(6)
    pts = pd.DataFrame({"point_id": ["W", "E"], "lat": [LAT, LAT], "lon": [18.42, 18.52]})
    n = nearest_point_catchments(pts, areas)
    west = n[n.geometry.representative_point().x < 18.47]
    assert (west["nearest_point"] == "W").all()
    g = add_travel_times(grid_graph(bbox=BBOX, step=0.004), mode="drive")
    nt = nearest_point_catchments(pts, areas, graph=g)
    assert nt["minutes_to_nearest_point"].notna().all()
    assert (nt["nearest_point_by_time"] == nt["nearest_point"]).mean() > 0.8
    v = voronoi_catchments(pts, clip=gpd.GeoDataFrame(geometry=[box(*BBOX)], crs=4326))
    assert set(v["point_id"]) == {"W", "E"} and v["area_km2"].sum() == pytest.approx(
        gpd.GeoSeries([box(*BBOX)], crs=4326).to_crs("EPSG:6933").area.iloc[0] / 1e6, rel=0.01)


# ------------------------------------------------------------------ geocoding
def test_geocode_with_custom_geocoder_and_cache(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # read_points(geocode=True) caches in the working folder
    calls = []

    def fake(q):
        calls.append(q)
        return None if "Nowhere" in q else (-33.92, 18.42, f"match for {q}")

    df = pd.DataFrame({"name": ["a", "b", "c"], "address": ["1 Long St, Cape Town", "Nowhere", "1 Long St, Cape Town"]})
    cache = tmp_path / "cache.csv"
    out = geocode_addresses(df, geocoder=fake, cache=cache)
    assert out["geocode_status"].tolist() == ["ok", "not found", "ok"]
    assert len(calls) == 2  # duplicate address looked up once
    geocode_addresses(df, geocoder=fake, cache=cache)
    assert len(calls) == 2  # second run comes from the cache
    pts = read_points(df, geocode=True, geocoder=fake)
    assert len(pts) == 2


def test_geocode_builds_address_from_parts():
    df = pd.DataFrame({"street": ["5 Main Rd"], "suburb": ["Claremont"], "city": ["Cape Town"]})
    seen = []
    geocode_addresses(df, geocoder=lambda q: seen.append(q) or (-33.98, 18.46, "x"), cache=None)
    assert seen == ["5 Main Rd, Claremont, Cape Town, South Africa"]


# ------------------------------------------------------------------ OSM places
def test_osm_place_polygons_from_xml(tmp_path):
    pytest.importorskip("osmium")
    from geosnap_southafrica.places import export_places, read_osm_place_polygons

    xml = """<?xml version='1.0' encoding='UTF-8'?>
<osm version="0.6">
 <node id="1" lat="-33.95" lon="18.46" version="1"/><node id="2" lat="-33.95" lon="18.47" version="1"/>
 <node id="3" lat="-33.94" lon="18.47" version="1"/><node id="4" lat="-33.94" lon="18.46" version="1"/>
 <way id="10" version="1"><nd ref="1"/><nd ref="2"/><nd ref="3"/><nd ref="4"/><nd ref="1"/>
  <tag k="place" v="suburb"/><tag k="name" v="Testville"/></way>
 <way id="11" version="1"><nd ref="1"/><nd ref="2"/><nd ref="3"/><nd ref="1"/>
  <tag k="place" v="island"/><tag k="name" v="Not A Suburb"/></way>
</osm>"""
    f = tmp_path / "t.osm"
    f.write_text(xml)
    g = read_osm_place_polygons(f)
    assert g["name"].tolist() == ["Testville"] and g.geometry.iloc[0].area > 0
    assert export_places(g, tmp_path / "x.geojson").exists()


# ------------------------------------------------------------------ demo, maps, one-call, CLI
@pytest.fixture()
def fake_demo(tmp_path, monkeypatch):
    folder = make_fake_demo(tmp_path / "demo")
    monkeypatch.setenv("GEOSNAP_SA_DEMO_DIR", str(folder))
    return folder


def test_load_demo_and_network(fake_demo):
    d = load_demo()
    assert len(d.points) == 8 and len(d.wards) == 16 and len(d.candidates) == 40
    g = d.graph("walk")
    assert g.number_of_nodes() > 100
    cat = travel_time_catchments(d.points.head(2), minutes=5, mode="walk", graph=g)
    assert not cat.geometry.iloc[0].is_empty


def test_pickup_coverage_full(fake_demo, tmp_path):
    pytest.importorskip("folium")
    d = load_demo()
    res = pickup_coverage(d.points, d.suburbs, out=tmp_path / "o", radius_m=2000, worldpop=d.worldpop,
                          mode="drive", minutes=3, graph=d.graph("drive"))
    assert {"gaps", "gap_totals", "population"} <= set(res)
    assert res["summary"]["worldpop"].gt(0).all()
    for f in ("coverage.xlsx", "coverage_gaps.csv", "coverage_map.html", "coverage_map.gpkg"):
        assert (tmp_path / "o" / f).exists()
    xl = pd.ExcelFile(tmp_path / "o" / "coverage.xlsx")
    assert {"by point", "detail", "gap totals", "gaps", "settings"} <= set(xl.sheet_names)


def test_cli_select_sites_and_geocode_help(fake_demo, tmp_path):
    d = load_demo()
    cand = tmp_path / "cand.csv"
    pd.DataFrame(d.candidates.drop(columns="geometry")).to_csv(cand, index=False)
    areas = tmp_path / "wards.gpkg"
    d.wards.to_file(areas, driver="GPKG")
    assert main(["select-sites", str(cand), "--areas", str(areas), "--n", "3", "--radius", "2000",
                 "--out", str(tmp_path / "s.xlsx")]) == 0
    assert (tmp_path / "s.xlsx").exists()
