from __future__ import annotations

import argparse
import logging
import sys

from .connector import get_south_africa, store_south_africa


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
    bc.add_argument("--pbf", default=None, help="use this local .osm.pbf instead of downloading one")
    bc.add_argument("--skip-worldpop", action="store_true")
    bc.add_argument("--verbose", action="store_true")
    cov = sub.add_parser("coverage", help="which suburbs/sub-places/wards lie within a radius of each point (e.g. pickup points)")
    cov.add_argument("points", help="CSV, Excel or GIS file of points with lat/lon columns")
    cov.add_argument("--areas", default=None, help="polygon file (sub-places, suburbs), or 'wards' for the 2022 wards")
    cov.add_argument("--census2011", default=None, help="DataFirst Census 2011 Community Profiles folder (sub-places)")
    cov.add_argument("--sal-geometry", default=None, help="Census 2011 small-area polygons (with --census2011)")
    cov.add_argument("--radius", type=float, default=5000, help="radius in metres (default 5000)")
    cov.add_argument("--min-share", type=float, default=0.95, help="share of an area inside the circle to count as 'mostly inside' (default 0.95)")
    cov.add_argument("--out", default="coverage_output", help="output folder (default coverage_output)")
    cov.add_argument("--lat", default=None, help="latitude column, if not detected")
    cov.add_argument("--lon", default=None, help="longitude column, if not detected")
    cov.add_argument("--id-col", default=None, help="point ID column, if not detected")
    cov.add_argument("--name-col", default=None, help="point name column, if not detected")
    cov.add_argument("--sheet", default=None, help="Excel sheet name")
    cov.add_argument("--data-dir", default=None)
    cov.add_argument("--verbose", action="store_true")
    return p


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
                                  census2011=args.census2011, sal_geometry=args.sal_geometry, data_dir=args.data_dir,
                                  lat=args.lat, lon=args.lon, id_col=args.id_col, name_col=args.name_col, sheet=args.sheet)
            s = res["summary"]
            print(s.head(20).to_string(index=False))
            print(f"\n{len(s):,} points; areas fully inside: {int(s['n_fully'].sum()):,}, mostly inside: "
                  f"{int(s['n_mostly'].sum()):,}. Results in {args.out}/ (coverage.xlsx, CSVs, coverage_map.gpkg)")
        elif command == "build-cache":
            import os
            os.environ["GEOSNAP_SA_NO_PREBUILT"] = "1"
            from .annual import WORLDPOP_YEARS
            from .prebuilt import build_worldpop_table
            wards = get_south_africa(years=[2022], data_dir=args.data_dir)
            from .connector import _data_root
            raw = _data_root(None, args.data_dir) / "south_africa" / "raw"
            if not args.skip_worldpop:
                path = build_worldpop_table(wards, raw, args.out, args.years or WORLDPOP_YEARS)
                print(f"{path} ({path.stat().st_size / 1e6:.1f} MB) - attach this to a GitHub Release named data-v1")
            if args.amenities:
                from .osm_pbf import AMENITY_TABLE, build_amenity_table
                path = build_amenity_table(wards, AMENITY_TABLE, pbf_path=args.pbf, raw_dir=raw)
                print(f"{path} ({path.stat().st_size / 1e6:.1f} MB) - attach this to the same GitHub Release (OSM data: ODbL, credit OpenStreetMap contributors)")
        else:
            path = store_south_africa(years=args.years, province=args.province, data_dir=args.data_dir, overwrite=args.overwrite)
            print(path)
    except Exception as exc:  # noqa: BLE001
        logging.exception("South African geosnap connector failed: %s", exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
