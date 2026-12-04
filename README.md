# geosnap-southafrica

A **South Africa connector for [geosnap](https://github.com/spatialucr/geosnap)**: ward-level neighbourhood data for the whole country, in geosnap's long-form GeoDataFrame format (`geoid` + `year`).

```python
from geosnap import DataStore
from geosnap_southafrica import get_south_africa

sa = get_south_africa(DataStore(), years=[2022])                                   # all 4,468 wards
ct = get_south_africa(DataStore(), years=[2022], municipality="City of Cape Town") # one city
w  = get_south_africa(DataStore(), years=[2022], municipality="CPT", ward=[1, 2, 3])
```

## What you get

| | |
|---|---|
| Coverage | All nine provinces, 4,468 wards (2020 ward boundaries, Municipal Demarcation Board) |
| Census data | **2022** Stats SA ward product: population, 5-year age bands, sex, population group |
| IDs | `geoid` = 8-digit ward code; `ward_name` e.g. `City of Cape Town - Ward 12`; `ward_label` e.g. `CPT_12` |
| Derived | race shares (`pct_*`), youth / working-age / older shares, dependency and ageing ratios |
| `population_basis` | `stats_sa_2022` (official) or `worldpop_anchored` (modelled, see below) |
| Coverage tools | which suburbs, sub-places or wards fall within X km or N minutes (drive / walk) of your own points, people covered, gaps, best new sites (see [Coverage and catchments](#radius-coverage-which-suburbs-are-within-x-km-of-each-point)) |
| National suburb layers | every Census 2011 sub-place (suburb) or town as polygons, or open OpenStreetMap place polygons (see [National suburb layers](#national-suburb-layers)) |
| Teaching | seven notebooks and a small real Cape Town demo dataset that needs no login (see [Teaching notebooks](#teaching-notebooks-and-demo-data)) |

## Use it with geosnap's analysis tools

The output is a long-form GeoDataFrame keyed by `geoid` and `year`, which is what geosnap's analysis functions take:

```python
from geosnap import DataStore
from geosnap.analyze import cluster, transition, sequence
from geosnap_southafrica import get_south_africa

gdf = get_south_africa(DataStore(), years=[2015, 2022, 2025], municipality="City of Cape Town")
cols = ["pct_black_african", "pct_coloured", "pct_indian_asian", "pct_white",
        "youth_share", "working_age_share", "older_share"]

gdf = cluster(gdf, columns=cols, method="kmeans", n_clusters=4, random_state=1)   # neighbourhood types
trans = transition(gdf, cluster_col="kmeans")                                      # how types change over time
seq = sequence(gdf, seq_clusters=3, cluster_col="kmeans", dist_type="hamming")     # neighbourhood trajectories
```

`cluster`, `transition` and `sequence` are exercised in the test setup; other `geosnap.analyze` functions take the same `gdf` / `temporal_index="year"` / `unit_index="geoid"` arguments but have not been tried here. Non-2022 years are modelled (see below), so change over time in those runs comes from population counts, not from shifting shares.

## How this differs from geosnap's built-in constructors

| | `geosnap.io.get_census` etc. (US) | `get_south_africa` |
|---|---|---|
| Import | `from geosnap.io import ...` | `from geosnap_southafrica import get_south_africa` |
| Geography filters | `states=`, `counties=`, `boundary=` | `province=`, `municipality=`, `ward=`, `boundary=` |
| Column selection | `columns=` | none - pick columns from the result |
| Time coverage | decennial and ACS vintages, harmonised | one census vintage (2022) + modelled 2015-2030 |
| Variables | income, poverty, education, housing, jobs, ... | population, age, sex, population group (see next section) |
| Status | part of geosnap | separate package; an upstream proposal is sketched in `upstream/` |

## What is included, and what is not

geosnap's US datasets carry far more than population, age, sex and race. This is where this connector stands:

| Topic | Status | How |
|---|---|---|
| Population, age bands, sex, population group | **Official, 2022**, all 4,468 wards | built in |
| Income (median household income, low/high-income shares), dwelling type, tenure, water, household size, household-head unemployment, foreign-born, mobility, cell phone / car / internet | **Official, Census 2011**, re-based to 2020 wards | `census2011=` (DataFirst files, see below) |
| Education, toilet, electricity, refuse | **Supported, needs those DataFirst files** | add the matching `.dta` tables to the same folder |
| Real change over time | **Census 2011 to 2022** two-census panel; other years are *modelled* | `years=[2011, 2022]`; `years=2015..2030` modelled |
| Wealth / deprivation proxy | Proxy | `extras=["rwi"]` (Meta Relative Wealth Index) |
| Schools, clinics, transit, shops | Proxy (OSM, partial coverage) | `extras=["amenities"]` |
| Vegetation, biomes, protected areas, land cover, elevation, climate | Environmental layers | `extras=[...]`, see below |
| Language, disability | Not yet | Census 2011 Community Profiles tables; importer not written |
| Jobs / workplace data (LEHD-like) | Not available | no South African equivalent bundled |
| Night-time lights, heat maps, geology | Not yet | use `add_raster_stats` / `add_polygon_layer` with a file you supply |

Census 2011 ward-level exports from Stats SA's SuperWEB2 use 2011-era ward boundaries, so their ward codes do not match the 2020 ward IDs; they must be re-based (small-area counts are placed in 2020 wards by representative point, see `geosnap_southafrica.census2011`), not joined on code.

## Extra ward variables, fetched automatically

```python
ct = get_south_africa(DataStore(), years=[2022], municipality="CPT", extras=["amenities", "rwi"])
```

| Extra | Columns | Source |
|---|---|---|
| `"amenities"` | `n_schools`, `n_tertiary`, `n_health`, `n_pharmacies`, `n_bus_stops`, `n_rail_stations`, `n_taxi_ranks`, `n_shops`, `n_markets` | OpenStreetMap (ODbL); counts per ward, coverage varies |
| `"rwi"` | `rwi_mean`, `rwi_cells` | Meta Relative Wealth Index, 2.4 km grid, from the Humanitarian Data Exchange. A wealth *proxy*, not income. Its licence is listed as non-commercial: check it before commercial use |

Extras are static (repeated on every year's rows). Amenities are fetched per 0.25° tile and cached, so a city takes seconds; the whole country needs hundreds of requests to the public Overpass servers, so prefer a province or municipality. `extras_errors="warn"` skips a source that cannot be downloaded instead of raising.
Have your own ward table on the 2020 ward codes (for example a Stats SA export)? `add_ward_table(gdf, table, table_on="ward_code")` joins it and refuses if the codes do not match.

## Yearly data

Stats SA publishes the ward product for one vintage (2022) - there is **no official yearly ward series**. For any year 2015-2030 the connector returns a *modelled* series: each ward's 2022 counts scaled by how that ward's WorldPop population changed (annual 100 m rasters, ~100 MB each, downloaded on first use):

```python
sa = get_south_africa(DataStore(), years=range(2015, 2026), municipality="CPT")
sa.groupby("year")["population"].sum()
```

Race and age *shares* are held at 2022 values; only counts change. Treat non-2022 years as estimates, not census counts.

## Filters
`province=`, `municipality=` (name, partial name, or MDB code such as `"CPT"`), `ward=` (id, label, name or number), `boundary=` (any polygon GeoDataFrame).

## Suburbs

```python
ct = get_south_africa(DataStore(), years=[2022], municipality="CPT", suburbs=True)
ct[["ward_name", "main_suburb", "suburb_count", "suburbs"]]
```

- `suburbs=True` / `"osm"`: OpenStreetMap suburb/neighbourhood points, nationwide (coverage varies; (c) OpenStreetMap contributors, ODbL).
- `suburbs="cape_town"`: City of Cape Town official suburb polygons (Cape Town only).
- `suburbs="my_suburbs.shp"` (or URL / GeoDataFrame): any layer; `suburb_name_field=` if the name column is not detected.

With polygon layers, `ward_suburb_overlap()` gives area shares and `interpolate_to_suburbs()` area-weights ward counts onto suburbs (assumes even density in a ward).

## Radius coverage: which suburbs are within X km of each point

For questions like "which suburbs lie fully within 5 km of each of our pickup points". Straight-line distance, not
drive time. Each circle is drawn exactly around its own point, and every area it touches gets the share of its
surface inside the circle and a status: **fully inside** (>= 99.9%), **mostly inside** (>= `min_share`, default 95%)
or **partly inside**.

Give it a CSV or Excel file of points. It finds the latitude/longitude columns itself (`lat`/`lon`, `latitude`/`longitude`,
a Google Maps `"lat, lon"` column, decimal commas, semicolon-separated files) and swaps them if they are the wrong way round.

```bash
# suburbs = Census 2011 sub-places, nationwide (DataFirst files, see below)
geosnap-southafrica coverage pickup_points.csv --census2011 C:/data/census2011 --sal-geometry C:/data/SAL_SA_2011.shp

# or any polygon layer you have, or the 2022 wards
geosnap-southafrica coverage pickup_points.csv --areas SP_SA_2011.shp --radius 5000
geosnap-southafrica coverage pickup_points.csv --areas wards
```

```python
from geosnap_southafrica import pickup_coverage
res = pickup_coverage("pickup_points.csv", census2011=r"C:\data\census2011", sal_geometry=r"C:\data\SAL_SA_2011.shp")
res["summary"]   # one row per point: n_fully, n_mostly, n_partly, the suburb names, population/households covered
res["detail"]    # one row per (point, suburb): status, share_inside, area_km2, km_to_area_centre, place names, ...
```

Output folder `coverage_output/`: `coverage.xlsx` (by point, detail, gap totals, gaps, settings), the same tables as CSV,
`coverage_map.gpkg` (points, catchments, coverage_detail, coverage_gaps) for QGIS and `coverage_map.html`, an interactive
map that opens in any browser (needs `pip install folium`). `examples/pickup_coverage.py` is a ready-to-edit script
with `examples/sample_points.csv`. Lower-level pieces: `read_points`, `radius_circles`, `coverage_within_radius`,
`coverage_summary`. Caveat: Census 2011 sub-places are 2011 boundaries; large rural sub-places rarely fall fully inside
a 5 km circle, which is what `min_share` is for.

### Travel time instead of distance

A circle ignores rivers, railways and one-way streets. `--mode drive` or `--mode walk` builds each catchment from the
OpenStreetMap road network instead (downloaded once per area and cached; needs `pip install "geosnap-southafrica[network]"`):

```bash
geosnap-southafrica coverage pickup_points.csv --areas wards --mode drive --minutes 5
```

```python
from geosnap_southafrica import travel_time_catchments
drive = travel_time_catchments("pickup_points.csv", minutes=5, mode="drive", speed_factor=0.7)
```

Driving speeds come from OSM speed limits (with fallbacks by road type), which overstate real urban speeds, so
`speed_factor` slows every road down (0.7 = 30% slower). This is free-flow travel, not peak-hour traffic. Pass `graph=`
to use your own network. Any catchments (circles, drive, walk) go into `coverage_of_catchments`, `coverage_gaps` and
`population_in_catchments`.

### People covered, and who is left out

```bash
geosnap-southafrica coverage pickup_points.csv --areas wards --radius 5000 --population-year 2025
```

`--population-year` adds WorldPop's 100 m population inside each catchment and the total inside at least one catchment
(so people near two points are counted once). The gaps table lists every area near your points with how much of it any
catchment covers: fully, mostly, partly or not covered, its nearest point and the distance to it. `gap_totals` adds up
areas and people per status.

### Where should the next sites go?

```bash
geosnap-southafrica select-sites candidates.csv --areas wards --n 5 --radius 5000 --existing pickup_points.csv
```

`select_sites` picks the candidates that together cover the most people within the radius (the maximal covering
location problem). The default greedy method is fast and close to optimal; `--method mclp` solves it exactly with an
optimisation solver. Existing points are counted first, so new sites go where the gaps are. `nearest_point_catchments`
assigns each area to its closest point, in a straight line or by travel time on a road graph, and `voronoi_catchments`
draws the classic Thiessen polygons.

### Addresses instead of coordinates

```bash
geosnap-southafrica geocode addresses.csv          # writes addresses_geocoded.csv
geosnap-southafrica coverage addresses.csv --geocode --areas wards
```

Uses OpenStreetMap's Nominatim at one request a second with every answer cached (their usage policy). Fine for a few
hundred addresses; for thousands, pass your own geocoder function to `geocode_addresses(geocoder=...)`.

## National suburb layers

```bash
# every Census 2011 sub-place (about 22,000 suburbs, townships and villages) with census indicators
geosnap-southafrica suburbs --census2011 C:/data/census2011 --sal-geometry C:/data/SAL_SA_2011.shp --out south_africa_suburbs.gpkg
geosnap-southafrica suburbs --level main_place --out south_africa_towns.geojson

# open OpenStreetMap suburb / town polygons, no login
geosnap-southafrica suburbs --source osm --out osm_places.gpkg
```

The Census 2011 layer is built on your machine from the free DataFirst files and cached, so later calls
(`south_africa_subplaces()`, or `--areas subplaces` in the coverage command) need no paths. It is not published
because Stats SA and DataFirst terms apply. The OpenStreetMap layer is open data (ODbL) and comes from the `data-v1`
release; coverage is good in the metros and patchy elsewhere.

## Teaching notebooks and demo data

`examples/teaching/` holds seven notebooks that build up from a first map to site selection, each with an "Open in
Colab" badge. Notebooks 1 to 6 use `load_demo()`: real wards, official suburbs, sample points, candidate sites, drive
and walk road networks and a WorldPop raster for central Cape Town, about 30 MB, downloaded on first use with no
login. Notebook 7 moves to your own data and the whole country. See `examples/teaching/README.md`.

```bash
pip install "geosnap-southafrica[teaching]"
```

For an offline lab, copy the three demo files to each machine and set `GEOSNAP_SA_DEMO_DIR` to their folder.

## Census 2011 (income, dwellings, services, sub-places)

Stats SA's 2022 ward product only has age, sex and population group. Richer variables come from Census 2011, via the
DataFirst **Census Community Profiles 2011** (free DataFirst login, Stata files, one per topic, at small-area level):

```python
from geosnap_southafrica import get_south_africa, subplaces_2011

# official places with census data - needs only the .dta files. level: sub_place (suburb), main_place
# (town / township / village), municipality, district, province
from geosnap_southafrica import places_2011
suburbs = subplaces_2011(r"C:\data\census2011")
towns = places_2011(r"C:\data\census2011", "main_place")

# 2011 + 2022 on the 2020 wards (needs the small-area polygons to place each small area in a ward)
wards = get_south_africa(years=[2011, 2022], municipality="CPT",
                         census2011=r"C:\data\census2011", sal_geometry=r"C:\data\sal_2011.shp")
```

Each small area goes to the 2020 ward containing its representative point and counts are summed, so totals are preserved
(Cape Town 3.74 M). 2011 rows have `population_basis == "census_2011_rebased"`. Median household income is interpolated
from Stats SA's income bands (annual, nominal 2011 rand). Data are not bundled: download them yourself (licence terms
apply) and keep them out of git.

Census 2011 place names (main place and sub-place) are part of the DataFirst small-area files, so no separate purchase from
Stats SA is needed for those names. Cape Town's main places, for example, range from a median household income near R146,000 (Cape Town)
to about R20,000 (Khayelitsha). Also derived: difficulty communicating (a disability proxy) and household composition from the
relationship-to-head table (`pct_rel_grandchild`, `pct_rel_extended`, ...). Language is a separate DataFirst table and is not read yet.

## Prebuilt tables (faster yearly data)

Only small derived tables are published, never raw source files. `worldpop_ward_sums.parquet` (WorldPop Global2 R2025A,
CC BY 4.0, (c) WorldPop) holds each ward's summed population raster per year, so `years=[2015, ..., 2030]` needs no
raster downloads. It is fetched once from the `data-v1` GitHub Release and cached; if it is not there the connector
computes it locally. Maintainers: `geosnap-southafrica build-cache` (add `--amenities` for the national OpenStreetMap
amenity counts and `--places` for the OSM place polygons, both built from a Geofabrik extract; OSM data
(c) OpenStreetMap contributors, ODbL), then attach the files to a release tagged `data-v1`. The teaching demo is built
with `geosnap-southafrica build-demo` and its three files go on a release tagged `demo-v1`.

**OpenStreetMap coverage is uneven.** Treat amenity counts as *minimums of what is mapped*, not census counts: cities are mapped well
(Cape Town has about 1,000 schools in OSM, close to the real number) but rural wards are under-mapped (nationally OSM holds roughly 11,000 of South
Africa's ~25,000 schools). Compare wards within a city, not a mapped city against a rural area. `n_rail_stations` counts every OSM
`railway=station`/`halt` and can include non-passenger stations.

## Environmental layers (vegetation, land cover, climate, ...)

```python
sa = get_south_africa(municipality="CPT", extras=["vegetation", "threat_status", "protected_areas",
                                                   "landcover", "elevation", "climate_temp", "climate_rain"])
```

| extra | columns | source |
|---|---|---|
| `vegetation`, `biome` | `veg_dominant`, `veg_dominant_share`, `veg_n_classes`, `biome_dominant` ... | SANBI National Vegetation Map 2018 |
| `threat_status` | `threat_dominant`, ... | SANBI NBA 2018 terrestrial ecosystem threat status |
| `protected_areas` | `protected_cover_share` | SANBI BGIS protected areas |
| `cba` | `cba_dominant`, ... | SANBI biodiversity priority areas |
| `landcover` | `lc_share_tree`, `lc_share_built`, `lc_share_water`, ... | ESA WorldCover 2021 (CC BY 4.0) |
| `elevation` | `elevation_mean` | Copernicus GLO-30 |
| `climate_temp`, `climate_heat`, `climate_rain` | `climate_temp_mean`, ... | CHELSA v2.1, 1981-2010 (CC BY 4.0) |

Anything else (geology, temperature or heat-stress maps, tree canopy, species records) works through the generic tools:

```python
from geosnap_southafrica import add_polygon_layer, add_raster_stats, add_point_counts
sa = add_polygon_layer(sa, "geology.gpkg", prefix="geology", class_field="LITHOLOGY", shares=True)
sa = add_raster_stats(sa, "lst_summer.tif", prefix="heat")                    # continuous raster
sa = add_point_counts(sa, "threatened_plants.gpkg", prefix="plants", kind_field="status")
```

SANBI services are read live from BGIS (`bgismaps.sanbi.org`); class fields for the services not yet confirmed are
auto-detected (pass your own layer and `class_field=` if that fails). Rasters are read by window over HTTP, so a city
needs only a few MB. SANBI data are (c) SANBI: check its terms before redistributing. These are landscape-scale
layers: fine for ward summaries, not for site decisions. Vegetation is the *potential* (historical) map, not current cover;
use `landcover` for what is there now.

## Install

```
pip install geosnap-southafrica                 # core
pip install "geosnap-southafrica[teaching]"     # plus road networks, maps and plotting for the notebooks
pip install "geosnap-southafrica[all]"          # everything, including osmium for OpenStreetMap extracts
```

Python >= 3.10. Optional extras: `network` (osmnx, for drive / walk catchments), `maps` (folium, for HTML maps), `osm`
(osmium, for building OSM tables). First use downloads the Stats SA workbook and the ward boundaries, and caches them under the geosnap data directory (`.../south_africa/`).

## Check it works

```
python -m geosnap_southafrica.selftest           # national totals vs Census 2022, provinces, filters, suburbs
python -m geosnap_southafrica.selftest --annual  # also the yearly series
pytest                                           # unit tests (no network)
```

## Status

Unit tests cover the loaders, filters, suburbs and yearly series against synthetic data; the live self-test checks real downloads against published totals. `get_south_africa_population_surface()` (WorldPop 100 m dasymetric surfaces) is experimental. See `docs/methodology.md`. An `upstream/` folder describes how this could be proposed to geosnap itself.

## Data sources and licences
Stats SA (ward statistical product) - Statistics South Africa; Municipal Demarcation Board (ward boundaries); WorldPop (CC BY 4.0); OpenStreetMap (ODbL), including road networks, place polygons and Nominatim geocoding; City of Cape Town Open Data Portal (suburbs in the demo). Code: MIT (see LICENSE).
