# Teaching notebooks

A short course in spatial analysis of South African neighbourhoods with `geosnap-southafrica`. Notebooks 1 to 6 use
a small real dataset for central Cape Town that downloads on its own (about 30 MB), so students need no logins and
no big downloads. Notebook 7 moves to your own data and the whole country.

| | Notebook | What it covers | |
|---|---|---|---|
| 1 | Getting started | wards vs suburbs, projections, density, choropleth and interactive maps | [![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/dmtsnyders-maker/geosnap-southafrica/blob/main/examples/teaching/01_getting_started.ipynb) |
| 2 | Neighbourhood types | clustering wards with geosnap, naming the clusters | [![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/dmtsnyders-maker/geosnap-southafrica/blob/main/examples/teaching/02_neighbourhood_types.ipynb) |
| 3 | Radius coverage | which suburbs are within X km of each point | [![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/dmtsnyders-maker/geosnap-southafrica/blob/main/examples/teaching/03_radius_coverage.ipynb) |
| 4 | Population and gaps | WorldPop counts, double counting, who is left out | [![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/dmtsnyders-maker/geosnap-southafrica/blob/main/examples/teaching/04_population_and_gaps.ipynb) |
| 5 | Travel time | drive and walk catchments on the road network | [![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/dmtsnyders-maker/geosnap-southafrica/blob/main/examples/teaching/05_travel_time.ipynb) |
| 6 | Site selection | maximal covering, greedy vs exact, Voronoi and nearest-by-road | [![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/dmtsnyders-maker/geosnap-southafrica/blob/main/examples/teaching/06_site_selection.ipynb) |
| 7 | Your own data | spreadsheets, geocoding, national suburb layers, the command line | [![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/dmtsnyders-maker/geosnap-southafrica/blob/main/examples/teaching/07_your_own_data.ipynb) |

**Running them**
- On Colab: click a badge. The first cell installs everything.
- On your own machine: `pip install "geosnap-southafrica[teaching]"`, then open the notebooks in Jupyter or VS Code.
- Offline lab: copy the three demo files to each machine and set `GEOSNAP_SA_DEMO_DIR` to that folder.

**Data credits:** ward boundaries Municipal Demarcation Board; ward data Statistics South Africa (Census 2022);
suburbs City of Cape Town Open Data Portal; roads and shops (c) OpenStreetMap contributors (ODbL); population
WorldPop (CC BY 4.0). The sample points are illustrative, not anyone's real sites.
