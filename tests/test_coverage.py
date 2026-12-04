import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from pyproj import Geod
from shapely.geometry import box

from geosnap_southafrica import coverage_summary, coverage_within_radius, pickup_coverage, radius_circles, read_points
from geosnap_southafrica.cli import main

LAT, LON = -33.92, 18.42          # central Cape Town
DLAT = 1 / 110.9                  # ~1 km in degrees latitude
DLON = 1 / (111.3 * np.cos(np.radians(LAT)))  # ~1 km in degrees longitude here


def _box_km(cx_km, cy_km, half_km):
    x, y = LON + cx_km * DLON, LAT + cy_km * DLAT
    return box(x - half_km * DLON, y - half_km * DLAT, x + half_km * DLON, y + half_km * DLAT)


def _areas():
    return gpd.GeoDataFrame(
        {"sp_code": ["1", "2", "3", "4"], "sp_name": ["Small Centre", "Big Square", "Far Away", "Edge"],
         "mp_name": ["Cape Town"] * 4, "population": [1000, 50000, 10, 300]},
        geometry=[_box_km(0, 0, 0.5), _box_km(0, 0, 6), _box_km(100, 0, 1), _box_km(4.6, 0, 0.5)], crs=4326)


def _points():
    return pd.DataFrame({"Store ID": ["P1", "P2"], "Store Name": ["CBD", "Ocean"],
                         "Latitude": [LAT, -36.5], "Longitude": [LON, 18.0]})


def test_circle_is_exact_radius():
    c = radius_circles(pd.DataFrame({"lat": [LAT], "lon": [LON]}), 5000)
    ring = np.asarray(c.geometry.iloc[0].exterior.coords)
    _, _, d = Geod(ellps="WGS84").inv(np.full(len(ring), LON), np.full(len(ring), LAT), ring[:, 0], ring[:, 1])
    assert np.allclose(d, 5000, atol=0.01)
    area = c.to_crs("EPSG:6933").area.iloc[0]
    assert area == pytest.approx(np.pi * 5000 ** 2, rel=1e-3)


def test_status_and_shares():
    d = coverage_within_radius(_points(), _areas(), radius_m=5000).set_index("area_name")
    assert d.loc["Small Centre", "status"] == "fully inside"
    assert d.loc["Small Centre", "share_inside"] == pytest.approx(1.0, abs=1e-3)
    # circle (78.5 km2) inside a 12 x 12 km square (144 km2)
    assert d.loc["Big Square", "status"] == "partly inside"
    assert d.loc["Big Square", "share_inside"] == pytest.approx(np.pi * 25 / 144, rel=0.02)
    assert d.loc["Edge", "status"] == "partly inside"   # straddles the 5 km line
    assert "Far Away" not in d.index
    assert set(d["point_id"]) == {"P1"}
    assert d.loc["Small Centre", "mp_name"] == "Cape Town"   # extra columns carried through


def test_min_share_controls_mostly():
    d = coverage_within_radius(_points(), _areas(), radius_m=5000, min_share=0.5).set_index("area_name")
    assert d.loc["Big Square", "status"] == "mostly inside"


def test_summary_includes_points_with_nothing():
    pts = read_points(_points())
    s = coverage_summary(coverage_within_radius(pts, _areas()), pts).set_index("point_id")
    assert s.loc["P1", "n_fully"] == 1 and s.loc["P1", "fully_inside"] == "Small Centre"
    assert s.loc["P1", "population_fully_or_mostly"] == 1000
    assert s.loc["P2", "n_fully"] == 0 and s.loc["P2", "n_partly"] == 0
    assert s.loc["P1", "point_name"] == "CBD"


def test_read_points_semicolons_decimal_commas_and_swapped(tmp_path):
    f = tmp_path / "pts.csv"
    f.write_text("name;lon;lat\nA;-33,92;18,42\nB;-26,1;28,05\n", encoding="utf-8")   # columns swapped
    p = read_points(f)
    assert p["lat"].round(2).tolist() == [-33.92, -26.1]
    assert p["point_id"].tolist() == ["1", "2"] and p["point_name"].tolist() == ["A", "B"]


def test_read_points_google_maps_pairs_and_duplicate_ids():
    df = pd.DataFrame({"id": ["X", "X"], "where": ["-33.92, 18.42", "-26.10, 28.05"]})
    p = read_points(df)
    assert p["lon"].tolist() == [18.42, 28.05]
    assert p["point_id"].tolist() == ["X", "X_2"]


def test_read_points_missing_columns_message():
    with pytest.raises(ValueError, match="lat"):
        read_points(pd.DataFrame({"a": [1], "b": [2]}))


def test_pickup_coverage_writes_outputs(tmp_path):
    csv = tmp_path / "pickup.csv"
    _points().to_csv(csv, index=False)
    res = pickup_coverage(csv, _areas(), out=tmp_path / "out")
    for name in ("coverage_by_point.csv", "coverage_detail.csv", "coverage.xlsx", "coverage_map.gpkg"):
        assert (tmp_path / "out" / name).exists()
    assert len(res["summary"]) == 2
    layers = gpd.list_layers(tmp_path / "out" / "coverage_map.gpkg")["name"].tolist()
    assert {"points", "catchments", "coverage_detail", "coverage_gaps"} <= set(layers)


def test_cli_coverage(tmp_path, capsys):
    csv, shp = tmp_path / "pickup.csv", tmp_path / "areas.gpkg"
    _points().to_csv(csv, index=False)
    _areas().to_file(shp, driver="GPKG")
    assert main(["coverage", str(csv), "--areas", str(shp), "--out", str(tmp_path / "o")]) == 0
    assert "Small Centre" in capsys.readouterr().out
