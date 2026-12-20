#!/usr/bin/env python3
"""
Debug Step 8 (border I/N check + DEM terrain-diffraction recheck) from the terminal.

It runs Step 5 first (same code as run_step5_headless.py, all of its options work here), then does
what Step 8's "Analyze borders" button does - with every intermediate value printed - and checks the
data files Step 8 depends on.

Put it in the project root next to run_step5_headless.py and run, e.g.:

  python debug_step8.py --lat 40.4093 --lon 49.8671 --freq 6.2875 --p 0.01 ^
      --pt <Pt> --gr <Gr> --pr-p <Pr(p)> --gx <Gx> --diameter 3.7 --sat-lon 52 ^
      --use-gis --rain-zone <zone> ^
      --home-country Azerbaijan --te <Te K> --b <B Hz> --csv-borders step8_rows.csv

Extra options (all optional): --dem (also the DEM the horizon profile is computed from), --es-height, --target-height, --no-diffraction, --num-points,
--borders-file (e.g. the 10 m .shp), --compare-borders, --limit (manual I/N limit instead of Pr(p)-N).

What it prints
  1. DATA CHECK     borders file the app will really use, DEM bounds / dtype / nodata / station value.
  2. BORDER TABLE   per azimuth: required km, border km (app's data, and 10 m file if present),
                    overlap, I/N vs limit, status, diffraction loss, adjusted status, earth-curve loss.
  3. DEM PATH TABLE per overlapping azimuth: DEM coverage along the path, highest point, the knife
                    edge the app picked (nu, h, d1), and two what-if numbers computed HERE (not in the
                    app): the same knife edge with 400 samples + earth-bulge (k = 4/3).
  4. SUMMARY        counts of PASS / FAIL / PASS (diffraction), and why diffraction was unavailable.
"""
from __future__ import annotations

import csv
import math
import os
import sys
import warnings
from collections import Counter

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

import run_step5_headless as h                                       # noqa: E402
from core import propagation_calculator as pc                        # noqa: E402
from core import country_borders as cb                               # noqa: E402
from ui.state import resolve_dem_path                                # noqa: E402

warnings.filterwarnings("ignore", message=".*geographic CRS.*")

EARTH_R_M = 6371e3
K_FACTOR = 4.0 / 3.0


def fm(v, nd=1, w=8):
    return h._fmt(v, nd, w)


# --------------------------------------------------------------------------- data checks
def check_data(args):
    print("=" * 78)
    print("1. DATA CHECK")
    print("=" * 78)
    bundled = cb.bundled_borders_path()
    print(f"borders file the app loads first : {bundled}")
    ok = os.path.isfile(bundled)
    print(f"   exists: {ok}")
    if not ok:
        print("   !! MISSING -> core.country_borders silently falls back to DOWNLOADING the coarse 110 m")
        print("      Natural Earth layer (or, offline, to no borders at all = 'No border found').")
        print("      path_composition uses the 10 m .shp instead, so the two parts of the app disagree.")
    shp = os.path.join(ROOT, "data_sources", "ne_10m_admin_0_countries.shp")
    print(f"10 m shapefile present           : {os.path.isfile(shp)}  ({shp})")

    dem = args.dem
    print(f"\nDEM used for diffraction         : {dem}")
    info = {"ok": False}
    if not os.path.isfile(dem):
        print("   !! DEM file not found -> diffraction is 'unavailable' for every row (status stays FAIL).")
        return info, ok
    try:
        import rasterio
        with rasterio.open(dem) as src:
            b = src.bounds
            print(f"   crs={src.crs}  size={src.width}x{src.height}  res={src.res}  dtype={src.dtypes[0]}  nodata={src.nodata}")
            print(f"   bounds: lon {b.left:.3f}..{b.right:.3f}   lat {b.bottom:.3f}..{b.top:.3f}")
            inside = b.left <= args.lon <= b.right and b.bottom <= args.lat <= b.top
            v = None
            if inside:
                r, c = src.index(args.lon, args.lat)
                v = float(src.read(1, window=((r, r + 1), (c, c + 1)))[0, 0])
            print(f"   station inside DEM: {inside}   DEM value at station: {v}")
            if str(src.dtypes[0]) in ("uint8", "int8"):
                print("   !! 8-bit DEM: heights are clipped to 0..255 m. Mountains cannot be represented.")
            if src.nodata is None:
                print("   !  nodata not declared: void cells (-32768, -9999) would be read as real heights.")
            info = {"ok": True, "left": b.left, "right": b.right, "bottom": b.bottom, "top": b.top}
    except Exception as ex:  # noqa: BLE001
        print(f"   could not open DEM: {ex}")
    return info, ok


# --------------------------------------------------------------------------- what-if knife edge
def knife_edge_bulge(profile, freq_ghz, h_es, h_tg, ke=K_FACTOR):
    """Same method as terrain_diffraction.calculate_knife_edge_diffraction, plus the earth bulge
    d1*d2/(2*ke*R) added to the terrain. Diagnostic only - NOT what the app does."""
    valid = [p for p in profile if p["elevation_m"] is not None]
    if len(valid) < 3:
        return None
    e0 = profile[0]["elevation_m"] if profile[0]["elevation_m"] is not None else valid[0]["elevation_m"]
    e1 = profile[-1]["elevation_m"] if profile[-1]["elevation_m"] is not None else valid[-1]["elevation_m"]
    a0, a1 = e0 + h_es, e1 + h_tg
    total = profile[-1]["distance_km"] * 1000.0
    lam = 299792458.0 / (freq_ghz * 1e9)
    guard = 0.02 * total
    best = None
    for p in profile[1:-1]:
        if p["elevation_m"] is None:
            continue
        d1 = p["distance_km"] * 1000.0
        d2 = total - d1
        if d1 < guard or d2 < guard:
            continue
        los = a0 + (a1 - a0) * d1 / total
        bulge = d1 * d2 / (2.0 * ke * EARTH_R_M)
        hh = p["elevation_m"] + bulge - los
        nu = hh * math.sqrt((2.0 / lam) * (1.0 / d1 + 1.0 / d2))
        if best is None or nu > best[0]:
            best = (nu, hh, d1 / 1000.0)
    if best is None:
        return None
    nu = best[0]
    j = 6.9 + 20.0 * math.log10(math.sqrt((nu - 0.1) ** 2 + 1.0) + nu - 0.1) if nu > -0.78 else 0.0
    return {"loss": max(j, 0.0), "nu": nu, "h": best[1], "d1": best[2]}


def dem_path_diag(args, f, az, border_km, geod):
    """Everything about the DEM along one azimuth. Returns a dict (never raises)."""
    from core import terrain_diffraction as td
    res = {}
    b_lon, b_lat, _ = geod.fwd(args.lon, args.lat, az, border_km * 1000.0)
    res["b_lat"], res["b_lon"] = b_lat, b_lon
    try:
        prof = td.extract_elevation_profile(args.lat, args.lon, b_lat, b_lon, args.dem, args.num_points)
    except Exception as ex:  # noqa: BLE001
        res["error"] = str(ex)
        return res
    vals = [p for p in prof if p["elevation_m"] is not None]
    res["n"], res["n_valid"] = len(prof), len(vals)
    res["spacing_km"] = prof[-1]["distance_km"] / max(len(prof) - 1, 1)
    if vals:
        top = max(vals, key=lambda p: p["elevation_m"])
        res["max_elev"], res["max_at_km"] = top["elevation_m"], top["distance_km"]
        res["es_elev"], res["tg_elev"] = vals[0]["elevation_m"], vals[-1]["elevation_m"]
        res["first_valid_km"], res["last_valid_km"] = vals[0]["distance_km"], vals[-1]["distance_km"]
    try:
        d = td.calculate_knife_edge_diffraction(args.lat, args.lon, args.es_height, b_lat, b_lon,
                                                args.target_height, args.dem, f, args.num_points)
        res["app"] = {k: d[k] for k in ("diffraction_loss_db", "nu", "h_m", "d1_km", "d2_km",
                                        "obstruction_lat", "obstruction_lon", "clear_line_of_sight")}
    except Exception as ex:  # noqa: BLE001
        res["app_error"] = str(ex)
    try:
        fine = td.extract_elevation_profile(args.lat, args.lon, b_lat, b_lon, args.dem, 400)
        res["whatif"] = knife_edge_bulge(fine, f, args.es_height, args.target_height)
    except Exception as ex:  # noqa: BLE001
        res["whatif_error"] = str(ex)
    return res


# --------------------------------------------------------------------------- main
def main() -> int:
    ap = h.build_parser()
    ap.add_argument("--home-country", default="Azerbaijan")
    ap.add_argument("--limit", type=float, default=None, help="manual I/N limit (dB) instead of Pr(p) - N")
    ap.add_argument("--es-height", type=float, default=10.0, help="Step 8 default 10 m")
    ap.add_argument("--target-height", type=float, default=0.0, help="Step 8 default 0 m")
    ap.add_argument("--num-points", type=int, default=100, help="DEM samples per path (app: 100)")
    ap.add_argument("--no-diffraction", action="store_true")
    ap.add_argument("--borders-file", default=None,
                    help="use this file (e.g. data_sources\\ne_10m_admin_0_countries.shp) for borders")
    ap.add_argument("--compare-borders", action="store_true",
                    help="also compute borders from the 10 m .shp and show both columns")
    ap.add_argument("--only-overlap", action="store_true",
                    help="print only the azimuths whose contour reaches a border")
    ap.add_argument("--csv-borders", default=None, help="write the border rows to this CSV")
    args = ap.parse_args()
    if args.te is None or args.b is None:
        ap.error("--te and --b (victim Te in K and reference bandwidth in Hz) are required")
    args.dem = os.path.abspath(args.dem or resolve_dem_path(None))

    # ---- Step 5 ----
    print("=" * 78)
    print("STEP 5")
    print("=" * 78)
    ctx = h.run_step5(args, ap)
    h.print_step5(ctx)
    out, params, pt, gr, pr_p, gx, gt = (ctx[k] for k in ("out", "params", "pt", "gr", "pr_p", "gx", "gt"))
    diag = out["diag"]
    contour = out["final_contour"] or out["profile"]
    if not contour:
        print("No contour - nothing to analyse.")
        return 1
    f = float(params["frequency_GHz"])

    # ---- data check ----
    print()
    _dem_info, _borders_ok = check_data(args)

    # ---- borders ----
    from ui import right_pane as rp
    azs = [a for a, _k in contour]
    shp = os.path.join(ROOT, "data_sources", "ne_10m_admin_0_countries.shp")
    orig_loader = cb.load_country_borders
    if args.borders_file:
        import geopandas as gpd

        def _loader(resolution="110m", min_area_deg2=cb.DEFAULT_MIN_POLYGON_AREA_DEG2):
            g = gpd.read_file(args.borders_file)
            if g.crs is not None and g.crs.to_epsg() != 4326:
                g = g.to_crs(epsg=4326)
            return g[g.geometry.area > min_area_deg2].reset_index(drop=True) if min_area_deg2 else g
        cb.load_country_borders = _loader
        print(f"\n[borders] using --borders-file {args.borders_file}")
    border_km, warn = rp._find_borders(args.lat, args.lon, azs, args.home_country, {})
    if warn:
        print("[borders] WARNING (app falls back to manual / no borders):", warn)
    border_alt = None
    if args.compare_borders and not args.borders_file:
        if os.path.isfile(shp):
            import geopandas as gpd

            def _loader10(resolution="110m", min_area_deg2=cb.DEFAULT_MIN_POLYGON_AREA_DEG2):
                g = gpd.read_file(shp)
                if g.crs is not None and g.crs.to_epsg() != 4326:
                    g = g.to_crs(epsg=4326)
                return g[g.geometry.area > min_area_deg2].reset_index(drop=True)
            cb.load_country_borders = _loader10
            border_alt, w2 = rp._find_borders(args.lat, args.lon, azs, args.home_country, {})
            cb.load_country_borders = orig_loader
            if w2:
                print("[borders] 10 m comparison WARNING:", w2)
        else:
            print("[borders] --compare-borders: 10 m .shp not found")
    cb.load_country_borders = orig_loader

    # ---- Step 8 rows (the app's own function) ----
    limit = args.limit if args.limit is not None else pc.calculate_IN_ratio(pr_p, args.te, args.b)["IN_ratio_dB"]
    gt_by_az = {float(d["azimuth"]): d["gt"] for d in diag if d.get("gt") is not None}
    path_by_az = {float(d["azimuth"]): {k: d.get(k) for k in ("dtm", "dlm", "dc", "eps_h", "dh")} for d in diag}
    diff_cfg = {"enabled": not args.no_diffraction, "es_height_m": args.es_height,
                "target_height_m": args.target_height, "dem_path": args.dem}
    rows = rp._analyze_rows(params, contour, border_km, gt_by_az, gt, pt, gx, args.te, args.b,
                            limit, diff_cfg, path_by_az)

    print("\n" + "=" * 78)
    print(f"2. BORDER TABLE   (I/N limit = {limit:.2f} dB, home country = {args.home_country})")
    print("=" * 78)
    hdr = "  az  required  border" + ("  border10m" if border_alt else "") + \
          "  overlap    Gt     I/N  margin  status               diffr   adjI/N  earthLoss  physical"
    print(hdr)
    csv_rows = []
    for r in rows:
        inr = (r.get("in_result") or {}).get("IN_ratio_dB")
        dr = r.get("diffraction_result") or {}
        st = rp.effective_status(r)
        margin = None if inr is None else inr - r["limit_db"]
        line = (f"{int(r['azimuth_deg']):4d} {fm(r['required_km'],1,8)} {fm(r['border_km'],1,7)}"
                + (f" {fm(border_alt.get(r['azimuth_deg']),1,9)}" if border_alt else "")
                + f"  {str(bool(r['overlap'])):>7} {fm(r['Gt_alpha_dBi'],1,5)} {fm(inr,1,7)} {fm(margin,1,6)}  "
                  f"{st:<20} {fm(dr.get('diffraction_loss_dB'),1,6) if dr.get('diffraction_available') else '   n/a'} "
                  f"{fm(dr.get('adjusted_IN_ratio_dB'),1,7)} {fm(r.get('spherical_earth_loss_db'),1,9)}  "
                  f"{r.get('physical_status')}")
        if not (args.only_overlap and not r["overlap"]):
            print(line)
        csv_rows.append({
            "azimuth": r["azimuth_deg"], "required_km": r["required_km"], "border_km": r["border_km"],
            "border10m_km": (border_alt or {}).get(r["azimuth_deg"]), "overlap": r["overlap"],
            "Gt": r["Gt_alpha_dBi"], "IN_dB": inr, "limit_dB": r["limit_db"], "status": st,
            "diffraction_available": dr.get("diffraction_available"),
            "diffraction_loss_dB": dr.get("diffraction_loss_dB"),
            "diffraction_warning": dr.get("diffraction_warning"),
            "adjusted_IN_dB": dr.get("adjusted_IN_ratio_dB"),
            "earth_curve_loss_dB": r.get("spherical_earth_loss_db"), "los_horizon_km": r.get("los_horizon_km"),
            "physical_status": r.get("physical_status"),
            "mechanism": (r.get("in_result") or {}).get("mechanism"),
            "L_path_dB": (r.get("in_result") or {}).get("L_path_dB"),
        })

    # ---- DEM path diagnostics ----
    overlapping = [r for r in rows if r["overlap"]]
    dem_diags = {}
    if overlapping and os.path.isfile(args.dem) and not args.no_diffraction:
        from pyproj import Geod
        geod = Geod(ellps="WGS84")
        print("\n" + "=" * 78)
        print(f"3. DEM PATH TABLE  (overlapping azimuths only; app uses {args.num_points} samples, "
              f"ES {args.es_height:g} m, target {args.target_height:g} m)")
        print("=" * 78)
        print("  az  valid/n  spacing  ES_elev  max_elev@km  tgt_elev | app: loss    nu       h   d1km |"
              " what-if(400pts+bulge): loss    nu      h")
        for r in overlapping:
            az = r["azimuth_deg"]
            d = dem_path_diag(args, f, az, r["border_km"], geod)
            dem_diags[az] = d
            if "error" in d:
                print(f"{int(az):4d}  ERROR {d['error']}")
                continue
            app = d.get("app")
            wi = d.get("whatif")
            cov = f"{d['n_valid']}/{d['n']}"
            print(f"{int(az):4d} {cov:>8} {fm(d['spacing_km'],2,7)} {fm(d.get('es_elev'),0,8)} "
                  f"{fm(d.get('max_elev'),0,6)}@{d.get('max_at_km', 0):5.0f} {fm(d.get('tg_elev'),0,8)} | "
                  + (f"{fm(app['diffraction_loss_db'],1,9)} {fm(app['nu'],2,6)} {fm(app['h_m'],0,7)} {fm(app['d1_km'],0,6)}"
                     if app else f"  unavailable: {d.get('app_error')}")
                  + " | "
                  + (f"{fm(wi['loss'],1,9)} {fm(wi['nu'],2,8)} {fm(wi['h'],0,7)}" if wi else "n/a"))
            if d["n_valid"] < d["n"]:
                print(f"       DEM valid only from {d['first_valid_km']:.0f} to {d['last_valid_km']:.0f} km of "
                      f"{r['border_km']:.0f} km -> samples outside the DEM are ignored; the nearest valid sample "
                      f"is used as the far end.")
            csv_rows_az = next(c for c in csv_rows if c["azimuth"] == az)
            csv_rows_az.update({
                "dem_valid_samples": d["n_valid"], "dem_samples": d["n"], "dem_max_elev_m": d.get("max_elev"),
                "dem_max_at_km": d.get("max_at_km"),
                "whatif_bulge_loss_dB": wi["loss"] if wi else None})

    # ---- summary ----
    print("\n" + "=" * 78)
    print("4. SUMMARY")
    print("=" * 78)
    cnt = Counter(rp.effective_status(r) for r in rows)
    for k in ("FAIL", "PASS (diffraction)", "PASS", "No overlap", "No border found", "Error"):
        if cnt.get(k):
            print(f"  {k:<20}: {cnt[k]}")
    n_nb = cnt.get("No border found", 0)
    if n_nb:
        print(f"  !! {n_nb} azimuths have NO border distance: the border data failed to load "
              f"(see the DATA CHECK / WARNING lines) or no foreign polygon lies on that ray.")
    warns = Counter((r.get("diffraction_result") or {}).get("diffraction_warning")
                    for r in rows if r.get("diffraction_result")
                    and not r["diffraction_result"].get("diffraction_available"))
    for w, n in warns.items():
        print(f"  diffraction unavailable on {n} row(s): {w}")
    fails = [r for r in rows if rp.effective_status(r) == "FAIL"]
    if fails:
        w = max(fails, key=lambda r: (r.get("in_result") or {}).get("IN_ratio_dB", -1e9) - r["limit_db"])
        ww = (w.get("in_result") or {})
        print(f"  worst FAIL: az {int(w['azimuth_deg'])}, border {w['border_km']:.1f} km, required "
              f"{w['required_km']:.1f} km, I/N {ww.get('IN_ratio_dB', float('nan')):.1f} dB "
              f"(limit {w['limit_db']:.1f}), mechanism {ww.get('mechanism')}")
    if out["mode2"] and out["final_contour"]:
        n2 = sum(1 for (_a, k1), (_b, k) in zip(out["profile"], out["final_contour"]) if k > k1 + 1e-9)
        print(f"  contour set by mode 2 (circle dr = {out['mode2']['dr_km']:.1f} km) on {n2} of {len(azs)} azimuths")
    print("\n  Reminder: a FAIL here is 'contour reaches the border' by construction (I/N limit and Lb(p)")
    print("  both come from Pr(p)); the diffraction recheck is the only thing that can turn it into a PASS.")

    if args.csv_borders and csv_rows:
        keys = []
        for c in csv_rows:
            for k in c:
                if k not in keys:
                    keys.append(k)
        with open(args.csv_borders, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=keys)
            w.writeheader()
            w.writerows(csv_rows)
        print(f"\nCSV written: {os.path.abspath(args.csv_borders)}")
    if args.csv:
        with open(args.csv, "wb") as fh:
            fh.write(h.s5.diag_to_csv(diag))
        print(f"CSV written: {os.path.abspath(args.csv)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())