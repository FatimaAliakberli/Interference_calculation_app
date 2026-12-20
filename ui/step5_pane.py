"""
Left Pane content (Phase 4B): Step 5 - coordination distance.

Public entry point
------------------
``step5_form(state)``
    Refreshable form for Step 5. It holds:
      * a button that opens the large "Propagation Parameters" dialog (the old Streamlit
        ``@st.dialog``): earth-station location, horizon profile computed from the DEM, common parameters,
        Mode 1 radio-climatic zone + path composition, Mode 2 rain zone + elevation / Gx;
      * a "Calculate coordination distance" button that runs the iterative propagation
        mode (1) per-azimuth loop and propagation mode (2) in a worker thread, ONCE FOR EVERY
        frequency group of the imported ITU station (``state.itu_import.all_frequencies``;
        just the saved frequency when nothing was imported);
      * the results: the Mode 1 / Mode 2 / combined distances (plus a one-row-per-frequency table
        when several frequencies were computed), the polar contour plot (``ui.pyplot``) with a
        PNG image download, a CSV download and a per-azimuth diagnostics table.

State used
----------
    * ``state.step5_inputs``  - horizon_profile, altitude_val, fetch_key, auto_zone(_name),
                                n0_val / be_val / dm_val / dx1_val / dc_val, autofill_sig,
                                ppd_params (the accepted parameter set) and ready.
    * ``state.step1``         - es_lat / es_lon (also the shared drafts "es_lat" / "es_lon").
    * ``state.step3``         - selected_freq (frequency pre-fill).
    * ``state.wizard_results``- pt, gt, gt_geometry, gr, pr_p (the Lb(p) terms).
    * ``state.itu_import``    - all_frequencies (every Tx / Rx frequency group, Part 1).
    * ``state.results``       - results_by_frequency {freq: FrequencyResults} and
                                active_frequency (the one the single-frequency panels show).
    * ``state.drafts``        - remembered field values, keys prefixed "s5_" (plus the shared
                                "es_lat", "es_lon", "freq_ghz", "p_percent").

Path composition (dtm / dlm / dc / land fraction) is either entered by hand or, by default,
measured along every azimuth with ``core.path_composition`` (great-circle rays over the Natural
Earth land + coastline data); see ``_gis_path_composition``.

Nothing in ``core/`` is modified; it is only imported. The slow calls (horizon profile from the DEM, R0.01
map lookup, the Mode 1 / Mode 2 iterations) all go through ``nicegui.run.io_bound`` so the
window never freezes.
"""
from __future__ import annotations

import csv
import io
import logging
import math
import os
import re
import sys
import threading
import traceback
from typing import Any, Dict, List, Optional, Tuple

from nicegui import run, ui

from core import calculations, propagation_calculator as pc, tables_data, time_percentage, victim_modulation
from core.itu_import import PWR_DENS_NOTE, pt_from_power_density
from ui.left_pane import (
    MODE_CASE1,
    MODE_DIRECT,
    _compute_phi,
    _draft,
    _drafted_number,
    _f,
    _fmt,
    _readonly_field,
    _section_title,
    _status,
)
from ui.state import (
    UNSPECIFIED_FREQ_KEY,
    AppState,
    FrequencyResults,
    freq_key,
    get_resource_path,
    resolve_dem_path,
)
from ui.step3_pane import _row_values  # Gr / Pr(p) / Te / B of one ITU table row (same as Step 3)

_log = logging.getLogger(__name__)

try:  # matplotlib is only needed for the polar plot
    import matplotlib.pyplot as plt
except ImportError:  # pragma: no cover - depends on the environment
    plt = None

# Optional module: automatic radio-climatic zone (A1/A2/B/C) detection from lat/lon.
try:
    from core import radio_climatic_zone as _rcz
except ImportError:  # pragma: no cover - depends on the project
    _rcz = None

# Optional module: GIS path composition (dtm / dlm / dc / land fraction along each azimuth).
try:
    from core import path_composition as _pcomp
except ImportError:  # pragma: no cover - depends on the project / environment
    _pcomp = None

_COASTLINE_NAME = "ne_10m_coastline.shp"
_coastline_cache: Dict[str, Any] = {}


def _find_coastline_shp() -> Tuple[Optional[str], List[str]]:
    """Locate ne_10m_coastline.shp independent of the working directory.

    Looks in the usual folders under the project root (or the PyInstaller bundle), then
    searches data_sources/ recursively, then falls back to paths relative to the cwd.
    Returns (path or None, every place that was checked)."""
    import os
    checked: List[str] = []
    candidates = [
        get_resource_path(os.path.join("data_sources", "coastline", _COASTLINE_NAME)),
        get_resource_path(os.path.join("data_sources", "costline", _COASTLINE_NAME)),
        get_resource_path(os.path.join("data_sources", "ne_10m_coastline", _COASTLINE_NAME)),
        get_resource_path(os.path.join("data_sources", _COASTLINE_NAME)),
        os.path.join("data_sources", "coastline", _COASTLINE_NAME),   # cwd-relative fallbacks
        os.path.join("data_sources", _COASTLINE_NAME),
        _COASTLINE_NAME,
    ]
    for p in candidates:
        checked.append(p)
        if os.path.isfile(p):
            return p, checked
    root = get_resource_path("data_sources")
    checked.append(os.path.join(root, "**", _COASTLINE_NAME))
    if os.path.isdir(root):
        for dirpath, _dirs, files in os.walk(root):
            for f in files:
                if f.lower() == _COASTLINE_NAME:
                    return os.path.join(dirpath, f), checked
    return None, checked


def _load_coastline_gdf():
    """GeoDataFrame of the coastline, read once and cached (the 10m file is large)."""
    if "gdf" in _coastline_cache:
        return _coastline_cache["gdf"]
    import geopandas as gpd          # ImportError -> reported as such, not as "file not found"
    path, checked = _find_coastline_shp()
    if path is None:
        raise FileNotFoundError(
            f"{_COASTLINE_NAME} not found. Looked in: " + "; ".join(checked))
    try:
        gdf = gpd.read_file(path)    # needs the .shx/.dbf (and ideally .prj) next to the .shp
    except Exception as primary:     # noqa: BLE001 - typically a broken pyogrio/fiona + GDAL install
        try:
            gdf = _read_shapefile_pure_python(path)
        except Exception as fallback:  # noqa: BLE001
            raise RuntimeError(
                f"geopandas could not read the shapefile ({primary}). The pure-Python fallback "
                f"failed too ({fallback}). Fix the GDAL backend (reinstall pyogrio) or run: "
                f"pip install pyshp") from fallback
    _coastline_cache["gdf"] = gdf
    return gdf


def _read_shapefile_pure_python(path: str):
    """Read a shapefile with pyshp + shapely, bypassing GDAL (pyogrio / fiona) completely.
    Natural Earth data is WGS84, so EPSG:4326 is assigned."""
    import geopandas as gpd
    import shapefile                       # pip install pyshp
    from shapely.geometry import shape

    rows = []
    with shapefile.Reader(path) as reader:
        for sr in reader.iterShapeRecords():
            if sr.shape.shapeType == shapefile.NULL:
                continue
            row = dict(sr.record.as_dict())
            row["geometry"] = shape(sr.shape.__geo_interface__)
            rows.append(row)
    if not rows:
        raise ValueError("the shapefile contains no geometries")
    return gpd.GeoDataFrame(rows, geometry="geometry", crs="EPSG:4326")


# ===========================================================================
# Pure helpers (no UI - safe to call from a worker thread)
# ===========================================================================
# def _detect_radio_climatic_zone(lat: float, lon: float) -> Dict[str, Any]:
#     """Run ``core.radio_climatic_zone`` and normalise whatever it returns to
#     ``{"zone": str, "name": str | None, "dc": float | None}``.

#     The module's API is not part of the files this port was written from, so a few likely
#     function names are tried and str / dict / tuple results are accepted. Raises RuntimeError
#     when the module is missing or nothing usable comes back (the dialog then falls back to the
#     manual zone selector).
#     """
#     if _rcz is None:
#         raise RuntimeError("core.radio_climatic_zone is not available - choose the zone manually.")
#     fn = None
#     for name in ("detect_zone", "get_radio_climatic_zone", "get_zone", "lookup_zone",
#                  "classify_zone", "detect_radio_climatic_zone"):
#         fn = getattr(_rcz, name, None)
#         if callable(fn):
#             break
#     if not callable(fn):
#         raise RuntimeError("core.radio_climatic_zone has no recognised lookup function - "
#                            "choose the zone manually.")
#     out = fn(lat, lon)
#     zone: Optional[str] = None
#     name: Optional[str] = None
#     dc: Optional[float] = None
#     if isinstance(out, str):
#         zone = out
#     elif isinstance(out, dict):
#         zone = out.get("zone") or out.get("zone_code") or out.get("code")
#         name = out.get("zone_name") or out.get("name")
#         dc = out.get("dc") if out.get("dc") is not None else out.get("dc_km")
#     elif isinstance(out, (tuple, list)) and out:
#         zone = out[0]
#         name = out[1] if len(out) > 1 and isinstance(out[1], str) else None
#     zone = str(zone).upper() if zone else None
#     if zone not in pc.ZONES:
#         raise RuntimeError(f"Zone detection returned {out!r}, which is not one of {pc.ZONES}.")
#     return {"zone": zone, "name": name, "dc": dc}




def _resolve_dem_for_gis(state) -> Optional[str]:
    """Path of the DEM GeoTIFF for the A1 100 m altitude rule, or None if there is none."""
    import os
    try:
        from ui.state import resolve_dem_path
        path = resolve_dem_path(state.border.dem_path)
        return path if path and os.path.isfile(path) else None
    except Exception:  # noqa: BLE001 - no DEM: the GIS code falls back to the distance rule and warns
        return None


def _detect_radio_climatic_zone(lat: float, lon: float, altitude: float) -> Dict[str, Any]:
    """Run `core.radio_climatic_zone` and normalise whatever it returns to
    `{"zone": str, "name": str | None, "dc": float | None}`."""
    if _rcz is None:
        raise RuntimeError("core.radio_climatic_zone is not available - choose the zone manually.")
    fn = None
    for name in ("detect_zone", "get_radio_climatic_zone", "get_zone", "lookup_zone",
                 "classify_zone", "detect_radio_climatic_zone", "determine_radio_climatic_zone"):
        fn = getattr(_rcz, name, None)
        if callable(fn):
            break
    if not callable(fn):
        raise RuntimeError("core.radio_climatic_zone has no recognised lookup function.")

    import inspect
    sig = inspect.signature(fn)
    params = list(sig.parameters.keys())

    out = None
    if len(params) >= 4 and 'coastline_gdf' in params:
        # It's the old GIS-heavy function: determine_radio_climatic_zone(lon, lat, alt, gdf)
        try:
            gdf = _load_coastline_gdf()
        except Exception as e:
            raise RuntimeError(f"Failed to load coastline shapefile for zone detection: {e}")
        # NOTE: the function signature is (station_lon, station_lat, station_alt, coastline_gdf).
        # Errors raised by the zone function itself are NOT labelled as a coastline-loading problem.
        out = fn(lon, lat, altitude, gdf)
    else:
        # New signature: (lat, lon)
        out = fn(lat, lon)

    zone: Optional[str] = None
    name: Optional[str] = None
    dc: Optional[float] = None
    if isinstance(out, str):
        zone = out
    elif isinstance(out, dict):
        zone = out.get("zone") or out.get("zone_code") or out.get("code")
        name = out.get("zone_name") or out.get("name")
        dc = out.get("dc") if out.get("dc") is not None else out.get("dc_km")
    elif isinstance(out, (tuple, list)) and out:
        zone = out[0]
        name = out[1] if len(out) > 1 and isinstance(out[1], str) else None
        dc = out[2] if len(out) > 2 else None

    zone = str(zone).upper() if zone else None
    if zone not in pc.ZONES:
        raise RuntimeError(f"Zone detection returned {out!r}, which is not one of {pc.ZONES}.")
    return {"zone": zone, "name": name, "dc": dc}



# Horizon profile settings (the same density the old precomputed grid was meant to approximate
# at the single-station defaults): 100 km radius, a DEM sample every 0.5 km, every 5 degrees.
HORIZON_MAX_DISTANCE_KM = 100.0
HORIZON_STEP_KM = 0.5
HORIZON_AZIMUTH_STEP_DEG = 5


def _query_horizon(lat: float, lon: float, dem_path: Optional[str] = None, *,
                   antenna_height_m: float = 0.0, k_factor: Optional[float] = None,
                   start_km: Optional[float] = None) -> Dict[str, Any]:
    """Horizon profile and exact ground altitude computed AT (lat, lon) from the DEM.

    Slow (a few seconds of DEM reads for 72 azimuths x 200 samples): call it through
    ``run.io_bound``. ``dem_path`` None = the bundled / $LBC_DEM_PATH DEM. The record has the same
    shape the old grid-DB lookup returned (see core.horizon_core.compute_site_horizon).
    """
    from core.horizon_core import compute_site_horizon  # lazy: pulls in rasterio / pyproj

    return compute_site_horizon(
        dem_path or resolve_dem_path(None), lat, lon,
        max_distance_km=HORIZON_MAX_DISTANCE_KM, step_km=HORIZON_STEP_KM,
        azimuth_increment=HORIZON_AZIMUTH_STEP_DEG,
        start_km=start_km, antenna_height_m=antenna_height_m, k_factor=k_factor or None)


def _detect_rain_zone(lat: float, lon: float, txt_path: Optional[str]) -> Dict[str, Any]:
    """R0.01 from the ITU-R P.837-8 map and the nearest rain zone (slow: parses a 1441x2881 grid
    the first time; ``rain_zone`` caches it afterwards)."""
    from core import rain_zone as rz  # lazy

    r001 = rz.get_r001_from_txt(lat, lon, txt_path or None)
    return {"r001": r001, "zone": rz.get_rain_zone_from_r001(r001)}


# ---------------------------------------------------------------------------
# Mode 1 profile + helpers now live in core/ (importable headless / in tests). Re-exported here
# so every existing ``from ui.step5_pane import ...`` keeps working.
# ---------------------------------------------------------------------------
from core.coordination_profile import (  # noqa: E402,F401
    DEFAULT_AZIMUTH_STEP_DEG,
    DEFAULT_GIS_RAY_KM,
    GIS_RAY_RANGE_KM,
    GT_MODE_FIXED,
    GT_MODE_MANUAL,
    GT_MODE_SECTOR_ARC,
    GT_MODE_SECTOR_FREE,
    GT_MODES,
    GT_NOT_FILED_NOTE,
    _PATH_CACHE_SIZE,
    _az_in_sector,
    _gis_path_composition,
    _gis_ray_length_km,
    _gt_and_phi_at_azimuth,
    _gt_at_azimuth,
    _mode1_runner,
    _path_cache,
    _path_cache_lock,
    _pos_or_zero,
    _profile_dh,
    _satellite_pointing,
    _sector_gt_and_phi,
    _sector_gt_details,
    _sector_phi_min,
    compute_mode1_profile,
    gt_mode_banner,
    mode1_warning_text,
)


# ---------------------------------------------------------------------------
# Mode 2 contour geometry (AP7 Annex 2, Eq. 83): an OFFSET circle
# ---------------------------------------------------------------------------
# The mode (2) contour is a circle of radius dr whose CENTRE lies delta_d km from the earth
# station along the earth-station -> satellite azimuth az_s (NOT a circle centred on the
# station). For an azimuth theta, with phi = theta - az_s, the distance from the station to
# that circle is
#     d2(theta) = delta_d*cos(phi) + sqrt(dr^2 - (delta_d*sin(phi))^2)
# and the final required distance is max(d1(theta), d2(theta)).
def mode2_centre_azimuth(gt_geometry: Optional[Dict[str, Any]]) -> Tuple[Optional[float], Optional[str]]:
    """(az_s, None) with az_s = earth-station -> satellite azimuth in degrees (0 = north,
    clockwise) from the Step 1 satellite-pointing code (_satellite_pointing), or
    (None, reason) when it is unavailable: manual Gt (no ``gt_geometry``), an operating-sector
    antenna, or a Case 2 inclined orbit (no single satellite direction)."""
    if not gt_geometry:
        return None, "Gt was entered manually, so there is no satellite geometry"
    if gt_geometry.get("sector"):
        return None, "the antenna is an operating-sector what-if, so there is no single satellite direction"
    pointing = _satellite_pointing(gt_geometry)
    if pointing is None:
        return None, "the satellite direction is not a single fixed azimuth (inclined orbit / undefined)"
    return float(pointing[0]) % 360.0, None


def mode2_circle_geometry(mode2: Optional[Dict[str, Any]]) -> Tuple[float, float, Optional[float]]:
    """(dr_km, delta_d_km used for the centre offset, az_s in degrees or None) of a stored
    mode (2) result. The offset is 0 (concentric circle) when the result carries no centre
    azimuth - e.g. manual Gt, or a result saved before the offset geometry existed."""
    dr = float(mode2["dr_km"])
    az_s = mode2.get("contour_centre_az_deg")
    dd = mode2.get("contour_centre_offset_km")
    if az_s is None or dd is None:
        return dr, 0.0, None
    return dr, float(dd), float(az_s)


def mode2_azimuth_distance(az_deg: float, mode2: Dict[str, Any]) -> float:
    """d2(theta): distance (km) from the earth station to the mode (2) circle along azimuth
    ``az_deg``. Equals dr for the concentric fallback (no az_s / delta_d = 0)."""
    dr, dd, az_s = mode2_circle_geometry(mode2)
    if az_s is None or dd <= 0.0:
        return dr
    phi = math.radians(float(az_deg) - az_s)
    return dd * math.cos(phi) + math.sqrt(max(0.0, dr * dr - (dd * math.sin(phi)) ** 2))


def mode2_circle_points(mode2: Dict[str, Any], step_deg: float = 1.0) -> Tuple[List[float], List[float]]:
    """(theta in radians, d2 in km) tracing the mode (2) circle as seen from the earth station,
    for a polar plot (0 = north, clockwise). Closed (last point = first)."""
    n = max(1, int(round(360.0 / step_deg)))
    azs = [k * 360.0 / n for k in range(n + 1)]
    return [math.radians(a) for a in azs], [mode2_azimuth_distance(a, mode2) for a in azs]


def combine_with_mode2(profile: Optional[List[Tuple[float, float]]],
                       mode2: Optional[Dict[str, Any]]) -> Optional[List[Tuple[float, float]]]:
    """AP7 S1.6: final(theta) = max(d1(theta), d2(theta)) with the OFFSET mode (2) circle.
    None when either input is missing."""
    if not profile or not mode2:
        return None
    return [(az, max(d1, mode2_azimuth_distance(az, mode2))) for az, d1 in profile]


def mode2_centre_description(mode2: Dict[str, Any]) -> str:
    """One-line description of where the mode (2) circle is centred (for labels/legends)."""
    _dr, dd, az_s = mode2_circle_geometry(mode2)
    if az_s is None:
        return "centred on the station (concentric fallback)"
    return f"centre {dd:.1f} km from the station towards az {az_s:.1f}\u00b0"


def _safe_float(value: Any, default: float = 0.0) -> float:
    """float(value), or ``default`` when it is missing / not finite."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return default
    return v if math.isfinite(v) else default


def run_coordination(params: Dict[str, Any], pt: float, gt: float, gr: float, pr_p: float,
                     gt_geometry: Optional[Dict[str, Any]],
                     frequency_ghz: Optional[float] = None) -> Dict[str, Any]:
    """Mode 1 profile + Mode 2 + the AP7 S1.6 combined contour (worker-thread entry point;
    touches no UI).

    ``frequency_ghz`` runs both modes at that frequency instead of ``params["frequency_GHz"]``
    (``params`` itself is not modified). The other arguments must already be the values for
    that frequency: ``pt``, ``gr`` and ``pr_p`` (Lb(p) terms; Table 7/8/9 values for the
    frequency), ``gt_geometry`` (D/lambda and Gmax at that frequency) and the per-frequency
    entries of ``params`` (is_transmitter, gx, ...). ``build_frequency_plan`` prepares all of
    these. ``out["frequency_ghz"]`` is the frequency actually used. Called without
    ``frequency_ghz`` it behaves exactly as before (Step 8 mitigation relies on that).

    ``out["final_contour"]`` is ``[(azimuth, max(d1, d2)), ...]``: d1 is the mode (1) distance and
    d2(theta) = delta_d*cos(phi) + sqrt(dr^2 - (delta_d*sin(phi))^2), phi = theta - az_s, is the
    distance to the mode (2) circle, which has radius dr and is CENTRED delta_d km from the
    station towards the satellite azimuth az_s (see mode2_azimuth_distance). az_s comes from the
    Step 1 satellite pointing; when it is unavailable (manual Gt, sector antenna, inclined
    orbit) the circle falls back to being concentric (d2 = dr) and
    ``out["mode2"]["geometry_warning"]`` says so. ``out["mode2"]`` additionally carries
    ``contour_centre_az_deg`` / ``contour_centre_offset_km`` (the centre used). If delta_d > dr
    the offset is limited to dr and a warning is set. ``final_contour`` is None when mode (2)
    was not computed or there is no mode (1) profile. A mode (2) failure never discards the
    mode (1) results; it is recorded in ``mode2_error``.
    """
    if frequency_ghz is not None and float(frequency_ghz) != float(params["frequency_GHz"]):
        params = {**params, "frequency_GHz": float(frequency_ghz)}
    out = compute_mode1_profile(params, pt, gt, gr, pr_p, gt_geometry)
    out["frequency_ghz"] = float(params["frequency_GHz"])
    out["mode2"], out["mode2_error"], out["final_contour"] = None, None, None
    if params.get("rain_zone"):
        try:
            if float(params["p_percent"]) <= 0.001:
                # Same guard as the Streamlit app: Eq. 63-67 are defined for p > 0.001 %.
                raise ValueError(f"p = {params['p_percent']:g}% is outside the Annex 2 range "
                                 "(p must be > 0.001%).")
            mode2_result = pc.run_mode2(
                pt, pr_p, params["frequency_GHz"], params["p_percent"], params["rain_zone"],
                params["latitude"], params["longitude"], params["elevation_angle"],
                params["gx"], params["step"])
            mode2_result = dict(mode2_result)           # augmented below; core result untouched
            dr_km = float(mode2_result["dr_km"])
            az_s, why = mode2_centre_azimuth(gt_geometry)
            warning = None
            centre_offset = 0.0
            if az_s is None:
                warning = (f"Mode 2 circle drawn CONCENTRIC with the station (not offset by "
                           f"delta_d = {_safe_float(mode2_result.get('delta_d_km')):.1f} km towards the "
                           f"satellite): {why}. The mode 2 distance may be wrong by up to delta_d.")
            else:
                dd = _safe_float(mode2_result.get("delta_d_km"))
                if dd < 0.0:
                    dd = 0.0
                if dd > dr_km:
                    warning = (f"delta_d = {dd:.1f} km is larger than dr = {dr_km:.1f} km: the offset "
                               f"was limited to dr (the circle then just touches the station).")
                    dd = dr_km
                centre_offset = dd
            mode2_result["contour_centre_az_deg"] = az_s
            mode2_result["contour_centre_offset_km"] = centre_offset
            mode2_result["geometry_warning"] = warning
            if warning:
                _log.warning("Mode 2 geometry: %s", warning)
            out["final_contour"] = combine_with_mode2(out["profile"], mode2_result)
            out["mode2"] = mode2_result
        except Exception as ex:  # noqa: BLE001
            out["mode2_error"] = str(ex)
    else:
        out["mode2_error"] = "No rain climatic zone selected - propagation mode (2) was skipped."
    return out


# ===========================================================================
# Multi-frequency planning (pure functions - no UI, safe in a worker thread)
# ===========================================================================
FREQ_MATCH_TOL_GHZ = 1e-3          # a group within 1 MHz of the saved frequency IS the saved one
FREQ_RANGE_GHZ = (0.1, 105.0)      # the range the Annex 1 band functions cover

# Which ITU table to try first for a frequency group, by direction (7 = transmitting ES,
# 8 = receiving ES, 9 = bidirectional). Receive / unknown keep Step 3's order (8, 7, 9).
_TABLE_ORDER: Dict[Optional[str], Tuple[str, ...]] = {
    "E": ("7", "9", "8"),
    "R": ("8", "7", "9"),
    None: ("8", "7", "9"),
}
_TABLE_LABEL = {"7": "Table 7", "8": "Table 8", "9": "Table 9"}


def _pos_num(value: Any) -> Optional[float]:
    """float(value) when it is a finite number > 0, else None (blank / 0 = missing)."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if (v == v and 0.0 < v < float("inf")) else None


def _group_direction(group: Optional[Dict[str, Any]]) -> Optional[str]:
    d = str((group or {}).get("direction") or (group or {}).get("emi_rcp") or "").strip().upper()
    return d if d in ("E", "R") else None


def _dir_label(direction: Optional[str]) -> str:
    return {"E": "Tx", "R": "Rx"}.get(direction, "?")


def lookup_victim_for_frequency(freq_ghz: float, direction: Optional[str],
                                modulation: str = "WORST", terrestrial_modulation: str = "WORST",
                                te_k: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """Gr, Pr(p), Te, B and Pt for one frequency from the ITU tables (RR Appendix 7 Tables 7/8/9).

    In Tables 7 and 8 "Gr" here is the gain Gx of the TERRESTRIAL station. "pt" is the Table 8
    power of the TERRESTRIAL transmitter (dBW, already in the reference bandwidth B) - the Pt a
    RECEIVING earth station's Lb(p) and L(p) must use; None when the chosen row has no such value
    (and always None for Tables 7/9). Table 8 gives it for analogue (Pt-A) and digital (Pt-N)
    TERRESTRIAL stations: ``terrestrial_modulation`` ("WORST" = the larger, "A", "N") picks one,
    see tables_data.terrestrial_pt(). ``modulation`` is the EARTH STATION's modulation (it picks
    the table row, i.e. its Gr / Pr(p) / Te / B / NL / Ms / W).

    Table 8 leaves Pr(p) blank in many bands (e.g. 3.4-4.2 GHz): it is then derived from the SAME
    row's B, NL, Ms, W and the earth station's own noise temperature ``te_k`` (SF.1006 Eq. 4),
    so Pt never depends on Pr(p) being printed. Without ``te_k`` such a row is not usable.

    Same selection as Step 3's "Use frequencies from imported ITU MDB file": the first table (in
    ``_TABLE_ORDER`` for the direction) with a row at this frequency that has BOTH Gr and Pr(p);
    among such rows a GSO row is preferred (this tool only supports GSO). Returns
    {"gr", "pr", "te", "b", "pt", "table", "band", "orbit", "n_rows", "modulation",
     "modulation_note", "pt_note", "pt_terrestrial_modulation", "pr_note", "p", "p_source",
     "p_note"} or None when nothing usable.

    ``p`` is the time percentage (%) of the SAME row (p (%) cell, else p0 / n; None when the row
    gives none), ``p_source`` its readable source and ``p_note`` how it was derived. Pr(p) is only
    valid for this p, so the prediction models must use it. The row selection is unchanged.
    """
    for alias in _TABLE_ORDER.get(direction, _TABLE_ORDER[None]):
        try:
            rows = tables_data.get_victim_parameters(alias, freq_ghz)
        except Exception:  # noqa: BLE001 - workbook missing / unreadable: caller falls back
            continue
        if alias == "8":        # a blank Pr(p) is derived (needs Te), not a reason to drop the row
            rows = [tables_data.with_computed_pr(r, te_k) for r in rows]
        usable = [r for r in rows
                  if _row_values(alias, r)["gr"] is not None and _row_values(alias, r)["pr"] is not None]
        if not usable:
            continue
        # GSO first; between A and N rows: ``modulation`` ("A" / "N" / "WORST" = largest Gr - Pr(p)).
        best, minfo = victim_modulation.pick_row(usable, lambda r: _row_values(alias, r), modulation)
        if best is None:        # the requested modulation has no usable row at this frequency
            continue
        v = _row_values(alias, best)
        pt_info = (tables_data.terrestrial_pt(best, terrestrial_modulation)
                   if alias == "8" else {"pt": None, "terrestrial_modulation": None, "note": None})
        p_info = time_percentage.row_p_info(best, alias, minfo["modulation"])
        return {"gr": v["gr"], "pr": v["pr"], "te": v["te"], "b": v["b"],
                "p": p_info["p"], "p_source": p_info["text"], "p_note": p_info["note"],
                "pt": pt_info["pt"],    # terrestrial transmitter power (Table 8 only), else None
                "pt_note": pt_info["note"], "pt_terrestrial_modulation": pt_info["terrestrial_modulation"],
                "pr_note": best.get("_pr_calc"),
                "table": _TABLE_LABEL.get(alias, alias), "band": best.get("Frequency Band"),
                "orbit": best.get("Orbit"), "n_rows": len(usable),
                "modulation": minfo["modulation"], "modulation_note": minfo.get("note")}
    return None


def table8_gap_reason(freq_ghz: float, te_k: Optional[float] = None) -> Optional[str]:
    """Why Table 8 gives no usable row at this frequency, for the "Pt missing" message: no Table 8
    row at all, rows without Gx, or rows whose blank Pr(p) cannot be derived (no Te / table
    value). None when nothing specific is known."""
    try:
        rows = tables_data.get_victim_parameters("8", freq_ghz)
    except Exception as ex:  # noqa: BLE001
        return f"Table 8 could not be read ({ex})"
    if not rows:
        return "no Table 8 row covers this frequency"
    with_gx = [r for r in rows if _row_values("8", r)["gr"] is not None]
    if not with_gx:
        return "the Table 8 row at this frequency has no Gx"
    reasons = [tables_data.with_computed_pr(r, te_k).get("_pr_reason") for r in with_gx]
    reasons = [x for x in reasons if x]
    return reasons[0] if reasons else None


def geometry_for_frequency(base_geom: Dict[str, Any], base_freq: float, freq_ghz: float,
                           group: Optional[Dict[str, Any]]) -> Tuple[Dict[str, Any], List[str]]:
    """The Step 1 Gt recipe (``wizard_results.gt_geometry``) re-targeted to another frequency.

    Only the frequency-dependent antenna terms change; the geometry (mode, zeta, delta0, K,
    i / is_max / step) is copied. The physical dish is the same at every frequency:
      * diameter D  = the group's own e_ant diameter, else the Step 1 diameter, else the Step 1
                      D/lambda scaled back to a diameter at ``base_freq``;
      * D/lambda    = D / lambda(f);
      * Gmax        = the group's own e_ant gain when it has one, else the Step 1 Gmax moved by
                      20*log10(f / base_freq) (fixed aperture, gain ~ f^2), else S.465 from D/lambda.
    Returns (geometry copy, notes).
    """
    notes: List[str] = []
    g = dict(base_geom)
    f = float(freq_ghz)
    lam = calculations.wavelength_from_ghz(f)
    grp = group or {}
    grp_d, grp_gain = _pos_num(grp.get("ant_diam_m")), _pos_num(grp.get("ant_gain_dbi"))
    base_dl, base_gmax = _pos_num(base_geom.get("d_over_lambda")), _pos_num(base_geom.get("gmax"))

    diam: Optional[float] = None
    if grp_d is not None:
        diam, d_src = grp_d, "antenna diameter of this group (e_ant)"
    elif _pos_num(base_geom.get("diameter")) is not None:
        diam, d_src = _pos_num(base_geom.get("diameter")), "Step 1 diameter"
    elif base_dl is not None and base_freq > 0:
        diam, d_src = base_dl * calculations.wavelength_from_ghz(base_freq), "Step 1 D/λ scaled with frequency"
    if diam is not None:
        dl = diam / lam
    else:  # no diameter anywhere: ITU defaults (S.465, else 3.7 m) at this frequency
        r = calculations.resolve_antenna_defaults(gmax_dbi=grp_gain, frequency_ghz=f)
        dl, diam, d_src = r["d_over_lambda"], r["diameter_m"], r["note"]

    if grp_gain is not None:
        gmax, g_src = grp_gain, "Gmax of this group (e_ant)"
    elif base_gmax is not None and base_freq > 0:
        gmax = base_gmax + 20.0 * math.log10(f / base_freq)
        g_src = f"Step 1 Gmax {base_gmax:.2f} dBi scaled from {base_freq:g} GHz"
    else:
        gmax, g_src = calculations.gmax_from_d_over_lambda(dl), "estimated from D/λ (S.465)"

    g.update({"d_over_lambda": dl, "gmax": gmax, "wavelength": lam, "diameter": diam})
    notes.append(f"Gt geometry at {f:.4f} GHz: D = {diam:.3f} m ({d_src}), D/λ = {dl:.2f}, "
                 f"Gmax = {gmax:.2f} dBi ({g_src})")
    return g, notes


def params_for_frequency(base: Dict[str, Any], freq_ghz: float, direction: Optional[str],
                         gx: Optional[float] = None,
                         p_percent: Optional[float] = None) -> Dict[str, Any]:
    """Copy of the accepted parameter set (``ppd_params``) for one frequency.

    Location, zone, N0, horizon profile, path composition and rain zone are the station's and
    stay as saved; so is p unless ``p_percent`` is given (the time percentage of the victim table
    row at this frequency, which dmax1 then follows). Changed: the frequency; dmin and dmax1
    (frequency-dependent auto-fill values);
    ``is_transmitter`` (Tx group -> True, Rx group -> False; unknown keeps the saved value);
    and Gx (the victim station's gain, used by mode 2) when given.
    """
    p = dict(base)
    p["frequency_GHz"] = float(freq_ghz)
    if _pos_num(p_percent) is not None:
        p["p_percent"] = float(p_percent)
    if direction == "E":
        p["is_transmitter"] = True
    elif direction == "R":
        p["is_transmitter"] = False
    p_pct = _pos_num(p.get("p_percent"))
    try:
        p["dmin"] = pc.dmin(float(freq_ghz), p["latitude"])
        p["dmax1"] = pc.dmax1(float(freq_ghz), p.get("zone"), p_pct)
    except Exception:  # noqa: BLE001 - informational only: the Annex 1 runners compute their own
        pass
    if gx is not None:
        p["gx"] = float(gx)
    return p


def _format_bandwidth(bw_hz: float) -> str:
    """Human-readable bandwidth, e.g. 36e6 -> '36 MHz', 12500 -> '12.5 kHz'."""
    for scale, unit in ((1e9, "GHz"), (1e6, "MHz"), (1e3, "kHz")):
        if bw_hz >= scale:
            return f"{bw_hz / scale:g} {unit}"
    return f"{bw_hz:g} Hz"


# ITU SNS schema (confirmed): grp.pwr_max is the maximum TOTAL peak envelope/aggregate power
# (dBW); the maximum power DENSITY (dBW/Hz) is emiss.pwr_ds_max. When the density is available
# Pt is derived from it (Appendix 7: Pt = density + 10*log10(B victim), see
# _plan_entry); only without a density does grp.pwr_max (total dBW) + the Bi/Bv rule apply.
# The note is carried to the UI in params["pt_unit_note"].
PT_UNIT_NOTE = ("No maximum power density (emiss.pwr_ds_max) available for this group: Pt is the "
                "interferer's TOTAL power grp.pwr_max (dBW, ITU SNS schema), reduced by the Bi/Bv "
                "bandwidth rule when the interferer is wider than the victim reference bandwidth B.")


def bandwidth_mismatch_db(interferer_bw_hz: Any, victim_bw_hz: Any) -> Optional[float]:
    """Bandwidth correction in dB to add to Pt, or None when no reduction applies.

    Pt must be the power INSIDE the victim reference bandwidth B (Bv):
      * Interferer narrower than or equal to Bv (Bi <= Bv): all its power falls inside B ->
        NO reduction (None).
      * Interferer wider than Bv (Bi > Bv): only the fraction Bv/Bi of its power falls inside
        B -> reduction = -10*log10(Bi / Bv), a NEGATIVE dB value added to Pt.
      * Missing / zero / non-finite bandwidth on either side -> no reduction (None).
    """
    bi, bv = _pos_num(interferer_bw_hz), _pos_num(victim_bw_hz)
    if bi is None or bv is None or not (math.isfinite(bi) and math.isfinite(bv)):
        return None
    if bi <= bv:
        return None
    return -10.0 * math.log10(bi / bv)


def bandwidth_mismatch_factor_db(interferer_bw_hz: Any, victim_bw_hz: Any) -> Optional[float]:
    """The RAW bandwidth ratio factor 10*log10(B_interferer / B_victim) in dB, or None when
    either bandwidth is missing. Positive = interferer wider than B (its power is reduced by
    this many dB when applied), zero/negative = interferer within B (no reduction is applied).
    Unlike ``bandwidth_mismatch_db`` it is returned for every case so the UI can always show
    the number; the dB actually added to Pt is -factor, and only when factor > 0."""
    bi, bv = _pos_num(interferer_bw_hz), _pos_num(victim_bw_hz)
    if bi is None or bv is None or not (math.isfinite(bi) and math.isfinite(bv)):
        return None
    return 10.0 * math.log10(bi / bv)


def _resolve_entry_p(base_params: Dict[str, Any], is_base: bool, row_p: Optional[float],
                     row_source: Optional[str]) -> Dict[str, Any]:
    """The p of one plan entry (see time_percentage.resolve_p). The BASE frequency honours a Step 5
    override (``p_user_override``); other frequencies always take their own row's p."""
    override = bool(base_params.get("p_user_override")) if is_base else False
    return time_percentage.resolve_p(base_params.get("p_percent"), override, row_p, row_source)


def _record_p(params: Dict[str, Any], pres: Dict[str, Any], notes: List[str], is_base: bool,
              f: Optional[float] = None) -> None:
    """Write the resolved p into ``params`` (+ source, warnings) and the entry's notes. When the
    base frequency's p changes (Step 3 changed after the parameters were saved) dmax1, which
    depends on p, follows it."""
    old = _pos_num(params.get("p_percent"))
    params["p_percent"] = float(pres["p"])
    params["p_source"] = pres["source"]
    params["p_from_table"] = bool(pres["from_table"])
    params["p_warnings"] = list(pres["warnings"])
    notes.append(f"p = {pres['p']:g} % ({pres['source']})")
    notes.extend("⚠ " + w for w in pres["warnings"])
    if is_base and f is not None and (old is None or abs(old - pres["p"]) > 1e-12 * max(old, 1.0)):
        try:
            params["dmax1"] = pc.dmax1(f, params.get("zone"), pres["p"])
            notes.append("dmax1 recomputed for this p")
        except Exception:  # noqa: BLE001 - informational only: the Annex 1 runners compute their own
            pass


def _plan_entry(base_params: Dict[str, Any], pt: float, gt: float, gr: float, pr_p: float,
                gt_geometry: Optional[Dict[str, Any]], group: Optional[Dict[str, Any]],
                freq_ghz: float, is_base: bool,
                victim_b_hz: Optional[float] = None,
                victim_mod: str = "WORST",
                terrestrial_mod: str = "WORST",
                base_rx_pt: Optional[float] = None,
                base_victim_table: Optional[str] = None,
                victim_p: Optional[float] = None,
                victim_p_source: Optional[str] = None) -> Dict[str, Any]:
    """Everything one frequency needs. The BASE frequency (the one saved in the Propagation
    Parameters dialog) uses the Step 1-3 values exactly as saved - the same inputs as a
    single-frequency run, which Step 8's mitigation re-runs. Every other frequency derives
    its own Pt, Gt geometry, Gr / Pr(p) / Gx and is_transmitter.

    Pt depends on the group's direction:
      * Tx / unknown groups: the earth station's own power. When the group carries a maximum
        power density: Pt = density + 10*log10(B victim) (Appendix 7; no Bi/Bv rule on top).
        Otherwise grp.pwr_max (taken as total dBW), else Step 2.
      * Rx groups (direction "R", Table 8): the earth station only RECEIVES, so its own Pt is
        meaningless. Lb(p) = Pt + Gt + Gx - Pr(p) and L(p) = Pt - Pr(p) (mode 2) use the power of
        the TERRESTRIAL transmitter from the Table 8 row ("pt" of lookup_victim_for_frequency;
        Pt-A / Pt-N picked by ``terrestrial_mod``). At the BASE frequency that is the Pt saved with
        the Step 3 row (``base_rx_pt``), so Pt, Gx and Pr(p) always come from one row; when Step 3
        saved a Table 8 victim (``base_victim_table == "8"``) the base frequency is an Rx one
        even if it is not one of the ITU groups. There is NO silent fallback: when the value is
        missing the entry gets ``pt_missing = True`` and a ``skip_reason`` starting with
        "Pt missing" (the frequency is not calculated and the warning is shown to the user).
    The bandwidth rule is applied to the Pt chosen here, afterwards.

    Time percentage p: it must come from the SAME Appendix 7 row as Gr / Pr(p). The BASE frequency
    uses the p saved in Step 3 (``victim_p``) - or the Step 5 value when the user typed a different
    one (``base_params["p_user_override"]``); every other frequency uses the p of the victim row
    looked up at that frequency (``victim["p"]``). A row without p keeps the Step 5 value and says
    so. ``params["p_percent"]`` / ``["p_source"]`` / ``["p_warnings"]`` carry the result; p is never
    clamped or replaced to fit a model: a p outside a model's range surfaces as that model's error."""
    direction = _group_direction(group)
    if direction is None and is_base and base_victim_table == "8":
        direction = "R"                 # Step 3 saved a Table 8 (receiving ES) victim
    te_k = _pos_num((group or {}).get("noise_t"))   # the earth station's own Te (K), for Pr(p)
    pt_source = "step2"                 # "step2" | "grp_pwr_max" | "table8" | "table8_step3" | "missing"
    pt_missing_reason: Optional[str] = None
    base_f = float(base_params["frequency_GHz"])
    notes: List[str] = []
    victim: Optional[Dict[str, Any]] = None

    if is_base:
        params, e_pt, e_gt, e_gr, e_pr, geom = dict(base_params), pt, gt, gr, pr_p, gt_geometry
        pres = _resolve_entry_p(base_params, True, victim_p, victim_p_source)
        _record_p(params, pres, notes, True, f=float(base_params["frequency_GHz"]))
        notes.append("Saved propagation parameters and Step 1-3 values used as entered"
                     + ("" if group is not None else " (frequency is not one of the ITU groups)"))
    else:
        grp_pwr = (group or {}).get("pwr_max_dbw")
        e_pt = float(grp_pwr) if grp_pwr is not None else pt
        pt_source = "grp_pwr_max" if grp_pwr is not None else "step2"
        if direction != "R":
            notes.append(f"Pt = {e_pt:.2f} dBW (" + ("grp.pwr_max of this group)" if grp_pwr is not None
                                                    else "Step 2 value: this group has no pwr_max)"))
        victim = lookup_victim_for_frequency(freq_ghz, direction, victim_mod, terrestrial_mod, te_k)
        if victim is not None:
            e_gr, e_pr, gx = victim["gr"], victim["pr"], victim["gr"]
            m = victim.get("modulation")
            notes.append(f"Gr = {e_gr:.2f} dBi, Pr(p) = {e_pr:.2f} dBW from {victim['table']}, "
                         f"{victim['band']}"
                         + (f", modulation {m}" + (" (worst case)" if victim_mod == "WORST" else "")
                            if m else ""))
            if victim.get("modulation_note"):
                notes.append(victim["modulation_note"])
            if victim.get("pr_note"):
                notes.append(victim["pr_note"])
        else:
            e_gr, e_pr, gx = gr, pr_p, None
            notes.append("No ITU table row with both Gr and Pr(p) at this frequency: "
                         "Step 3 values used")
        pres = _resolve_entry_p(base_params, False, (victim or {}).get("p") if victim is not None else victim_p,
                                (victim or {}).get("p_source") if victim is not None else victim_p_source)
        params = params_for_frequency(base_params, freq_ghz, direction, gx, pres["p"])
        _record_p(params, pres, notes, False)
        e_gt, geom = gt, None
        if gt_geometry:
            try:
                geom, gnotes = geometry_for_frequency(gt_geometry, base_f, freq_ghz, group)
                notes.extend(gnotes)
            except Exception as ex:  # noqa: BLE001
                geom = gt_geometry
                notes.append(f"Gt geometry could not be re-targeted ({ex}); Step 1 geometry used")
        else:
            notes.append("Gt entered manually in Step 1: the same Gt is used at every frequency")

    # ---- Receive-earth-station groups: Pt = the TERRESTRIAL transmitter's power (Table 8) ----
    pt_note: Optional[str] = None
    if direction == "R":
        if is_base and base_rx_pt is not None:
            # The Pt saved in Step 3 with the Gx / Pr(p) of the SAME Table 8 row.
            e_pt, pt_source = float(base_rx_pt), "table8_step3"
            pt_note = (f"Rx group: Pt = {e_pt:.2f} dBW is the terrestrial transmitter power of the "
                       "Table 8 row chosen in Step 3 (same row as Gx and Pr(p); NOT the earth "
                       "station's own Pt)")
            notes.append(pt_note)
        else:
            v_pt = victim
            if v_pt is None:
                try:
                    v_pt = lookup_victim_for_frequency(freq_ghz, direction, victim_mod,
                                                       terrestrial_mod, te_k)
                except Exception:  # noqa: BLE001 - workbook missing / unreadable
                    v_pt = None
            tbl_pt = (v_pt or {}).get("pt")
            if tbl_pt is not None and (v_pt or {}).get("table") == _TABLE_LABEL["8"]:
                e_pt, pt_source = float(tbl_pt), "table8"
                pt_note = (f"Rx group: Pt = {e_pt:.2f} dBW is the terrestrial transmitter power from "
                           f"{v_pt['table']}, {v_pt['band']} (NOT the earth station's own Pt)")
                notes.append(pt_note)
                if v_pt.get("pt_note"):
                    notes.append(v_pt["pt_note"])
            else:
                pt_source = "missing"
                if v_pt is None:
                    why = " (" + (table8_gap_reason(freq_ghz, te_k)
                                  or "no Table 8 row with both Gx and Pr(p) at this frequency") + ")"
                else:
                    why = " (" + (v_pt.get("pt_note") or "the chosen Table 8 row has no Pt") + ")"
                pt_missing_reason = (
                    "Pt missing: this is a receiving earth station group (Rx) and no terrestrial "
                    "transmitter power (Pt) could be taken from Table 8 for it" + why
                    + ". The earth station's own Pt is not used for Rx groups, so this frequency "
                    "is skipped.")
                notes.append("⚠ " + pt_missing_reason)
                _log.warning("Frequency %.4f GHz (Rx): %s", freq_ghz, pt_missing_reason)
    params["pt_source"] = pt_source

    # Bandwidth of the ITU group: its own grp bandwidth column when available, otherwise the
    # FULL freq_max - freq_min span (see itu_import.extract_all_frequencies, "bandwidth_source"),
    # and the victim's reference bandwidth B, both made available through params.
    bw_hz = _pos_num((group or {}).get("bandwidth_hz"))
    if direction == "R":
        # For an Rx group the interferer is the terrestrial transmitter, whose bandwidth is not
        # known here: the group's bandwidth belongs to the earth station's own receive channel.
        # So no interferer bandwidth -> the rule below leaves the Table 8 Pt unchanged.
        # Table 8's Pt is used as given (it already refers to the reference bandwidth B).
        bw_hz = None
    params["bandwidth_hz"] = bw_hz
    params["interferer_bandwidth_hz"] = bw_hz
    params["interferer_bw_source"] = (group or {}).get("bandwidth_source") if bw_hz is not None else None
    params["pt_unit_note"] = (
        "Pt is the terrestrial transmitter power from ITU Table 8 (dBW); grp.pwr_max is not used "
        "for Rx groups." if direction == "R" else PT_UNIT_NOTE)
    # The base frequency does not look up its victim above; do it here for B only (Gr / Pr(p)
    # of the base entry stay exactly as saved).
    # B_victim: for the BASE frequency it is the reference bandwidth of the victim the user
    # fixed in Step 3 (chosen beam -> Table 7/8 row, or the Pr(p) calculator's B), so the factor
    # always matches the Gr / Pr(p) / Te used everywhere else. Other frequencies derive their
    # own victim from the ITU tables at that frequency.
    victim_bw_hz: Optional[float] = None
    victim_bw_source: Optional[str] = None
    if is_base and _pos_num(victim_b_hz) is not None:
        victim_bw_hz = _pos_num(victim_b_hz)
        victim_bw_source = "Step 3 victim (chosen beam / table row)"
    else:
        victim_for_bw = victim
        # The BASE frequency must only use the victim the user fixed in Step 3: when Step 3 gave no
        # B (victim_b_hz is None), do NOT borrow one from an ITU table row the user never chose.
        # Then B is unknown -> Pt is not derived from the power density and no Bi/Bv rule applies.
        if victim_for_bw is None and bw_hz is not None and not is_base:
            try:
                victim_for_bw = lookup_victim_for_frequency(freq_ghz, direction, victim_mod,
                                                            terrestrial_mod, te_k)
            except Exception:  # noqa: BLE001 - no victim B -> no correction
                victim_for_bw = None
        victim_bw_hz = _pos_num((victim_for_bw or {}).get("b"))
        if victim_bw_hz is not None:
            victim_bw_source = f"{victim_for_bw.get('table')} lookup at this frequency"
    if is_base and victim_bw_hz is None:
        notes.append("No victim reference bandwidth B from Step 3 for the base frequency: B is not "
                     "taken from the ITU tables, so the power density and the bandwidth rule are not used")
    # No victim B from Step 3, but the filing carries a power density: the density can only be
    # turned into Pt with a B. Rather than silently keeping the TOTAL power (grp.pwr_max, tens of
    # dB too high), use the reference bandwidth of the ITU table row for this frequency as an
    # explicit, loudly flagged default. Step 3 (an explicit victim choice) always wins.
    if (victim_bw_hz is None and direction != "R"
            and (group or {}).get("pwr_dens_dbw_hz") is not None):
        try:
            _dv = lookup_victim_for_frequency(freq_ghz, direction, victim_mod, terrestrial_mod, te_k)
        except Exception:  # noqa: BLE001 - workbook missing / unreadable: no default
            _dv = None
        _b_default = _pos_num((_dv or {}).get("b"))
        if _b_default is not None:
            victim_bw_hz = _b_default
            victim_bw_source = (f"ITU {_dv.get('table')} default ({_dv.get('band')}) - "
                                "no victim chosen in Step 3")
            notes.append(f"WARNING: no victim reference bandwidth from Step 3; B = "
                         f"{_format_bandwidth(_b_default)} taken from the ITU {_dv.get('table')} row "
                         f"({_dv.get('band')}) as a default. Choose the victim in Step 3 to confirm it "
                         "(Gr and Pr(p) are still the values saved in Steps 2-3).")
    params["victim_bandwidth_hz"] = victim_bw_hz
    params["victim_bw_source"] = victim_bw_source

    # ---- Pt from the filing's maximum power DENSITY (RR Appendix 7: Pt = power in B) ----------
    # Pt = density(dBW/Hz) + 10*log10(B_victim). A density is already normalised to the victim
    # reference bandwidth, so the Bi/Bv bandwidth rule below must NOT be applied on top of it.
    # Tx / unknown groups only (Rx groups take Pt from Table 8). The BASE frequency keeps a Pt the
    # user typed over the imported one in Step 2 (it is only replaced when Step 2 still holds the
    # value that was auto-filled from the import).
    density_used = False
    dens_db = (group or {}).get("pwr_dens_dbw_hz")
    if direction != "R" and dens_db is not None:
        pt_dens = pt_from_power_density(dens_db, victim_bw_hz) if victim_bw_hz is not None else None
        if pt_dens is None:
            notes.append(f"WARNING: power density {float(dens_db):.2f} dBW/Hz found but no victim "
                         f"reference bandwidth B: Pt was NOT derived from it. Pt = {float(e_pt):.2f} dBW "
                         "(grp.pwr_max = total power / Step 2 value) can be tens of dB too high - choose "
                         "the victim (Table 7 row) in Step 3.")
        else:
            imported = []
            if (group or {}).get("pwr_max_dbw") is not None:
                imported.append(float(group["pwr_max_dbw"]))
            if bw_hz is not None:
                prov = pt_from_power_density(dens_db, bw_hz)       # the provisional import value
                if prov is not None:
                    imported.append(prov)
            user_value = is_base and not any(abs(float(pt) - v) < 1e-6 for v in imported)
            if user_value:
                notes.append(f"Power density {float(dens_db):.2f} dBW/Hz is available, but Step 2 holds "
                             f"a Pt ({float(pt):.2f} dBW) that differs from the imported one: the value "
                             "entered by the user is kept")
            else:
                e_pt, pt_source, density_used = float(pt_dens), "grp_power_density", True
                params["pt_source"] = pt_source
                params["pt_unit_note"] = ("Pt = emiss.pwr_ds_max + 10*log10(B victim) "
                                          f"(dBW/Hz -> dBW). {PWR_DENS_NOTE}")
                notes.append(f"Pt = {e_pt:.2f} dBW = power density {float(dens_db):.2f} dBW/Hz + "
                             f"10*log10({_format_bandwidth(victim_bw_hz)}) (victim reference bandwidth B)")

    if bw_hz is not None:
        _log.info("Frequency %.4f GHz: interferer bandwidth %s (%s)", freq_ghz,
                  _format_bandwidth(bw_hz), params.get("interferer_bw_source"))
    # Bandwidth correction: Pt must be the power inside the victim reference bandwidth B.
    # Interferer WIDER than B -> reduction -10*log10(Bi/Bv) (negative dB) added to Pt for this
    # frequency only. Interferer narrower than or equal to B (all its power is inside B), or a
    # missing / zero bandwidth on either side -> original Pt, no reduction.
    pt_before_bw = e_pt
    bw_eff_hz = None if density_used else bw_hz     # a power density already refers to B
    bw_factor_db = bandwidth_mismatch_factor_db(bw_eff_hz, victim_bw_hz)   # raw 10*log10(Bi/Bv)
    bw_reduction_db = bandwidth_mismatch_db(bw_eff_hz, victim_bw_hz)       # applied part (<= 0) or None
    if bw_reduction_db is not None:
        e_pt = e_pt + bw_reduction_db
        bw_note = (f"Applied bandwidth correction: {bw_reduction_db:.2f} dB on Pt "
                   f"(interferer BW {_format_bandwidth(bw_hz)} > victim reference BW "
                   f"{_format_bandwidth(victim_bw_hz)}: only the part inside B counts)")
        notes.append(bw_note + f"; effective Pt = {e_pt:.2f} dBW")
        _log.info("Frequency %.4f GHz: bandwidth mismatch %.2f dB applied to Pt", freq_ghz, bw_reduction_db)
    elif density_used:
        notes.append("Bandwidth correction not applied: Pt was derived from the power density in the "
                     "victim reference bandwidth B, so it already counts only the power inside B")
    elif bw_hz is None:
        notes.append("Bandwidth correction not applied: "
                     + ("Rx group - the terrestrial transmitter's bandwidth is not known"
                        if direction == "R" else "no bandwidth for this group"))
    elif victim_bw_hz is None:
        notes.append(f"Bandwidth correction not applied: no victim reference bandwidth "
                     f"(interferer bandwidth {_format_bandwidth(bw_hz)})")
    else:
        notes.append(f"Bandwidth correction not applied: interferer BW "
                     f"{_format_bandwidth(bw_hz)} <= victim reference BW {_format_bandwidth(victim_bw_hz)} "
                     f"(all its power falls inside B; raw factor {bw_factor_db:+.2f} dB shown for information)")
    params["bw_reduction_db"] = bw_reduction_db
    params["bw_factor_db"] = bw_factor_db
    params["pt_before_bw_dbw"] = float(pt_before_bw)
    params["bw_note"] = bw_note if bw_reduction_db is not None else notes[-1]

    entry: Dict[str, Any] = {
        "key": freq_key(freq_ghz), "frequency_ghz": float(params["frequency_GHz"]),
        "direction": direction, "group": group, "is_base": is_base,
        "params": params, "pt": float(e_pt), "gt": float(e_gt), "gr": float(e_gr),
        "pr_p": float(e_pr), "geometry": geom, "victim": victim, "notes": notes,
        "skip_reason": pt_missing_reason, "pt_missing": pt_missing_reason is not None,
    }
    lo, hi = FREQ_RANGE_GHZ
    if not lo <= entry["frequency_ghz"] <= hi and entry["skip_reason"] is None:
        entry["skip_reason"] = f"{entry['frequency_ghz']:g} GHz is outside the supported {lo:g}-{hi:g} GHz range"
    return entry


def _entry_rank(e: Dict[str, Any]) -> Tuple[Any, ...]:
    """Worst case first, used only when two groups share one dictionary key."""
    gmax = (e["geometry"] or {}).get("gmax")
    return (e["skip_reason"] is None, e["is_base"], e["direction"] == "E",
            e["pt"] + (gmax if gmax is not None else e["gt"]))


def build_frequency_plan(base_params: Dict[str, Any], pt: float, gt: float, gr: float, pr_p: float,
                         gt_geometry: Optional[Dict[str, Any]],
                         groups: Optional[List[Dict[str, Any]]],
                         victim_b_hz: Optional[float] = None,
                         victim_mod: str = "WORST",
                         terrestrial_mod: str = "WORST",
                         base_rx_pt: Optional[float] = None,
                         base_victim_table: Optional[str] = None,
                         victim_p: Optional[float] = None,
                         victim_p_source: Optional[str] = None
                         ) -> Tuple[List[Dict[str, Any]], List[str]]:
    """One plan entry per frequency to calculate, plus run-level notes.

    ``terrestrial_mod`` ("WORST" / "A" / "N") picks Pt-A / Pt-N of Table 8 for receiving-earth-
    station groups; ``base_rx_pt`` / ``base_victim_table`` are the terrestrial Pt and table that
    Step 3 saved with the victim's Gx / Pr(p) (``wizard_results.pt_terr`` / ``victim_table``), used
    for the base frequency so that Pt, Gx and Pr(p) come from one Table 8 row.

    ``victim_p`` / ``victim_p_source`` are the time percentage of that same Step 3 table row
    (``wizard_results.victim_p`` / ``victim_p_source``): the base frequency's p (unless the user typed
    one in Step 5); other frequencies use the p of their own victim row.

    ``victim_b_hz`` is the victim reference bandwidth saved in Step 3 (``wizard_results.final_b``);
    it is B_victim of the bandwidth mismatch factor for the base frequency.
    ``groups`` is ``state.itu_import.all_frequencies``. With no groups the plan is the saved
    frequency alone (a single-frequency run, as before). Otherwise it is every group, in table
    order; if none of them is the saved frequency, the saved frequency is calculated too (first),
    so the saved parameters, Step 8 mitigation and the results always agree.

    Results are keyed by frequency, so groups with the same centre frequency collapse into one
    entry: the saved one, else Tx before Rx, else the highest Pt + Gmax (worst case); the dropped
    ones are named in that entry's notes. Entries are returned in first-appearance order.
    Slow only because of the ITU table lookups: call it through ``run.io_bound``.
    """
    f0 = float(base_params["frequency_GHz"])
    usable = [(g, c) for g in (groups or []) for c in [_pos_num(g.get("freq_center_ghz"))] if c is not None]
    run_notes: List[str] = []
    skipped = len(groups or []) - len(usable)
    if skipped:
        run_notes.append(f"{skipped} frequency group(s) without a usable centre frequency were ignored.")

    base_idx: Optional[int] = None
    if usable:
        idx = min(range(len(usable)), key=lambda i: abs(usable[i][1] - f0))
        if abs(usable[idx][1] - f0) <= FREQ_MATCH_TOL_GHZ:
            base_idx = idx

    entries: List[Dict[str, Any]] = []
    if base_idx is None and usable:
        run_notes.append(f"The saved frequency {f0:g} GHz is not one of the ITU groups; it is "
                         "calculated as well so Step 8 stays consistent with the saved parameters.")
    if base_idx is None:
        entries.append(_plan_entry(base_params, pt, gt, gr, pr_p, gt_geometry, None, f0, True,
                                   victim_b_hz, victim_mod, terrestrial_mod,
                                   base_rx_pt, base_victim_table, victim_p, victim_p_source))
    for i, (g, c) in enumerate(usable):
        entries.append(_plan_entry(base_params, pt, gt, gr, pr_p, gt_geometry, g,
                                   f0 if i == base_idx else c, i == base_idx, victim_b_hz,
                                   victim_mod, terrestrial_mod, base_rx_pt, base_victim_table,
                                   victim_p, victim_p_source))

    merged: Dict[float, Dict[str, Any]] = {}
    for e in entries:
        cur = merged.get(e["key"])
        if cur is None:
            merged[e["key"]] = e
            continue
        win, lose = (e, cur) if _entry_rank(e) > _entry_rank(cur) else (cur, e)
        dropped = (lose["group"] or {}).get("beam_name") or (lose["group"] or {}).get("grp_id") or "other"
        win["notes"].append(f"Another group at the same frequency ({dropped}) was not calculated "
                            "separately (results are keyed by frequency)")
        merged[e["key"]] = win
    return list(merged.values()), run_notes


def _entry_inputs(e: Dict[str, Any]) -> Dict[str, Any]:
    """The inputs a frequency was calculated with (stored in ``mode1_result["inputs"]``)."""
    grp = e["group"] or {}
    v = e["victim"] or {}
    return {
        "frequency_ghz": e["frequency_ghz"], "direction": e["direction"], "is_base": e["is_base"],
        "pt": e["pt"], "pt_source": e["params"].get("pt_source"), "gt_default": e["gt"], "gr": e["gr"], "pr_p": e["pr_p"],
        "gx": e["params"].get("gx"), "is_transmitter": e["params"].get("is_transmitter"),
        "bandwidth_hz": e["params"].get("bandwidth_hz"),
        "interferer_bandwidth_hz": e["params"].get("interferer_bandwidth_hz"),
        "interferer_bw_source": e["params"].get("interferer_bw_source"),
        "pt_unit_note": e["params"].get("pt_unit_note"),
        "victim_bandwidth_hz": e["params"].get("victim_bandwidth_hz"),
        "bw_reduction_db": e["params"].get("bw_reduction_db"),
        "bw_factor_db": e["params"].get("bw_factor_db"),
        "bw_note": e["params"].get("bw_note"),
        "pt_before_bw_dbw": e["params"].get("pt_before_bw_dbw"),
        "victim_bw_source": e["params"].get("victim_bw_source"),
        "grp_id": grp.get("grp_id"), "beam_name": grp.get("beam_name"),
        "table": v.get("table"), "band": v.get("band"),
        # time percentage used by the prediction models and where it came from (same Table row as Pr(p))
        "p_percent": e["params"].get("p_percent"), "p_source": e["params"].get("p_source"),
        "p_from_table": e["params"].get("p_from_table"), "p_warnings": list(e["params"].get("p_warnings") or []),
        "victim_row_p": v.get("p"),
        # the victim's own Te / B / modulation (border I/N must use these, not Step 3's, off-base)
        "victim_te": v.get("te"), "victim_b": v.get("b"), "victim_modulation": v.get("modulation"),
        "d_over_lambda": (e["geometry"] or {}).get("d_over_lambda"),
        "gmax": (e["geometry"] or {}).get("gmax"),
        "notes": list(e["notes"]),
    }


def p_info_lines(mode1_result: Optional[Dict[str, Any]]) -> List[str]:
    """CSV / report header lines for the time percentage p of a Mode 1 result: p, where it came
    from, the table row / modulation behind it and any warning. Empty when no inputs were recorded."""
    inp = (mode1_result or {}).get("inputs") or {}
    p = inp.get("p_percent")
    if p is None:
        return []
    lines = [f"p_percent = {p:g} % (source: {inp.get('p_source') or 'unknown'})"]
    row = ", ".join(x for x in (inp.get("table"), inp.get("band"),
                                f"modulation {inp['victim_modulation']}" if inp.get("victim_modulation") else None)
                    if x)
    if row:
        lines.append(f"victim table row at this frequency: {row}")
    lines.extend("WARNING: " + w for w in inp.get("p_warnings") or [])
    return lines


def diag_to_csv(diag: List[Dict[str, Any]], errors: Optional[List[Any]] = None,
                warning: Optional[str] = None,
                info_lines: Optional[List[str]] = None) -> bytes:
    """CSV of the per-azimuth diagnostics. ``errors`` = [(azimuth, message)] of azimuths that
    could not be computed: they are written as ``NOT COMPUTED`` rows, and ``warning`` (e.g. the
    INCOMPLETE text) as a first ``# WARNING`` line, so a partial result can never pass as full.
    ``info_lines`` are extra ``# ...`` header comments (time percentage p, its source, the table row);
    the p of every azimuth is also in the ``p_percent`` column."""
    buf = io.StringIO()
    cols = ["azimuth", "eps_h", "phi", "in_sector", "dh", "dtm", "dlm", "dc", "land_fraction", "path_source", "gt",
            "gt_mode", "gt_fallback", "p_percent", "lb_p", "km", "ah", "iterations", "terminated_by", "note"]
    w = csv.writer(buf)
    for line in info_lines or []:
        w.writerow(["# " + line])
    if warning:
        w.writerow(["# WARNING: " + warning])
    # Gt not from the filed pointing (sector what-if / legacy / manual): always in the header.
    banner = gt_mode_banner(diag)
    if banner and banner not in (warning or ""):
        w.writerow(["# WARNING: " + banner])
    w.writerow(["azimuth_deg", "eps_h_deg", "phi_deg", "in_operating_sector", "dh_km", "dtm_km", "dlm_km", "dc_km", "land_fraction",
                "path_composition_source", "Gt_dBi", "Gt_mode", "Gt_fallback_to_step1", "p_percent", "Lb_p_dB", "mode1_distance_km",
                "Ah_dB", "iterations", "terminated_by", "note"])
    for row in diag:
        w.writerow([row.get(c) for c in cols])
    for az, msg in errors or []:
        w.writerow([az] + [None] * (len(cols) - 2) + [f"NOT COMPUTED: {msg}"])
    return buf.getvalue().encode("utf-8")


# ---------------------------------------------------------------------------
# Export (CSV / XLSX)
# ---------------------------------------------------------------------------
# Why the old button did nothing: the app runs in a native pywebview window, and pywebview
# ignores the browser-style download that ``ui.download`` triggers. So in native mode the file
# is now written from Python after a native "Save as" dialog; in a normal browser the
# standard ``ui.download`` is still used.
_NUMBER_RE = re.compile(r"^-?(0|[1-9]\d*)(\.\d+)?([eE][-+]?\d+)?$")


def csv_bytes_to_xlsx(data: bytes, sheet_name: str = "Results") -> bytes:
    """Convert the CSV bytes produced by ``diag_to_csv`` / ``border_rows_to_csv`` into an .xlsx
    workbook (numbers stored as numbers, bold header, frozen header row, sized columns)."""
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    rows = list(csv.reader(io.StringIO(data.decode("utf-8-sig"))))
    wb = Workbook()
    ws = wb.active
    ws.title = sheet_name[:31]
    widths: Dict[int, int] = {}
    for r in rows:
        out = []
        for i, v in enumerate(r):
            cell: Any = v
            if v and _NUMBER_RE.match(v):
                try:
                    cell = float(v) if any(c in v for c in ".eE") else int(v)
                except ValueError:
                    cell = v
            out.append(cell)
            if not (r and r[0].startswith("#")):          # the "# WARNING" line must not widen column A
                widths[i] = max(widths.get(i, 8), min(len(str(v)) + 2, 45))
        ws.append(out)
    header_row = 2 if rows and rows[0] and rows[0][0].startswith("#") else 1
    if rows and len(rows) >= header_row:
        for c in ws[header_row]:
            c.font = Font(bold=True)
        ws.freeze_panes = ws.cell(row=header_row + 1, column=1)
    if header_row == 2:
        ws["A1"].font = Font(bold=True, color="C00000")
    for i, w in widths.items():
        ws.column_dimensions[get_column_letter(i + 1)].width = w
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


async def _save_export(data: bytes, filename: str, media_type: str) -> None:
    """Save ``data``: native "Save as" dialog in the desktop window, else a browser download."""
    window = None
    try:
        from nicegui import app
        window = app.native.main_window
    except Exception:  # noqa: BLE001 - not in native mode
        window = None

    if window is not None:
        try:
            import webview
            enum = getattr(webview, "FileDialog", None)
            dialog_type = enum.SAVE if enum is not None else webview.SAVE_DIALOG
            ext = os.path.splitext(filename)[1].lower()
            label = {".xlsx": "Excel files", ".png": "PNG images"}.get(ext, "CSV files")
            result = await window.create_file_dialog(
                dialog_type, save_filename=filename,
                file_types=(f"{label} (*{ext})", "All files (*.*)"))
        except Exception as exc:  # noqa: BLE001
            _log.warning("native save dialog unavailable (%s); using browser download", exc)
            window = None
        else:
            if isinstance(result, (list, tuple)):
                result = result[0] if result else None
            if not result:
                return                                    # cancelled
            path = str(result)
            if not path.lower().endswith(ext):
                path += ext
            try:
                with open(path, "wb") as fh:
                    fh.write(data)
            except OSError as exc:
                ui.notify(f"Could not save the file: {exc}", type="negative")
                return
            ui.notify("File saved", type="positive", caption=path)
            return

    ui.download(data, filename, media_type)               # normal browser


_XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def export_button(label: str, make_csv, basename: str, props: str = "outline no-caps") -> ui.button:
    """A button whose menu offers 'Download as CSV' / 'Download as XLSX'.

    ``make_csv`` is a callable returning the CSV bytes; ``basename`` has no extension."""

    async def _do(fmt: str) -> None:
        try:
            csv_data = make_csv()
            if fmt == "xlsx":
                await _save_export(csv_bytes_to_xlsx(csv_data), basename + ".xlsx", _XLSX_MIME)
            else:
                await _save_export(csv_data, basename + ".csv", "text/csv")
        except Exception as exc:  # noqa: BLE001
            _log.exception("export failed")
            ui.notify(f"Export failed: {exc}", type="negative")

    btn = ui.button(label, icon="download").props(props)
    with btn:
        with ui.menu():
            ui.menu_item("Download as CSV (.csv)", on_click=lambda: _do("csv"))
            ui.menu_item("Download as Excel (.xlsx)", on_click=lambda: _do("xlsx"))
    return btn


# ===========================================================================
# Propagation Parameters dialog
# ===========================================================================
def _state_number(label: str, obj: Any, attr: str, fmt: str = "%.4f", **kwargs: Any) -> ui.number:
    """A ui.number mirrored into ``obj.attr`` (used for the Step5Inputs auto-fill fields)."""
    el = ui.number(label, value=getattr(obj, attr), format=fmt, **kwargs).props("dense outlined")
    el.on_value_change(lambda e: setattr(obj, attr, _f(e.value)))
    return el


def build_params_dialog(state: AppState, on_saved) -> ui.dialog:
    """Create (closed) the Propagation Parameters dialog. ``on_saved()`` runs after the accepted
    parameter set has been stored in ``state.step5_inputs.ppd_params``."""
    s5 = state.step5_inputs
    wr = state.wizard_results

    with ui.dialog() as dialog, ui.card().style(
            "width: 820px; max-width: 95vw; max-height: 92vh; overflow-y: auto;"):
        ui.label("Propagation Parameters").classes("text-h6")
        ui.label("AP7 main body, Annex 1 (propagation mode 1) and Annex 2 (propagation mode 2)") \
            .classes("text-caption text-grey-7")

        # ---- 1. Earth station location -----------------------------------------------
        _section_title("1. Earth station location")
        ui.label("Shared with the Gt calculator (Step 1); pre-filled from there and from an ITU import.") \
            .classes("text-caption text-grey-7")
        with ui.row().classes("w-full no-wrap q-gutter-sm"):
            lat_in = _drafted_number(state, "Latitude (deg, +N/−S)", "es_lat",
                                     _f(state.step1.es_lat)).classes("col")
            lon_in = _drafted_number(state, "Longitude (deg, +E/−W)", "es_lon",
                                     _f(state.step1.es_lon)).classes("col")
            # Editable: filled from the DEM by "Compute horizon profile"; zone detection and the
            # saved parameters use whatever is in the box.
            alt_field = _state_number("Altitude (m) — from DEM, editable", s5, "altitude_val",
                                      fmt="%.2f").classes("col")

        # ---- 2. Horizon profile (computed at the exact site from the DEM) ------------
        _section_title("2. Horizon profile")
        ui.label(f"Computed at the exact station from the DEM (the DEM chosen in Step 8): "
                 f"up to {HORIZON_MAX_DISTANCE_KM:g} km, a sample every {HORIZON_STEP_KM:g} km, "
                 f"every {HORIZON_AZIMUTH_STEP_DEG}°. The defaults below reproduce the plain "
                 f"ground-level, flat-earth horizon.").classes("text-caption text-grey-7")
        with ui.row().classes("w-full no-wrap q-gutter-sm"):
            ant_in = _drafted_number(state, "Antenna height above ground (m)", "s5_antenna_h", 0.0,
                                     fmt="%.1f", min=0.0).classes("col")
            k_in = _drafted_number(state, "Earth-curvature factor k (0 = off, 1.333 = standard)",
                                   "s5_k_factor", 0.0, fmt="%.3f", min=0.0).classes("col")
        horizon_lbl = ui.label().classes("text-caption text-grey-7")

        def _show_horizon() -> None:
            rec = s5.horizon_profile
            if not rec:
                horizon_lbl.set_text("No horizon profile fetched yet (the manual εh / dh below are used).")
                return
            if rec.get("source") == "dem":
                k = rec.get("k_factor")
                txt = (f"Computed at {rec['lat']:.5f}°, {rec['lon']:.5f}° from the DEM; "
                       f"{len(rec['profile'])} azimuths, increment {rec['azimuth_increment']}°, "
                       f"{rec['max_distance_km']:g} km / {rec['step_km']:g} km step; "
                       f"antenna {rec.get('antenna_height_m') or 0:g} m, "
                       f"curvature {'k = %.3f' % k if k else 'off'}; "
                       f"ground altitude {rec['station_alt']:.2f} m.")
                missing = rec.get("no_data_azimuths") or []
                if missing:
                    txt += (f" No DEM data on {len(missing)} azimuth(s) — the manual εh / dh are used "
                            f"there.")
            else:  # profile restored from a project saved with the old precomputed grid DB
                txt = (f"Legacy grid-DB profile: grid point {rec['lat']:.5f}°, {rec['lon']:.5f}° "
                       f"({rec.get('offset_km', 0.0):.2f} km from the station); "
                       f"{len(rec['profile'])} azimuths, increment {rec['azimuth_increment']}°. "
                       f"Fetch again to compute it at the exact site.")
            horizon_lbl.set_text(txt)
            alt_field.set_value(s5.altitude_val)

        async def fetch_horizon() -> None:
            lat, lon = _f(lat_in.value), _f(lon_in.value)
            dem_path = resolve_dem_path(state.border.dem_path)
            if not os.path.isfile(dem_path):
                ui.notify(f"DEM file not found: {dem_path}. Choose a DEM in Step 8 (or set LBC_DEM_PATH).",
                          type="negative", multi_line=True)
                return
            ant_h, k = max(_f(ant_in.value), 0.0), max(_f(k_in.value), 0.0)

            busy = ui.notification("Computing horizon profile and exact DEM altitude…",
                                   spinner=True, timeout=None)
            try:
                rec = await run.io_bound(_query_horizon, lat, lon, dem_path,
                                         antenna_height_m=ant_h, k_factor=k or None)  # slow: keep UI alive
            except Exception as ex:  # noqa: BLE001
                ui.notify(f"Horizon calculation failed: {ex}", type="negative", multi_line=True)
                return
            finally:
                busy.dismiss()

            s5.horizon_profile = rec
            s5.altitude_val = _f(rec.get("station_alt"))
            s5.altitude_note = f"exact from DEM ({s5.altitude_val:.2f} m)"
            s5.fetch_key = (lat, lon, dem_path, ant_h, k)
            _show_horizon()
            missing = rec.get("no_data_azimuths") or []
            ui.notify(f"Horizon profile computed. Earth station altitude: {s5.altitude_val:.2f} m."
                      + (f" {len(missing)} azimuth(s) had no DEM data." if missing else ""),
                      type="warning" if missing else "positive")

        ui.button("Compute horizon profile", icon="terrain", on_click=fetch_horizon) \
            .props("unelevated no-caps color=primary")
        with ui.row().classes("w-full no-wrap q-gutter-sm"):
            eps_in = _drafted_number(state, "Manual εh (deg) — used without a profile", "s5_eps_h", 0.0) \
                .classes("col")
            dh_in = _drafted_number(state, "Manual dh (km) — used without a profile", "s5_dh", 0.5) \
                .classes("col")
        _show_horizon()

        # ---- 3. Common parameters ----------------------------------------------------
        _section_title("3. Common parameters")
        with ui.row().classes("w-full no-wrap q-gutter-sm items-center"):
            # "freq_ghz" is the same draft the ITU import fills with the transmit frequency;
            # the Step 3 selected frequency is the fallback.
            freq_in = _drafted_number(state, "Frequency (GHz)", "freq_ghz",
                                      _f(state.step3.selected_freq), fmt="%.4f", min=0.0).classes("col")
            # Default: the p of the Appendix 7 table row chosen in Step 3 (same row as Pr(p)).
            p_in = _drafted_number(state, "Time percentage p (%)", "p_percent",
                                   wr.victim_p if wr.victim_p is not None
                                   else time_percentage.DEFAULT_P_PERCENT,
                                   fmt="%.6f", min=0.0).classes("col")
        p_src_lbl = ui.label("").classes("text-caption text-grey-7")
        p_warn_lbl = ui.label("").classes("text-caption text-warning")
        _p_prog = {"on": False}          # True while the code (not the user) changes the field

        def _p_refresh() -> None:
            """Source of p under the field + the warnings (no table p / typed p differs)."""
            typed = _f(p_in.value)
            warns: List[str] = []
            if wr.victim_p is not None:
                p_src_lbl.set_text((wr.victim_p_source or f"p = {wr.victim_p:g} %")
                                   + " - same row as Gr / Pr(p) / Te / B (Step 3)")
                if time_percentage.p_differs(typed, wr.victim_p):
                    warns.append(time_percentage.P_DIFFERS_WARNING)
            else:
                p_src_lbl.set_text("")
                warns.append(time_percentage.P_NOT_FROM_TABLE_WARNING)
            p_warn_lbl.set_text(" | ".join(warns))
            p_warn_lbl.set_visibility(bool(warns))

        def _p_edited(e) -> None:
            """A user edit that differs from the table row's p is an override (kept when Step 3
            changes); typing the row's p back removes it. Programmatic changes are ignored."""
            if not _p_prog["on"]:
                rp, v = wr.victim_p, e.value
                same = (rp is not None and v is not None and abs(float(v) - rp) <= 1e-9 + 1e-6 * rp)
                state.put_draft("p_user_override", not same)
            _p_refresh()

        p_in.on_value_change(_p_edited)

        def _p_use_row() -> None:
            if wr.victim_p is None:
                ui.notify("Step 3 has no table-row p saved.", type="warning")
                return
            _p_prog["on"] = True
            try:
                p_in.set_value(wr.victim_p)
            finally:
                _p_prog["on"] = False
            state.put_draft("p_user_override", False)
            state.put_draft("p_percent", wr.victim_p)
            _p_refresh()

        def _p_sync_from_step3() -> None:
            """Dialog opened: follow Step 3's p unless the user typed their own."""
            if wr.victim_p is not None and not state.get_draft("p_user_override"):
                _p_prog["on"] = True
                try:
                    p_in.set_value(wr.victim_p)
                finally:
                    _p_prog["on"] = False
            _p_refresh()

        ui.button("Use the Table row p", icon="restart_alt", on_click=_p_use_row) \
            .props("flat dense no-caps")
        _p_refresh()
        dialog.on("show", lambda _e=None: _p_sync_from_step3())
        is_tx = ui.checkbox("Earth station is a transmitter", value=_draft(state, "s5_is_tx", True),
                            on_change=lambda e: state.put_draft("s5_is_tx", e.value))


            # ---- 3b. Operating azimuth sector (from ITU filing, display + override) ----
        _section_title("3b. Operating azimuth sector (ITU AP4 A.7.c)")
        ui.label("Filled from the ITU .mdb file (azm_fr / azm_to). Leave blank for full 360°. "
                "The contour is still calculated for all 360° — this only draws the overlay "
                "on the polar plot.").classes("text-caption text-grey-7")
        with ui.row().classes("w-full no-wrap q-gutter-sm"):
            azm_fr_in = ui.number("Azimuth from (°)", value=s5.azm_fr,
                                format="%.1f", min=0.0, max=360.0,
                                step=1.0).props("dense outlined").classes("col")
            azm_to_in = ui.number("Azimuth to (°)", value=s5.azm_to,
                                format="%.1f", min=0.0, max=360.0,
                                step=1.0).props("dense outlined").classes("col")

        # ---- 4. Radio-climatic zone (Mode 1) ----------------------------------------
        _section_title("4. Radio-climatic zone (propagation mode 1)")
        zone_sel = ui.select(list(pc.ZONES), label="Radio-climatic zone",
                             value=_draft(state, "s5_zone", s5.auto_zone or pc.ZONES[0])) \
            .props("dense outlined").classes("w-full")
        zone_sel.on_value_change(lambda e: state.put_draft("s5_zone", e.value))
        zone_lbl = ui.label(s5.auto_zone_name or "").classes("text-caption text-grey-7")

        # async def detect_zone() -> None:
        #     busy = ui.notification("Detecting radio-climatic zone…", spinner=True, timeout=None)
        #     try:
        #         r = await run.io_bound(_detect_radio_climatic_zone, _f(lat_in.value), _f(lon_in.value))
        #     except Exception as ex:  # noqa: BLE001
        #         ui.notify(f"Zone detection failed: {ex}", type="warning", multi_line=True)
        #         return
        #     finally:
        #         busy.dismiss()


        async def detect_zone() -> None:
            busy = ui.notification("Detecting radio-climatic zone…", spinner=True, timeout=None)
            try:
                # Pass altitude as the third argument
                r = await run.io_bound(_detect_radio_climatic_zone,
                                    _f(lat_in.value), _f(lon_in.value), _f(s5.altitude_val))
            except Exception as ex:  # noqa: BLE001
                ui.notify(f"Zone detection failed: {ex}", type="warning", multi_line=True)
                return
            finally:
                busy.dismiss()
                
            # Update the UI with the results
            s5.auto_zone, s5.auto_zone_name = r["zone"], r["name"]
            if r["dc"] is not None:
                s5.auto_dc = _f(r["dc"])
                s5.dc_val = s5.auto_dc  # Ensures the dc input box updates!
            zone_sel.value = r["zone"]
            zone_lbl.set_text(f"Detected zone {r['zone']}" + (f" — {r['name']}" if r["name"] else ""))
            ui.notify(f"Radio-climatic zone {r['zone']} detected.", type="positive")
            
            # SMARTER WARNING: Only warn if altitude is 0.0 AND we haven't successfully fetched a profile
            if s5.altitude_val == 0.0 and not s5.horizon_profile:
                ui.notify("The station altitude is 0 m (horizon profile not computed?). A1 vs A2 depends "
                        "on the altitude (A1 needs <= 100 m above the water level): check it.",
                        type="warning", multi_line=True, timeout=10000)

        if _rcz is not None:
            ui.button("Detect zone from location", icon="public", on_click=detect_zone) \
                .props("outline no-caps")
        else:
            ui.label("core.radio_climatic_zone is not available — choose the zone manually.") \
                .classes("text-caption text-grey-7")

        with ui.row().classes("w-full no-wrap q-gutter-sm"):
            n0_in = _state_number("N0 (N-units)", s5, "n0_val").classes("col")
            be_field = _readonly_field("βe (deg) — info only", _fmt(s5.be_val)).classes("col")
        with ui.row().classes("w-full no-wrap q-gutter-sm"):
            dm_field = _readonly_field("dmin (km) — info only", _fmt(s5.dm_val)).classes("col")
            # Editable: the ray length of the GIS path composition (dtm, dlm, dc) follows this value.
            dx1_field = _state_number("dmax1 (km) — editable", s5, "dx1_val", min=0.0).classes("col") \
                .tooltip("Length of the ray along which the GIS path composition (dtm, dlm, dc) is "
                         "measured (limited to 100…3000 km).")
        ui.label("βe and dmin are shown for information only: the Mode 1 calculation evaluates them "
                 "itself from the latitude and frequency (Eq. 7-18), so they are not editable. N0, "
                 "dmax1 and the altitude are used as typed.").classes("text-caption text-grey-7")

        def _signature() -> Tuple[Any, ...]:
            return (_f(lat_in.value), _f(lon_in.value), s5.altitude_val,
                    _f(freq_in.value), _f(p_in.value))

        def autofill() -> None:
            lat, f, p = _f(lat_in.value), _f(freq_in.value), _f(p_in.value)
            try:
                be = pc.beta_e(lat)
                n0 = pc.N0(lat)
                dm = pc.dmin(f, lat)
                dx1 = pc.dmax1(f, zone_sel.value, p if p > 0 else None)
            except Exception as ex:  # noqa: BLE001
                ui.notify(f"Auto-fill failed: {ex}", type="negative", multi_line=True)
                return
            s5.be_val, s5.dm_val, s5.dx1_val, s5.n0_val = be, dm, dx1, n0
            n0_in.value = n0  # also saved on s5 by the value-change handler
            be_field.set_value(_fmt(be))
            dm_field.set_value(_fmt(dm))
            dx1_field.set_value(dx1)
            s5.autofill_sig = _signature()
            ui.notify(f"N0 = {n0:.2f}, βe = {be:.2f}°, dmin = {dm:.2f} km, dmax1 = {dx1:.2f} km.",
                      type="positive")

        ui.button("Auto-fill N0, βe, dmin, dmax1", icon="auto_fix_high", on_click=autofill) \
            .props("outline no-caps")

        # # ---- 5. Path composition (Mode 1) --------------------------------------------
        # _section_title("5. Path composition (propagation mode 1)")
        # gis_available = _pcomp is not None
        # use_gis = ui.checkbox(
        #     "Use GIS-calculated path composition (Recommended)",
        #     value=_draft(state, "s5_use_gis_path", gis_available),
        #     on_change=lambda e: state.put_draft("s5_use_gis_path", e.value))
        # gis_hint = ui.label().classes("text-caption text-grey-7")
        # with ui.row().classes("w-full no-wrap q-gutter-sm"):
        #     inland_in = _drafted_number(state, "Inland threshold (km from coast)", "s5_inland_km",
        #                                 50.0, min=0.0).classes("col") \
        #         .tooltip("Land closer than this to the coastline is coastal; only land beyond it "
        #                  "counts towards dlm. 0 = dlm equals dtm.")
        #     ui.label().classes("col")
        # ui.label("dtm = longest continuous land section, dlm = longest continuous inland section, "
        #          "dc = station-to-coast distance, land fraction = land share of the path.") \
        #     .classes("text-caption text-grey-7")
        # with ui.row().classes("w-full no-wrap q-gutter-sm"):
        #     dtm_in = _drafted_number(state, "dtm (km)", "s5_dtm", 0.0, min=0.0).classes("col") \
        #         .tooltip("Longest continuous land (inland + coastal) section of the path")
        #     dlm_in = _drafted_number(state, "dlm (km)", "s5_dlm", 0.0, min=0.0).classes("col") \
        #         .tooltip("Longest continuous inland section of the path (zone A2)")
        # with ui.row().classes("w-full no-wrap q-gutter-sm"):
        #     dc_in = _state_number("dc (km)", s5, "dc_val", min=0.0).classes("col") \
        #         .tooltip("Distance of the station from the coast")
        #     land_in = _drafted_number(state, "Land fraction", "s5_land_fraction", 0.0, min=0.0).classes("col")
        #     step_in = _drafted_number(state, "Iteration step (km)", "s5_step", 1.0, min=0.0).classes("col")

        # def _sync_gis_mode(_e: Any = None) -> None:
        #     on = bool(use_gis.value)
        #     for el in (dtm_in, dlm_in, dc_in, land_in):
        #         el.set_enabled(not on)
        #     inland_in.set_enabled(on)
        #     if on:
        #         gis_hint.set_text("dtm, dlm, dc and the land fraction are measured along every azimuth "
        #                           "when you press Calculate (rays of length dmax1 over the Natural Earth "
        #                           "data). The manual values below are only a fallback if the GIS "
        #                           "calculation is unavailable.")
        #     else:
        #         gis_hint.set_text("Manual entry. Defaults are the worst-case ITU values: all zero, 1 km "
        #                           "iteration step.")

        # use_gis.on_value_change(_sync_gis_mode)
        # _sync_gis_mode()




            # ---- 5. Path composition (Mode 1) --------------------------------------------
        _section_title("5. Path composition (propagation mode 1)")
        gis_available = _pcomp is not None
        use_gis = ui.checkbox(
            "Use GIS-calculated path composition (Recommended)",
            value=_draft(state, "s5_use_gis_path", gis_available),
            on_change=lambda e: state.put_draft("s5_use_gis_path", e.value))
        gis_hint = ui.label().classes("text-caption text-grey-7")
        with ui.row().classes("w-full no-wrap q-gutter-sm"):
            inland_in = _drafted_number(state, "Inland threshold (km from coast)", "s5_inland_km",
                                        50.0, min=0.0).classes("col") \
                .tooltip("Land is coastal (zone A1) only if it is closer than this to the coastline AND "
                        "at most 100 m above the water level (needs the DEM); all other land counts "
                        "towards dlm. 0 = dlm equals dtm.")
            ui.label().classes("col")
        ui.label("dtm = longest continuous land section, dlm = longest continuous inland section, "
                "dc = distance to the coast in the direction of the path, land fraction = land share of the path.") \
            .classes("text-caption text-grey-7")
        with ui.row().classes("w-full no-wrap q-gutter-sm"):
            dtm_in = _drafted_number(state, "dtm (km)", "s5_dtm", 0.0, min=0.0).classes("col") \
                .tooltip("Longest continuous land (inland + coastal) section of the path")
            dlm_in = _drafted_number(state, "dlm (km)", "s5_dlm", 0.0, min=0.0).classes("col") \
                .tooltip("Longest continuous inland section of the path (zone A2)")
        with ui.row().classes("w-full no-wrap q-gutter-sm"):
            dc_in = _state_number("dc (km)", s5, "dc_val", min=0.0).classes("col") \
                .tooltip("Distance from the station to the coast in the direction of the path "
                        "(measured per azimuth when the GIS path composition is on)")
            land_in = _drafted_number(state, "Land fraction", "s5_land_fraction", 0.0, min=0.0).classes("col")
            step_in = _drafted_number(state, "Iteration step (km)", "s5_step", 1.0, min=0.0).classes("col")

        # ---- TEMPORARY: GIS debug button ---------------------------------------------
        async def debug_gis() -> None:
            """Run the GIS path composition for ONE azimuth / 500 km and show the full result or
            the full traceback on screen and in the console (no silent fallback here)."""
            dbg_az, dbg_len = 90.0, 500.0
            lat, lon = _f(lat_in.value), _f(lon_in.value)
            thr = max(0.0, _f(inland_in.value, 50.0))
            header = (f"GIS DEBUG  station=({lat:.5f}, {lon:.5f})  azimuth={dbg_az:g} deg  "
                      f"length={dbg_len:g} km  inland threshold={thr:g} km")
            print("\n" + "=" * 78 + "\n" + header, flush=True)
            if _pcomp is None:
                msg = header + "\nFAILED: core.path_composition could not be imported (see the import error at start-up)."
                print(msg, flush=True)
                ui.notify(msg, type="negative", multi_line=True, timeout=20,
                          close_button=True, classes="multi-line-notification")
                return
            try:
                versions = []
                for mod in ("shapely", "pyproj", "numpy", "geopandas", "shapefile"):
                    try:
                        m = __import__(mod)
                        versions.append(f"{mod} {getattr(m, '__version__', getattr(m, 'VERSION', '?'))}")
                    except Exception as ie:  # noqa: BLE001
                        versions.append(f"{mod} NOT AVAILABLE ({type(ie).__name__}: {ie})")
                ver_txt = "Libraries: " + "; ".join(versions)
                print(ver_txt, flush=True)
                res = await run.io_bound(
                    lambda: _pcomp.calculate_path_params_by_azimuth(
                        lat, lon, [dbg_az], dbg_len, inland_threshold_km=thr))
                print("GIS DEBUG result:", res, flush=True)
                r = res.get(dbg_az) or next(iter(res.values()))
                msg = (f"{header}\nSUCCESS\n"
                       f"dtm = {r['dtm']:.3f} km\n"
                       f"dlm = {r['dlm']:.3f} km\n"
                       f"dc = {r['dc']:.3f} km\n"
                       f"land_fraction = {r['land_fraction']:.4f}\n"
                       f"Full dict: {res}\n{ver_txt}")
                if all(float(r[k]) == 0.0 for k in ("dtm", "dlm", "dc", "land_fraction")):
                    msg += "\nWARNING: all values are 0.0 - see the [path_composition] lines in the terminal."
                ui.notify(msg, type="positive", multi_line=True, timeout=20,
                          close_button=True, classes="multi-line-notification")
            except BaseException as ex:  # noqa: BLE001 - show ANY failure, never fall back silently
                tb = traceback.format_exc()
                msg = (f"{header}\nFAILED: {type(ex).__name__}: {ex}\n\n{tb}\n"
                       f"Python {sys.version.split()[0]}")
                print(msg, flush=True)
                ui.notify(msg, type="negative", multi_line=True, timeout=20,
                          close_button=True, classes="multi-line-notification")

        ui.button("🐞 Debug GIS Calculation", on_click=debug_gis) \
            .props("outline no-caps color=orange dense") \
            .tooltip("Temporary: runs the GIS path composition for azimuth 90 deg / 500 km from the "
                     "station above and shows the result or the full error.")

        def _sync_gis_mode(_e: Any = None) -> None:
            on = bool(use_gis.value)
            for el in (dtm_in, dlm_in, dc_in, land_in):
                el.set_enabled(not on)
            inland_in.set_enabled(on)
            if on:
                gis_hint.set_text("dtm, dlm, dc and the land fraction are measured along every azimuth "
                                "when you press Calculate (rays of length dmax1 over the Natural Earth "
                                "data). The manual values below are only a fallback if the GIS "
                                "calculation is unavailable.")
            else:
                gis_hint.set_text("Manual entry. Defaults are the worst-case ITU values: all zero, 1 km "
                                "iteration step.")
        use_gis.on_value_change(_sync_gis_mode)
        _sync_gis_mode()

        # ---- 6. Rain climatic zone (Mode 2) ------------------------------------------
        _section_title("6. Rain climatic zone (propagation mode 2)")
        r001_in = ui.input("R0.01 map path override (optional — blank = data_sources/R001.TXT)",
                           value=_draft(state, "s5_r001_path", "")).props("dense outlined").classes("w-full")
        r001_in.on_value_change(lambda e: state.put_draft("s5_r001_path", e.value))
        rain_sel = ui.select(list(pc.RAIN_ZONES), label="Rain climatic zone",
                             value=_draft(state, "s5_rain_zone", None), clearable=True) \
            .props("dense outlined").classes("w-full")
        rain_sel.on_value_change(lambda e: state.put_draft("s5_rain_zone", e.value))
        rain_lbl = ui.label().classes("text-caption text-grey-7")

        async def detect_rain() -> None:
            busy = ui.notification("Reading the R0.01 map…", spinner=True, timeout=None)
            try:
                r = await run.io_bound(_detect_rain_zone, _f(lat_in.value), _f(lon_in.value),
                                       (r001_in.value or "").strip() or None)
            except Exception as ex:  # noqa: BLE001
                ui.notify(f"Rain zone detection failed: {ex}", type="negative", multi_line=True)
                return
            finally:
                busy.dismiss()
            if r["zone"] not in pc.RAIN_ZONES:
                ui.notify(f"Detected zone {r['zone']} is not in Table 4 — choose one manually.",
                          type="warning")
                return
            rain_sel.value = r["zone"]
            rain_lbl.set_text(f"R0.01 = {r['r001']:.1f} mm/h → nearest zone {r['zone']} (approximate).")
            ui.notify(f"Rain zone {r['zone']} detected (R0.01 = {r['r001']:.1f} mm/h).", type="positive")

        ui.button("Detect rain zone from location", icon="water_drop", on_click=detect_rain) \
            .props("outline no-caps")
        with ui.row().classes("w-full no-wrap q-gutter-sm"):
            elev_in = _drafted_number(state, "Elevation angle (deg)", "s5_elevation", 0.0).classes("col")
            # Gx is the victim station's gain (Step 3 Gr) unless the user overrides it.
            gx_in = _drafted_number(state, "Gx (dBi)", "s5_gx", _f(wr.gr)).classes("col")

        ui.separator()

        # ---- accept ------------------------------------------------------------------
        def save() -> None:
            lat, lon, f, p = _f(lat_in.value), _f(lon_in.value), _f(freq_in.value), _f(p_in.value)
            step = _f(step_in.value, 1.0)
            problems: List[str] = []
            if not -90.0 <= lat <= 90.0:
                problems.append("latitude must be within −90…90°")
            if not 0.1 <= f <= 105.0:
                problems.append("frequency must be within 0.1…105 GHz")
            if p <= 0:
                problems.append("p must be > 0 %")
            if step <= 0:
                problems.append("iteration step must be > 0 km")
            if f < 60.0 and zone_sel.value not in pc.ZONES:
                problems.append("choose a radio-climatic zone")
            if problems:
                ui.notify("Cannot save: " + "; ".join(problems) + ".", type="negative", multi_line=True)
                return
            # p: the Table row's p of Step 3 unless the user typed their own (then it wins, with a warning).
            pres = time_percentage.resolve_p(p, bool(state.get_draft("p_user_override")),
                                             wr.victim_p, wr.victim_p_source)
            p = pres["p"]
            if pres["warnings"]:
                ui.notify("p: " + " | ".join(pres["warnings"]), type="warning", multi_line=True)
            if s5.autofill_sig is not None and s5.autofill_sig != _signature():
                ui.notify("Location, frequency or p changed since the last auto-fill — "
                          "N0 / βe / dmin / dmax1 shown may be out of date.", type="warning")
            s5.ppd_params = {
                "latitude": lat, "longitude": lon, "altitude": s5.altitude_val,
                "frequency_GHz": f, "p_percent": p, "p_source": pres["source"],
                "p_user_override": bool(pres["overridden"]), "p_from_table": bool(pres["from_table"]),
                "p_warnings": list(pres["warnings"]), "is_transmitter": bool(is_tx.value),
                "zone": zone_sel.value, "N0": s5.n0_val,
                "eps_h": _f(eps_in.value), "dh": _f(dh_in.value, 0.5),
                "dtm": _f(dtm_in.value), "dlm": _f(dlm_in.value), "dc": s5.dc_val,
                "land_fraction": _f(land_in.value), "step": step,
                "use_gis_path": bool(use_gis.value),
                "inland_threshold_km": max(0.0, _f(inland_in.value, 50.0)),
                # DEM for the 100 m altitude rule of zone A1 in the GIS dlm calculation
                "dem_path": _resolve_dem_for_gis(state),
                "beta_e": s5.be_val, "dmin": s5.dm_val, "dmax1": s5.dx1_val,
                "horizon_profile": s5.horizon_profile,
                "rain_zone": rain_sel.value, "elevation_angle": _f(elev_in.value),
                "gx": _f(gx_in.value),
                "azm_fr": _f(azm_fr_in.value) if azm_fr_in.value is not None else None,
                "azm_to": _f(azm_to_in.value) if azm_to_in.value is not None else None,
            }
            # The plot, the Step 5 label and the diagnostics all read s5.azm_fr / s5.azm_to, so the
            # sector typed here must be stored in the state, not only inside ppd_params.
            s5.azm_fr = s5.ppd_params["azm_fr"]
            s5.azm_to = s5.ppd_params["azm_to"]
            s5.ready = True
            dialog.close()
            ui.notify("Propagation parameters saved.", type="positive")
            on_saved()
            step5_results.refresh()      # redraw the polar plot so the sector wedge follows the edit

        with ui.row().classes("w-full justify-end q-gutter-sm"):
            ui.button("Cancel", on_click=dialog.close).props("flat no-caps")
            ui.button("Save parameters", on_click=save).props("unelevated no-caps color=primary")
    return dialog


# ===========================================================================
# Results
# ===========================================================================
DIAG_COLUMNS = [
    {"name": "azimuth", "label": "Az (°)", "field": "azimuth", "sortable": True, "align": "right"},
    {"name": "eps_h", "label": "εh (°)", "field": "eps_h", "sortable": True, "align": "right"},
    {"name": "phi", "label": "φ (°)", "field": "phi", "sortable": True, "align": "right"},
    {"name": "in_sector", "label": "In sector", "field": "in_sector", "align": "center"},
    {"name": "dh", "label": "dh (km)", "field": "dh", "align": "right"},
    {"name": "dtm", "label": "dtm (km)", "field": "dtm", "sortable": True, "align": "right"},
    {"name": "dlm", "label": "dlm (km)", "field": "dlm", "sortable": True, "align": "right"},
    {"name": "dc", "label": "dc (km)", "field": "dc", "align": "right"},
    {"name": "land_fraction", "label": "Land frac.", "field": "land_fraction", "align": "right"},
    {"name": "gt", "label": "Gt (dBi)", "field": "gt", "sortable": True, "align": "right"},
    {"name": "gt_mode", "label": "Gt mode", "field": "gt_mode", "sortable": True, "align": "left"},
    {"name": "gt_fallback", "label": "Gt fallback", "field": "gt_fallback", "align": "center"},
    {"name": "lb_p", "label": "Lb(p) (dB)", "field": "lb_p", "sortable": True, "align": "right"},
    {"name": "km", "label": "Distance (km)", "field": "km", "sortable": True, "align": "right"},
    {"name": "ah", "label": "Ah (dB)", "field": "ah", "align": "right"},
    {"name": "iterations", "label": "Iter.", "field": "iterations", "align": "right"},
    {"name": "terminated_by", "label": "Terminated by", "field": "terminated_by", "align": "left"},
    {"name": "note", "label": "Note", "field": "note", "align": "left"},
]


def _round_row(row: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(row)
    for k in ("eps_h", "phi", "dh", "dtm", "dlm", "dc", "land_fraction", "gt", "lb_p", "km", "ah"):
        if isinstance(out.get(k), (int, float)):
            out[k] = round(float(out[k]), 3)
    return out


def _draw_step5_contour(ax: Any, profile: List[Tuple[float, float]], m2: Optional[Dict[str, Any]],
                        s5: Any, subtitle: Optional[str] = None, legend_y: float = -0.2) -> None:
    """Draw the Step 5 coordination contour on the matplotlib POLAR axes ``ax``: Mode 1, the
    offset Mode 2 circle, the combined max(Mode 1, Mode 2) contour and the operating-sector
    wedge. Used for the on-screen plot AND for the PNG download, so both show the same picture.
    ``subtitle`` (e.g. the frequency) is added under the title; ``legend_y`` is the legend's
    vertical offset below the plot."""
    azs = [az for az, _ in profile]
    kms = [km for _az, km in profile]
    theta = [math.radians(a) for a in azs] + [math.radians(azs[0])]
    r = kms + [kms[0]]
    ax.set_theta_zero_location("N")
    ax.set_theta_direction(-1)

    # Sector overlay (visualisation only): wedge between azm_fr and azm_to, clockwise.
    # It is drawn from the filing data and has no influence on any calculated value.
    r_top = max(r + ([max(d, mode2_azimuth_distance(a, m2)) for a, d in zip(azs, kms)]
                      if m2 else []))
    if s5.azm_fr is not None and s5.azm_to is not None and s5.azm_fr != s5.azm_to:
        a0 = math.radians(s5.azm_fr)
        a1 = math.radians(s5.azm_to)
        if a1 < a0:
            a1 += 2.0 * math.pi
        n_pts = max(2, int(math.degrees(a1 - a0) / 2.0) + 1)
        wedge = [a0 + (a1 - a0) * k / (n_pts - 1) for k in range(n_pts)]
        ax.fill_between(wedge, 0, r_top * 1.05, color="tab:green", alpha=0.15, zorder=0,
                        label=f"Operating sector {s5.azm_fr:.0f}°–{s5.azm_to:.0f}°")

    # Plot Mode 1
    ax.plot(theta, r, color="tab:blue", linewidth=1.2, label="Mode 1 (great circle)")
    ax.fill(theta, r, color="tab:blue", alpha=0.15)

    if m2:
        # Plot Mode 2 as a circle of radius dr at its TRUE centre (delta_d km from the
        # station towards the satellite azimuth az_s): seen from the station its
        # distance is d2(theta), see mode2_azimuth_distance.
        dr_km, dd_km, az_s_deg = mode2_circle_geometry(m2)
        ring, ring_r = mode2_circle_points(m2)
        ax.plot(ring, ring_r, "--", color="tab:orange", linewidth=1.2,
                label=f"Mode 2 (rain scatter) dr = {dr_km:.1f} km, {mode2_centre_description(m2)}")
        if az_s_deg is not None:
            ax.plot([math.radians(az_s_deg)], [dd_km], marker="+", color="tab:orange",
                    markersize=9, linestyle="none", label="Mode 2 circle centre")

        # Calculate and plot the combined contour: max(d1, d2) per azimuth
        finals = [max(d, mode2_azimuth_distance(a, m2)) for a, d in zip(azs, kms)]
        finals_closed = finals + [finals[0]]
        ax.plot(theta, finals_closed, "-", color="tab:red",
                linewidth=2.0, label="Final = max(mode 1, offset mode 2)")
        ax.fill(theta, finals_closed, alpha=0.12, color="tab:red")
        title = "Coordination contour: max(Mode 1, offset Mode 2 circle) per AP7 §1.6"
    else:
        title = "Propagation mode (1) required-distance contour"

    ax.set_title(title + (f"\n{subtitle}" if subtitle else ""), pad=14)
    ax.set_rmin(0)
    ax.set_rmax(r_top * 1.05)
    ax.legend(loc="lower left", bbox_to_anchor=(-0.15, legend_y), fontsize=8)


def contour_png_bytes(profile: List[Tuple[float, float]], m2: Optional[Dict[str, Any]], s5: Any,
                      subtitle: Optional[str] = None, dpi: int = 200) -> bytes:
    """The Step 5 contour plot as PNG bytes (for the download button). Drawn on a standalone
    matplotlib Figure (not pyplot), so it touches no global state and is safe in any thread."""
    from matplotlib.figure import Figure
    fig = Figure(figsize=(7, 7), dpi=dpi)
    ax = fig.add_subplot(111, projection="polar")
    _draw_step5_contour(ax, profile, m2, s5, subtitle, legend_y=-0.27)   # clear of the 180° label
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=dpi, bbox_inches="tight", facecolor="white")
    return buf.getvalue()


FREQ_SUMMARY_COLUMNS = [
    {"name": "frequency", "label": "Frequency", "field": "frequency", "align": "left"},
    {"name": "m1_min", "label": "Mode 1 min (km)", "field": "m1_min", "align": "right"},
    {"name": "m1_max", "label": "Mode 1 max (km)", "field": "m1_max", "align": "right"},
    {"name": "m1_mean", "label": "Mode 1 mean (km)", "field": "m1_mean", "align": "right"},
    {"name": "m2_dr", "label": "Mode 2 dr (km)", "field": "m2_dr", "align": "right"},
    {"name": "m2_dd", "label": "Mode 2 Δd (km)", "field": "m2_dd", "align": "right"},
    {"name": "m2_centre", "label": "Mode 2 circle", "field": "m2_centre", "align": "left"},
    {"name": "c_min", "label": "Combined min (km)", "field": "c_min", "align": "right"},
    {"name": "c_max", "label": "Combined max (km)", "field": "c_max", "align": "right"},
    {"name": "notes", "label": "Notes", "field": "notes", "align": "left"},
]


def _frequency_summary_rows(state: AppState) -> List[Dict[str, Any]]:
    """One row of Mode 1 / Mode 2 / combined distances for every shown frequency that has a
    Mode 1 profile (same frequencies, same numbers the Results pane used to print)."""
    from ui.middle_pane import effective_frequencies, frequency_label, result_for_frequency
    rows: List[Dict[str, Any]] = []
    seen: List[FrequencyResults] = []
    for freq in effective_frequencies(state):
        fr = result_for_frequency(state, freq)
        if fr is None or not fr.mode1_profile or any(fr is o for o in seen):
            continue
        seen.append(fr)
        kms = [km for _az, km in fr.mode1_profile]
        m2 = fr.mode2_result
        combined = fr.final_contour or combine_with_mode2(fr.mode1_profile, m2)
        ckms = [km for _az, km in combined] if combined else []
        notes: List[str] = []
        if fr.mode1_profile_errors:
            notes.append(f"INCOMPLETE: {len(fr.mode1_profile_errors)} azimuth(s) not computed")
        if m2 and m2.get("geometry_warning"):
            notes.append(str(m2["geometry_warning"]))
        if fr.mode2_error and not m2:
            notes.append(f"Mode 2 not computed: {fr.mode2_error}")
        rows.append({
            "frequency": frequency_label(state, freq),
            "m1_min": round(min(kms), 1), "m1_max": round(max(kms), 1),
            "m1_mean": round(sum(kms) / len(kms), 1),
            "m2_dr": round(float(m2["dr_km"]), 1) if m2 else None,
            "m2_dd": round(float(m2["delta_d_km"]), 1) if m2 and m2.get("delta_d_km") is not None else None,
            "m2_centre": mode2_centre_description(m2) if m2 else None,
            "c_min": round(min(ckms), 1) if ckms else None,
            "c_max": round(max(ckms), 1) if ckms else None,
            "notes": "; ".join(notes),
        })
    return rows


def _render_frequency_summary(state: AppState) -> None:
    """Per-frequency Mode 1 / Mode 2 / combined table. Only shown when more than one frequency
    has results; with a single frequency the lines above already give every number."""
    rows = _frequency_summary_rows(state)
    if len(rows) < 2:
        return
    _section_title("Mode 1 / Mode 2 distances for every frequency")
    ui.table(columns=FREQ_SUMMARY_COLUMNS, rows=rows, row_key="frequency").props(
        "dense flat bordered").classes("w-full")


@ui.refreshable
def step5_results(state: AppState) -> None:
    res = state.results
    profile = res.mode1_profile_result
    if not profile:
        if res.mode1_profile_errors:
            ui.label(f"Mode 1 failed for every azimuth ({len(res.mode1_profile_errors)} errors).") \
                .classes("text-negative")
            for az, msg in list(res.mode1_profile_errors)[:5]:
                ui.label(f"{az}°: {msg}").classes("text-caption text-negative")
        return

    kms = [km for _az, km in profile]
    # Azimuths that raised are missing from the contour: say so right here, in the plot area.
    missing = [e[0] for e in (res.mode1_profile_errors or [])]
    if missing:
        ui.label("⚠ INCOMPLETE RESULT — " + f"{len(missing)} azimuth(s) are missing from this contour: "
                 + ", ".join(f"{a:g}°" if isinstance(a, (int, float)) else str(a) for a in missing[:24])
                 + (f" … (+{len(missing) - 24} more)" if len(missing) > 24 else "")
                 + ". The plot, CSV and report below are not the full 360° result.") \
            .classes("text-negative text-weight-bold")
    # Gt not from the filed pointing: visible right at the contour, same text as in the CSV header.
    _gt_banner = gt_mode_banner(res.mode1_profile_diag)
    if _gt_banner:
        _modes = sorted({d.get("gt_mode") for d in (res.mode1_profile_diag or [])} - {None, GT_MODE_FIXED})
        ui.label("⚠ " + _gt_banner + " (Gt mode: " + ", ".join(_modes) + ").") \
            .classes("text-negative text-weight-bold")
        _m1 = res.mode1_result if isinstance(res.mode1_result, dict) else {}
        for _w in _m1.get("gt_warnings") or []:
            if _w != _gt_banner + ".":
                ui.label(_w).classes("text-caption text-warning")
    # Time percentage used by this run, where it came from, and any warning about it.
    _inp = (res.mode1_result.get("inputs") if isinstance(res.mode1_result, dict) else None) or {}
    if _inp.get("p_percent") is not None:
        ui.label(f"p = {_inp['p_percent']:g} % - {_inp.get('p_source') or 'source not recorded'}") \
            .classes("text-caption text-grey-7")
        for _pw in _inp.get("p_warnings") or []:
            ui.label("⚠ " + _pw).classes("text-caption text-warning")
    gt_fb = [d["azimuth"] for d in (res.mode1_profile_diag or []) if d.get("gt_fallback")]
    if gt_fb:
        ui.label(f"⚠ Gt(α) could not be calculated at {len(gt_fb)} azimuth(s) "
                 f"({', '.join(f'{a:g}°' for a in gt_fb[:24])}); the Step 1 Gt was used there "
                 "(see the 'Gt fallback' column).").classes("text-warning")
    ui.label(f"Propagation mode (1): {len(profile)} azimuths — min {min(kms):.1f} km, "
             f"max {max(kms):.1f} km, mean {sum(kms) / len(kms):.1f} km.").classes("text-positive")

    # Gt(alpha) spread: ~0 dB means a static (manual) Gt -> circular contour, no teardrop.
    diag_rows = res.mode1_profile_diag or []
    gts = [d["gt"] for d in diag_rows if isinstance(d.get("gt"), (int, float))]
    s5 = state.step5_inputs
    if gts:
        if max(gts) - min(gts) < 1e-6:
            ui.label(f"Gt is the same ({gts[0]:.2f} dBi) at every azimuth, so the contour is "
                     "circular. Calculate Gt in Step 1 (Eq. 84-97) to get Gt(α) per azimuth.") \
                .classes("text-caption text-warning")
        else:
            txt = f"Gt(α) over all {len(gts)} azimuths: {min(gts):.1f} to {max(gts):.1f} dBi"
            outside = [d["gt"] for d in diag_rows
                       if d.get("in_sector") is False and isinstance(d.get("gt"), (int, float))]
            if outside:
                txt += f"; outside the operating sector at most {max(outside):.1f} dBi"
            ui.label(txt + ".").classes("text-caption text-grey-7")

    m2 = res.mode2_result
    if m2:
        ui.label(f"Propagation mode (2): dr = {m2['dr_km']:.1f} km, Δd = {m2['delta_d_km']:.1f} km "
                 f"(zone R(p) = {m2['R_p']:.1f} mm/h, terminated by {m2['terminated_by'].split(' (')[0]}).") \
            .classes("text-positive")
        ui.label(f"Mode 2 circle: radius dr, {mode2_centre_description(m2)}.") \
            .classes("text-caption text-grey-7")
        if m2.get("geometry_warning"):
            ui.label("⚠ " + m2["geometry_warning"]).classes("text-warning")
    elif res.mode2_error:
        ui.label(f"Propagation mode (2) not computed: {res.mode2_error}").classes("text-warning")
    combined = res.final_contour_result
    if combined:
        ckms = [km for _az, km in combined]
        ui.label(f"Combined contour max(mode 1, offset mode 2 circle) (AP7 §1.6): min {min(ckms):.1f} km, "
                 f"max {max(ckms):.1f} km.").classes("text-positive")
    else:
        ui.label("No combined contour: it needs both a mode 1 profile and a mode 2 result.") \
            .classes("text-caption text-grey-7")

    # ---- Mode 1 / Mode 2 numbers for every frequency (only when there are several) -----
    _render_frequency_summary(state)

    # ---- polar plot -------------------------------------------------------------------
    if plt is None:
        ui.label("matplotlib is not installed, so the polar plot is unavailable.").classes("text-warning")
    else:
        with ui.pyplot(figsize=(5, 5)):
            ax = plt.subplot(111, projection="polar")
            _draw_step5_contour(ax, profile, m2, s5)

    # ---- downloads: contour image (PNG) + CSV/XLSX --------------------------------------
    async def _download_contour_image() -> None:
        fq = res.active_frequency
        has_freq = isinstance(fq, (int, float)) and fq != UNSPECIFIED_FREQ_KEY
        try:
            data = contour_png_bytes(profile, m2, s5, subtitle=f"{fq:g} GHz" if has_freq else None)
            await _save_export(data, f"coordination_contour{f'_{fq:g}GHz' if has_freq else ''}.png",
                               "image/png")
        except Exception as exc:  # noqa: BLE001
            _log.exception("contour image export failed")
            ui.notify(f"Image export failed: {exc}", type="negative")

    diag = res.mode1_profile_diag or []
    csv_errors = list(res.mode1_profile_errors or [])
    csv_warning = (f"INCOMPLETE - {len(csv_errors)} azimuth(s) not computed: "
                   + ", ".join(str(e[0]) for e in csv_errors[:50]) if csv_errors else None)
    # (diag_to_csv adds the "Gt not from the filed pointing" line itself when gt_mode requires it.)
    csv_info = p_info_lines(res.mode1_result if isinstance(res.mode1_result, dict) else None)
    with ui.row().classes("items-center gap-2"):
        if plt is not None:
            ui.button("Download image (PNG)", icon="image", on_click=_download_contour_image) \
                .props("outline no-caps")
        export_button("Download" + (" (INCOMPLETE)" if csv_errors else ""),
                      lambda: diag_to_csv(diag, csv_errors, csv_warning, csv_info),
                      "coordination_distance_mode1",
                      "outline no-caps" + (" color=negative" if csv_errors else ""))

    if res.mode1_profile_errors:
        with ui.expansion(f"{len(res.mode1_profile_errors)} azimuth(s) could not be computed",
                          icon="warning").classes("w-full text-warning"):
            for az, msg in res.mode1_profile_errors:
                ui.label(f"{az}°: {msg}").classes("text-caption")

    # ---- per-azimuth diagnostics ----------------------------------------------------------
    _section_title("Per-azimuth diagnostics")
    ui.table(columns=DIAG_COLUMNS, rows=[_round_row(d) for d in diag], row_key="azimuth",
             pagination=10).props("dense flat bordered").classes("w-full")


# ===========================================================================
# Step 5 form
# ===========================================================================
@ui.refreshable
def step5_form(state: AppState) -> None:
    s5, wr, res = state.step5_inputs, state.wizard_results, state.results
    ui.label("AP7 Annex 1 (mode 1) and Annex 2 (mode 2)").classes("text-caption text-grey-7")

    @ui.refreshable
    def params_summary() -> None:
        p = s5.ppd_params
        if not (s5.ready and p):
            _status(False, "Propagation parameters not saved yet.")
            return
        hp = p.get("horizon_profile")
        _status(True, f"Parameters saved: {p['latitude']:.4f}°, {p['longitude']:.4f}°, "
                      f"{p['frequency_GHz']:g} GHz, p = {p['p_percent']:g} %, "
                      f"{'transmitter' if p['is_transmitter'] else 'receiver'}.")
        ui.label(f"p source: {p.get('p_source') or 'not recorded (saved by an older version)'}.") \
            .classes("text-caption text-grey-7")
        for _pw in p.get("p_warnings") or []:
            ui.label("⚠ " + _pw).classes("text-caption text-warning")
        ui.label(
            f"Mode 1 zone {p.get('zone') or '—'}; horizon: "
            f"{'profile with ' + str(len(hp['profile'])) + ' azimuths' if hp else 'manual εh/dh'}; "
            f"rain zone {p.get('rain_zone') or '— (mode 2 skipped)'}; "
            f"path composition {'GIS-calculated per azimuth' if p.get('use_gis_path') else 'manual'}."
        ).classes("text-caption text-grey-7")

    dialog = build_params_dialog(state, on_saved=params_summary.refresh)

    ui.button("Open propagation parameters…", icon="tune", on_click=dialog.open) \
        .props("unelevated no-caps color=primary")
    params_summary()

    # ---- Lb(p) terms -----------------------------------------------------------------------
    # Pt of Lb(p): the earth station's own (Step 2) - or, for a receiving-earth-station victim
    # (Table 8), the terrestrial transmitter's Pt saved in Step 3 with the same row as Gx / Pr(p).
    lb_pt, _lb_pt_src, pt_is_terrestrial = wr.lb_pt()
    pt_label = "Pt (terrestrial transmitter, Table 8 - Step 3)" if pt_is_terrestrial else "Pt (Step 2)"
    missing = [name for name, v in (("Gt (Step 1)", wr.gt), (pt_label, lb_pt),
                                    ("Gr (Step 3)", wr.gr), ("Pr(p) (Step 3)", wr.pr_p)) if v is None]
    if missing:
        ui.label("Still needed for the calculation: " + ", ".join(missing) + ".").classes("text-warning")
    elif wr.gt_geometry and wr.gt_geometry.get("sector"):
        sc = wr.gt_geometry["sector"]
        if sc.get("free_pointing"):
            ui.label(f"⚠ Gt(α) uses LEGACY free pointing in the sector {sc['fr']:.1f}° → {sc['to']:.1f}° "
                     f"(elevation {sc.get('el_min', 0.0):g}°–{sc.get('el_max', 90.0):g}°): Gt = Gmax over the "
                     "whole sector. This is an unphysical worst case, not an ITU / GIBC method. "
                     + GT_NOT_FILED_NOTE + ". Step 9 uses the same per-azimuth Gt."
                     ).classes("text-caption text-warning")
        else:
            ui.label(f"Gt(α) is a what-if: the dish is assumed to point only along the geostationary arc inside "
                     f"the operating sector {sc['fr']:.1f}° → {sc['to']:.1f}° "
                     f"(elevation {sc.get('el_min', 0.0):g}°–{sc.get('el_max', 90.0):g}°); Eq. 97 is evaluated at "
                     "the smallest angle to that arc. GIBC uses the filed pointing. "
                     + GT_NOT_FILED_NOTE + ". Step 9 uses the same per-azimuth Gt."
                     ).classes("text-caption text-warning")
    elif wr.gt_geometry:
        ui.label("Gt will be recomputed for each of the 360° of azimuth from the filed satellite pointing "
                 "(Eq. 84-97 geometry from Step 1, the ITU / GIBC method): full gain towards the satellite, "
                 "back-lobe levels down to -10 dBi away from it.").classes("text-caption text-grey-7")
    else:
        ui.label("Gt was entered manually, so the same Gt is used at every azimuth and the "
                 "contour will be circular. Use “Calculate” in Step 1 for the per-azimuth "
                 "(teardrop) gain.").classes("text-caption text-warning")
    if s5.azm_fr is not None and s5.azm_to is not None:
        ui.label(f"Operating azimuth sector from the ITU filing: {s5.azm_fr:.1f}° → "
                 f"{s5.azm_to:.1f}° (shown as an overlay on the plot; all azimuths are "
                 "still calculated).").classes("text-caption text-grey-7")

    calc_btn = ui.button("Calculate coordination distance", icon="calculate") \
        .props("unelevated no-caps color=primary")

    async def calculate() -> None:
        if not (s5.ready and s5.ppd_params):
            ui.notify("Save the propagation parameters first.", type="negative")
            return
        if missing:
            ui.notify("Missing: " + ", ".join(missing) + ".", type="negative")
            return
        base_params = dict(s5.ppd_params)
        # Make sure the sector from the state object is visible to compute_mode1_profile
        # (the dialog save() already writes it into ppd_params, but this covers the case
        # where the user imported a station and never re-opened the dialog).
        # s5 is the single source of truth (import and dialog save() both write to it).
        base_params["azm_fr"], base_params["azm_to"] = s5.azm_fr, s5.azm_to   # diagnostics only
        # Step 1 Gmax (calculator draft): only lets a MANUAL Gt that equals Gmax be flagged.
        base_params["manual_gt_gmax"] = _pos_num(state.get_draft("gw_Gt_gmax"))
        groups = [dict(g) for g in (state.itu_import.all_frequencies or [])]
        # Re-read now: Step 3 may have been changed since this panel was drawn.
        lb_pt, _lb_pt_src, pt_is_terrestrial = wr.lb_pt()
        if lb_pt is None:
            ui.notify("Missing: " + ("Pt of the terrestrial transmitter (ITU Table 8, Step 3)"
                                     if pt_is_terrestrial else "Pt (Step 2)") + ".", type="negative")
            return
        pt, gt, gr, pr_p = float(lb_pt), float(wr.gt), float(wr.gr), float(wr.pr_p)
        calc_btn.disable()
        busy = ui.notification("Preparing the frequency list…", spinner=True, timeout=None)
        try:
            plan, run_notes = await run.io_bound(build_frequency_plan, base_params, pt, gt, gr,
                                                 pr_p, wr.gt_geometry, groups, wr.final_b,
                                                 state.step3.victim_modulation,
                                                 state.step3.terrestrial_modulation,
                                                 wr.pt_terr if pt_is_terrestrial else None,
                                                 wr.victim_table, wr.victim_p, wr.victim_p_source)
            # Remember the bandwidth correction applied to the base frequency's Pt so the border
            # analysis and Step 8 mitigation (which start from the Step 2 Pt) stay consistent.
            base_entry = next((e for e in plan if e["is_base"]), None)
            s5.base_bw_reduction_db = ((base_entry["params"].get("bw_reduction_db") or 0.0)
                                       if base_entry is not None else 0.0)
            s5.base_bw_note = base_entry["params"].get("bw_note") if base_entry is not None else None
            new_results: Dict[float, FrequencyResults] = {}
            debug_runs: List[Dict[str, Any]] = []      # for core.debug_report
            lines: List[str] = []
            n_ok = 0
            for n, e in enumerate(plan, 1):
                tag = f"{e['key']:.4f} GHz ({_dir_label(e['direction'])})"
                busy.message = f"Calculating {tag} — frequency {n} of {len(plan)}…"
                fr = FrequencyResults(frequency_ghz=e["key"], direction=e["direction"])
                new_results[e["key"]] = fr
                if e["skip_reason"]:
                    fr.mode1_profile_errors = [("—", e["skip_reason"])]
                    lines.append(f"{tag}: skipped — {e['skip_reason']}")
                    continue
                try:
                    out = await run.io_bound(run_coordination, e["params"], e["pt"], e["gt"],
                                             e["gr"], e["pr_p"], e["geometry"], e["frequency_ghz"])
                except Exception as ex:  # noqa: BLE001 - one bad frequency must not lose the others
                    fr.mode1_profile_errors = [("—", str(ex))]
                    lines.append(f"{tag}: failed — {ex}")
                    continue
                debug_runs.append({"entry": e, "out": out})
                fr.mode1_profile = out["profile"] or None
                fr.mode1_profile_diag = out["diag"]
                fr.mode1_profile_errors = out["errors"] or None
                kms = [km for _az, km in out["profile"]]
                if kms:
                    inputs = _entry_inputs(e)
                    inputs["path_composition"] = out.get("path_composition")
                    fr.mode1_result = {"max_km": max(kms), "min_km": min(kms),
                                       "n_azimuths": len(kms), "inputs": inputs,
                                       "incomplete": bool(out.get("incomplete")),
                                       "missing_azimuths": list(out.get("missing_azimuths") or []),
                                       "gt_fallback_azimuths": list(out.get("gt_fallback_azimuths") or []),
                                       "gt_modes": list(out.get("gt_modes") or []),
                                       "gt_warnings": list(out.get("gt_warnings") or [])}
                    n_ok += 1
                    lines.append(f"{tag}: max {max(kms):.1f} km"
                                 + (f" — INCOMPLETE: {len(out['errors'])} azimuth(s) failed "
                                    f"({', '.join(f'{a}°' for a, _m in out['errors'][:12])})"
                                    if out["errors"] else "")
                                 + (f" — Gt fallback at {len(out['gt_fallback_azimuths'])} azimuth(s)"
                                    if out.get("gt_fallback_azimuths") else ""))
                else:
                    lines.append(f"{tag}: no azimuth could be computed")
                pc_info = out.get("path_composition") or {}
                if pc_info.get("error"):
                    lines.append(f"{tag}: GIS path composition unavailable - manual dtm/dlm/dc/land "
                                 f"fraction used ({pc_info['error']})")
                fr.mode2_result, fr.mode2_error = out["mode2"], out["mode2_error"]
                # AP7 S1.6 combined contour max(mode 1, mode 2), or None when mode 2 was not computed.
                fr.final_contour = out["final_contour"]
        except Exception as ex:  # noqa: BLE001
            ui.notify(f"Calculation failed: {ex}", type="negative", multi_line=True)
            return
        finally:
            busy.dismiss()
            calc_btn.enable()

        # Replace the previous run as a whole (frequencies that are no longer in the list must
        # not linger), then pick the frequency the single-frequency panels / Step 8 work on:
        # the saved one when it was computed (Step 8 re-runs with the saved parameters), else
        # the first frequency with a mode 1 contour.
        if debug_runs:
            from core import debug_report        # same numbers as run_step5_headless.py, in the log
            rp = debug_report.log_step5_report(debug_runs)
            if rp:
                lines.append(f"Debug report: {rp}")
        pt_missing = [e for e in plan if e.get("pt_missing")]
        if pt_missing:
            ui.notify("Pt missing for Rx frequency group(s), skipped: "
                      + ", ".join(f"{e['key']:.4f} GHz" for e in pt_missing)
                      + ". Receive earth stations need the terrestrial transmitter power (Pt) from "
                      "ITU Table 8 (and, where Table 8 leaves Pr(p) blank, the earth station's Te to "
                      "derive it); the earth station's own Pt is not used.",
                      type="warning", multi_line=True, timeout=0, close_button=True)
        res.results_by_frequency = new_results
        ok_entries = [e for e in plan if new_results[e["key"]].mode1_profile]
        pick = next((e for e in ok_entries if e["is_base"]), None) or (ok_entries or plan)[0]
        res.active_frequency = pick["key"]
        state.border.analysis_rows = None
        state.border.analysis_warning = None
        state.bump_map_version()        # new mode 1 / mode 2 contours -> maps are out of date

        any_incomplete = any(isinstance(f_.mode1_result, dict) and f_.mode1_result.get("incomplete")
                             for f_ in new_results.values())
        if n_ok:
            ui.notify(f"Done: {n_ok} of {len(plan)} frequenc{'y' if len(plan) == 1 else 'ies'} "
                      f"calculated"
                      + (" — SOME RESULTS ARE INCOMPLETE (azimuths missing)" if any_incomplete else "")
                      + ".\n" + "\n".join(lines + run_notes),
                      type="warning" if any_incomplete else "positive",
                      multi_line=True, classes="multi-line-notification",
                      timeout=0 if any_incomplete else 10000, close_button=any_incomplete)
        else:
            ui.notify("No frequency could be computed - see the errors below.\n"
                      + "\n".join(lines + run_notes), type="negative", multi_line=True,
                      classes="multi-line-notification", timeout=10000)
        step5_results.refresh()

    calc_btn.on_click(calculate)

    ui.separator()
    step5_results(state)