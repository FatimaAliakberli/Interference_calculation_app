#!/usr/bin/env python3
"""
Run Step 5 (coordination distance) from the terminal - no desktop_app.py, no GUI.

It calls the SAME functions the application uses (ui.step5_pane.run_coordination, diag_to_csv and,
with --borders, ui.right_pane._analyze_rows), so the numbers are identical to the app's. Importing
those modules does not start NiceGUI; it only needs the package installed.

Put this file in the project root (the folder that contains core/ and ui/) and run, for example:

  python run_step5_headless.py --lat 40.4093 --lon 49.8671 --freq 6.2875 --p 0.01 ^
      --zone B --pt -30 --gr 33 --pr-p -148 --diameter 3.7 --sat-lon 49.9 ^
      --use-gis --rain-zone K --gx 33 --csv step5_diag.csv

Add  --borders Azerbaijan --te 75 --b 1e6  to also print the FAIL/PASS border table.
The horizon profile is computed at the exact station from the DEM (default: the bundled DEM, or
--dem FILE). Add --no-horizon to use the manual --eps-h / --dh at every azimuth instead, and
--antenna-height M / --k-factor K (4/3 = standard) for the optional corrections.
Add  --lb-override 150  to force Lb(p) at every azimuth (the same thing as inspect_horizon_db --lb).
"""
from __future__ import annotations

import argparse
import math
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

from core import calculations, propagation_calculator as pc          # noqa: E402
from ui import step5_pane as s5                                       # noqa: E402
from ui.state import resolve_dem_path                                 # noqa: E402


def _fmt(v, nd=2, w=8):
    if v is None:
        return " " * (w - 1) + "-"
    if isinstance(v, bool):
        return str(v).rjust(w)
    if isinstance(v, (int, float)):
        return f"{v:{w}.{nd}f}"
    return str(v).rjust(w)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Headless Step 5 runner")
    # station / propagation
    ap.add_argument("--lat", type=float, required=True)
    ap.add_argument("--lon", type=float, required=True)
    ap.add_argument("--freq", type=float, required=True, help="GHz")
    ap.add_argument("--p", type=float, default=0.01, help="time percentage p (%%)")
    ap.add_argument("--zone", default=None, help="radio-climatic zone A1/A2/B/C (omit = auto-detect)")
    ap.add_argument("--rx", action="store_true", help="interferer is a RECEIVING station (default: transmitting)")
    ap.add_argument("--step", type=float, default=1.0, help="iteration step km")
    # horizon
    ap.add_argument("--dem", default=None,
                    help="DEM GeoTIFF (EPSG:4326) the horizon profile is computed from "
                         "(default: the bundled DEM / $LBC_DEM_PATH)")
    ap.add_argument("--no-horizon", action="store_true",
                    help="do not compute a horizon profile: use --eps-h / --dh at every azimuth")
    ap.add_argument("--antenna-height", type=float, default=0.0,
                    help="antenna height above ground (m), added to the station altitude (default 0)")
    ap.add_argument("--k-factor", type=float, default=0.0,
                    help="Earth-curvature factor k for the horizon angle (4/3 = standard; default 0 = off)")
    ap.add_argument("--db", default=None, help=argparse.SUPPRESS)   # obsolete: kept so old command lines still parse
    ap.add_argument("--eps-h", type=float, default=0.0)
    ap.add_argument("--dh", type=float, default=0.5)
    # path composition
    ap.add_argument("--use-gis", action="store_true", help="measure dtm/dlm/dc per azimuth with core.path_composition")
    ap.add_argument("--inland-threshold", type=float, default=50.0)
    ap.add_argument("--dtm", type=float, default=0.0)
    ap.add_argument("--dlm", type=float, default=0.0)
    ap.add_argument("--dc", type=float, default=0.0)
    ap.add_argument("--land-fraction", type=float, default=0.0)
    # Lb(p) terms
    ap.add_argument("--pt", type=float, required=True, help="Pt (dBW in the reference bandwidth)")
    ap.add_argument("--gr", type=float, required=True, help="victim antenna gain Gr (dBi)")
    ap.add_argument("--pr-p", type=float, required=True, help="Pr(p) (dBW)")
    ap.add_argument("--lb-override", type=float, default=None, help="use this Lb(p) at every azimuth")
    # Gt geometry (Eq. 84-97)
    ap.add_argument("--sat-lon", type=float, default=None, help="satellite longitude (deg E); needed unless --gt")
    ap.add_argument("--gmax", type=float, default=None, help="antenna Gmax (dBi)")
    ap.add_argument("--d-over-lambda", type=float, default=None)
    ap.add_argument("--diameter", type=float, default=None, help="dish diameter m (gives D/lambda and Gmax if not set)")
    ap.add_argument("--gt", type=float, default=None, help="MANUAL Gt: one value for all azimuths (circular contour)")
    ap.add_argument("--K", type=float, default=calculations.K_DEFAULT)
    ap.add_argument("--pattern", default=calculations.PATTERN_DEFAULT, choices=sorted(calculations.PATTERN_LABELS),
                    help="far-side-lobe envelope of Gt: ap7 = RR App.7 Annex 3 Eq. 97 (default); "
                         "s580 = APEREC015V01 / S.580-6 (32-25log phi up to 48 deg, as GIBC does for that pattern)")
    # mode 2
    ap.add_argument("--rain-zone", default=None, help="rain zone letter A-Q (omit = skip mode 2)")
    ap.add_argument("--elev", type=float, default=None, help="satellite elevation for mode 2 (default: computed)")
    ap.add_argument("--gx", type=float, default=None, help="Gx for mode 2 / border I/N (default: --gr)")
    # operating sector Gt (replaces the GSO-satellite Gt when given)
    ap.add_argument("--sector", type=float, nargs="+", metavar="DEG", default=None,
                    help="FR TO [EL_MIN EL_MAX]: Gt = Gmax inside the clockwise azimuth sector, Eq. 97 outside "
                         "(needs --diameter or --gmax/--d-over-lambda; no --sat-lon needed)")
    # sector (diagnostics only)
    ap.add_argument("--azm-fr", type=float, default=None)
    ap.add_argument("--azm-to", type=float, default=None)
    # border analysis
    ap.add_argument("--borders", default=None, metavar="HOME_COUNTRY", help="also run the border I/N analysis")
    ap.add_argument("--te", type=float, default=None, help="victim Te (K) - needed with --borders")
    ap.add_argument("--b", type=float, default=None, help="reference bandwidth B (Hz) - needed with --borders")
    # output
    ap.add_argument("--csv", default=None, help="write the Step 5 diagnostics CSV here")
    ap.add_argument("--verbose-gis", action="store_true",
                    help="show the (very long) core.path_composition log lines")
    return ap


def run_step5(args, ap) -> dict:
    """Everything up to and including run_coordination(); returns the context other tools reuse."""

    f = args.freq
    gx = args.gx if args.gx is not None else args.gr

    # ---- horizon profile (same call the app's "Compute horizon profile" button makes) ----
    horizon = None
    altitude = 0.0
    if args.db:
        print("[horizon] note: --db is obsolete and ignored - the horizon is now computed from the DEM "
              "at the exact station")
    if args.no_horizon:
        print("[horizon] --no-horizon: manual eps_h=%.3f dh=%.2f at azimuths 0..355 step 5" % (args.eps_h, args.dh))
    else:
        dem = os.path.abspath(args.dem) if args.dem else resolve_dem_path(None)
        if not os.path.isfile(dem):
            print(f"[horizon] ERROR: DEM not found: {dem}\n"
                  f"          (relative paths are resolved from the folder you run the command in, "
                  f"not from the script; use --dem FILE, or --no-horizon for manual eps_h / dh)")
            return 2
        try:
            horizon = s5._query_horizon(args.lat, args.lon, dem, antenna_height_m=args.antenna_height,
                                        k_factor=args.k_factor or None)
        except (ValueError, FileNotFoundError) as ex:
            print(f"[horizon] ERROR: {ex}")
            return 2
        altitude = float(horizon.get("station_alt") or 0.0)
        miss = horizon.get("no_data_azimuths") or []
        print(f"[horizon] computed at the station from {dem}: alt={altitude:.1f} m, "
              f"{len(horizon['profile'])} azimuths"
              + (f", antenna {args.antenna_height:g} m" if args.antenna_height else "")
              + (f", k={args.k_factor:g}" if args.k_factor else "")
              + (f", NO DATA on {len(miss)} azimuth(s): manual eps_h/dh used there" if miss else ""))

    # ---- radio-climatic zone ----
    zone, dc = args.zone, args.dc
    if zone is None and f < 60.0:
        z = s5._detect_radio_climatic_zone(args.lat, args.lon, altitude)
        zone = z["zone"]
        dc = z["dc"] if z.get("dc") is not None else dc
        print(f"[zone] auto-detected {zone} ({z.get('name')}), dc={dc}")
    if zone is None:
        zone = "B"

    # ---- Gt geometry ----
    geometry = None
    gt_scalar = args.gt if args.gt is not None else 0.0
    sat_el = args.elev
    if args.gt is None:
        if args.sat_lon is None and not args.sector:
            ap.error("give --sat-lon (and --diameter or --gmax/--d-over-lambda), or a manual --gt")
        dl, gmax = args.d_over_lambda, args.gmax
        if dl is None and args.diameter:
            dl = args.diameter / (0.299792458 / f)
        if gmax is None and dl:
            gmax = calculations.gmax_from_d_over_lambda(dl)
        if dl is None and gmax is not None:
            dl = calculations.d_over_lambda_from_gmax(gmax)
        if dl is None or gmax is None:
            ap.error("need --diameter, or --gmax / --d-over-lambda")
        delta0 = (args.sat_lon if args.sat_lon is not None else args.lon) - args.lon
        geometry = {"mode": s5.MODE_CASE1, "zeta": args.lat, "delta0": delta0, "i": 0.0,
                    "K": args.K, "gmax": gmax, "d_over_lambda": dl, "is_max": 0.0, "step": 1.0,
                    "pattern": args.pattern}
        if args.sector:
            if len(args.sector) not in (2, 4):
                ap.error("--sector needs FR TO or FR TO EL_MIN EL_MAX")
            sc = {"fr": args.sector[0], "to": args.sector[1],
                  "el_min": args.sector[2] if len(args.sector) == 4 else 0.0,
                  "el_max": args.sector[3] if len(args.sector) == 4 else 90.0}
            geometry["sector"] = sc
            print(f"[Gt] OPERATING SECTOR {sc['fr']}..{sc['to']} deg, elevation {sc['el_min']}..{sc['el_max']}: "
                  f"Gmax={gmax:.2f} dBi inside, Eq. 97 off-axis outside (D/lambda={dl:.1f})")
        sat_az, sat_el_calc = calculations.satellite_azimuth_elevation(args.lat, delta0, 0.0, args.K)
        sat_el = sat_el if sat_el is not None else sat_el_calc
        gt_scalar = gmax
        print(f"[Gt] satellite az={sat_az:.1f} el={sat_el_calc:.1f}  D/lambda={dl:.1f}  Gmax={gmax:.2f} dBi")
    else:
        print(f"[Gt] MANUAL Gt={args.gt:.2f} dBi -> the same value at every azimuth (circular contour)")
    if sat_el is None:
        sat_el = 0.0

    params = {
        "latitude": args.lat, "longitude": args.lon, "altitude": altitude,
        "frequency_GHz": f, "p_percent": args.p, "is_transmitter": not args.rx,
        "zone": zone, "N0": 0.0,
        "eps_h": args.eps_h, "dh": args.dh,
        "dtm": args.dtm, "dlm": args.dlm, "dc": dc, "land_fraction": args.land_fraction,
        "step": args.step, "use_gis_path": bool(args.use_gis),
        "inland_threshold_km": args.inland_threshold,
        "beta_e": None, "dmin": None, "dmax1": pc.dmax1(f, zone, args.p) if f <= 60 else None,
        "horizon_profile": horizon,
        "rain_zone": args.rain_zone, "elevation_angle": sat_el, "gx": gx,
        "azm_fr": args.azm_fr, "azm_to": args.azm_to,
    }

    # ---- the calculation (mode 1 per azimuth + mode 2 + combined contour) ----
    pt, gr, pr_p = args.pt, args.gr, args.pr_p
    if args.lb_override is not None:
        # Lb(p) = Pt + Gt + Gr - Pr(p). Pick Pt so that the first azimuth gives the override, and
        # drop the geometry so that Gt is the fixed scalar (this isolates Annex 1).
        geometry, gt_scalar = None, 0.0
        pt = args.lb_override - gt_scalar - gr + pr_p
        print(f"[override] Lb(p) = {args.lb_override} dB at every azimuth")
    import contextlib
    import io
    import logging
    if args.verbose_gis:
        out = s5.run_coordination(params, pt, gt_scalar, gr, pr_p, geometry)
    else:
        logging.disable(logging.INFO)
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                out = s5.run_coordination(params, pt, gt_scalar, gr, pr_p, geometry)
        finally:
            logging.disable(logging.NOTSET)
    return {"args": args, "ap": ap, "params": params, "out": out, "pt": pt, "gt": gt_scalar,
            "gr": gr, "pr_p": pr_p, "gx": gx, "geometry": geometry, "sat_el": sat_el}


def print_step5(ctx: dict) -> None:
    args, out = ctx["args"], ctx["out"]
    diag = out["diag"]

    print("\n--- mode 1: per azimuth ---")
    print("  az   eps_h    dh    phi      Gt      Lb(p)   dtm    dlm     dc     Ah    km   term")
    for d in diag:
        print(f"{d['azimuth']:4d} {_fmt(d['eps_h'],3,7)} {_fmt(d['dh'],2,5)} {_fmt(d['phi'],1,6)} "
              f"{_fmt(d['gt'],2,7)} {_fmt(d['lb_p'],2,8)} {_fmt(d['dtm'],0,6)} {_fmt(d['dlm'],0,6)} "
              f"{_fmt(d['dc'],0,6)} {_fmt(d['ah'],2,6)} {_fmt(d['km'],1,6)}  {d['terminated_by']}")
    gts = [d["gt"] for d in diag if d.get("gt") is not None]
    kms = [d["km"] for d in diag]
    if gts:
        print(f"\nGt min/max over azimuths: {min(gts):.2f} / {max(gts):.2f} dBi"
              + ("   <-- flat: no teardrop, contour shape comes only from terrain/path" if max(gts) - min(gts) < 0.5 else ""))
    if kms:
        print(f"mode 1 distance min/max: {min(kms):.1f} / {max(kms):.1f} km")
    for az, msg in out["errors"]:
        print(f"  ERROR az {az}: {msg}")
    pcinfo = out.get("path_composition") or {}
    print(f"path composition: {pcinfo.get('mode')}" + (f"  ({pcinfo['error']})" if pcinfo.get("error") else ""))

    m2 = out["mode2"]
    if m2:
        print(f"mode 2: dr = {m2['dr_km']:.1f} km (dmax2 {m2['dmax2']:.0f}, stopped by {m2['terminated_by'].split(' (')[0]})")
    else:
        print(f"mode 2: not computed - {out['mode2_error']}")
    if out["final_contour"]:
        fk = [k for _a, k in out["final_contour"]]
        n_floor = sum(1 for (_a, k1), k in zip(out["profile"], fk) if k > k1 + 1e-9)
        print(f"combined max(mode1, mode2): min {min(fk):.1f}  max {max(fk):.1f} km  "
              f"({n_floor} of {len(fk)} azimuths are set by mode 2)")

    if args.csv:
        with open(args.csv, "wb") as fh:
            fh.write(s5.diag_to_csv(diag))
        print(f"\nCSV written: {os.path.abspath(args.csv)}")



def main() -> int:
    ap = build_parser()
    args = ap.parse_args()
    ctx = run_step5(args, ap)
    print_step5(ctx)
    out, params, pt, gt_scalar, gr, pr_p, gx = (ctx[k] for k in ("out", "params", "pt", "gt", "gr", "pr_p", "gx"))
    diag = out["diag"]
    # ---- optional border I/N table (what the right pane does; use debug_step8.py for the full Step 8) ----
    if args.borders:
        if args.te is None or args.b is None:
            ap.error("--borders needs --te and --b")
        from ui import right_pane as rp
        contour = out["final_contour"] or out["profile"]
        azs = [a for a, _k in contour]
        border_km, warn = rp._find_borders(args.lat, args.lon, azs, args.borders, {})
        if warn:
            print("[borders] WARNING:", warn)
        limit = pc.calculate_IN_ratio(pr_p, args.te, args.b)["IN_ratio_dB"]
        gt_by_az = {float(d["azimuth"]): d["gt"] for d in diag if d.get("gt") is not None}
        path_by_az = {float(d["azimuth"]): {k: d.get(k) for k in ("dtm", "dlm", "dc", "eps_h", "dh")} for d in diag}
        rows = rp._analyze_rows(params, contour, border_km, gt_by_az, gt_scalar, pt, gx,
                                args.te, args.b, limit, {"enabled": False}, path_by_az)
        print(f"\n--- border analysis (limit I/N = {limit:.2f} dB) ---")
        print("  az  required  border   I/N     status")
        nf = 0
        for r in rows:
            st = rp.row_status(r)
            nf += st == "FAIL"
            inr = (r.get("in_result") or {}).get("IN_ratio_dB")
            print(f"{int(r['azimuth_deg']):4d} {_fmt(r['required_km'],1,8)} {_fmt(r['border_km'],1,7)} "
                  f"{_fmt(inr,2,7)}  {st}")
        print(f"FAIL azimuths: {nf} of {len(rows)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())