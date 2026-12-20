"""
debug_report.py - the same numbers run_step5_headless.py / debug_step8.py print, written by the
DESKTOP APP itself every time it calculates, so a surprising result can be explained from the log.

Two reports, both written to  %LOCALAPPDATA%\\InterferenceCalculator\\logs\\  AND to app.log:

  last_step5_debug.txt   every Step 5 run (one block per frequency): all inputs the calculation really
                         used (zone, horizon DB, Pt after bandwidth correction, Gt geometry / sector,
                         Gr, Pr(p), Gx, rain zone ...) and the per-azimuth table.
  last_step9_debug.txt   every "Analyze borders": Te, B, N, I/N limit, Pt / Gx used, and per azimuth
                         required km, border km, Gt, I/N, margin, status, diffraction.

Nothing here changes a result. Every public function swallows its own errors (a failing report must
never break a calculation) and returns the path of the file it wrote (or None).
"""
from __future__ import annotations

import datetime
import logging
import math
from typing import Any, Callable, Dict, List, Optional

_log = logging.getLogger(__name__)

STEP5_FILE = "last_step5_debug.txt"
STEP9_FILE = "last_step9_debug.txt"


# ------------------------------------------------------------------------------------------------
def _n(v: Any, nd: int = 2, w: int = 8) -> str:
    if v is None:
        return " " * (w - 1) + "-"
    if isinstance(v, bool):
        return str(v).rjust(w)
    if isinstance(v, (int, float)):
        if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
            return str(v).rjust(w)
        return f"{v:{w}.{nd}f}"
    return str(v).rjust(w)


def _g(d: Any, key: str, default: Any = None) -> Any:
    return d.get(key, default) if isinstance(d, dict) else default


def _write(filename: str, text: str, append_key: Optional[str] = None) -> Optional[str]:
    try:
        from core.app_paths import get_user_data_dir
        path = get_user_data_dir("logs") / filename
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        return str(path)
    except Exception:  # noqa: BLE001
        _log.exception("could not write %s", filename)
        return None


def _to_app_log(title: str, text: str) -> None:
    # One INFO record per report; the app's RotatingFileHandler keeps the multi-line text intact.
    _log.info("%s\n%s", title, text)


# ------------------------------------------------------------------------------------------------
# STEP 5
# ------------------------------------------------------------------------------------------------
def format_step5_block(entry: Dict[str, Any], out: Dict[str, Any]) -> str:
    """Text report for ONE frequency: ``entry`` is a build_frequency_plan() entry, ``out`` what
    run_coordination() returned."""
    p = entry.get("params") or {}
    geom = entry.get("geometry")
    hz = p.get("horizon_profile")
    diag: List[Dict[str, Any]] = out.get("diag") or []
    L: List[str] = []
    add = L.append

    add("=" * 100)
    add(f"STEP 5 - {entry.get('frequency_ghz'):.4f} GHz  direction={entry.get('direction')}  "
        f"base_frequency={entry.get('is_base')}")
    add("=" * 100)

    # ---- inputs -----------------------------------------------------------------------------
    add("INPUTS ACTUALLY USED")
    add(f"  station            lat {p.get('latitude')}  lon {p.get('longitude')}  altitude {p.get('altitude')} m")
    add(f"  p (time %)         {p.get('p_percent')}      is_transmitter {p.get('is_transmitter')}")
    add(f"  p source           {p.get('p_source')}")
    _v = entry.get("victim") or {}
    if _v:
        add(f"  victim table row   {_v.get('table')}, {_v.get('band')}, modulation {_v.get('modulation')}   "
            f"(row p {_v.get('p')} %)")
    for _pw in p.get("p_warnings") or []:
        add(f"  p WARNING          {_pw}")
    add(f"  radio-climatic zone {p.get('zone')}   dc {p.get('dc')}   dtm {p.get('dtm')}   dlm {p.get('dlm')}   "
        f"N0 {p.get('N0')}   use_gis_path {p.get('use_gis_path')}")
    add(f"  dmin {p.get('dmin')}   dmax1 {p.get('dmax1')}   step {p.get('step')} km")
    add(f"  mode 2             rain_zone {p.get('rain_zone')}   elevation {p.get('elevation_angle')}   Gx {p.get('gx')}")
    if isinstance(hz, dict):
        if hz.get("source") == "dem":
            k = hz.get("k_factor")
            add(f"  horizon profile    computed at the station from the DEM  alt {hz.get('station_alt')} m  "
                f"{len(hz.get('profile') or {})} azimuths  increment {hz.get('azimuth_increment')} deg")
            add(f"  horizon settings   max {hz.get('max_distance_km')} km  step {hz.get('step_km')} km  "
                f"start {hz.get('start_km') or hz.get('step_km')} km  antenna {hz.get('antenna_height_m') or 0} m  "
                f"curvature {'k=%s' % k if k else 'off'}")
            miss = hz.get("no_data_azimuths") or []
            add(f"  horizon DEM file   {hz.get('dem_path', '(not recorded)')}"
                + (f"   NO DATA on {len(miss)} azimuth(s): {miss}" if miss else ""))
        else:   # profile from a project saved with the old precomputed grid DB
            add(f"  horizon profile    grid_id {hz.get('grid_id')}  offset {_g(hz, 'offset_km', 0.0):.2f} km  "
                f"alt {hz.get('station_alt')} m  {len(hz.get('profile') or {})} azimuths  "
                f"increment {hz.get('azimuth_increment')} deg   (LEGACY grid-DB profile - recompute it)")
            add(f"  horizon DB file    {hz.get('db_path', '(path not recorded)')}")
    else:
        add(f"  horizon profile    NONE -> manual eps_h={p.get('eps_h')} dh={p.get('dh')} at every azimuth")
    add("")
    add("  Lb(p) = Pt + Gt + Gr - Pr(p)")
    add(f"  Pt before bandwidth correction {_n(p.get('pt_before_bw_dbw'))} dBW")
    add(f"  interferer BW {p.get('interferer_bandwidth_hz')} Hz   victim ref BW {p.get('victim_bandwidth_hz')} Hz "
        f"({p.get('victim_bw_source')})")
    add(f"  bandwidth correction applied   {p.get('bw_reduction_db')} dB   (raw factor {p.get('bw_factor_db')})")
    add(f"  Pt USED                        {_n(entry.get('pt'))} dBW")
    add(f"  Gt scalar (Step 1 / Gmax)      {_n(entry.get('gt'))} dBi")
    add(f"  Gr                             {_n(entry.get('gr'))} dBi")
    add(f"  Pr(p)                          {_n(entry.get('pr_p'))} dBW")
    if geom:
        add(f"  Gt geometry: mode={geom.get('mode')}  Gmax={_n(geom.get('gmax'))}  D/lambda={_n(geom.get('d_over_lambda'))}  "
            f"diameter={geom.get('diameter')}  zeta={geom.get('zeta')}  delta0={geom.get('delta0')}")
        sc = geom.get("sector")
        if sc:
            add(f"  Gt SECTOR MODE: {sc.get('fr')} -> {sc.get('to')} deg, elevation {sc.get('el_min')}..{sc.get('el_max')}  "
                f"(Gmax inside, Eq. 97 outside)")
        else:
            add("  Gt SECTOR MODE: OFF -> Gt follows the satellite-pointing geometry (Eq. 84-97)")
            if p.get("azm_fr") is not None and p.get("azm_to") is not None:
                add(f"  !! the ITU filing has an operating sector {p.get('azm_fr')} -> {p.get('azm_to')} deg but "
                    f"it is NOT used for Gt. Tick 'Use operating sector' in the Step 1 Gt calculator.")
    else:
        add("  Gt geometry: NONE (manual Gt) -> the same Gt at every azimuth (circular contour)")
    for note in entry.get("notes") or []:
        add(f"  note: {note}")

    # ---- per azimuth ------------------------------------------------------------------------
    add("")
    add("MODE 1 PER AZIMUTH")
    add("   az    eps_h     dh     phi      Gt    Lb(p)    dtm    dlm     dc      Ah      km  insec  term")
    for d in diag:
        add(f"{int(d['azimuth']):5d} {_n(d.get('eps_h'), 3, 8)} {_n(d.get('dh'), 2, 6)} {_n(d.get('phi'), 1, 7)} "
            f"{_n(d.get('gt'), 2, 7)} {_n(d.get('lb_p'), 2, 8)} {_n(d.get('dtm'), 0, 6)} {_n(d.get('dlm'), 0, 6)} "
            f"{_n(d.get('dc'), 0, 6)} {_n(d.get('ah'), 2, 7)} {_n(d.get('km'), 1, 7)}  "
            f"{str(d.get('in_sector')):>5}  {d.get('terminated_by')}")

    # ---- summary ----------------------------------------------------------------------------
    add("")
    add("SUMMARY")
    gts = [d["gt"] for d in diag if d.get("gt") is not None]
    kms = [d["km"] for d in diag if d.get("km") is not None]
    if gts:
        flat = "   <-- FLAT: no per-azimuth Gt, contour shape comes only from terrain/path" \
            if max(gts) - min(gts) < 0.5 else ""
        add(f"  Gt min / max over azimuths   {min(gts):.2f} / {max(gts):.2f} dBi{flat}")
    if kms:
        capped = sum(1 for d in diag if str(d.get("terminated_by", "")).startswith("max_distance"))
        add(f"  mode 1 distance min / max    {min(kms):.1f} / {max(kms):.1f} km   "
            f"({capped} of {len(diag)} azimuths stopped at the distance cap dmax)")
    pcinfo = out.get("path_composition") or {}
    add(f"  path composition             {pcinfo.get('mode')}" + (f"  ERROR: {pcinfo['error']}" if pcinfo.get("error") else ""))
    m2 = out.get("mode2")
    if m2:
        add(f"  mode 2                       dr = {m2['dr_km']:.1f} km  (dmax2 {m2.get('dmax2')}, "
            f"stopped by {str(m2.get('terminated_by')).split(' (')[0]})")
    else:
        add(f"  mode 2                       not computed - {out.get('mode2_error')}")
    fc = out.get("final_contour")
    if fc:
        fk = [k for _a, k in fc]
        n_floor = sum(1 for (_a, k1), k in zip(out.get("profile") or [], fk) if k > k1 + 1e-9)
        add(f"  combined max(mode1, mode2)   min {min(fk):.1f}  max {max(fk):.1f} km  "
            f"({n_floor} of {len(fk)} azimuths are RAISED by mode 2)")
        if n_floor and m2:
            add(f"  !! mode 2 sets a floor of {m2['dr_km']:.1f} km on {n_floor} azimuth(s): those required "
                f"distances do not come from the mode 1 / Gt calculation.")
    for az, msg in out.get("errors") or []:
        add(f"  ERROR az {az}: {msg}")
    add("")
    return "\n".join(L)


def log_step5_report(plan_results: List[Dict[str, Any]]) -> Optional[str]:
    """``plan_results`` = [{"entry": plan entry, "out": run_coordination output}, ...] (all
    frequencies of one 'Calculate'). Writes last_step5_debug.txt and app.log."""
    try:
        stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        blocks = [f"Step 5 debug report - {stamp}\n"]
        for r in plan_results:
            blocks.append(format_step5_block(r["entry"], r["out"]))
        text = "\n".join(blocks)
        _to_app_log("STEP 5 DEBUG REPORT", text)
        return _write(STEP5_FILE, text)
    except Exception:  # noqa: BLE001
        _log.exception("step 5 debug report failed")
        return None


# ------------------------------------------------------------------------------------------------
# STEP 9 (border I/N)
# ------------------------------------------------------------------------------------------------
def format_step9_block(job: Dict[str, Any], rows: List[Dict[str, Any]], home_country: str,
                       warning: Optional[str], status_fn: Callable[[Dict[str, Any]], str],
                       label: str = "") -> str:
    p = job.get("params") or {}
    L: List[str] = []
    add = L.append
    add("=" * 100)
    add(f"STEP 9 BORDER ANALYSIS {label} - {p.get('frequency_GHz')} GHz, home country = {home_country}")
    add("=" * 100)
    limit = job.get("limit")
    te, b, pr_p = job.get("te"), job.get("b"), job.get("pr_p")
    add(f"  I/N limit            {_n(limit)} dB    (= Pr(p) - N,  Te = {te} K,  B = {b} Hz)")
    add(f"  Pt used              {_n(job.get('pt'))} dBW     Gx used {_n(job.get('gx'))} dBi    "
        f"Gt default {job.get('gt_default')}")
    add(f"  zone {p.get('zone')}   p {p.get('p_percent')} % ({p.get('p_source')})   N0 {p.get('N0')}   is_transmitter {p.get('is_transmitter')}")
    add(f"  diffraction recheck  {job.get('diff_cfg')}")
    if warning:
        add(f"  !! border lookup WARNING: {warning}")
    add("")
    add("   az  required  border  overlap     Gt    I/N  margin  mech        Ah   L_path  diffr  adjI/N  earthLoss  status")
    counts: Dict[str, int] = {}
    worst = None
    for r in rows:
        inr = r.get("in_result") or {}
        dr = r.get("diffraction_result") or {}
        st = status_fn(r)
        counts[st] = counts.get(st, 0) + 1
        in_db = inr.get("IN_ratio_dB")
        margin = (in_db - limit) if (in_db is not None and limit is not None) else None
        if in_db is not None and st.startswith("FAIL") and (worst is None or in_db > worst[0]):
            worst = (in_db, r)
        add(f"{int(r['azimuth_deg']):5d} {_n(r.get('required_km'), 1, 9)} {_n(r.get('border_km'), 1, 7)} "
            f"{str(r.get('overlap')):>7} {_n(r.get('Gt_alpha_dBi'), 1, 6)} {_n(in_db, 1, 6)} {_n(margin, 1, 7)}  "
            f"{str(inr.get('mechanism') or inr.get('error') or '-')[:10]:<10} {_n(inr.get('Ah'), 1, 5)} "
            f"{_n(inr.get('L_path_dB'), 1, 7)} {_n(dr.get('diffraction_loss_dB'), 1, 6)} "
            f"{_n(dr.get('adjusted_IN_ratio_dB'), 1, 7)} {_n(r.get('spherical_earth_loss_db'), 1, 9)}  {st}")
    add("")
    add("SUMMARY  " + ", ".join(f"{k}: {v}" for k, v in sorted(counts.items())) + f"   (total {len(rows)})")
    if worst:
        r = worst[1]
        inr = r.get("in_result") or {}
        add(f"  worst FAIL: az {r['azimuth_deg']:g}  border {r.get('border_km'):.1f} km, required "
            f"{r.get('required_km'):.1f} km, I/N {worst[0]:.1f} dB (limit {limit:.1f}) "
            f"= Pt {job.get('pt'):.1f} + Gt {r.get('Gt_alpha_dBi'):.1f} + Gx {job.get('gx'):.1f} "
            f"- L_path {inr.get('L_path_dB', float('nan')):.1f} - N {inr.get('N_dBW', float('nan')):.1f}")
    add("")
    return "\n".join(L)


def log_step9_report(jobs: List[Dict[str, Any]], results: Dict[int, Dict[str, Any]], home_country: str,
                     status_fn: Callable[[Dict[str, Any]], str]) -> Optional[str]:
    try:
        stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        blocks = [f"Step 9 debug report - {stamp}\n"]
        for j in jobs:
            res = results.get(j["idx"]) or {}
            blocks.append(format_step9_block(j, res.get("rows") or [], home_country, res.get("warning"),
                                             status_fn, label=f"#{j['idx'] + 1}"))
        text = "\n".join(blocks)
        _to_app_log("STEP 9 DEBUG REPORT", text)
        return _write(STEP9_FILE, text)
    except Exception:  # noqa: BLE001
        _log.exception("step 9 debug report failed")
        return None