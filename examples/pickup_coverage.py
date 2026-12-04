"""Which suburbs lie within 5 km (straight line) of each pickup point?

1. Put your points in a CSV or Excel file with columns for latitude and longitude
   (names like lat/lon, latitude/longitude or a Google Maps "lat, lon" column all work).
   An ID and a name column are optional. See sample_points.csv.
2. Choose the area layer below (Census 2011 sub-places = suburbs, nationwide).
3. Run:  python pickup_coverage.py

Results land in coverage_output/:
  coverage.xlsx          - "by point" sheet (one row per point) and "detail" sheet (one row per point x suburb)
  coverage_by_point.csv  - same as the "by point" sheet
  coverage_detail.csv    - same as the "detail" sheet
  coverage_gaps.csv      - suburbs near your points that no circle covers
  coverage_map.gpkg      - points, catchments and suburbs with their status, for QGIS
  coverage_map.html      - the same as an interactive map for the browser (needs folium)

Status: "fully inside" (>= 99.9% of the suburb inside the circle), "mostly inside" (>= MIN_SHARE),
"partly inside" (touches the circle). Set MODE to "drive" or "walk" for travel time instead of a circle
(needs: pip install "geosnap-southafrica[network]"), and POPULATION_YEAR to count WorldPop people too.
The same thing from the command line:

  geosnap-southafrica coverage my_points.csv --census2011 C:/data/census2011 --sal-geometry C:/data/SAL_SA_2011.shp
"""
from geosnap_southafrica import pickup_coverage

POINTS = "sample_points.csv"   # your CSV or Excel file
RADIUS_M = 5000                # straight-line radius in metres
MIN_SHARE = 0.95               # share of a suburb inside the circle to count as "mostly inside"
MODE = "radius"                # "radius" (straight line), "drive" or "walk"
MINUTES = 5                    # travel time, for MODE "drive" or "walk"
POPULATION_YEAR = None         # e.g. 2025 to add WorldPop population (downloads about 100 MB once)

# Area layer: pick ONE of these.
# (a) Census 2011 sub-places (suburbs) for the whole country, with population, households and income.
#     Needs the DataFirst Census 2011 Community Profiles .dta files and the small-area (SAL) shapefile.
CENSUS2011 = r"C:\data\census2011"
SAL_GEOMETRY = r"C:\data\SAL_SA_2011.shp"
# (b) Any polygon file you already have, e.g. a sub-place shapefile or a city's suburb layer:
#     AREAS = r"C:\data\SP_SA_2011.shp"
# (c) The 4,468 wards with Census 2022 population (downloaded automatically):
#     AREAS = "wards"

if __name__ == "__main__":
    res = pickup_coverage(POINTS, census2011=CENSUS2011, sal_geometry=SAL_GEOMETRY,
                          radius_m=RADIUS_M, min_share=MIN_SHARE, mode=MODE, minutes=MINUTES,
                          population_year=POPULATION_YEAR, out="coverage_output")
    # for (b) or (c):  res = pickup_coverage(POINTS, AREAS, radius_m=RADIUS_M, min_share=MIN_SHARE)
    print(res["summary"].to_string(index=False))
