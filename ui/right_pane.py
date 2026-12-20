"""
Right Pane (Phase 6, split view in Part 4): results - border I/N table, affected
administrations, mitigation. The polar contour plot and the Mode 1 / Mode 2 distances are
shown in Step 5 (left pane), not here.

Public entry point
------------------
``build_right_pane(state, on_map_refresh=None) -> refresh_all``
    Builds three refreshable sections (each wrapped in ``@ui.refreshable``):

    * ``results_grid``     - one cell per selected frequency, laid out by
                             ``middle_pane.build_split_layout`` (1: single column, 2: two
                             columns, 3+: a grid). Each cell holds that frequency's
                             - per-azimuth Azimuth / Required / Border / I/N / Status table,
                               rows tinted green (PASS) or red (FAIL).
    * ``analysis_panel``   - I/N limit, home country, terrain-diffraction options and the
                             "Analyze borders" button (the NiceGUI port of Streamlit Step 7).
                             One press analyzes EVERY selected frequency that has a contour,
                             each with its own Pt / Gt / Gx / Pr(p) / limit, and stores the rows
                             in ``FrequencyResults.border_rows``.
    * ``mitigation_panel`` - only when some azimuth FAILs: sliders for Pt, satellite
                             longitude and antenna diameter. Mitigation acts on the ACTIVE
                             frequency only (Step 8 re-runs with the saved parameters).

Why the sections refresh by themselves
--------------------------------------
NiceGUI refreshables do not notice state changes on their own, so a light poll
(``ui.timer``) compares a signature of the relevant ``AppState`` fields and refreshes
every section when it changes. The Step 5 pane therefore needs no edits. The poll never
rebuilds the map; the map is rebuilt through ``on_map_refresh`` (the callable returned by
``build_middle_pane``) after "Analyze borders" and after a mitigation.

Mitigation
----------
While a slider is dragged only a cheap preview for the worst azimuth is updated
(same maths as the Streamlit panel). When a slider is RELEASED the mitigation is committed
and everything is recomputed in a worker thread:

    new Pt / satellite longitude / diameter  ->  Mode 1 + Mode 2 (``run_coordination``)
    -> combined contour -> I/N at the already-known border distances (no border re-download)
    -> table, plot and map refresh.

The commit is all-or-nothing: ``wizard_results.pt``, ``wizard_results.gt_geometry``,
``step1.sat_lon`` and ``border.applied_*`` are only changed if the recompute succeeded.
The slider ranges are fixed when the analysis is run, so they do not shift after a commit.

There is no ``state.mitigation``; the mitigation values live in
``state.border.applied_pt / applied_sat_lon / applied_diameter`` (see ui/state.py).
"""
from __future__ import annotations

import asyncio
import inspect
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from nicegui import run, ui

from core import border_export as bx
from core import calculations
from core import propagation_calculator as pc
from ui.left_pane import _f, _section_title
from ui.middle_pane import (
    border_rows_for,
    build_split_layout,
    effective_frequencies,
    frequency_label,
    result_for_frequency,
)
from ui.state import AppState, FrequencyResults, normalize_dem_path, resolve_dem_path
from ui.step5_pane import (
    GT_NOT_FILED_NOTE,
    export_button,
    gt_mode_banner,
    _format_bandwidth,
    _gt_at_azimuth,
    _profile_dh,
    bandwidth_mismatch_factor_db,
    combine_with_mode2,
    params_for_frequency,
    run_coordination,
)

try:  # border-distance lookup (Natural Earth download) - optional, manual km is the fallback
    from core import country_borders as borders
except ImportError:  # pragma: no cover
    borders = None

try:  # DEM sampling / validation for the terrain-diffraction recheck (deps are optional inside)
    from core import terrain_diffraction as td
except ImportError:  # pragma: no cover
    td = None

try:  # geodesic forward calc, only needed for the terrain-diffraction recheck
    from pyproj import Geod
    _GEOD = Geod(ellps="WGS84")
except ImportError:  # pragma: no cover
    _GEOD = None

MaybeAwaitable = Optional[Callable[[], Any]]

# Table columns (name = row key). Row tint comes from the hidden "_bg" field.
TABLE_COLUMNS = [
    {"name": "azimuth", "label": "Azimuth (°)", "field": "azimuth", "align": "right", "sortable": True},
    {"name": "required", "label": "Required dist (km)", "field": "required", "align": "right"},
    {"name": "border", "label": "Border dist (km)", "field": "border", "align": "right"},
    {"name": "in_ratio", "label": "I/N (dB)", "field": "in_ratio", "align": "right"},
    {"name": "los_horizon", "label": "LOS Horizon (km)", "field": "los_horizon", "align": "right"},
    {"name": "sph_earth_loss", "label": "Earth Curve Loss (dB)", "field": "sph_earth_loss", "align": "right"},
    {"name": "status", "label": "Status", "field": "status", "align": "left"},
]
TABLE_ROW_SLOT = r"""
<q-tr :props="props" :style="{ background: props.row._bg }">
  <q-td v-for="col in props.cols" :key="col.name" :props="props">{{ col.value }}</q-td>
</q-tr>
"""
# Same tint mechanism for the Physical Reality Diagnostics table, driven by "_phys_bg".
# PHYS_ROW_SLOT = r"""
# <q-tr :props="props" :style="{ background: props.row._phys_bg }">
#   <q-td v-for="col in props.cols" :key="col.name" :props="props">{{ col.value }}</q-td>
# </q-tr>
# """
# PHYS_TABLE_COLUMNS = [
#     {"name": "azimuth", "label": "Az (°)", "field": "azimuth", "align": "right"},
#     {"name": "border", "label": "Border (km)", "field": "border", "align": "right"},
#     {"name": "reg_in", "label": "Regulatory I/N (dB)", "field": "reg_in", "align": "right"},
#     {"name": "earth_loss", "label": "Earth Curve Loss (dB)", "field": "earth_loss", "align": "right"},
#     {"name": "phys_in", "label": "Physical I/N (dB)", "field": "phys_in", "align": "right"},
#     {"name": "phys_status", "label": "Physical Status", "field": "phys_status", "align": "left"},
# ]
# PHYS_PASS = "PASS (blocked by Earth)"
# PHYS_FAIL = "STILL FAIL"
# PHYS_NA = "N/A"
# DEM diagnostics table (one line per azimuth that went through the diffraction recheck).
DEM_DIAG_COLUMNS = [
    {"name": "azimuth", "label": "Az (°)", "field": "azimuth", "align": "right"},
    {"name": "border", "label": "Border (km)", "field": "border", "align": "right"},
    {"name": "coverage", "label": "DEM samples valid/total", "field": "coverage", "align": "right"},
    {"name": "spacing", "label": "Spacing (km)", "field": "spacing", "align": "right"},
    {"name": "max_elev", "label": "Highest terrain (m @ km)", "field": "max_elev", "align": "right"},
    {"name": "nu", "label": "Knife-edge ν", "field": "nu", "align": "right"},
    {"name": "h", "label": "h above LoS (m)", "field": "h", "align": "right"},
    {"name": "d1", "label": "Edge at d1 (km)", "field": "d1", "align": "right"},
    {"name": "bulge", "label": "Earth bulge (m)", "field": "bulge", "align": "right"},
    {"name": "loss", "label": "Diffraction loss (dB)", "field": "loss", "align": "right"},
    {"name": "status", "label": "Status", "field": "status", "align": "left"},
]

# Notices shown in the right pane.
NOTICE_FAIL_MEANING = (
    "A FAIL means the coordination contour reaches the border. This is expected by construction: "
    "the I/N limit and the contour both derive from Pr(p), so a border inside the contour fails "
    "automatically. Only the terrain-diffraction recheck (ITU-R P.526) or a mitigation below can "
    "change it."
)
NOTICE_AFFECTED = (
    "An administration is listed when at least one azimuth still FAILs at its border: the coordination "
    "contour reaches that country's border and the I/N there is above the limit, after the optional "
    "DEM terrain-diffraction recheck. An administration whose every FAIL azimuth becomes “PASS "
    "(diffraction)” is not listed as affected but is named separately as cleared. Only the first "
    "foreign border crossed along each azimuth is checked (a country behind another one on the "
    "same azimuth is not listed), using the approximate 110 m Natural Earth borders."
)
AFFECTED_COLUMNS = [
    {"name": "administration", "label": "Administration", "field": "administration", "align": "left"},
    {"name": "azimuths", "label": "Azimuths (°)", "field": "azimuths", "align": "left"},
    {"name": "n_azimuths", "label": "FAIL azimuths", "field": "n_azimuths", "align": "right"},
    {"name": "nearest", "label": "Nearest border (km)", "field": "nearest", "align": "right"},
    {"name": "excess", "label": "Worst I/N over limit (dB)", "field": "excess", "align": "right"},
    {"name": "still", "label": "Still FAIL after DEM recheck", "field": "still", "align": "right"},
    {"name": "frequencies", "label": "Frequencies", "field": "frequencies", "align": "left"},
]

BG_PASS = "rgba(76, 175, 80, 0.22)"
BG_FAIL = "rgba(244, 67, 54, 0.22)"

# Explanation shown just above the "I/N at the border" table (information only).
STATUS_GUIDE_TITLE = "What the Status column means"
STATUS_GUIDE = [
    ("FAIL", BG_FAIL,
     "Our signal reaches the border at this azimuth and the I/N there is above the limit."),
    ("PASS", BG_PASS,
     "Our signal reaches the border physically, but it is lost on the way (for “PASS (diffraction)”: "
     "because of terrain diffraction), so the I/N at the border is within the limit."),
    ("No overlap", "",
     "Our signal does not reach the border at this azimuth: the contour ends before it."),
]
# STATUS_GUIDE_NOTE = (
#     "“PASS (diffraction)” is informational only: the terrain-diffraction recheck (ITU-R P.526 "
#     "knife-edge on a DEM) is not an ITU coordination method, since RR Appendix 7 counts local "
#     "terrain only through Ah. It does not mean that no coordination is needed."
# )

# Nominal diameter used to back out an implied wavelength when the Gt geometry recorded none
# (same fallback as the Streamlit mitigation panel).
FALLBACK_DIAMETER_M = 3.0


# ===========================================================================
# Pure helpers (no UI; the worker-thread ones touch no AppState either)
# ===========================================================================
def combine_contours(profile: Optional[List[Tuple[float, float]]],
                     mode2: Optional[Dict[str, Any]]) -> Optional[List[Tuple[float, float]]]:
    """AP7 S1.6: required distance per azimuth = max(d1, d2) where d1 is the mode 1 distance and
    d2(theta) = delta_d*cos(phi) + sqrt(dr^2 - (delta_d*sin(phi))^2), phi = theta - az_s, is the
    distance to the mode 2 circle: radius dr, CENTRED delta_d km from the station towards the
    satellite azimuth az_s (kept in the mode 2 result; see step5_pane.mode2_azimuth_distance).
    Without az_s (manual Gt etc.) the circle is concentric (d2 = dr) and the mode 2 result's
    ``geometry_warning`` says so. None when either input is missing."""
    return combine_with_mode2(profile, mode2)


def sync_combined_contour(state: AppState) -> None:
    """Keep ``results.final_contour_result`` equal to the combined contour. Assigns only on a
    real change, so callers (and the change-detection poll) see a stable object."""
    new = combine_contours(state.results.mode1_profile_result, state.results.mode2_result)
    if new != state.results.final_contour_result:
        state.results.final_contour_result = new
        state.bump_map_version()


def _derived_limit(state: AppState) -> Optional[Dict[str, Any]]:
    """I/N limit = Pr(p) - N with N from the Step 3 Te / B (Streamlit Step 7)."""
    wr = state.wizard_results
    if wr.pr_p is None or wr.final_te is None or wr.final_b is None:
        return None
    return pc.calculate_IN_ratio(wr.pr_p, wr.final_te, wr.final_b)


def _current_limit(state: AppState) -> Optional[float]:
    if state.drafts.get("s8_limit_manual_on"):
        return _f(state.drafts.get("s8_limit_manual"))
    derived = _derived_limit(state)
    return None if derived is None else float(derived["IN_ratio_dB"])


def _missing_inputs(state: AppState) -> List[str]:
    wr = state.wizard_results
    p = state.step5_inputs.ppd_params
    missing = []
    if wr.lb_pt()[0] is None:
        missing.append("Pt of the terrestrial transmitter (Table 8, Step 3)" if wr.lb_pt()[2]
                       else "Pt (Step 2)")
    if wr.gr is None:
        missing.append("Gx / victim antenna gain (Step 3)")
    if wr.pr_p is None:
        missing.append("Pr(p) (Step 3)")
    if wr.final_te is None or wr.final_b is None:
        missing.append("Te and B (Step 3)")
    if not p or p.get("latitude") is None or p.get("longitude") is None:
        missing.append("propagation parameters (Step 5)")
    return missing


def _horizon_at(params: Dict[str, Any], az: float) -> Tuple[float, float]:
    """(eps_h, dh) for an azimuth, resolved exactly as step5_pane.compute_mode1_profile does."""
    horizon = (params.get("horizon_profile") or {}).get("profile") or {}
    entry = horizon.get(int(round(az))) or {}
    eps_h = _f(entry.get("elevation_angle"), _f(params.get("eps_h")))
    dh = _profile_dh(entry) if entry else None
    if dh is None:
        dh = _f(params.get("dh"), 0.5)
    return eps_h, dh


def row_status(row: Dict[str, Any]) -> str:
    """Plain status of one border-analysis row (before any diffraction recheck)."""
    if not row.get("overlap"):
        return "No overlap" if row.get("border_km") is not None else "No border found"
    in_res = row.get("in_result")
    if not in_res or "IN_ratio_dB" not in in_res:
        return "Error"
    return "FAIL" if in_res["IN_ratio_dB"] > row["limit_db"] else "PASS"


def effective_status(row: Dict[str, Any]) -> str:
    """row_status, except that a FAIL turned into a PASS by the ITU-R P.526 diffraction
    recheck shows as 'PASS (diffraction)'. The mitigation panel acts on this status."""
    base = row_status(row)
    diff = row.get("diffraction_result")
    if base == "FAIL" and diff and diff.get("diffraction_available"):
        return "PASS (diffraction)" if diff["adjusted_status"] == "PASS" else "FAIL"
    return base


# def _physical_reality(in_result: Optional[Dict[str, Any]], earth_loss_db: Optional[float],
#                       limit_db: Optional[float]) -> Tuple[Optional[float], str]:
#     """(physical I/N in dB, physical status). Physical I/N = regulatory I/N minus the
#     spherical-Earth diffraction loss. ("N/A" when I/N, earth loss or limit is missing.)
#     Diagnostic only: it never changes the regulatory status."""
#     if (not in_result or "IN_ratio_dB" not in in_result
#             or earth_loss_db is None or limit_db is None):
#         return None, PHYS_NA
#     physical_in_db = in_result["IN_ratio_dB"] - earth_loss_db
#     return physical_in_db, (PHYS_PASS if physical_in_db <= limit_db else PHYS_FAIL)


def _find_borders_with_countries(
        lat: float, lon: float, azimuths: List[float], home_country: str, manual_km: Dict[Any, Any]
) -> Tuple[Dict[float, Optional[float]], Optional[str], Dict[float, Optional[str]]]:
    """(distance to the nearest foreign border per azimuth, warning, name of that foreign country
    per azimuth). Falls back to the user's manual km values (no country names, and the reason as
    the warning) when the border data cannot be loaded."""
    try:
        if borders is None:
            raise ImportError("core.country_borders is not available")
        found = borders.find_border_distances(
            lat=lat, lon=lon, azimuths_deg=azimuths,
            home_country_name=home_country, max_distance_km=2000.0, return_countries=True)
        return ({az: v[0] for az, v in found.items()}, None,
                {az: v[1] for az, v in found.items()})
    except (ImportError, RuntimeError) as e:
        return {az: manual_km.get(az) for az in azimuths}, str(e), {az: None for az in azimuths}


def _find_borders(lat: float, lon: float, azimuths: List[float], home_country: str,
                  manual_km: Dict[Any, Any]) -> Tuple[Dict[float, Optional[float]], Optional[str]]:
    """Distance to the nearest foreign border per azimuth. Falls back to the user's manual
    km values (and returns the reason) when the border data cannot be loaded."""
    km, warning, _countries = _find_borders_with_countries(lat, lon, azimuths, home_country, manual_km)
    return km, warning


def _analyze_rows(params: Dict[str, Any], contour: List[Tuple[float, float]],
                  border_km_by_az: Dict[float, Optional[float]], gt_by_az: Dict[float, float],
                  gt_default: Optional[float], pt: float, gx: float, te: float, b: float,
                  limit: float, diff_cfg: Dict[str, Any],
                  path_by_az: Optional[Dict[float, Dict[str, float]]] = None,
                  country_by_az: Optional[Dict[float, Optional[str]]] = None) -> List[Dict[str, Any]]:
    """I/N at the border for every azimuth whose required distance reaches the border.

    Same rows as Streamlit Step 7 ("limit_db" and "diffraction_result" included, which the
    map overlay needs). Worker-thread safe.
    """
    rows: List[Dict[str, Any]] = []
    lat, lon = params["latitude"], params["longitude"]
    path_by_az = path_by_az or {}
    country_by_az = country_by_az or {}
    n0_val = _f(params.get("N0"), 0.0)
    n0_override = n0_val if n0_val > 0 else None
    for az, required_km in contour:
        border_km = border_km_by_az.get(az)
        gt_alpha = gt_by_az.get(float(az), gt_default)
        overlap = border_km is not None and required_km > border_km
        in_row: Optional[Dict[str, Any]] = None
        diffraction_result: Optional[Dict[str, Any]] = None

        if overlap:
            try:
                if gt_alpha is None:
                    raise ValueError("no Gt available for this azimuth")
                # Per-azimuth values from the Step 5 diagnostics (same ones the contour used);
                # fall back to the global parameters / horizon profile when missing.
                pv = path_by_az.get(float(az)) or {}
                eps_h_fb, dh_fb = _horizon_at(params, az)
                eps_h = pv["eps_h"] if pv.get("eps_h") is not None else eps_h_fb
                dh = pv["dh"] if pv.get("dh") is not None else dh_fb
                dtm_az = pv["dtm"] if pv.get("dtm") is not None else params["dtm"]
                dlm_az = pv["dlm"] if pv.get("dlm") is not None else params.get("dlm", 0.0)
                dc_az = pv["dc"] if pv.get("dc") is not None else params.get("dc", 0.0)
                in_kwargs = dict(
                    Pt=pt, Gt_dBi=gt_alpha, Gx_dBi=gx, Te_K=te, B_Hz=b,
                    distance_km=border_km, frequency_GHz=params["frequency_GHz"],
                    p_percent=params["p_percent"], zone=params["zone"],
                    dtm_km=dtm_az, dlm_km=dlm_az,
                    is_transmitter=params["is_transmitter"], latitude_deg=lat,
                    dc_km=dc_az,
                    horizon_elevation_deg=eps_h, horizon_distance_km=dh,
                    N0_override=n0_override,
                    sea_zone=pv.get("sea_zone"))      # per-azimuth cold-sea override (Caspian > 30 N)
                # Status basis: AP7 S3 Lpred WITH site shielding Ah (same model as the contour).
                in_row = pc.calculate_IN_at_distance(**in_kwargs)

                # ITU-R P.526 terrain-diffraction recheck, FAIL azimuths only.
                if in_row["IN_ratio_dB"] > limit and diff_cfg.get("enabled") and _GEOD is not None:
                    b_lon, b_lat, _ = _GEOD.fwd(lon, lat, az, border_km * 1000.0)
                    # DEM diffraction models the terrain, so use the base loss WITHOUT Ah
                    # to avoid counting the site shielding twice.
                    base_noAh = pc.calculate_IN_at_distance(
                        **in_kwargs, apply_site_shielding=False)["L_path_dB"]
                    calc = pc.calculate_path_loss_with_diffraction(
                        frequency_GHz=params["frequency_GHz"], distance_km=border_km,
                        latitude_deg=lat, es_lat=lat, es_lon=lon,
                        es_height_m=diff_cfg["es_height_m"],
                        target_lat=b_lat, target_lon=b_lon,
                        target_height_m=diff_cfg["target_height_m"],
                        dem_path=diff_cfg["dem_path"],
                        num_points=int(diff_cfg.get("num_points") or 100),
                        base_loss_override_dB=base_noAh)
                    det = calc.get("diffraction_detail") or {}
                    # Compact knife-edge record (no raw profile: rows are autosaved / exported).
                    detail = ({k: det.get(k) for k in ("nu", "h_m", "d1_km", "d2_km", "bulge_m",
                                                      "earth_bulge_applied", "num_points",
                                                      "diagnostics", "obstruction_lat",
                                                      "obstruction_lon")} if det else None)
                    adj_I = pt + gt_alpha + gx - calc["L_path_dB"]
                    adj_IN = adj_I - in_row["N_dBW"]
                    diffraction_result = {
                        "diffraction_available": calc["diffraction_available"],
                        "diffraction_loss_dB": calc["diffraction_loss_dB"],
                        "diffraction_warning": calc["diffraction_warning"],
                        "base_loss_dB": calc["base_loss_dB"],
                        "adjusted_L_path_dB": calc["L_path_dB"],
                        "adjusted_I_dBW": adj_I,
                        "adjusted_IN_ratio_dB": adj_IN,
                        "adjusted_status": "PASS" if adj_IN <= limit else "FAIL",
                        "border_lat": b_lat, "border_lon": b_lon,
                        "detail": detail,
                    }
            except Exception as e:  # noqa: BLE001 - one bad azimuth must not kill the table
                in_row = {"error": str(e)}
        if in_row and "error" not in in_row:
            # Shown later (table columns unchanged for now): mechanism, Ah, A1, A2.
            for k in ("mechanism", "Ah", "A1", "A2"):
                in_row.setdefault(k, None)

        # ADDITIVE DIAGNOSTIC (ITU-R P.526-16 S3.2): smooth spherical-Earth diffraction at the
        # border. Does not feed into I/N, status or the regulatory contour.
        spherical_earth_loss_db: Optional[float] = None
        los_horizon_km: Optional[float] = None
        if border_km is not None and border_km > 0:
            try:
                diff_result = pc.calculate_spherical_earth_diffraction(
                    distance_km=border_km,
                    frequency_ghz=params["frequency_GHz"],
                    h1_m=diff_cfg["es_height_m"],
                    h2_m=diff_cfg["target_height_m"],
                )
                spherical_earth_loss_db = diff_result["loss_db"]
                los_horizon_km = diff_result["d_los_km"]
            except Exception:  # noqa: BLE001 - diagnostic must never break the table
                pass

        row = {
            "azimuth_deg": az, "required_km": required_km, "border_km": border_km,
            "border_country": country_by_az.get(az),       # foreign country at that border
            "overlap": overlap, "Gt_alpha_dBi": gt_alpha, "in_result": in_row,
            "limit_db": limit, "diffraction_result": diffraction_result,
        }
        row["spherical_earth_loss_db"] = spherical_earth_loss_db
        row["los_horizon_km"] = los_horizon_km
        # # PHYSICAL REALITY DIAGNOSTIC: regulatory I/N minus the Earth-curve loss.
        # row["physical_in_db"], row["physical_status"] = _physical_reality(
        #     in_row, spherical_earth_loss_db, limit)
        rows.append(row)
    return rows


def _gt_map(diag: Optional[List[Dict[str, Any]]]) -> Dict[float, float]:
    """{azimuth: Gt(alpha)} from the Step 5 per-azimuth diagnostics."""
    return {float(d["azimuth"]): d["gt"] for d in (diag or []) if d.get("gt") is not None}


def _path_map(diag: Optional[List[Dict[str, Any]]]) -> Dict[float, Dict[str, Any]]:
    """{azimuth: {"dtm","dlm","dc","eps_h","dh","sea_zone"}} from the Step 5 per-azimuth diagnostics."""
    keys = ("dtm", "dlm", "dc", "eps_h", "dh", "sea_zone")
    return {float(d["azimuth"]): {k: d.get(k) for k in keys} for d in (diag or [])
            if d.get("azimuth") is not None}


def _border_analysis_worker(params, contour, gt_by_az, gt_default, pt, gx, te, b, limit,
                            home_country, manual_km, diff_cfg, path_by_az=None) -> Dict[str, Any]:
    """'Analyze borders': look up the border distances, then build the rows."""
    azimuths = [az for az, _ in contour]
    border_km, warning = _find_borders(params["latitude"], params["longitude"], azimuths,
                                       home_country, manual_km)
    rows = _analyze_rows(params, contour, border_km, gt_by_az, gt_default, pt, gx, te, b,
                         limit, diff_cfg, path_by_az)
    return {"rows": rows, "warning": warning}


def _mitigation_worker(params, pt, gt, gr, pr_p, geometry, gx, te, b, limit,
                       border_km_by_az, diff_cfg, country_by_az=None) -> Dict[str, Any]:
    """Recompute Mode 1 + Mode 2 for trial parameters, combine, and redo the border rows at
    the already-known border distances. Touches no AppState: the caller commits on success."""
    out = run_coordination(params, pt, gt, gr, pr_p, geometry)
    if not out["profile"]:
        return {"ok": False, "out": out, "rows": None}
    contour = combine_contours(out["profile"], out["mode2"]) or out["profile"]
    rows = _analyze_rows(params, contour, border_km_by_az, _gt_map(out["diag"]), gt, pt, gx,
                         te, b, limit, diff_cfg, _path_map(out["diag"]), country_by_az)
    return {"ok": True, "out": out, "rows": rows}


def _store_coordination(state: AppState, out: Dict[str, Any]) -> None:
    """Write a run_coordination() result into state (same fields Step 5's button sets)."""
    res = state.results
    res.mode1_profile_result = out["profile"] or None
    res.mode1_profile_diag = out["diag"]
    res.mode1_profile_errors = out["errors"] or None
    kms = [km for _az, km in out["profile"]]
    res.mode1_result = ({"max_km": max(kms), "min_km": min(kms), "n_azimuths": len(kms)}
                        if kms else None)
    res.mode2_result, res.mode2_error = out["mode2"], out["mode2_error"]
    res.final_contour_result = None
    res.blind_in_result = None
    sync_combined_contour(state)
    state.bump_map_version()            # mode 1 / mode 2 results replaced


def _diff_cfg(state: AppState) -> Dict[str, Any]:
    d = state.drafts
    return {
        "enabled": bool(d.get("s8_diffraction_enabled", True)) and _GEOD is not None,
        "es_height_m": _f(d.get("s8_es_height_m"), 10.0),
        "target_height_m": _f(d.get("s8_target_height_m"), 0.0),
        "dem_path": state.border.effective_dem_path,   # sentinel -> real bundled path
        # DEM samples per path (UI control, 50 ... 500). The Earth bulge is always applied.
        "num_points": (td.clamp_num_points(d.get("s8_num_points"))
                       if td is not None else 100),
    }


def _limit_for(state: AppState, pr_p: Optional[float], te: Optional[float] = None,
               b: Optional[float] = None) -> Optional[float]:
    """I/N limit for one frequency: the manual limit, else Pr(p) - N with that frequency's
    own Pr(p) and the Step 3 Te / B."""
    if state.drafts.get("s8_limit_manual_on"):
        return _f(state.drafts.get("s8_limit_manual"))
    wr = state.wizard_results
    te = wr.final_te if te is None else te      # per-frequency victim Te / B when given
    b = wr.final_b if b is None else b
    if pr_p is None or te is None or b is None:
        return None
    return float(pc.calculate_IN_ratio(pr_p, te, b)["IN_ratio_dB"])


def _base_bw_reduction_db(state: AppState) -> float:
    """ITU bandwidth mismatch correction (dB, <= 0) Step 5 applied to the base frequency's Pt;
    0.0 when none was applied (or Step 5 has not run)."""
    v = state.step5_inputs.base_bw_reduction_db
    try:
        v = float(v)
    except (TypeError, ValueError):
        return 0.0
    return v if (v == v and v < 0.0) else 0.0


def _bw_info(state: AppState, fr: Optional[FrequencyResults]) -> Optional[Dict[str, Any]]:
    """Bandwidth mismatch data of one frequency, read from the inputs Step 5 calculated it with.
    None when Step 5 has not produced a result for it. ``kind`` is one of
    'reduced' (interferer WIDER than the victim reference bandwidth B: Pt lowered by
    10*log10(Bi/Bv)), 'inside' (interferer narrower than or equal to B: all its power falls
    inside B, no reduction), 'missing' (a bandwidth is unknown: no correction)."""
    inp = fr.mode1_result.get("inputs") if (fr is not None and isinstance(fr.mode1_result, dict)) else None
    if not inp:
        return None
    bi, bv = inp.get("interferer_bandwidth_hz"), inp.get("victim_bandwidth_hz")
    factor = inp.get("bw_factor_db")
    if factor is None:                       # results saved before the factor was stored
        factor = bandwidth_mismatch_factor_db(bi, bv)
    applied = inp.get("bw_reduction_db")
    pt_eff = inp.get("pt")
    pt_orig = inp.get("pt_before_bw_dbw")
    if pt_orig is None and pt_eff is not None:
        pt_orig = float(pt_eff) - (float(applied) if applied is not None else 0.0)
    kind = "missing" if factor is None else ("reduced" if applied is not None else "inside")

    stale = False                            # Step 3's victim B changed after Step 5 ran
    fb = state.wizard_results.final_b
    if inp.get("is_base") and fb and bv and abs(float(bv) - float(fb)) > 1e-9 * max(float(fb), 1.0):
        stale = True
    return {"kind": kind, "bi": bi, "bv": bv, "factor": factor, "applied": applied,
            "pt_orig": pt_orig, "pt_eff": pt_eff, "source": inp.get("victim_bw_source"),
            "beam": inp.get("beam_name"), "note": inp.get("bw_note"), "stale": stale,
            "bi_source": inp.get("interferer_bw_source"), "pt_unit_note": inp.get("pt_unit_note"),
            "is_base": bool(inp.get("is_base"))}


def _bw_message(info: Dict[str, Any]) -> Tuple[str, str]:
    """(text, quasar colour class) explaining what the factor does to the result."""
    bi = _format_bandwidth(info["bi"]) if info["bi"] else "unknown"
    bv = _format_bandwidth(info["bv"]) if info["bv"] else "unknown"
    if info["kind"] == "reduced":
        return (f"Your interferer bandwidth ({bi}) is wider than the victim's reference bandwidth "
                f"({bv}), so only the part of your power inside the victim bandwidth counts. Pt is "
                f"lowered by {abs(info['applied']):.2f} dB (= −10·log₁₀(Bi/Bv)) for this "
                "calculation → lower I/N at the border, a smaller contour and fewer FAIL "
                "azimuths.", "text-positive")
    if info["kind"] == "inside":
        return (f"Your interferer bandwidth ({bi}) is narrower than or equal to the victim's "
                f"reference bandwidth ({bv}), so all of your power falls inside it: no reduction "
                f"is applied and Pt is unchanged. The raw factor 10·log₁₀(Bi/Bv) = "
                f"{info['factor']:+.2f} dB is shown for information only.", "text-grey-7")
    why = info["note"] or "a bandwidth is missing"
    return (f"No bandwidth correction: {why}.", "text-grey-7")


_BI_SOURCE_TEXT = {"grp_bandwidth": "filing's own grp bandwidth column",
                   "freq_span": "full grp freq_max − freq_min span"}


def _render_bw_card(state: AppState, fr: Optional[FrequencyResults], compact: bool) -> None:
    """The bandwidth mismatch factor of one frequency, always visible above its plot."""
    info = _bw_info(state, fr)
    if info is None:
        return
    text, cls = _bw_message(info)
    with ui.card().classes("w-full").props("flat bordered"):
        with ui.row().classes("w-full items-baseline justify-between no-wrap"):
            ui.label("Bandwidth factor (interferer vs victim reference B)") \
                .classes("text-subtitle2 text-weight-medium")
            if info["factor"] is not None:
                ui.label(f"{info['factor']:+.2f} dB" + (f"  (applied: Pt {info['applied']:+.2f} dB)"
                                                          if info["kind"] == "reduced" else
                                                          "  (no reduction applied)")) \
                    .classes(("text-h6 " if not compact else "text-subtitle1 ") + cls)
            else:
                ui.label("n/a").classes("text-h6 text-grey-7")
        ui.label(f"B interferer = {_format_bandwidth(info['bi']) if info['bi'] else '—'}"
                 + (f" [source: {_BI_SOURCE_TEXT.get(info['bi_source'], info['bi_source'])}]"
                    if info.get("bi_source") else "")
                 + (f" (beam {info['beam']})" if info["beam"] else "")
                 + f"   ·   B victim = {_format_bandwidth(info['bv']) if info['bv'] else '—'}"
                 + (f" ({info['source']})" if info["source"] else "")).classes("text-caption")
        if info["factor"] is not None:
            ui.label("Raw factor 10·log₁₀(B interferer / B victim) = "
                     f"{info['factor']:+.2f} dB; applied to Pt only when positive (interferer wider "
                     "than B), as −factor.").classes("text-caption text-grey-7")
        if info["pt_eff"] is not None:
            same = info["pt_orig"] is None or abs(float(info["pt_orig"]) - float(info["pt_eff"])) < 1e-9
            ui.label(f"Pt used: {float(info['pt_eff']):.2f} dBW"
                     + ("" if same else f"  (original {float(info['pt_orig']):.2f} dBW "
                                          f"{float(info['pt_eff']) - float(info['pt_orig']):+.2f} dB)")) \
                .classes("text-caption text-weight-medium")
        ui.label(text).classes("text-caption " + cls)
        if info.get("pt_unit_note"):
            ui.label("Note: " + info["pt_unit_note"]).classes("text-caption text-grey-7")
        if info["stale"]:
            ui.label("⚠ The victim bandwidth in Step 3 changed after Step 5 ran — run Step 5 again "
                     "to update this factor.").classes("text-caption text-negative")


def _bw_one_liner(state: AppState, label: str, fr: Optional[FrequencyResults]) -> Optional[Tuple[str, str]]:
    info = _bw_info(state, fr)
    if info is None:
        return None
    if info["factor"] is None:
        return f"{label}: bandwidth mismatch n/a — Pt used unchanged.", "text-grey-7"
    pt = f"{float(info['pt_eff']):.2f} dBW" if info["pt_eff"] is not None else "—"
    if info["kind"] == "reduced":
        return (f"{label}: interferer wider than victim B — Pt reduced by {abs(info['applied']):.2f} dB "
                f"→ Pt used {pt} (lower power, lower I/N).", "text-positive")
    return (f"{label}: interferer within victim B (factor {info['factor']:+.2f} dB) — no reduction, "
            f"Pt used {pt}.", "text-grey-7")


def _frequency_context(state: AppState, fr: FrequencyResults) -> Dict[str, Any]:
    """The inputs the border analysis of one frequency needs (params, Pt, default Gt, Gx,
    Pr(p)). The base frequency (or results without recorded inputs) uses the Step 1-3 values as
    they are now - including any Step 8 mitigation; every other frequency uses the values it
    was calculated with (``mode1_result["inputs"]``, written by Step 5)."""
    wr = state.wizard_results
    base = dict(state.step5_inputs.ppd_params)
    inp = fr.mode1_result.get("inputs") if isinstance(fr.mode1_result, dict) else None
    if not inp or inp.get("is_base"):
        # Step 2 Pt plus the bandwidth correction Step 5 applied to this frequency, so the
        # border analysis matches the Step 5 run (and follows any Step 8 Pt mitigation).
        return {"params": base, "pt": float(wr.lb_pt()[0]) + _base_bw_reduction_db(state), "gt": wr.gt,
                "gx": float(wr.gr), "pr_p": float(wr.pr_p),
                "te": wr.final_te, "b": wr.final_b}
    gx = inp.get("gx") if inp.get("gx") is not None else inp.get("gr")
    params = params_for_frequency(base, inp.get("frequency_ghz", fr.frequency_ghz),
                                  fr.direction, inp.get("gx"))
    return {"params": params, "pt": float(inp["pt"]), "gt": inp.get("gt_default"),
            "gx": float(gx if gx is not None else wr.gr), "pr_p": float(inp["pr_p"]),
            # Te / B of the SAME table row as this frequency's Pr(p); Step 3's only as fallback
            "te": inp.get("victim_te") if inp.get("victim_te") is not None else wr.final_te,
            "b": inp.get("victim_b") if inp.get("victim_b") is not None else wr.final_b}


def _multi_border_worker(jobs: List[Dict[str, Any]], home_country: str,
                         manual_km: Dict[Any, Any]) -> Dict[int, Dict[str, Any]]:
    """'Analyze borders' for several frequencies in one worker thread. The border distances
    only depend on the station and the azimuths, so they are looked up once and shared.
    Touches no AppState. Returns {job index: {"rows": [...], "warning": str | None}}."""
    out: Dict[int, Dict[str, Any]] = {}
    borders_cache: Dict[Tuple[Any, ...], Tuple[Dict[float, Optional[float]], Optional[str],
                                               Dict[float, Optional[str]]]] = {}
    for job in jobs:
        params, contour = job["params"], job["contour"]
        azimuths = [az for az, _ in contour]
        key = (round(float(params["latitude"]), 6), round(float(params["longitude"]), 6), tuple(azimuths))
        if key not in borders_cache:
            borders_cache[key] = _find_borders_with_countries(
                params["latitude"], params["longitude"], azimuths, home_country, manual_km)
        border_km, warning, countries = borders_cache[key]
        rows = _analyze_rows(params, contour, border_km, job["gt_by_az"], job["gt_default"],
                             job["pt"], job["gx"], job["te"], job["b"], job["limit"], job["diff_cfg"],
                             job.get("path_by_az"), countries)
        out[job["idx"]] = {"rows": rows, "warning": warning}
    return out


def _fmt(v: Any, nd: int = 1) -> Optional[str]:
    return None if v is None else f"{v:.{nd}f}"


def _dem_diag_table_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Rows of the DEM diagnostics table for the azimuths that went through the diffraction recheck."""
    out: List[Dict[str, Any]] = []
    for r in bx.rows_with_dem_diagnostics(rows, effective_status):
        dg = bx.dem_diagnostics(r) or {}
        status = effective_status(r)
        base = {"azimuth": r["azimuth_deg"], "border": _fmt(r.get("border_km")), "status": status,
                "_bg": BG_FAIL if status == "FAIL" else BG_PASS}
        if not dg.get("available"):
            base.update({"coverage": "unavailable", "spacing": None, "max_elev": dg.get("warning"),
                         "nu": None, "h": None, "d1": None, "bulge": None, "loss": None})
        else:
            mx = (f"{dg['max_elev_m']:.0f} @ {dg['max_at_km']:.1f}"
                  if dg.get("max_elev_m") is not None and dg.get("max_at_km") is not None else None)
            base.update({
                "coverage": (dg["coverage"] or "") + (" ⚠" if dg.get("partial_coverage") else ""),
                "spacing": _fmt(dg.get("spacing_km"), 2), "max_elev": mx,
                "nu": _fmt(dg.get("nu"), 2), "h": _fmt(dg.get("h_m"), 1),
                "d1": _fmt(dg.get("d1_km"), 1), "bulge": _fmt(dg.get("bulge_m"), 1),
                "loss": _fmt(dg.get("loss_db"), 1)})
        out.append(base)
    return out


def _table_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for r in rows:
        status = effective_status(r)
        in_res = r.get("in_result")
        # # Rows stored by an older analysis may lack the physical keys: derive them then.
        # if "physical_status" in r:
        #     phys_in, phys_status = r.get("physical_in_db"), r["physical_status"]
        # else:
        #     phys_in, phys_status = _physical_reality(
        #         in_res, r.get("spherical_earth_loss_db"), r.get("limit_db"))
        out.append({
            "azimuth": r["azimuth_deg"],
            "required": round(r["required_km"], 2),
            "border": round(r["border_km"], 2) if r["border_km"] is not None else None,
            "in_ratio": (round(in_res["IN_ratio_dB"], 2)
                         if in_res and "IN_ratio_dB" in in_res else None),
            "los_horizon": (round(r["los_horizon_km"], 1)
                            if r.get("los_horizon_km") is not None else None),
            "sph_earth_loss": (round(r["spherical_earth_loss_db"], 1)
                               if r.get("spherical_earth_loss_db") is not None else None),
            "status": status,
            "_bg": BG_FAIL if status == "FAIL" else BG_PASS if status.startswith("PASS") else "",
            # # Physical Reality Diagnostics (secondary table)
            # "reg_in": (round(in_res["IN_ratio_dB"], 2)
            #            if in_res and "IN_ratio_dB" in in_res else None),
            # "earth_loss": (round(r["spherical_earth_loss_db"], 1)
            #                if r.get("spherical_earth_loss_db") is not None else None),
            # "phys_in": round(phys_in, 2) if phys_in is not None else None,
            # "phys_status": phys_status,
            # "_phys_bg": (BG_PASS if phys_status == PHYS_PASS
            #              else BG_FAIL if phys_status == PHYS_FAIL else ""),
        })
    return out


# Full per-azimuth results (the same facts as the map's sector popups, one row per azimuth).
BG_DIFF = "rgba(255, 193, 7, 0.28)"          # PASS thanks to terrain diffraction
DETAIL_COLUMNS = [
    {"name": "azimuth", "label": "Az (°)", "field": "azimuth", "align": "right", "sortable": True},
    {"name": "status", "label": "Status", "field": "status", "align": "left"},
    {"name": "country", "label": "Border country", "field": "country", "align": "left"},
    {"name": "border", "label": "Border dist (km)", "field": "border", "align": "right"},
    {"name": "required", "label": "Required dist (km)", "field": "required", "align": "right"},
    {"name": "in_ratio", "label": "I/N (dB)", "field": "in_ratio", "align": "right"},
    {"name": "limit", "label": "Limit (dB)", "field": "limit", "align": "right"},
    {"name": "margin", "label": "Margin to limit (dB)", "field": "margin", "align": "right"},
    {"name": "diff_loss", "label": "Diffraction loss (dB)", "field": "diff_loss", "align": "right"},
    {"name": "in_diff", "label": "I/N with diffraction (dB)", "field": "in_diff", "align": "right"},
    {"name": "diff_result", "label": "Diffraction result", "field": "diff_result", "align": "left"},
    {"name": "los_horizon", "label": "LOS horizon (km)", "field": "los_horizon", "align": "right"},
    {"name": "earth_loss", "label": "Earth curve loss (dB)", "field": "earth_loss", "align": "right"},
]


def _detail_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """One display row per azimuth with the map-popup facts: status (PASS / FAIL /
    PASS (diffraction)), distances, I/N, limit, margin (limit - I/N, + = within the limit) and the
    ITU-R P.526 diffraction recheck."""
    def r2(v: Any, nd: int = 2) -> Any:
        return round(v, nd) if isinstance(v, (int, float)) and not isinstance(v, bool) else None

    out = []
    for r in rows:
        status = effective_status(r)
        inr = r.get("in_result") or {}
        in_db, limit = inr.get("IN_ratio_dB"), r.get("limit_db")
        dr = r.get("diffraction_result") or {}
        has_diff = bool(dr.get("diffraction_available"))
        if has_diff:
            diff_result = ("PASSes with diffraction" if dr.get("adjusted_status") == "PASS"
                           else "still FAILs with diffraction")
        elif dr:
            diff_result = "unavailable"
        else:
            diff_result = ""
        out.append({
            "azimuth": r.get("azimuth_deg"),
            "status": status,
            "country": r.get("border_country") or "",
            "border": r2(r.get("border_km")),
            "required": r2(r.get("required_km")),
            "in_ratio": r2(in_db),
            "limit": r2(limit),
            "margin": r2(limit - in_db) if (in_db is not None and limit is not None) else None,
            "diff_loss": r2(dr.get("diffraction_loss_dB")) if has_diff else None,
            "in_diff": r2(dr.get("adjusted_IN_ratio_dB")) if has_diff else None,
            "diff_result": diff_result,
            "los_horizon": r2(r.get("los_horizon_km"), 1),
            "earth_loss": r2(r.get("spherical_earth_loss_db"), 1),
            "_bg": (BG_DIFF if status == "PASS (diffraction)" else BG_FAIL if status == "FAIL"
                    else BG_PASS if status.startswith("PASS") else ""),
        })
    return out


def _detail_rows_to_csv(detail: List[Dict[str, Any]]) -> bytes:
    """CSV (UTF-8 with BOM so Excel opens it correctly) of the per-azimuth results table."""
    import csv
    import io
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow([c["label"] for c in DETAIL_COLUMNS])
    for d in detail:
        w.writerow([d.get(c["field"]) for c in DETAIL_COLUMNS])
    return buf.getvalue().encode("utf-8-sig")


def _render_status_guide() -> None:
    """Small legend explaining FAIL / PASS / No overlap (shown above the I/N table)."""
    with ui.card().props("flat bordered").classes("w-full q-pa-sm gap-1"):
        ui.label(STATUS_GUIDE_TITLE).classes("text-caption text-weight-bold")
        for name, bg, text in STATUS_GUIDE:
            with ui.row().classes("items-start no-wrap w-full gap-2"):
                ui.label(name).classes("text-caption text-weight-bold rounded px-2").style(
                    f"background: {bg or 'rgba(158, 158, 158, 0.22)'}; min-width: 84px; "
                    "text-align: center")
                ui.label(text).classes("text-caption text-grey-8")
        # ui.label(STATUS_GUIDE_NOTE).classes("text-caption text-grey-7")   # constant is commented out above


async def _call_maybe_async(cb: MaybeAwaitable) -> None:
    if cb is None:
        return
    result = cb()
    if inspect.isawaitable(result):
        await result


# ===========================================================================
# UI
# ===========================================================================
def build_right_pane(state: AppState, on_map_refresh: MaybeAwaitable = None) -> Callable[[], None]:
    """Build the Right Pane contents. Call inside the Right Pane's scroll area.

    ``on_map_refresh``: callable (sync or async) that rebuilds the map, e.g. the function
    returned by ``build_middle_pane``. Returns ``refresh_all`` to refresh every section.
    """
    res, wr, bd = state.results, state.wizard_results, state.border

    # Mitigation slider ranges, fixed when an analysis is run (cleared when it is invalidated).
    baseline: Dict[str, float] = {}
    busy = {"on": False, "pending": False}
    dem_state: Dict[str, Any] = {"result": None}      # last DEM validation (core.terrain_diffraction.validate_dem)

    def run_dem_check() -> Optional[Dict[str, Any]]:
        """Validate the configured DEM against the station (fast: metadata + one pixel)."""
        if td is None:
            dem_state["result"] = {"ok": False, "errors": ["core.terrain_diffraction is not available."],
                                   "warnings": [], "info": {}}
        else:
            p = state.step5_inputs.ppd_params or {}
            dem_state["result"] = td.validate_dem(state.border.effective_dem_path,
                                                  p.get("latitude"), p.get("longitude"))
        dem_check_view.refresh()
        return dem_state["result"]

    @ui.refreshable
    def dem_check_view() -> None:
        r = dem_state["result"]
        if r is None:
            ui.label("DEM not checked yet - it is checked automatically when you press “Analyze borders”."
                     ).classes("text-caption text-grey-7")
            return
        info = r.get("info") or {}
        if info:
            bits = [f"dtype {info.get('dtype')}", f"nodata {info.get('nodata')}", f"CRS {info.get('crs')}"]
            if info.get("station_elev_m") is not None:
                bits.append(f"station {info['station_elev_m']:.0f} m")
            ui.label("DEM: " + ", ".join(bits)).classes("text-caption text-grey-7")
        for msg in r.get("errors") or []:
            ui.label("✖ " + msg).classes("text-caption text-negative")
        for msg in r.get("warnings") or []:
            ui.label("⚠ " + msg).classes("text-caption text-warning")
        if r.get("ok") and not r.get("warnings"):
            ui.label("✔ DEM looks usable (covers the station, no void cells found).").classes(
                "text-caption text-positive")

    # ---- per-frequency cell: I/N table ---------------------------------------------------
    def render_no_contour_notice(fr: Optional[FrequencyResults]) -> None:
        """The contour plot and the Mode 1 / Mode 2 numbers live in Step 5; here only say why
        there is nothing to analyze when a frequency has no contour."""
        if fr is None:
            ui.label("No results for this frequency yet - run Step 5 (Calculate coordination distance)."
                     ).classes("text-grey-7")
            return
        if not fr.mode1_profile:
            errs = fr.mode1_profile_errors
            first = errs[0] if errs else None
            reason = first[1] if isinstance(first, (list, tuple)) and len(first) > 1 else first
            ui.label(f"No contour for this frequency: {reason}" if reason
                     else "Run Step 5 (coordination distance) to see the contour.").classes("text-grey-7")

    def render_table(fr: Optional[FrequencyResults], compact: bool) -> None:
        rows = border_rows_for(state, fr)
        if not rows:
            ui.label("Run “Analyze borders” to see the per-azimuth I/N results."
                     if fr is not None and fr.active_contour() else
                     "No I/N table: this frequency has no contour.").classes("text-grey-7")
            return
        stats = [effective_status(r) for r in rows]
        n_fail = stats.count("FAIL")
        n_pass = sum(1 for s_ in stats if s_.startswith("PASS"))
        ui.label(f"{len(rows)} azimuths: {n_fail} FAIL, {n_pass} PASS, "
                 f"{len(rows) - n_fail - n_pass} not applicable.").classes(
            "text-caption " + ("text-negative" if n_fail else "text-positive"))
        _render_status_guide()
        table = ui.table(columns=TABLE_COLUMNS, rows=_table_rows(rows), row_key="azimuth",
                         pagination=8 if compact else 12).props("dense flat bordered").classes("w-full")
        table.add_slot("body", TABLE_ROW_SLOT)
        ui.label("Limit: " + f"{rows[0]['limit_db']:.2f} dB. "
                 "“PASS (diffraction)” = FAIL on free space + gases, PASS with terrain diffraction."
                 ).classes("text-caption text-grey-7")
        if n_fail:
            ui.label(NOTICE_FAIL_MEANING).classes("text-caption text-grey-7")
        f_tag = (f"_{fr.frequency_ghz:g}GHz" if fr is not None and getattr(fr, "frequency_ghz", None)
                 else "")
        export_button("Download", lambda rows=rows: bx.border_rows_to_csv(rows, effective_status),
                      f"border_analysis{f_tag}", "flat dense no-caps color=primary")
        render_azimuth_details(rows, compact, f_tag)
        render_dem_diagnostics(rows, compact)
        # render_physical_diagnostics(rows, compact)

    def render_azimuth_details(rows: List[Dict[str, Any]], compact: bool, f_tag: str) -> None:
        """Full per-azimuth table (what the map popups show): PASS / FAIL / PASS (diffraction),
        distances, I/N, limit, margin and the diffraction recheck."""
        detail = _detail_rows(rows)
        n_diff = sum(1 for d in detail if d["status"] == "PASS (diffraction)")
        with ui.expansion(f"Per-azimuth results ({len(detail)} azimuths)", icon="table_chart",
                          value=True).classes("w-full"):
            t = ui.table(columns=DETAIL_COLUMNS, rows=detail, row_key="azimuth",
                         pagination=8 if compact else 12).props("dense flat bordered").classes("w-full")
            t.add_slot("body", TABLE_ROW_SLOT)
            ui.label("Red = FAIL, green = PASS, amber = PASS only thanks to terrain diffraction"
                     + (f" ({n_diff} azimuth(s))" if n_diff else "")
                     + ". Margin = limit − I/N (positive = within the limit)."
                     ).classes("text-caption text-grey-7")
            export_button("Download", lambda detail=detail: _detail_rows_to_csv(detail),
                          f"per_azimuth_results{f_tag}", "flat dense no-caps color=primary")

    def render_dem_diagnostics(rows: List[Dict[str, Any]], compact: bool) -> None:
        """Per-azimuth DEM coverage / highest point / knife-edge details of the diffraction recheck."""
        diag_rows = _dem_diag_table_rows(rows)
        if not diag_rows:
            return
        with ui.expansion(f"DEM diagnostics ({len(diag_rows)} azimuth(s) rechecked)",
                          icon="terrain").classes("w-full"):
            t = ui.table(columns=DEM_DIAG_COLUMNS, rows=diag_rows, row_key="azimuth",
                         pagination=6 if compact else 10).props("dense flat bordered").classes("w-full")
            t.add_slot("body", TABLE_ROW_SLOT)
            n_part = sum(1 for r in diag_rows if str(r["coverage"]).endswith("⚠"))
            n_unav = sum(1 for r in diag_rows if r["coverage"] == "unavailable")
            if n_unav:
                ui.label(f"Diffraction was unavailable on {n_unav} azimuth(s) (see the status column "
                         "and “Check DEM”): those stay FAIL.").classes("text-caption text-warning")
            if n_part:
                ui.label(f"⚠ On {n_part} azimuth(s) the DEM does not cover the whole path: samples "
                         "outside it are ignored and the nearest valid sample is used as the far end."
                         ).classes("text-caption text-warning")
            ui.label("ν and h include the Earth bulge d1·d2/(2·k·R), k = 4/3. Highest terrain is the "
                     "highest DEM sample on the path (before the bulge).").classes("text-caption text-grey-7")

    # def render_physical_diagnostics(rows: List[Dict[str, Any]], compact: bool) -> None:
    #     """Additive diagnostic below the main table: regulatory-FAIL azimuths only, re-judged
    #     after subtracting the spherical-Earth loss. Does not alter any regulatory status."""
    #     fail_rows = [r for r in rows if effective_status(r) == "FAIL"]
    #     if not fail_rows:
    #         return
    #     phys_rows = _table_rows(fail_rows)
    #     n_total = len(phys_rows)
    #     n_pass = sum(1 for r in phys_rows if r["phys_status"] == PHYS_PASS)
    #     n_still = sum(1 for r in phys_rows if r["phys_status"] == PHYS_FAIL)
    #     n_na = n_total - n_pass - n_still
    #     ui.separator()
    #     _section_title("Physical Reality Diagnostics")
    #     banner = (f"Out of {n_total} regulatory FAIL azimuths: {n_pass} would physically PASS "
    #               f"(blocked by Earth curvature), {n_still} would STILL FAIL physically.")
    #     if n_na:
    #         banner += f" ({n_na} without Earth-loss data.)"
    #     tone = ("text-positive" if n_still == 0 and n_pass > 0
    #             else "text-negative" if n_pass == 0 else "text-warning")
    #     ui.label(banner).classes("text-caption " + tone)
    #     phys_table = ui.table(columns=PHYS_TABLE_COLUMNS, rows=phys_rows, row_key="azimuth",
    #                           pagination=6 if compact else 10).props("dense flat bordered").classes("w-full")
    #     phys_table.add_slot("body", PHYS_ROW_SLOT)
    #     ui.label("Physical I/N = regulatory I/N − spherical-Earth diffraction loss (ITU-R P.526 "
    #              "§3.2). Diagnostic only; the regulatory PASS/FAIL above is unchanged."
    #              ).classes("text-caption text-grey-7")

    @ui.refreshable
    def results_grid() -> None:
        freqs = effective_frequencies(state)
        compact = len(freqs) > 1
        for freq, cell in build_split_layout(freqs, state):
            with cell:
                fr = result_for_frequency(state, freq)
                _render_bw_card(state, fr, compact)
                render_no_contour_notice(fr)
                ui.separator()
                _section_title("I/N at the border")
                render_table(fr, compact)

    @ui.refreshable
    def affected_panel() -> None:
        """RESULT: the administrations whose border the coordination contour reaches (FAIL rows)."""
        sets: List[Tuple[str, List[Dict[str, Any]]]] = []
        seen: List[FrequencyResults] = []
        for freq in effective_frequencies(state):
            fr = result_for_frequency(state, freq)
            if fr is None or any(fr is o for o in seen):
                continue
            seen.append(fr)
            rows = border_rows_for(state, fr)
            if rows:
                sets.append((frequency_label(state, freq), rows))
        if not sets:
            ui.label("Run “Analyze borders” to list the affected administrations."
                     ).classes("text-grey-7")
            return
        # The contour behind these borders may use a Gt that is not the filed pointing.
        if any(gt_mode_banner(fr_.mode1_profile_diag) for fr_ in seen):
            ui.label("⚠ " + GT_NOT_FILED_NOTE + ".").classes("text-negative text-weight-bold")
        # Every administration with a regulatory (free-space) FAIL ...
        every = bx.affected_administrations(sets, row_status, effective_status)
        # ... of which only those that still FAIL after the DEM diffraction recheck are "affected";
        # the others are listed separately below, so nothing disappears silently.
        items = [i for i in every if i["n_still_fail"] > 0]
        cleared = [i for i in every if i["n_still_fail"] == 0]
        named = [i["administration"] for i in items if i["administration"] != bx.UNKNOWN_ADMINISTRATION]
        unknown = len(named) != len(items)
        if not items:
            ui.label("No administration is affected: no analyzed azimuth still FAILs at a foreign border."
                     if cleared else
                     "No administration is affected: no analyzed azimuth FAILs at a foreign border."
                     ).classes("text-positive")
        else:
            ui.label(f"{len(named)} administration(s) affected" + (": " + ", ".join(named) if named else "")
                     ).classes("text-subtitle2 text-negative")
            ui.table(columns=AFFECTED_COLUMNS, row_key="administration", pagination=10, rows=[{
                "administration": i["administration"], "azimuths": i["azimuths"],
                "n_azimuths": i["n_azimuths"], "nearest": _fmt(i["nearest_border_km"]),
                "excess": _fmt(i["worst_excess_db"], 2), "still": i["n_still_fail"],
                "frequencies": ", ".join(i["frequencies"])} for i in items]
            ).props("dense flat bordered").classes("w-full")
        if cleared:
            ui.label("Cleared by the DEM diffraction recheck (FAIL on free space, PASS with terrain "
                     "diffraction — not counted as affected): "
                     + "; ".join(f"{i['administration']} (azimuths {i['azimuths']})" for i in cleared)
                     ).classes("text-caption text-positive")
        if unknown:
            ui.label("The country could not be identified for some azimuths (border data not loaded, "
                     "manual border distances, or an analysis made before this list existed): run "
                     "“Analyze borders” again."
                     ).classes("text-caption text-warning")
        ui.label(NOTICE_AFFECTED).classes("text-caption text-grey-7")

    def _analysis_targets() -> List[Tuple[Optional[float], FrequencyResults]]:
        """Shown frequencies that have a contour to analyze (each result set at most once)."""
        out: List[Tuple[Optional[float], FrequencyResults]] = []
        for freq in effective_frequencies(state):
            fr = result_for_frequency(state, freq)
            if fr is not None and fr.active_contour() and all(fr is not o for _f_, o in out):
                out.append((freq, fr))
        return out

    # ---- border analysis controls ----------------------------------------------------------
    @ui.refreshable
    def analysis_panel() -> None:
        targets = _analysis_targets()
        if not targets:
            ui.label("Border analysis needs a full azimuth contour from Step 5.").classes("text-grey-7")
            return
        contour = targets[0][1].active_contour()      # same azimuth grid for every frequency
        missing = _missing_inputs(state)
        if missing:
            ui.label("Complete first: " + ", ".join(missing) + ".").classes("text-warning")
            return

        derived = _derived_limit(state)
        d = state.drafts
        d.setdefault("s8_limit_manual_on", False)
        d.setdefault("s8_limit_manual", round(float(derived["IN_ratio_dB"]), 2))
        d.setdefault("s8_diffraction_enabled", True)
        d.setdefault("s8_es_height_m", 10.0)
        d.setdefault("s8_target_height_m", 0.0)
        d.setdefault("s8_num_points", 200)  # Raised from 100 to 200 for better accuracy on long paths

        ui.label(f"Derived I/N limit = Pr(p) − N = {wr.pr_p:.2f} dBW − ({derived['N_dBW']:.2f} dBW) "
                 f"= {derived['IN_ratio_dB']:.2f} dB").classes("text-caption")
        for freq_t, fr_t in targets:        # the Pt each analysis uses already includes the factor
            line = _bw_one_liner(state, frequency_label(state, freq_t), fr_t)
            if line:
                ui.label(line[0]).classes("text-caption " + line[1])
        with ui.row().classes("w-full items-center no-wrap"):
            ui.checkbox("Manual limit").bind_value(d, "s8_limit_manual_on")
            ui.number("I/N limit (dB)", format="%.2f").props("dense outlined") \
                .bind_value(d, "s8_limit_manual").bind_enabled_from(d, "s8_limit_manual_on")
        ui.input("Home country (excluded from the border search)").props("dense outlined") \
            .classes("w-full").bind_value(bd, "home_country")

        with ui.expansion("Terrain diffraction recheck (ITU-R P.526)", icon="terrain").classes("w-full"):
            diff_cb = ui.checkbox("Recheck FAIL azimuths against a DEM").bind_value(d, "s8_diffraction_enabled")
            if _GEOD is None:
                diff_cb.disable()
                diff_cb.tooltip("pyproj is not installed")
            dem_seen = {"v": resolve_dem_path(bd.dem_path)}

            def _dem_path_changed(e) -> None:
                # Only a real change: the initial binding sync fires this once with the same value.
                if e.value != dem_seen["v"]:
                    dem_seen["v"] = e.value
                    state.bump_map_version()         # the maps' DEM layer depends on it

            ui.input("DEM GeoTIFF path").props("dense outlined").classes("w-full") \
                .bind_value(bd, "dem_path", forward=normalize_dem_path, backward=resolve_dem_path) \
                .bind_enabled_from(d, "s8_diffraction_enabled") \
                .on_value_change(_dem_path_changed)
            ui.number("Earth station height above ground (m)", min=0, format="%.1f") \
                .props("dense outlined").classes("w-full") \
                .bind_value(d, "s8_es_height_m").bind_enabled_from(d, "s8_diffraction_enabled")
            ui.number("Border point height above ground (m)", min=0, format="%.1f") \
                .props("dense outlined").classes("w-full") \
                .bind_value(d, "s8_target_height_m").bind_enabled_from(d, "s8_diffraction_enabled")
            ui.number("DEM samples per path (50-500)", min=50, max=500, step=50, value=200, format="%d") \
                .props("dense outlined").classes("w-full") \
                .bind_value(d, "s8_num_points").bind_enabled_from(d, "s8_diffraction_enabled") \
                .tooltip("Higher values give more accurate knife-edge diffraction on long paths (>300km) but take slightly longer.")
            ui.label("The Earth-curvature bulge (k = 4/3) is added to the terrain automatically."
                     ).classes("text-caption text-grey-7")
            with ui.row().classes("w-full items-center no-wrap"):
                ui.button("Check DEM", icon="fact_check", on_click=run_dem_check) \
                    .props("flat dense no-caps color=primary").bind_enabled_from(d, "s8_diffraction_enabled")
            dem_check_view()

        analyze_btn = ui.button(
            "Analyze borders" if len(targets) == 1 else f"Analyze borders ({len(targets)} frequencies)",
            icon="public").props("unelevated no-caps color=primary")

        async def analyze() -> None:
            targets_now = _analysis_targets()
            if not targets_now or _missing_inputs(state):
                ui.notify("Inputs changed - complete the earlier steps first.", type="negative")
                return
            jobs: List[Dict[str, Any]] = []
            skipped: List[str] = []
            for freq, fr in targets_now:
                ctx = _frequency_context(state, fr)
                limit = _limit_for(state, ctx["pr_p"], ctx["te"], ctx["b"])
                if limit is None:
                    skipped.append(frequency_label(state, freq))
                    continue
                jobs.append({
                    "idx": len(jobs), "freq": freq, "fr": fr, "params": ctx["params"],
                    "contour": list(fr.active_contour()), "gt_by_az": _gt_map(fr.mode1_profile_diag),
                    "path_by_az": _path_map(fr.mode1_profile_diag),
                    "gt_default": ctx["gt"], "pt": ctx["pt"], "gx": ctx["gx"], "pr_p": ctx["pr_p"],
                    "te": float(ctx["te"]), "b": float(ctx["b"]), "limit": limit,
                    "diff_cfg": _diff_cfg(state)})
            if skipped:
                ui.notify("No I/N limit for " + ", ".join(skipped) + " (Te, B and Pr(p) are needed).",
                          type="warning")
            if not jobs:
                return
            if d.get("s8_diffraction_enabled", True):       # DEM sanity check before the recheck
                chk = run_dem_check()
                if chk and (chk.get("errors") or chk.get("warnings")):
                    ui.notify("DEM check: " + " ".join((chk.get("errors") or []) + (chk.get("warnings") or [])),
                              type="negative" if chk.get("errors") else "warning", multi_line=True)
            analyze_btn.disable()
            note = ui.notification("Analyzing borders…", spinner=True, timeout=None)
            try:
                # Plain-data copies only: the worker thread must not touch AppState.
                plain = [{k: v for k, v in j.items() if k not in ("fr", "freq")} for j in jobs]
                out = await run.io_bound(_multi_border_worker, plain, bd.home_country, dict(bd.manual_km))
            except Exception as ex:  # noqa: BLE001
                ui.notify(f"Border analysis failed: {ex}", type="negative", multi_line=True)
                return
            finally:
                note.dismiss()
                analyze_btn.enable()
            try:                                    # same table as debug_step8.py, in the log
                from core import debug_report
                debug_report.log_step9_report(jobs, out, bd.home_country, effective_status)
            except Exception:  # noqa: BLE001 - a report must never break the analysis
                pass
            warning: Optional[str] = None
            for j in jobs:
                j["fr"].border_rows = out[j["idx"]]["rows"]
                warning = warning or out[j["idx"]]["warning"]
            bd.analysis_warning = warning
            active = res.active()
            if active is not None and active.border_rows is not None:
                bd.analysis_rows = active.border_rows      # the mitigation panel works on this one
            state.bump_map_version()                       # border rows changed
            baseline.clear()          # fresh analysis -> fresh slider ranges
            refresh_all()
            await _call_maybe_async(on_map_refresh)

        analyze_btn.on_click(analyze)

        if bd.analysis_warning:
            ui.label(f"Automatic border download unavailable: {bd.analysis_warning}. "
                     "Enter border distances below, then analyze again.").classes("text-caption text-warning")
            with ui.expansion("Manual border distances (km)", icon="edit").classes("w-full"):
                with ui.grid(columns=3).classes("w-full"):
                    for az, _km in contour:
                        ui.number(f"{az:g}°", value=bd.manual_km.get(az) or 0.0, min=0, format="%.2f",
                                  on_change=lambda e, a=az: bd.manual_km.__setitem__(
                                      a, e.value if e.value and e.value > 0 else None)
                                  ).props("dense outlined")

    # ---- mitigation ------------------------------------------------------------------------
    @ui.refreshable
    def mitigation_panel() -> None:
        rows = bd.analysis_rows
        if not rows:
            baseline.clear()
            return
        fails = [r for r in rows if effective_status(r) == "FAIL"]
        if not fails:
            ui.label("No azimuth both crosses the border and fails the I/N limit.").classes("text-positive")
            return

        worst = max(fails, key=lambda r: r["in_result"]["IN_ratio_dB"])
        limit = worst["limit_db"]
        bd.mitigation_az = worst["azimuth_deg"]
        _section_title("Mitigation" if res.active_frequency in (None, 0.0) else
                       f"Mitigation — {frequency_label(state, res.active_frequency)} (active frequency)")
        ui.label(f"Worst azimuth {worst['azimuth_deg']:g}°: I/N = {worst['in_result']['IN_ratio_dB']:.2f} dB "
                 f"(limit {limit:.2f} dB) — FAIL by {worst['in_result']['IN_ratio_dB'] - limit:.2f} dB."
                 ).classes("text-negative")

        geometry = wr.gt_geometry
        if not geometry:
            ui.label("Satellite longitude and antenna diameter need Gt from the Step 1 Eq. 84-97 "
                     "calculator; only Pt is available with a manually entered Gt."
                     ).classes("text-caption text-grey-7")

        # Current values, and the wavelength used to scale D/lambda from the diameter.
        # Pt of Lb(p): the earth station's own, or - for a receiving earth station (Table 8) - the
        # terrestrial transmitter's Pt saved in Step 3 (the earth station's own Pt does not enter).
        pt_now = float(wr.lb_pt()[0])
        if wr.lb_pt()[2]:
            ui.label("Receiving earth station (Table 8): the Pt slider changes the TERRESTRIAL "
                     "transmitter's power assumed in Lb(p), not the earth station's own power."
                     ).classes("text-caption text-warning")
        es_lon = state.step1.es_lon if state.step1.es_lon is not None else state.step5_inputs.ppd_params["longitude"]
        sat_now = float(state.step1.sat_lon or 0.0)
        dl_now = float((geometry or {}).get("d_over_lambda") or 1.0)
        d_now = (geometry or {}).get("diameter") or FALLBACK_DIAMETER_M
        wavelength = (geometry or {}).get("wavelength") or (d_now / dl_now if dl_now else None)

        if not baseline:
            baseline["pt"] = pt_now
        pt_lo, pt_hi = baseline["pt"] - 20.0, baseline["pt"] + 5.0

        def trial_geometry(sat: float, diameter: float) -> Optional[Dict[str, Any]]:
            if not geometry:
                return None
            g = dict(geometry)
            g["delta0"] = sat - float(es_lon)
            # D/lambda scales with the diameter RATIO (exactly dl_now when the slider is unchanged).
            new_dl = dl_now * diameter / float(d_now) if d_now else dl_now
            g["d_over_lambda"] = new_dl
            # Gmax grows with the dish: +20*log10 of the D/lambda ratio (same efficiency).
            # Before this fix only D/lambda changed, so a bigger dish got no main-lobe gain.
            if geometry.get("gmax") is not None:
                g["gmax"] = calculations.scale_gmax_for_d_over_lambda(geometry["gmax"], dl_now, new_dl)
            g["diameter"] = diameter
            if wavelength:
                g["wavelength"] = wavelength
            return g

        def make_slider(text: Callable[[float], str], **kwargs: Any) -> ui.slider:
            slider = ui.slider(step=0.1, **kwargs).props("label-always")
            ui.label().bind_text_from(slider, "value", text)
            return slider

        with ui.column().classes("w-full gap-0"):
            pt_slider = make_slider(lambda v: f"Transmit power Pt: {v:.1f} dBW", min=pt_lo, max=pt_hi,
                                    value=min(max(pt_now, pt_lo), pt_hi))
            sat_slider = make_slider(lambda v: f"Satellite longitude: {v:.1f}°", min=-180.0, max=180.0,
                                     value=sat_now)
            d_slider = make_slider(lambda v: f"Antenna diameter D: {v:.1f} m", min=1.0, max=15.0,
                                   value=min(max(float(d_now), 1.0), 15.0))
        if not geometry:
            sat_slider.disable()
            d_slider.disable()

        # -- cheap live preview for the worst azimuth (no propagation re-run) ---------------
        @ui.refreshable
        def preview() -> None:
            gt_new, note = worst["Gt_alpha_dBi"], ""
            g = trial_geometry(sat_slider.value, d_slider.value)
            if g is not None:
                try:
                    gt_new = _gt_at_azimuth(g, worst["azimuth_deg"],
                                            _horizon_at(state.step5_inputs.ppd_params, worst["azimuth_deg"])[0])
                except Exception as ex:  # noqa: BLE001
                    note = f"Could not recompute Gt(φ): {ex}"
            # Path loss and N do not depend on Pt / Gt / D, so reuse them.
            i_new = (pt_slider.value + _base_bw_reduction_db(state) + gt_new + float(wr.gr)
                     - worst["in_result"]["L_path_dB"])
            in_new = i_new - worst["in_result"]["N_dBW"]
            bw_db = _base_bw_reduction_db(state)
            if bw_db < 0.0:
                ui.label(f"Bandwidth correction: {bw_db:.2f} dB on Pt → effective Pt "
                         f"{pt_slider.value + bw_db:.2f} dBW (slider {pt_slider.value:.2f} dBW). "
                         f"(interferer wider than the victim reference bandwidth). I/N and the contour are {abs(bw_db):.2f} dB lower "
                         "than without it.").classes("text-caption text-positive")
            else:
                ui.label("Bandwidth correction: 0.00 dB (none applied"
                         + (f" — {state.step5_inputs.base_bw_note}" if state.step5_inputs.base_bw_note else "")
                         + ").").classes("text-caption text-grey-7")
            ui.label(f"Gt(φ) {gt_new:.2f} dBi  ·  I/N {in_new:.2f} dB "
                     f"({in_new - worst['in_result']['IN_ratio_dB']:+.2f})  ·  "
                     f"margin {limit - in_new:.2f} dB").classes("text-caption")
            if note:
                ui.label(note).classes("text-caption text-warning")
            if in_new <= limit:
                ui.label("With these settings the worst azimuth would PASS.").classes("text-caption text-positive")
            else:
                ui.label(f"Still FAILs by {in_new - limit:.2f} dB at the worst azimuth.").classes(
                    "text-caption text-negative")

        preview()
        ui.label("Release a slider to apply it and recompute the contour and table.").classes(
            "text-caption text-grey-7")

        for s in (pt_slider, sat_slider, d_slider):
            # leading_events=False: handle the settled value, not a stale first event.
            s.on("update:model-value", lambda: preview.refresh(), throttle=0.2, leading_events=False)
            s.on("change", lambda: commit(pt_slider.value, sat_slider.value, d_slider.value))

        async def commit(pt_val: float, sat_val: float, d_val: float) -> None:
            await asyncio.sleep(0.1)       # let the final model update arrive before reading values
            pt_val, sat_val, d_val = pt_slider.value, sat_slider.value, d_slider.value
            unchanged = (abs(pt_val - pt_now) < 1e-9
                         and (not geometry or (abs(sat_val - sat_now) < 1e-9 and abs(d_val - float(d_now)) < 1e-9)))
            if unchanged:
                return
            if busy["on"]:                 # a recompute is running: redo once with the latest values
                busy["pending"] = True
                return
            await apply_mitigation(pt_val, sat_val, d_val, trial_geometry(sat_val, d_val))

    async def apply_mitigation(pt_val: float, sat_val: float, d_val: float,
                               geometry: Optional[Dict[str, Any]]) -> None:
        """Commit a mitigation (all-or-nothing) and refresh table, plot and map."""
        if wr.gt is None or wr.gr is None or wr.pr_p is None or not state.step5_inputs.ppd_params:
            ui.notify("Gt, Gx, Pr(p) and the Step 5 parameters are needed first.", type="negative")
            return
        limit = _current_limit(state)
        if limit is None or wr.final_te is None or wr.final_b is None:
            ui.notify("Te, B and Pr(p) (Step 3) are needed to evaluate the I/N limit.", type="negative")
            return
        old_rows = bd.analysis_rows or []
        border_km = {r["azimuth_deg"]: r["border_km"] for r in old_rows}
        border_country = {r["azimuth_deg"]: r.get("border_country") for r in old_rows}
        busy["on"] = True
        note = ui.notification("Recomputing contour with the mitigated parameters…", spinner=True, timeout=None)
        try:
            out = await run.io_bound(
                _mitigation_worker, dict(state.step5_inputs.ppd_params),
                float(pt_val) + _base_bw_reduction_db(state), float(wr.gt),
                float(wr.gr), float(wr.pr_p), geometry, float(wr.gr), float(wr.final_te),
                float(wr.final_b), limit, border_km, _diff_cfg(state), border_country)
        except Exception as ex:  # noqa: BLE001
            ui.notify(f"Recompute failed: {ex}", type="negative", multi_line=True)
            return
        finally:
            note.dismiss()
            busy["on"] = False

        if not out["ok"]:
            ui.notify("Recompute failed for every azimuth - nothing was changed.", type="negative")
            return

        # Success: commit the mitigated parameters, then the results computed from them.
        if wr.lb_pt()[2]:               # receiving ES (Table 8): the terrestrial Pt is what changed
            wr.pt_terr = float(pt_val)
        else:
            wr.pt = float(pt_val)
        wr.lb_p = wr.lb_pt()[0] + float(wr.gt) + float(wr.gr) - float(wr.pr_p)
        bd.applied_pt, bd.applied_sat_lon, bd.applied_diameter = pt_val, sat_val, d_val
        if geometry is not None:
            wr.gt_geometry = geometry
            state.step1.sat_lon = sat_val
        _store_coordination(state, out["out"])
        bd.analysis_rows = out["rows"]
        if res.active() is not None:
            res.active().border_rows = out["rows"]      # keep the per-frequency copy in step
        state.bump_map_version()                        # border rows changed
        ui.notify(f"Applied: Pt = {pt_val:.2f} dBW, satellite longitude = {sat_val:.2f}°, "
                  f"D = {d_val:.2f} m.", type="positive")
        refresh_all()
        await _call_maybe_async(on_map_refresh)

        if busy["pending"]:
            busy["pending"] = False
            ui.notify("Sliders moved during the recompute - release one again to apply the latest values.",
                      type="info")

    # ---- refresh plumbing ---------------------------------------------------------------------
    def refresh_all() -> None:
        sync_combined_contour(state)
        results_grid.refresh()
        analysis_panel.refresh()
        mitigation_panel.refresh()
        affected_panel.refresh()

    def _signature() -> Tuple[Any, ...]:
        per_freq = tuple((k, id(v.mode1_profile), id(v.mode2_result), id(v.final_contour), id(v.border_rows))
                         for k, v in sorted(res.results_by_frequency.items()))
        return (tuple(state.selected_frequencies), res.active_frequency, per_freq,
                id(res.mode1_profile_result), id(res.mode2_result), res.mode2_error,
                id(res.final_contour_result), id(bd.analysis_rows), bd.analysis_warning,
                wr.pt, wr.pt_terr, wr.gr, wr.pr_p, wr.final_te, wr.final_b,
                bool(state.step5_inputs.ppd_params))

    # ---- layout --------------------------------------------------------------------------------
    sync_combined_contour(state)
    with ui.column().classes("w-full gap-2"):
        results_grid()
        ui.separator()
        _section_title("Border analysis")
        analysis_panel()
        mitigation_panel()
        ui.separator()
        _section_title("Result: affected administrations")
        affected_panel()

    last = {"sig": _signature()}

    def poll() -> None:
        sync_combined_contour(state)
        sig = _signature()
        if sig != last["sig"]:
            last["sig"] = sig
            if not bd.analysis_rows:
                baseline.clear()
            refresh_all()
            last["sig"] = _signature()

    ui.timer(0.7, poll)
    return refresh_all