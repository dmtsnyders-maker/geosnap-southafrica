from __future__ import annotations

import argparse
import logging
import sys

from .connector import get_south_africa, store_south_africa

log = logging.getLogger("geosnap_southafrica")


def _point_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--lat", default=None, help="latitude column, if not detected")
    p.add_argument("--lon", default=None, help="longitude column, if not detected")
    p.add_argument("--id-col", default=None, help="point ID column, if not detected")
    p.add_argument("--name-col", default=None, help="point name column, if not detected")
    p.add_argument("--sheet", default=None, help="Excel sheet name")
    p.add_argument("--geocode", action="store_true", help="geocode an address column when there are no coordinates")
    p.add_argument("--address-col", default=None, help="address column for --geocode, if not detected")


def _area_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--areas", default=None,
                   help="polygon file (sub-places, suburbs), 'wards' (2022 wards) or 'subplaces' (cached Census 2011)")
    p.add_argument("--census2011", default=None, help="DataFirst Census 2011 Community Profiles folder (sub-places)")
    p.add_argument("--sal-geometry", default=None, help="Census 2011 small-area polygons (with --census2011)")


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="South Africa connector for geosnap")
    sub = p.add_subparsers(dest="command", required=False)
    get = sub.add_parser("get", help="build/load the long-form South African ward dataset")
    get.add_argument("--years", nargs="+", type=int, default=[2022])
    get.add_argument("--province", default=None)
    get.add_argument("--data-dir", default=None)
    get.add_argument("--verbose", action="store_true")
    store = sub.add_parser("store", help="materialize the connector output to GeoParquet")
    store.add_argument("--years", nargs="+", type=int, default=[2022])
    store.add_argument("--province", default=None)
    store.add_argument("--data-dir", default=None)
    store.add_argument("--overwrite", action="store_true")
    store.add_argument("--verbose", action="store_true")
    bc = sub.add_parser("build-cache", help="build the small prebuilt WorldPop ward-sum table (to attach to a GitHub Release)")
    bc.add_argument("--data-dir", default=None)
    bc.add_argument("--out", default="worldpop_ward_sums.parquet")
    bc.add_argument("--years", nargs="+", type=int, default=None)
    bc.add_argument("--amenities", action="store_true", help="also build osm_amenity_ward_counts.parquet from a Geofabrik extract (needs: pip install osmium)")
    bc.add_argument("--places", action="store_true", help="also build osm_place_polygons.parquet (OSM suburb/town polygons; needs osmium)")
    bc.add_argument("--pbf", default=None, help="use this local .osm.pbf instead of downloading one")
    bc.add_argument("--skip-worldpop", action="store_true")
    bc.add_argument("--verbose", action="store_true")

    cov = sub.add_parser("coverage", help="which suburbs/sub-places/wards lie within a radius or travel time of each point")
    cov.add_argument("points", help="CSV, Excel or GIS file of points with lat/lon columns (or addresses with --geocode)")
    _area_args(cov)
    cov.add_argument("--mode", default="radius", choices=["radius", "drive", "walk", "bike"],
                     help="radius = straight line (default); drive / walk / bike = travel time on OSM roads (needs osmnx)")
    cov.add_argument("--radius", type=float, default=5000, help="radius in metres for --mode radius (default 5000)")
    cov.add_argument("--minutes", type=float, default=5, help="travel time for drive / walk / bike (default 5)")
    cov.add_argument("--min-share", type=float, default=0.95, help="share of an area inside to count as 'mostly inside' (default 0.95)")
    cov.add_argument("--population-year", type=int, default=None, help="add WorldPop population inside each catchment (2015-2030)")
    cov.add_argument("--worldpop", default=None, help="local WorldPop GeoTIFF (skips the download)")
    cov.add_argument("--no-gaps", action="store_true", help="skip the coverage-gaps table")
    cov.add_argument("--gap-km", type=float, default=None, help="look for gaps within this many km of a point (default: twice the reach)")
    cov.add_argument("--no-map", action="store_true", help="skip the HTML map")
    cov.add_argument("--out", default="coverage_output", help="output folder (default coverage_output)")
    _point_args(cov)
    cov.add_argument("--data-dir", default=None)
    cov.add_argument("--verbose", action="store_true")

    ss = sub.add_parser("select-sites", help="choose the N candidate sites that cover the most people within a radius")
    ss.add_argument("candidates", help="CSV, Excel or GIS file of candidate sites")
    _area_args(ss)
    ss.add_argument("--n", type=int, default=5, help="how many sites to choose (default 5)")
    ss.add_argument("--radius", type=float, default=5000, help="coverage radius in metres (default 5000)")
    ss.add_argument("--existing", default=None, help="points that already exist (their coverage counts first)")
    ss.add_argument("--weight", default="population", help="demand column to maximise (default population)")
    ss.add_argument("--method", default="greedy", choices=["greedy", "mclp"])
    ss.add_argument("--out", default="site_selection.xlsx")
    _point_args(ss)
    ss.add_argument("--data-dir", default=None)
    ss.add_argument("--verbose", action="store_true")

    gc = sub.add_parser("geocode", help="add lat/lon to a table of addresses (OSM Nominatim, 1 per second, cached)")
    gc.add_argument("table", help="CSV or Excel file with an address column")
    gc.add_argument("--address-col", default=None)
    gc.add_argument("--email", default=None, help="contact email sent to Nominatim (recommended by their policy)")
    gc.add_argument("--out", default=None, help="output CSV (default <input>_geocoded.csv)")
    gc.add_argument("--verbose", action="store_true")

    pl = sub.add_parser("suburbs", help="export a national suburb (sub-place) or town layer to GeoJSON / GeoPackage")
    pl.add_argument("--source", default="census2011", choices=["census2011", "osm"])
    pl.add_argument("--level", default="sub_place", choices=["sub_place", "main_place", "municipality", "district", "province"])
    pl.add_argument("--census2011", default=None)
    pl.add_argument("--sal-geometry", default=None)
    pl.add_argument("--pbf", default=None, help="local south-africa .osm.pbf for --source osm")
    pl.add_argument("--out", default="south_africa_suburbs.gpkg")
    pl.add_argument("--data-dir", default=None)
    pl.add_argument("--verbose", action="store_true")

    bd = sub.add_parser("build-demo", help="maintainers: build the Cape Town demo files (needs internet and osmnx)")
    bd.add_argument("--out", default="demo_assets")
    bd.add_argument("--data-dir", default=None)
    bd.add_argument("--verbose", action="store_true")
    return p


def _point_kwargs(args) -> dict:
    return {"lat": args.lat, "lon": args.lon, "id_col": args.id_col, "name_col": args.name_col, "sheet": args.sheet,
            "geocode": args.geocode, "address_col": args.address_col}


def _areas(args):
    from .coverage import _resolve_areas
    return _resolve_areas(args.areas, args.census2011, args.sal_geometry, args.data_dir)


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO if getattr(args, "verbose", False) else logging.WARNING,
                        format="%(asctime)s | %(levelname)s | %(message)s")
    command = args.command or "get"
    try:
        if command == "get":
            gdf = get_south_africa(years=args.years, province=args.province, data_dir=args.data_dir)
            print(gdf.head().to_string(index=False))
            print(f"\nRows: {len(gdf):,}; years: {sorted(gdf.year.unique().tolist())}")
        elif command == "coverage":
            from .coverage import pickup_coverage
            res = pickup_coverage(args.points, args.areas, out=args.out, radius_m=args.radius, min_share=args.min_share,
                                  mode=args.mode, minutes=args.minutes, census2011=args.census2011,
                                  sal_geometry=args.sal_geometry, data_dir=args.data_dir,
                                  population_year=args.population_year, worldpop=args.worldpop,
                                  gaps=not args.no_gaps, gap_within_km=args.gap_km, html_map=not args.no_map,
                                  **_point_kwargs(args))
            s = res["summary"]
            print(s.head(20).to_string(index=False))
            print(f"\n{len(s):,} points; areas fully inside: {int(s['n_fully'].sum()):,}, mostly inside: "
                  f"{int(s['n_mostly'].sum()):,}.")
            if "gap_totals" in res:
                print("\nCoverage of the areas near your points:")
                print(res["gap_totals"].to_string(index=False))
            print(f"\nResults in {args.out}/ (coverage.xlsx, CSVs, coverage_map.gpkg, coverage_map.html)")
        elif command == "select-sites":
            import pandas as pd

            from .coverage import read_points
            from .siting import select_sites
            res = select_sites(read_points(args.candidates, **_point_kwargs(args)), _areas(args), n_sites=args.n,
                               radius_m=args.radius, weight=args.weight, existing=args.existing, method=args.method)
            with pd.ExcelWriter(args.out) as xl:
                res["sites"].to_excel(xl, sheet_name="chosen sites", index=False)
                res["summary"].to_excel(xl, sheet_name="summary", index=False)
                res["demand"].to_excel(xl, sheet_name="demand", index=False)
            print(res["sites"].to_string(index=False))
            print("\n" + res["summary"].to_string(index=False))
            print(f"\nSaved to {args.out}")
        elif command == "geocode":
            from pathlib import Path

            from .geocode import geocode_addresses
            df = geocode_addresses(args.table, address_col=args.address_col, email=args.email)
            out = args.out or str(Path(args.table).with_suffix("")) + "_geocoded.csv"
            df.to_csv(out, index=False)
            print(df["geocode_status"].value_counts().to_string())
            print(f"\nSaved to {out}")
        elif command == "suburbs":
            from .places import export_places, osm_place_polygons, south_africa_places
            if args.source == "osm":
                g = osm_place_polygons(data_dir=args.data_dir, pbf_path=args.pbf)
            else:
                g = south_africa_places(args.level, census2011=args.census2011, sal_geometry=args.sal_geometry,
                                        data_dir=args.data_dir)
            print(f"{export_places(g, args.out)}: {len(g):,} polygons")
        elif command == "build-demo":
            from .demo import build_demo
            out = build_demo(args.out, data_dir=args.data_dir)
            print(f"Demo files in {out}/ - attach all three to a GitHub Release tagged demo-v1")
        elif command == "build-cache":
            import os
            os.environ["GEOSNAP_SA_NO_PREBUILT"] = "1"
            from .annual import WORLDPOP_YEARS
            from .connector import _data_root
            from .prebuilt import build_worldpop_table
            raw = _data_root(None, args.data_dir) / "south_africa" / "raw"
            wards = None
            if not args.skip_worldpop or args.amenities:
                wards = get_south_africa(years=[2022], data_dir=args.data_dir)
            if not args.skip_worldpop:
                path = build_worldpop_table(wards, raw, args.out, args.years or WORLDPOP_YEARS)
                print(f"{path} ({path.stat().st_size / 1e6:.1f} MB) - attach this to a GitHub Release named data-v1")
            if args.amenities:
                from .osm_pbf import AMENITY_TABLE, build_amenity_table
                path = build_amenity_table(wards, AMENITY_TABLE, pbf_path=args.pbf, raw_dir=raw)
                print(f"{path} ({path.stat().st_size / 1e6:.1f} MB) - attach this to the same GitHub Release (OSM data: ODbL, credit OpenStreetMap contributors)")
            if args.places:
                from .places import OSM_PLACES_TABLE, build_osm_place_table
                path = build_osm_place_table(OSM_PLACES_TABLE, pbf_path=args.pbf, raw_dir=raw)
                print(f"{path} ({path.stat().st_size / 1e6:.1f} MB) - attach this to the same GitHub Release (OSM data: ODbL, credit OpenStreetMap contributors)")
        else:
            path = store_south_africa(years=args.years, province=args.province, data_dir=args.data_dir, overwrite=args.overwrite)
            print(path)
    except Exception:
        log.exception("geosnap-southafrica %s failed", command)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
