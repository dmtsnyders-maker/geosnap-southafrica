# Methodology

## Data
| Layer | Source | Notes |
|---|---|---|
| Ward population, age (5-year bands), sex, population group | Stats SA ward product (2022, modelled small-area estimates) | One vintage only; fractional counts |
| Ward boundaries | Municipal Demarcation Board "MDB Wards 2020" (4,468 wards) | `WardID` = Stats SA `Ward_Code` |
| Yearly population 2015-2030 | WorldPop Global2 R2025A, 100 m, constrained | Modelled; used only to rescale 2022 |
| Suburbs | OpenStreetMap (ODbL) points, City of Cape Town polygons, or user supplied | Coverage of OSM varies |

## Yearly series
`pop_year(ward) = pop_2022(ward) x WP_year(ward) / WP_2022(ward)` where `WP` is the sum of the WorldPop raster
inside the ward. All count columns (population, age bands, sex) share the factor; race and age *shares* are
held at 2022. Wards with < 5 people in the anchor raster use their municipality's ratio. These are model
outputs, not census counts; years after the latest observations are projections. `population_basis` marks
which rows are which.

## Suburbs
Wards and suburbs do not nest. Polygon suburb layers use an equal-area overlay (share of ward, share of suburb;
a suburb is listed if >= 5% of the ward or >= 50% of the suburb lies in it). Point layers (OSM) use point-in-ward,
nearest the ward centre first. `interpolate_to_suburbs` uses area-weighted interpolation (tobler) and assumes even
density inside each ward.

## Radius coverage
`coverage_within_radius` draws a circle of the chosen radius around each point in an azimuthal equidistant projection
centred on that point, so the radius is a true geodesic distance anywhere in the country (vertices lie on the circle,
so the polygon never reaches past the radius). Areas touching the circle are found with a spatial index, and the share
of each area inside the circle is measured in an equal-area projection (EPSG:6933). An area is "fully inside" at
99.9% or more (to allow for boundary slivers), "mostly inside" at `min_share` or more (default 95%), otherwise
"partly inside". Population and household totals in the summary add up the fully and mostly inside areas only.
Distances are straight-line, not travel time.

## Travel-time catchments
Each point snaps to its nearest network node. Dijkstra's shortest paths by travel time run out to the time budget
(directed, so one-way streets count when driving). Every road reached is kept, and the last road on each path is cut
at the fraction of it that the remaining time allows. The roads are buffered (50 m driving, 25 m walking, 35 m
cycling), merged, and holes smaller than 1 km2 are filled so city blocks between reachable streets count as reached.
Driving speeds use OSM `maxspeed`, else a fallback by road type (e.g. residential 30 km/h, primary 60 km/h); walking is
4.8 km/h and cycling 15 km/h. `speed_factor` scales all speeds. The time to walk from the point to its snapped node is
not subtracted; `snap_m` reports that distance.

## Population in catchments
WorldPop Global2 R2025A 100 m rasters; a cell counts when its centre is inside the catchment. The unique total sums
the union of all catchments, part by part, so a person near several points is counted once.

## Coverage gaps
Each area is intersected with the union of all catchments and classed fully (>= 99.9%), mostly (>= `min_share`),
partly or not covered. Nearest point and distance use great-circle distance from the area's representative point.
`pickup_coverage` limits the gap table to areas within twice the catchment reach of a point (5 km radius gives 10 km).

## Site selection
Demand sits at each area's representative point with a weight (population by default). A candidate covers a demand
point within `radius_m` (great-circle). Greedy selection adds the candidate covering the most uncovered weight until
`n_sites` are chosen, which guarantees at least 63% of the optimum. `mclp` solves the maximal covering location
problem (Church and ReVelle, 1974) exactly as a mixed-integer programme with PuLP. Existing sites' coverage is
removed from the problem first.

## Voronoi and nearest-point catchments
Voronoi cells are built in an azimuthal equidistant projection centred on the points' mean, so distances are close
to true within a city or province but not across the whole country. Nearest-by-road uses one multi-source Dijkstra
run on the reversed graph, giving every node's travel time to its closest point.
