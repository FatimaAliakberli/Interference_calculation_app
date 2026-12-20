"""
core/coordination_profile.py - propagation mode (1) required-distance profile (UI-free).

``compute_mode1_profile`` (and the Gt / path-composition helpers it needs) used to live in
``ui/step5_pane.py``. They are here so headless runs and tests can import them without NiceGUI.
``ui.step5_pane`` re-exports every public/private name below, so existing imports keep working.

Robustness contract (no silent failures)
----------------------------------------
* An azimuth whose Annex 1 run raises is still skipped (the contour is built from the others), but
  the result is now marked ``incomplete=True`` and lists ``missing_azimuths``; ``warnings`` holds a
  ready-to-display text. Callers must show it wherever the contour / CSV / report is shown.
* A Gt(alpha) calculation that fails still falls back to the Step 1 Gt, but the diagnostics row
  carries ``gt_fallback=True`` (and the note), and the azimuths are listed in
  ``gt_fallback_azimuths``.
* ``path_composition`` says whether GIS or manual dtm/dlm/dc/land fraction was used; a failed GIS
  lookup is repeated in ``warnings``.

Gt(alpha) modes (every diagnostics row carries ``gt_mode``)
-----------------------------------------------------------
* ``fixed_pointing``      - DEFAULT. Eq. 84-97 from the filed satellite direction; this is the ITU
                            Annex 3 method the BR GIBC uses and the only GIBC-comparable one.
* ``sector_arc``          - optional what-if: the dish may point anywhere on the geostationary arc
                            that lies inside the operating sector (and the elevation limits).
* ``sector_free_legacy``  - legacy, unphysical worst case: any direction in azimuth sector x
                            elevation range, so Gt = Gmax over the whole sector. Not an ITU/GIBC method.
* ``manual_single_value`` - one manually entered Gt (or the Step 1 Gt used as a fallback).
Anything but ``fixed_pointing`` is flagged with GT_NOT_FILED_NOTE.
"""
from __future__ import annotations

import functools
import logging
import math
import threading
import traceback
from typing import Any, Dict, List, Optional, Tuple

from core import calculations, propagation_calculator as pc

_log = logging.getLogger(__name__)

# Optional module: GIS path composition (dtm / dlm / dc / land fraction along each azimuth).
try:
    from core import path_composition as _pcomp
except ImportError:  # pragma: no cover - depends on the project / environment
    _pcomp = None

# Used when no horizon profile has been fetched and the user did not scan azimuths themselves.
DEFAULT_AZIMUTH_STEP_DEG = 5

# Gain-calculator modes. These strings are what ``gt_geometry["mode"]`` holds; they MUST equal
# ``ui.left_pane.GAIN_MODES`` (left_pane imports NiceGUI, so it cannot be imported from core).
GAIN_MODES = [
    "Direct geometry (Eq. 84-89)",
    "Case 1 \u2013 no orbital inclination (Eq. 90)",
    "Case 2 \u2013 slightly inclined orbit (Eq. 91-96)",
]
MODE_DIRECT, MODE_CASE1, MODE_CASE2 = GAIN_MODES

# Gt(alpha) source labels written to every diagnostics row (``gt_mode``) and the CSV.
GT_MODE_FIXED = "fixed_pointing"
GT_MODE_SECTOR_ARC = "sector_arc"
GT_MODE_SECTOR_FREE = "sector_free_legacy"
GT_MODE_MANUAL = "manual_single_value"
GT_MODES = (GT_MODE_FIXED, GT_MODE_SECTOR_ARC, GT_MODE_SECTOR_FREE, GT_MODE_MANUAL)
GT_NOT_FILED_NOTE = "Gt not from the filed pointing: not comparable with GIBC / not for filing"

# Operating-sector what-if model: the dish can only point along the geostationary arc.
GSO_ARC_STEP_DEG = 0.1            # satellite longitude-difference step of the arc sampling
GSO_ARC_DELTA_MAX_DEG = 81.0      # arc sampled for delta = -81 ... +81 deg (beyond that eps_s < 0)

# Manual single Gt plausibility: a fixed-pointing Gt is at the -10 dBi floor at most azimuths.
MANUAL_GT_FLOOR_DBI = -10.0
MANUAL_GT_EXCESS_DB = 20.0

# Step 1 draft keys of the Gt calculator's sector widgets and their defaults. An import must
# reset them: a sector taken from the filing only fills the overlay, it never switches the
# sector Gt model on.
SECTOR_DRAFT_DEFAULTS: Dict[str, Any] = {
    "gw_Gt_sector_on": False,      # "Use operating sector for Gt(alpha)"
    "gw_Gt_sector_free": False,    # "Free pointing anywhere in the sector (legacy)"
    "gw_Gt_sec_fr": None,          # None -> the editable default is the imported azm_fr / azm_to
    "gw_Gt_sec_to": None,
    "gw_Gt_sec_emin": None,
    "gw_Gt_sec_emax": None,
}
SECTOR_LEGACY_WARNING = (
    "Free pointing anywhere in the sector (legacy): the dish is assumed able to point at ANY "
    "direction inside the sector, so Gt = Gmax over the whole sector. This is an unphysical worst "
    "case for a geostationary earth station and is not an ITU / GIBC method."
)


def _f(value: Any, default: float = 0.0) -> float:
    """float(value), or ``default`` for None / blank / NaN (a cleared ui.number gives None)."""
    try:
        if value is None:
            return default
        v = float(value)
    except (TypeError, ValueError):
        return default
    return v if v == v else default


def _pos_num(value: Any) -> Optional[float]:
    """float(value) when it is a finite number > 0, else None (blank / 0 = missing)."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if (v == v and 0.0 < v < float("inf")) else None


def _compute_phi(mode: str, zeta: float, i_val: float, delta: float, K: float,
                 alpha: float, eps_h: float, is_max: float, step: float) -> Tuple[float, str]:
    """phi (deg) and a note naming the equations used, per the selected inclination method.
    (Same as ``ui.left_pane._compute_phi``.)"""
    if mode == MODE_DIRECT:
        out, note = calculations.compute_all(zeta, i_val, delta, K, alpha, eps_h), "Eq. 84-89"
    elif mode == MODE_CASE1:
        out = calculations.phi_case1(alpha, eps_h, zeta, delta, K)
        note = out.get("case", "Eq. 90")
    else:
        out = calculations.phi_case2(alpha, eps_h, zeta, delta, is_max, K, step)
        note = out.get("case", "Eq. 91-96")
    if "phi" not in out:
        raise ValueError("No \u03c6 returned \u2014 check inputs.")
    return out["phi"], note


def _profile_dh(entry: Dict[str, Any]) -> Optional[float]:
    """Horizon distance (km) of one profile entry. The key name is not fixed in the files this
    port was written from, so the usual spellings are tried; None -> the calculator clamps to 0.5 km."""
    for key in ("distance_km", "horizon_distance_km", "distance", "dh", "dh_km"):
        v = entry.get(key)
        if v is not None:
            return _f(v, 0.5)
    return None


def _mode1_runner(freq_ghz: float):
    """The Annex 1 band function for this frequency."""
    if freq_ghz < 0.79:
        return pc.run_mode1_100_790
    if freq_ghz < 60.0:
        return pc.run_mode1_790_60000
    return pc.run_mode1_60_105


def _satellite_pointing(geom: Dict[str, Any]) -> Optional[Tuple[float, float]]:
    """(sat_az, sat_el) in degrees for a Step 1 recipe with a FIXED satellite direction (Direct
    geometry or Case 1, Eq. 84-88), else None. Case 2 (inclined orbit) has no single satellite
    direction - Eq. 91-96 take the minimum phi over the orbit box - so it returns None and
    _gt_and_phi_at_azimuth() uses the Eq. 91-96 route instead."""
    mode = geom.get("mode")
    if mode not in (MODE_DIRECT, MODE_CASE1):
        return None
    i_val = _f(geom.get("i")) if mode == MODE_DIRECT else 0.0
    try:
        return calculations.satellite_azimuth_elevation(
            _f(geom.get("zeta")), _f(geom.get("delta0")), i_val,
            _f(geom.get("K"), calculations.K_DEFAULT))
    except ValueError:      # e.g. station at the sub-satellite point: azimuth undefined
        return None


def _gt_and_phi_at_azimuth(geom: Dict[str, Any], az: float, eps_h: float,
                           pointing: Optional[Tuple[float, float]] = None
                           ) -> Tuple[float, float]:
    """(Gt(alpha) in dBi, phi in degrees) for azimuth ``az`` and horizon elevation ``eps_h``.

    With ``pointing`` = (sat_az, sat_el) this is calculations.get_gain_for_azimuth(): phi from
    the Eq. 89 cosine rule, then Eq. 97. Without it (Case 2) phi is the Eq. 91-96 minimum over
    the satellite's orbit box and Eq. 97 is applied to that. Either way there is NO notion of an
    operating sector: the gain falls to the -10 dBi floor once phi >= 36 deg.
    """
    gmax, dl = _f(geom["gmax"]), _f(geom["d_over_lambda"])
    pattern = geom.get("pattern") or calculations.PATTERN_DEFAULT
    if pointing is not None:
        det = calculations.get_gain_details_for_azimuth(az, pointing[0], pointing[1], eps_h,
                                                        gmax, dl, pattern)
        return float(det["gain"]), float(det["phi"])
    phi, _note = _compute_phi(
        geom["mode"], _f(geom.get("zeta")), _f(geom.get("i")), _f(geom.get("delta0")),
        _f(geom.get("K"), calculations.K_DEFAULT), az, eps_h,
        _f(geom.get("is_max")), _f(geom.get("step"), 1.0))
    return float(calculations.gain_at_phi(phi, dl, gmax, pattern)["gain"]), float(phi)


def _angle_between(a1: float, e1: float, a2: float, e2: float) -> float:
    """Angle (deg) between two directions given as (azimuth, elevation) in degrees."""
    return calculations.off_axis_angle_deg(a1, a2, e2, e1)


def _sector_phi_min_free(az: float, eps_h: float, fr: float, to: float,
                         el_min: float = 0.0, el_max: float = 90.0) -> float:
    """LEGACY free-pointing model (unphysical): smallest angle (deg) between the horizon direction
    (az, eps_h) and ANY direction in azimuth sector fr..to (clockwise, 0 = north) x elevation
    el_min..el_max. Inside the sector (and eps_h >= el_min) this is 0, i.e. Gt = Gmax. Closed form:
    inside the sector the same azimuth is reachable, outside it the nearest sector edge is; the
    best elevation for an azimuth offset d is atan2(sin eps, cos eps * cos d), clipped."""
    in_sector = (az - fr) % 360.0 <= (to - fr) % 360.0
    cands = ([az] if in_sector else []) + [fr, to]
    best = 180.0
    for a in cands:
        d = math.radians(((a - az + 180.0) % 360.0) - 180.0)
        aa, bb = math.cos(math.radians(eps_h)) * math.cos(d), math.sin(math.radians(eps_h))
        e_opt = math.degrees(math.atan2(bb, aa)) if (aa * aa + bb * bb) > 0 else 0.0
        for e in (min(max(e_opt, el_min), el_max), el_min, el_max):
            best = min(best, _angle_between(az, eps_h, a, e))
    return best


@functools.lru_cache(maxsize=64)
def _gso_arc_points(zeta: float, K: float, fr: float, to: float, el_min: float, el_max: float,
                    delta0: Optional[float] = None) -> Tuple[Tuple[float, float], ...]:
    """Reachable pointing directions (alpha_s, eps_s) of a GSO earth station inside an operating
    sector: the geostationary arc sampled every GSO_ARC_STEP_DEG for delta = -81 ... +81 deg
    (Eq. 85-88 with i = 0), keeping only the points that are visible (eps_s > 0), lie in the
    clockwise azimuth sector fr..to (wrap through 0 allowed) and satisfy el_min <= eps_s <= el_max.
    ``delta0`` (the filed satellite's longitude difference) is added as one extra sample so the
    filed satellite is always on the sampled arc. Cached per (zeta, K, fr, to, el_min, el_max,
    delta0): the 72-azimuth loop reuses one sampling."""
    span = (to - fr) % 360.0
    n = int(round(2.0 * GSO_ARC_DELTA_MAX_DEG / GSO_ARC_STEP_DEG))
    deltas = [-GSO_ARC_DELTA_MAX_DEG + i * GSO_ARC_STEP_DEG for i in range(n + 1)]
    if delta0 is not None:
        deltas.append(delta0)
    pts: List[Tuple[float, float]] = []
    for d in deltas:
        try:
            a_s, e_s = calculations.satellite_azimuth_elevation(zeta, d, 0.0, K)
        except ValueError:          # azimuth undefined (sub-satellite point / pole): skip the sample
            continue
        if not e_s > 0.0:           # below the horizon plane: not visible
            continue
        if (a_s - fr) % 360.0 > span:
            continue
        if e_s < el_min or e_s > el_max:
            continue
        pts.append((a_s, e_s))
    return tuple(pts)


def _sector_arc_points(geom: Dict[str, Any]) -> Optional[Tuple[Tuple[float, float], ...]]:
    """The cached GSO-arc points for a geometry with a ``sector``; None when geom lacks zeta."""
    if geom.get("zeta") is None:
        return None
    sc = geom["sector"]
    d0 = geom.get("delta0")
    if d0 is not None:
        d0 = round(((_f(d0) + 180.0) % 360.0) - 180.0, 6)
    return _gso_arc_points(float(_f(geom["zeta"])), float(_f(geom.get("K"), calculations.K_DEFAULT)),
                           float(_f(sc["fr"])), float(_f(sc["to"])),
                           float(_f(sc.get("el_min"), 0.0)), float(_f(sc.get("el_max"), 90.0)), d0)


def _sector_phi_min(az: float, eps_h: float, fr: float, to: float,
                    el_min: float = 0.0, el_max: float = 90.0, *,
                    zeta: Optional[float] = None, K: float = calculations.K_DEFAULT,
                    delta0: Optional[float] = None) -> Optional[float]:
    """Arc-aware operating-sector model: the smallest off-axis angle phi (deg) between the horizon
    direction (az, eps_h) and any point of the geostationary arc that is reachable inside the
    sector fr..to and the elevation limits el_min..el_max (see _gso_arc_points). A GSO earth
    station can only point at the arc, never at an arbitrary direction in the sky.

    Returns None when ``zeta`` (station latitude) is unknown or no arc point is reachable; the
    caller must NOT turn that into Gmax (see _sector_gt_details)."""
    if zeta is None:
        return None
    d0 = None if delta0 is None else round(((float(delta0) + 180.0) % 360.0) - 180.0, 6)
    pts = _gso_arc_points(float(zeta), float(K), float(fr), float(to), float(el_min), float(el_max), d0)
    if not pts:
        return None
    return min(calculations.off_axis_angle_deg(az, a_s, e_s, eps_h) for a_s, e_s in pts)


def _sector_gt_details(az: float, eps_h: float, geom: Dict[str, Any],
                       pointing: Optional[Tuple[float, float]] = None) -> Dict[str, Any]:
    """Gt(alpha) for an operating-sector geometry (``geom["sector"]`` = {"fr", "to", "el_min",
    "el_max", optional "free_pointing"}). Returns {"gain", "phi", "gt_mode", "warning"}.

    * ``free_pointing`` True  -> LEGACY: Gt = Gmax over the sector (gt_mode sector_free_legacy).
    * otherwise (default)     -> arc-aware: phi_min over the reachable GSO-arc points
                                 (gt_mode sector_arc).
    * no arc point reachable, or no ``zeta`` -> NEVER Gmax: the fixed-pointing Gt for ``pointing``
      (sat_az, sat_el) is used (gt_mode fixed_pointing, ``warning`` set); without a pointing a
      ValueError with a clear message is raised."""
    sc = geom["sector"]
    fr, to = _f(sc["fr"]), _f(sc["to"])
    el_min, el_max = _f(sc.get("el_min"), 0.0), _f(sc.get("el_max"), 90.0)
    gmax, dl = _f(geom["gmax"]), _f(geom["d_over_lambda"])
    pattern = geom.get("pattern") or calculations.PATTERN_DEFAULT

    if sc.get("free_pointing"):
        phi = _sector_phi_min_free(az, eps_h, fr, to, el_min, el_max)
        gain = calculations.gain_at_phi(phi, dl, gmax, pattern)["gain"]
        return {"gain": float(gain), "phi": float(phi), "gt_mode": GT_MODE_SECTOR_FREE, "warning": None}

    has_zeta = geom.get("zeta") is not None
    phi = None
    if has_zeta:
        d0 = geom.get("delta0")
        phi = _sector_phi_min(az, eps_h, fr, to, el_min, el_max, zeta=_f(geom["zeta"]),
                              K=_f(geom.get("K"), calculations.K_DEFAULT),
                              delta0=None if d0 is None else _f(d0))
    if phi is not None:
        gain = calculations.gain_at_phi(phi, dl, gmax, pattern)["gain"]
        return {"gain": float(gain), "phi": float(phi), "gt_mode": GT_MODE_SECTOR_ARC, "warning": None}

    why = ("the geometry has no station latitude (zeta)" if not has_zeta else
           f"no point of the geostationary arc is visible inside the sector {fr:g}\u00b0\u2192{to:g}\u00b0 "
           f"with elevation {el_min:g}\u00b0\u2013{el_max:g}\u00b0")
    if pointing is None:
        raise ValueError(f"Operating-sector Gt(\u03b1) impossible: {why}, and no fixed satellite "
                         "pointing is available to fall back on (Gmax is NOT used).")
    det = calculations.get_gain_details_for_azimuth(az, pointing[0], pointing[1], eps_h, gmax, dl, pattern)
    return {"gain": float(det["gain"]), "phi": float(det["phi"]), "gt_mode": GT_MODE_FIXED,
            "warning": f"{why}; the fixed-pointing Gt (filed satellite) was used instead"}


def _sector_gt_and_phi(az: float, eps_h: float, geom: Dict[str, Any],
                       pointing: Optional[Tuple[float, float]] = None) -> Tuple[float, float]:
    """(Gt in dBi, phi_min in deg) for an operating-sector geometry; see _sector_gt_details.
    ``pointing`` defaults to the geometry's own satellite direction when it has a latitude."""
    if pointing is None and geom.get("zeta") is not None:
        pointing = _satellite_pointing(geom)
    det = _sector_gt_details(az, eps_h, geom, pointing)
    return det["gain"], det["phi"]


def _gt_at_azimuth(geom: Dict[str, Any], az: float, eps_h: float) -> float:
    """Gt(alpha) only (kept for callers that do not need phi)."""
    if geom.get("sector"):
        return _sector_gt_and_phi(az, eps_h, geom)[0]
    return _gt_and_phi_at_azimuth(geom, az, eps_h, _satellite_pointing(geom))[0]


# def gt_mode_banner(diag: Optional[List[Dict[str, Any]]]) -> Optional[str]:
#     """GT_NOT_FILED_NOTE when any diagnostics row has a ``gt_mode`` other than fixed_pointing
#     (else None). Rows without ``gt_mode`` (results saved by an older version) are ignored."""
#     for row in diag or []:
#         m = row.get("gt_mode")
#         if m is not None and m != GT_MODE_FIXED:
#             return GT_NOT_FILED_NOTE
#     return None


def gt_mode_banner(diag: Optional[List[Dict[str, Any]]]) -> Optional[str]:
    """GT_NOT_FILED_NOTE when any diagnostics row has a ``gt_mode`` other than fixed_pointing
    (else None). Rows without ``gt_mode`` (results saved by an older version) are ignored."""
    return None   # banner disabled: the Step 1 sector checkbox already tells the user which Gt mode is used
    for row in diag or []:
        m = row.get("gt_mode")
        if m is not None and m != GT_MODE_FIXED:
            return GT_NOT_FILED_NOTE
    return None


def _pos_or_zero(value: Any) -> Optional[float]:
    """float(value), or None when missing / not a number (0 stays 0: it is a valid azimuth)."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if v == v else None


def _az_in_sector(az: float, azm_fr: Optional[float], azm_to: Optional[float]) -> Optional[bool]:
    """True if ``az`` lies in the clockwise sector azm_fr -> azm_to (wrap through 0 allowed);
    None when no sector is known. FOR DISPLAY / DIAGNOSTICS ONLY - never used to skip or alter
    a calculation."""
    if azm_fr is None or azm_to is None:
        return None
    span = (azm_to - azm_fr) % 360.0
    return ((az - azm_fr) % 360.0) <= span


# ---------------------------------------------------------------------------
# GIS path composition
# ---------------------------------------------------------------------------
DEFAULT_GIS_RAY_KM = 1200.0          # ray length when no dmax1 is known
GIS_RAY_RANGE_KM = (100.0, 3000.0)
_PATH_CACHE_SIZE = 4
_path_cache: Dict[Tuple[Any, ...], Dict[float, Dict[str, float]]] = {}
_path_cache_lock = threading.Lock()


def _gis_ray_length_km(params: Dict[str, Any]) -> float:
    """Length of the ray along which the path composition is measured: dmax1 (the largest
    distance mode 1 can return), clamped to a sane range. dtm is later capped at the trial
    distance by the Annex 1 code (dt = min(dtm, di)), so measuring out to dmax1 is consistent."""
    v = _pos_num(params.get("dmax1"))
    if v is None:
        return DEFAULT_GIS_RAY_KM
    lo, hi = GIS_RAY_RANGE_KM
    return min(max(v, lo), hi)


def _gis_path_composition(params: Dict[str, Any], azimuths: List[int]
                          ) -> Tuple[Optional[Dict[float, Dict[str, float]]], Optional[str]]:
    """{azimuth: {dtm, dlm, dc, land_fraction, sea_zone, ...}} for every azimuth, or (None, reason) when the GIS
    calculation is unavailable (libraries / data files missing, bad inputs). Results are cached,
    so a multi-frequency run measures each station / ray length only once."""
    if _pcomp is None:
        return None, "core.path_composition could not be imported"
    lat, lon = _f(params.get("latitude")), _f(params.get("longitude"))
    length = _gis_ray_length_km(params)
    thr = _pos_num(params.get("inland_threshold_km"))
    thr = 50.0 if thr is None else thr
    dem_path = params.get("dem_path") or None     # enables the 100 m altitude rule of zone A1
    key = (round(lat, 5), round(lon, 5), round(length, 1), round(thr, 2), tuple(azimuths),
           dem_path)
    with _path_cache_lock:
        hit = _path_cache.get(key)
    if hit is not None:
        return hit, None
    try:
        res = _pcomp.calculate_path_params_by_azimuth(lat, lon, azimuths, length,
                                                      inland_threshold_km=thr,
                                                      dem_path=dem_path)
    except Exception as ex:  # noqa: BLE001 - PathCompositionError, ValueError, GDAL problems...
        print("[step5] GIS path composition FAILED:\n" + traceback.format_exc(), flush=True)
        return None, (f"GIS FAILED: {ex}. Check terminal logs for details. "
                      "Ensure shapely>=2.0, pyproj, and numpy are installed, and that "
                      "ne_10m_admin_0_countries.shp (plus .shx/.dbf) exists in data_sources/.")
    with _path_cache_lock:
        while len(_path_cache) >= _PATH_CACHE_SIZE:
            _path_cache.pop(next(iter(_path_cache)))
        _path_cache[key] = res
    return res, None


def compute_mode1_profile(params: Dict[str, Any], pt: float, gt: float, gr: float, pr_p: float,
                          gt_geometry: Optional[Dict[str, Any]],
                          frequency_ghz: Optional[float] = None) -> Dict[str, Any]:
    """Propagation mode (1) required distance for every azimuth of the horizon profile.

    Lb(p) = Pt + Gt(alpha) + Gr - Pr(p), with Gt(alpha) recomputed for EVERY azimuth when the Gt
    came from the Eq. 84-97 calculator (``gt_geometry`` is not None): phi (Eq. 89) from the
    satellite direction, then G(phi) (Eq. 97) - high towards the satellite, falling to the
    -10 dBi floor away from it (the "teardrop"). The operating azimuth sector
    (``params["azm_fr"]`` / ``["azm_to"]``) is NEVER used to filter or alter the maths; it only
    fills the ``in_sector`` diagnostics column. DEFAULT Gt(alpha) is the fixed-pointing geometry
    (filed satellite, Eq. 84-97 = the ITU / GIBC method, ``gt_mode`` "fixed_pointing").
    OPTIONAL what-if: when ``gt_geometry["sector"]`` is set ({"fr", "to", "el_min", "el_max"}) the
    dish is assumed to point only along the geostationary arc inside that sector
    (``gt_mode`` "sector_arc", see _sector_phi_min); with ``sector["free_pointing"]`` it is the
    legacy unphysical model (Gt = Gmax over the sector, "sector_free_legacy"). A sector can never
    silently give Gmax: with no reachable arc point the fixed-pointing Gt is used (and warned
    about), and with no pointing at all the azimuth is reported as failed. A manually entered Gt
    (``gt_geometry`` None) has no geometry behind it, so the single Step 1 value is used for every
    azimuth (circular, ``gt_mode`` "manual_single_value"; ``params["manual_gt_gmax"]`` optionally
    carries the Step 1 Gmax so a manual Gt equal to Gmax is flagged).
    ``frequency_ghz`` selects the frequency (and so the Annex 1 band function); omitted, it is
    ``params["frequency_GHz"]``. For a multi-frequency run pass that frequency's own ``pt``,
    ``gr``, ``pr_p`` and ``gt_geometry`` (see build_frequency_plan).
    Path composition: when ``params["use_gis_path"]`` is true, dtm, dlm, dc and the land fraction
    are measured by ``core.path_composition`` along EVERY azimuth (ray of length dmax1 from the
    station) and passed to the Annex 1 runner for that azimuth. If the GIS data / libraries are
    unavailable, or one azimuth has no result, the manual values in ``params`` are used instead
    (and reported in ``out["path_composition"]`` / the diagnostics note).
    dc is measured per azimuth ray (distance to the first land/water crossing, see
    core.path_composition); manual dc is one value for all azimuths. ``params["dem_path"]``
    (optional) lets dlm apply the 100 m altitude rule of zone A1. For 100-790 MHz, a path whose
    sea is all Caspian north of 30 deg N uses the cold-sea formula (Eq. 30a, Zone B) via
    ``sea_zone`` (also stored in each diagnostics row).
    Returns {"profile": [(az, km)], "diag": [row dicts], "errors": [(az, message)],
             "path_composition": {"mode", "ray_km", "error"},
             "incomplete": bool,                 # True when any azimuth is missing from profile
             "missing_azimuths": [az, ...],      # the azimuths that raised (same as errors)
             "gt_fallback_azimuths": [az, ...],  # Gt(alpha) failed there, Step 1 Gt was used
             "gt_modes": [str, ...],             # distinct ``gt_mode`` values of the rows
             "gt_not_filed": bool,               # any row not "fixed_pointing" (GT_NOT_FILED_NOTE)
             "gt_warnings": [str, ...],          # the Gt-source part of ``warnings``
             "warnings": [str, ...]}             # display next to the contour / CSV / report
    Skipped azimuths and Gt fallbacks are never silent: see the module docstring.
    """
    f = float(frequency_ghz if frequency_ghz is not None else params["frequency_GHz"])
    runner = _mode1_runner(f)
    horizon = (params.get("horizon_profile") or {}).get("profile") or {}
    if horizon:
        azimuths = sorted(int(a) for a in horizon)
    else:
        azimuths = list(range(0, 360, DEFAULT_AZIMUTH_STEP_DEG))

    n0 = _f(params.get("N0"))
    azm_fr, azm_to = _pos_or_zero(params.get("azm_fr")), _pos_or_zero(params.get("azm_to"))
    # Satellite direction is the same for every azimuth: work it out once (None for Case 2). In
    # sector mode it is only the fallback, and only meaningful when the geometry has a latitude.
    sector_on = bool(gt_geometry and gt_geometry.get("sector"))
    pointing = (_satellite_pointing(gt_geometry)
                if (gt_geometry and (not sector_on or gt_geometry.get("zeta") is not None)) else None)
    sector_fixed_fb: List[float] = []       # azimuths where the sector model fell back to fixed pointing
    profile: List[Tuple[float, float]] = []
    diag: List[Dict[str, Any]] = []
    errors: List[Tuple[float, str]] = []

    gis: Optional[Dict[float, Dict[str, float]]] = None
    pc_info: Dict[str, Any] = {"mode": "manual", "ray_km": None, "error": None}
    if params.get("use_gis_path"):
        gis, gis_err = _gis_path_composition(params, azimuths)
        if gis is not None:
            pc_info.update(mode="gis", ray_km=_gis_ray_length_km(params))
        else:
            pc_info.update(mode="manual (GIS failed)", error=gis_err)

    for az in azimuths:
        entry = horizon.get(az) or {}
        eps_h = _f(entry.get("elevation_angle"), _f(params.get("eps_h")))
        dh = _profile_dh(entry) if entry else None
        if dh is None:
            dh = _f(params.get("dh"), 0.5)

        gt_az, gt_note, phi_az, gt_fallback = gt, "", None, False
        gt_mode = GT_MODE_FIXED if gt_geometry else GT_MODE_MANUAL
        if sector_on:
            try:
                det = _sector_gt_details(az, eps_h, gt_geometry, pointing)
            except Exception as ex:  # noqa: BLE001
                # The Step 1 Gt of a sector recipe is Gmax: never substitute it. The azimuth is
                # reported as NOT COMPUTED (INCOMPLETE warning) instead.
                errors.append((az, f"sector Gt failed: {ex}"))
                _log.warning("Mode 1: azimuth %s skipped (sector Gt): %s", az, ex)
                continue
            gt_az, phi_az, gt_mode = det["gain"], det["phi"], det["gt_mode"]
            if det["warning"]:
                gt_note = "sector: " + det["warning"]
                sector_fixed_fb.append(az)
        elif gt_geometry:
            try:
                gt_az, phi_az = _gt_and_phi_at_azimuth(gt_geometry, az, eps_h, pointing)
            except Exception as ex:  # noqa: BLE001 - keep the azimuth, fall back to the Step 1 Gt
                gt_note, gt_fallback = f"Gt(α) failed ({ex}); used Step 1 Gt", True
                gt_mode = GT_MODE_MANUAL        # the single Step 1 value is what was used
        lb_p = pt + gt_az + gr - pr_p       # Lb(p) = Pt + Gt(alpha) + Gr - Pr(p)

        # Path composition of this azimuth: GIS values, else the manual ones.
        dtm, dlm, dc, land_frac, pc_src = (params["dtm"], params["dlm"], params["dc"],
                                           params["land_fraction"], "manual")
        sea_zone: Optional[str] = None      # per-path override of the all-sea loss zone (Eq. 30)
        comp = gis.get(float(az)) if gis is not None else None
        if comp is not None:
            dtm, dlm, dc, land_frac, pc_src = (comp["dtm"], comp["dlm"], comp["dc"],
                                               comp["land_fraction"], "GIS")
            sea_zone = comp.get("sea_zone")
        elif gis is not None:
            gt_note = (gt_note + "; " if gt_note else "") + "no GIS path composition; manual values used"

        try:
            # sea_zone only exists in the 100-790 MHz model (Eq. 30a/30b cold / warm sea).
            extra = {"sea_zone": sea_zone} if (sea_zone and f < 0.79) else {}
            r = runner(lb_p, f, params["p_percent"], params.get("zone"), eps_h, dh,
                       params["latitude"], n0 if n0 > 0 else None, dtm, dlm,
                       dc, params["is_transmitter"], land_frac,
                       params["step"], **extra)
        except Exception as ex:  # noqa: BLE001 - one bad azimuth must not kill the profile
            errors.append((az, str(ex)))
            _log.warning("Mode 1: azimuth %s skipped: %s", az, ex)
            continue
        km = float(r["required_distance_km"])
        profile.append((float(az), km))
        diag.append({
            "azimuth": az, "eps_h": eps_h, "phi": phi_az,
            "in_sector": _az_in_sector(az, azm_fr, azm_to),
            "dh": dh, "gt": gt_az, "gt_mode": gt_mode, "gt_fallback": gt_fallback,
            "p_percent": params.get("p_percent"), "lb_p": lb_p,
            "dtm": dtm, "dlm": dlm, "dc": dc, "land_fraction": land_frac, "path_source": pc_src,
            "sea_zone": sea_zone,
            "km": km, "ah": r.get("Ah"), "iterations": r.get("iterations"),
            "terminated_by": (r.get("terminated_by") or "").split(" (")[0],
            "note": gt_note,
        })

    missing = [az for az, _msg in errors]
    gt_fb = [row["azimuth"] for row in diag if row.get("gt_fallback")]
    warnings: List[str] = []
    if missing:
        warnings.append(
            f"INCOMPLETE: {len(missing)} of {len(azimuths)} azimuth(s) could not be computed and are "
            f"missing from the contour: {_fmt_azimuths(missing)}. The contour/CSV/report is NOT the "
            f"full 360\u00b0 result.")
    if gt_fb:
        warnings.append(
            f"Gt(\u03b1) could not be calculated at {len(gt_fb)} azimuth(s) ({_fmt_azimuths(gt_fb)}); "
            f"the single Step 1 Gt was used there instead.")
    # ---- Gt source: anything but the filed pointing is flagged, never silent ----------------
    gt_warnings: List[str] = []
    modes_used = [m for m in GT_MODES if any(row.get("gt_mode") == m for row in diag)]
    sc_txt = ""
    if sector_on:
        sc = gt_geometry["sector"]
        sc_txt = (f"{_f(sc.get('fr')):.1f}\u00b0\u2192{_f(sc.get('to')):.1f}\u00b0, elevation "
                  f"{_f(sc.get('el_min'), 0.0):g}\u00b0\u2013{_f(sc.get('el_max'), 90.0):g}\u00b0")
    if sector_fixed_fb:
        gt_warnings.append(
            f"Operating-sector Gt: no usable geostationary-arc point inside the sector at "
            f"{len(sector_fixed_fb)} azimuth(s) ({_fmt_azimuths(sector_fixed_fb)}); the fixed-pointing "
            f"Gt of the filed satellite was used there (not Gmax).")
    if GT_MODE_SECTOR_FREE in modes_used:
        gt_warnings.append(SECTOR_LEGACY_WARNING + f" Sector {sc_txt}.")
    if GT_MODE_SECTOR_ARC in modes_used:
        gt_warnings.append(
            f"Gt(\u03b1) is a what-if analysis: the dish is assumed to point only along the "
            f"geostationary arc inside the operating sector ({sc_txt}). GIBC uses the filed pointing.")
    if not gt_geometry:
        gmax_hint = _pos_num(params.get("manual_gt_gmax"))
        if gt > MANUAL_GT_FLOOR_DBI + MANUAL_GT_EXCESS_DB:
            gt_warnings.append(
                f"Manual Gt = {gt:.1f} dBi is more than {MANUAL_GT_EXCESS_DB:g} dB above the "
                f"{MANUAL_GT_FLOOR_DBI:g} dBi that a fixed-pointing geometry gives at most azimuths. "
                "It is applied at EVERY azimuth - check that it is not Gmax.")
        elif gmax_hint is not None and abs(gt - gmax_hint) < 0.05:
            gt_warnings.append(
                f"Manual Gt = {gt:.1f} dBi equals Gmax: it is applied at every azimuth. Use the "
                "Step 1 calculator for the horizon gain G(\u03c6).")
    if any(m != GT_MODE_FIXED for m in modes_used):
        gt_warnings.append(GT_NOT_FILED_NOTE + ".")
    warnings.extend(gt_warnings)
    if pc_info.get("error"):
        warnings.append(f"GIS path composition unavailable - manual dtm/dlm/dc/land fraction used "
                        f"({pc_info['error']}).")
    if gis:
        rules = {str(c.get("alt_rule")) for c in gis.values() if c.get("alt_rule")}
        bad = sorted(r for r in rules if r.startswith("distance only"))
        if bad:
            warnings.append("GIS dlm: the 100 m altitude rule of zone A1 was NOT applied - " + "; ".join(bad)
                            + ". Land within 50 km of the coast counts as coastal whatever its height.")
    return {"profile": profile, "diag": diag, "errors": errors, "path_composition": pc_info,
            "incomplete": bool(missing), "missing_azimuths": missing,
            "gt_fallback_azimuths": gt_fb, "gt_modes": modes_used,
            "gt_not_filed": any(m != GT_MODE_FIXED for m in modes_used),
            "gt_warnings": gt_warnings, "warnings": warnings}


def _fmt_azimuths(azs: List[Any], limit: int = 24) -> str:
    """'0°, 5°, 10° ...' for warning texts (long lists are shortened)."""
    shown = ", ".join(f"{a:g}\u00b0" if isinstance(a, (int, float)) else str(a) for a in azs[:limit])
    return shown + (f" \u2026 (+{len(azs) - limit} more)" if len(azs) > limit else "")


def mode1_warning_text(out: Dict[str, Any]) -> Optional[str]:
    """All warnings of a compute_mode1_profile / run_coordination result as one text (or None)."""
    w = out.get("warnings") or []
    return " ".join(w) if w else None