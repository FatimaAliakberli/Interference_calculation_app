"""
Site shielding / horizon effect (AP7 Eq. 23-25) - per-azimuth metrics for the coordination map.

TERMINOLOGY
-----------
AP7 has NO separate "earth curvature attenuation" term. Curvature / beyond-horizon loss is
inside the Mode 1 ducting and troposcatter models (L5, L6, A1, A2). The horizon effect that
can be isolated is the SITE SHIELDING Ah (Eq. 23-25), used in A1 (Eq. 38) and, through
eps_h, in the 10*eps_h term of A2 (Eq. 41).

    Ah > 0 (eps_h > 0)  -> range REMOVED (attenuation).
    Ah < 0 (eps_h < 0)  -> range GAINED (enhancement).

Nothing in here is labelled "earth curvature attenuation" on purpose.

WHAT IS COMPUTED
----------------
For every azimuth of the horizon profile the Mode 1 required distance is computed twice with
``ui.step5_pane.compute_mode1_profile`` (read-only use):

* ACTUAL - the real horizon elevation angles;
* FLAT   - a deep copy of ``params`` with every horizon ``elevation_angle`` and ``eps_h`` set
           to 0.0 (no shielding, no eps_h term in A2). Nothing shared is modified.

and combined with the Mode 2 (rain scatter) distance, which does not depend on the azimuth:

    final = max(mode1, mode2)            (AP7 S1.6)

This module is pure: no UI, no AppState, no map objects. It is safe in a worker thread.
Existing calculation functions (run_mode1_*, run_mode2, compute_mode1_profile,
site_shielding_Ah, calculate_IN_at_distance) are only CALLED, never changed.
"""
from __future__ import annotations

import copy
import hashlib
import json
import logging
import math
import threading
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

log = logging.getLogger(__name__)

# Band in which the 790 MHz - 60 GHz model (L5, L6, A1, A2) is defined.
BAND_MIN_GHZ = 0.79
BAND_MAX_GHZ = 60.0
EXCESS_NOT_AVAILABLE = "not available for this band"

# A range change smaller than this (km) is treated as "no change" (float noise).
KM_EPS = 1e-9


class OverlayResult(Dict[float, Dict[str, Any]]):
    """``{azimuth: metrics}`` plus a few attributes describing what was skipped.

    ``skipped``  {azimuth: reason} - azimuths with no usable horizon data / a Mode 1 error.
    ``band_ok``  True when the excess-loss fields could be computed (0.79 <= f < 60 GHz).
    ``los_horizon_km`` the common line-of-sight horizon distance (k = 4/3).
    """

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.skipped: Dict[float, str] = {}
        self.band_ok: bool = True
        self.los_horizon_km: Optional[float] = None
        self.frequency_ghz: Optional[float] = None


# ---------------------------------------------------------------------------
# Small pure helpers
# ---------------------------------------------------------------------------
def _num(value: Any) -> Optional[float]:
    """float(value) when it is a finite number, else None."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def los_horizon_distance_km(es_height_m: float, target_height_m: float) -> float:
    """Radio line-of-sight horizon distance (km), effective Earth radius factor k = 4/3:
    ``4.12 * (sqrt(h_es) + sqrt(h_victim))`` with the heights in metres."""
    h1 = max(_num(es_height_m) or 0.0, 0.0)
    h2 = max(_num(target_height_m) or 0.0, 0.0)
    return 4.12 * (math.sqrt(h1) + math.sqrt(h2))


def free_space_loss_db(distance_km: float, frequency_ghz: float) -> float:
    """Free-space basic transmission loss (dB): 92.45 + 20 log10(f_GHz) + 20 log10(d_km)."""
    return 92.45 + 20.0 * math.log10(frequency_ghz) + 20.0 * math.log10(distance_km)


def band_supports_excess_loss(frequency_ghz: float) -> bool:
    """The Lpred = min(L5+A1, L6+A2) decomposition exists for 0.79 <= f < 60 GHz only."""
    return BAND_MIN_GHZ <= float(frequency_ghz) < BAND_MAX_GHZ


def _flat_params(params: Dict[str, Any]) -> Dict[str, Any]:
    """Deep copy of ``params`` with NO horizon shielding: every horizon_profile entry gets
    elevation_angle = 0.0 and the fallback ``eps_h`` is 0.0. The original is untouched."""
    flat = copy.deepcopy(params)
    profile = (flat.get("horizon_profile") or {}).get("profile") or {}
    for entry in profile.values():
        if isinstance(entry, dict):
            entry["elevation_angle"] = 0.0
    flat["eps_h"] = 0.0
    return flat


def _by_azimuth(diag: Sequence[Dict[str, Any]]) -> Dict[int, Dict[str, Any]]:
    return {int(row["azimuth"]): row for row in diag}


def _azimuth_key(az: Any) -> Optional[int]:
    v = _num(az)
    return None if v is None else int(round(v)) % 360


# ---------------------------------------------------------------------------
# Excess loss over free space at one distance (private helper)
# ---------------------------------------------------------------------------
def _loss_breakdown(frequency_ghz: float, params: Dict[str, Any], diag_row: Dict[str, Any],
                    distance_km: float) -> Dict[str, Optional[float]]:
    """Lpred(D) - FSPL(D) at ``distance_km`` along one azimuth, split into Ah and the rest.

    Lpred = min(L5 + A1, L6 + A2)  (Eq. 38/41/53/54) is what
    ``propagation_calculator._path_loss_790_60000_at_distance`` returns as ``L_path``; that
    helper evaluates exactly the per-iteration body of ``run_mode1_790_60000`` (read-only use).
    The azimuth's own horizon data (eps_h, dh) and path composition (dtm, dlm, dc) come from
    the Mode 1 diagnostics row, so GIS-derived values are honoured.

    Returns {"excess_loss_db", "ah_part", "other_part", "l_path_db", "fspl_db", "mechanism"};
    every value None when the distance is unusable.
    """
    out: Dict[str, Optional[Any]] = {"excess_loss_db": None, "ah_part": None, "other_part": None,
                                     "l_path_db": None, "fspl_db": None, "mechanism": None}
    d = _num(distance_km)
    if d is None or d <= 0.0:
        return out
    from core import propagation_calculator as pc          # lazy: keeps import light

    n0 = _num(params.get("N0")) or 0.0
    r = pc._path_loss_790_60000_at_distance(
        frequency_ghz, float(params["p_percent"]), d,
        float(diag_row["dtm"]), float(diag_row["dlm"]),
        float(params["latitude"]), bool(params["is_transmitter"]),
        pc.dmin(frequency_ghz, params["latitude"]),
        horizon_elevation_deg=float(diag_row["eps_h"]),
        horizon_distance_km=float(diag_row["dh"]),
        dc_km=float(diag_row["dc"]),
        N0_override=n0 if n0 > 0 else None,
    )
    fspl = free_space_loss_db(d, frequency_ghz)
    excess = float(r["L_path"]) - fspl
    ah = float(r["Ah"])
    out.update(excess_loss_db=excess, ah_part=ah, other_part=excess - ah,
               l_path_db=float(r["L_path"]), fspl_db=fspl, mechanism=r.get("mechanism"))
    return out


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------
def compute_curvature_overlay(
    params: Dict[str, Any], pt: float, gt: float, gr: float, pr_p: float,
    gt_geometry: Optional[Dict[str, Any]], mode2_result: Optional[Dict[str, Any]],
    frequency_ghz: float, es_height_m: float, target_height_m: float,
    border_rows: Optional[List[Dict[str, Any]]] = None,
    *, mode1_fn: Optional[Callable[..., Dict[str, Any]]] = None,
) -> OverlayResult:
    """Per-azimuth site-shielding / horizon-effect metrics ``{azimuth: metrics}``.

    ``mode1_fn`` (keyword-only) overrides ``ui.step5_pane.compute_mode1_profile``; it exists
    for tests only. See the module docstring for the method.

    Metrics per azimuth (all distances in km, losses in dB):
      eps_h, dh_km, ah_db                 horizon elevation (deg), horizon distance, Ah (Eq. 23-25)
      mode1_actual_km, mode1_flat_km      Mode 1 range with / without shielding
      km_lost, km_lost_pct                flat - actual (negative = range GAINED)
      mode2_km                            Mode 2 (rain scatter) distance, None if not computed
      final_actual_km, final_flat_km      max(mode1, mode2) with / without shielding
      final_km_lost                       final_flat - final_actual
      set_by                              "Mode 1" | "Mode 2" (what sets the ACTUAL final distance)
      los_horizon_km                      4.12*(sqrt(h_es)+sqrt(h_victim)), k = 4/3
      excess_loss_db, ah_part, other_part Lpred(D) - FSPL(D) at D = final_actual_km, Mode 1
                                          azimuths only, split into Ah and the rest; None (with
                                          ``excess_note``) otherwise
      border_km, border_excess_loss_db, border_ah_part, border_other_part   (border_rows given)

    Azimuths without horizon data (or whose Mode 1 run failed) are skipped and listed in
    ``result.skipped``.
    """
    if mode1_fn is None:
        from ui.step5_pane import compute_mode1_profile as mode1_fn    # noqa: PLC0415

    f = float(frequency_ghz)
    res = OverlayResult()
    res.frequency_ghz = f
    res.band_ok = band_supports_excess_loss(f)
    los_km = los_horizon_distance_km(es_height_m, target_height_m)
    res.los_horizon_km = los_km

    # 1) ACTUAL ----------------------------------------------------------------------
    actual = mode1_fn(params, pt, gt, gr, pr_p, gt_geometry, f)
    # 2) FLAT (deep copy - shared state is never touched) -------------------------------
    flat = mode1_fn(_flat_params(params), pt, gt, gr, pr_p, gt_geometry, f)

    act_rows = _by_azimuth(actual.get("diag") or [])
    flat_rows = _by_azimuth(flat.get("diag") or [])
    horizon = (params.get("horizon_profile") or {}).get("profile") or {}
    horizon_by_az = {int(a): e for a, e in horizon.items()}

    dr_km = _num((mode2_result or {}).get("dr_km"))

    border_by_az: Dict[int, float] = {}
    for row in border_rows or []:
        az_k, bkm = _azimuth_key(row.get("azimuth_deg")), _num(row.get("border_km"))
        overlap = row.get("overlap")
        if overlap is None:
            overlap = row.get("in_result") is not None
        if az_k is not None and bkm is not None and bkm > 0 and overlap:
            border_by_az[az_k] = bkm

    azimuths = sorted(set(horizon_by_az) or set(act_rows))
    for az in azimuths:
        # Horizon data missing for this azimuth -> skip (listed for the badge tooltip).
        if horizon_by_az:
            entry = horizon_by_az.get(az)
            if not isinstance(entry, dict) or _num(entry.get("elevation_angle")) is None:
                res.skipped[float(az)] = "no horizon data"
                continue
        a, fl = act_rows.get(az), flat_rows.get(az)
        if a is None or fl is None:
            res.skipped[float(az)] = "Mode 1 calculation failed"
            continue

        m1_act, m1_flat = float(a["km"]), float(fl["km"])
        km_lost = m1_flat - m1_act
        if abs(km_lost) < KM_EPS:
            km_lost = 0.0
        # Mode 2 does not depend on the azimuth; AP7 S1.6 takes the larger distance.
        fin_act = m1_act if dr_km is None else max(m1_act, dr_km)
        fin_flat = m1_flat if dr_km is None else max(m1_flat, dr_km)
        fin_lost = fin_flat - fin_act
        if abs(fin_lost) < KM_EPS:
            fin_lost = 0.0
        set_by = "Mode 2" if (dr_km is not None and dr_km > m1_act) else "Mode 1"

        m: Dict[str, Any] = {
            "azimuth": float(az),
            "eps_h": float(a["eps_h"]),
            "dh_km": _num(a.get("dh")),
            "ah_db": _num(a.get("ah")),
            "mode1_actual_km": m1_act,
            "mode1_flat_km": m1_flat,
            "km_lost": km_lost,
            "km_lost_pct": (100.0 * km_lost / m1_flat) if m1_flat > 0 else None,
            "mode2_km": dr_km,
            "final_actual_km": fin_act,
            "final_flat_km": fin_flat,
            "final_km_lost": fin_lost,
            "final_km_lost_pct": (100.0 * fin_lost / fin_flat) if fin_flat > 0 else None,
            "set_by": set_by,
            "los_horizon_km": los_km,
            "excess_loss_db": None, "ah_part": None, "other_part": None,
            "excess_note": None,
            "border_km": None, "border_excess_loss_db": None,
            "border_ah_part": None, "border_other_part": None,
            "mechanism": None,
        }

        # 5) excess loss over free space at the signal end (Mode 1 azimuths only) ----------
        if not res.band_ok:
            m["excess_note"] = EXCESS_NOT_AVAILABLE
        elif set_by == "Mode 2":
            m["excess_note"] = "final distance set by Mode 2 (rain scatter)"
        else:
            try:
                bd = _loss_breakdown(f, params, a, fin_act)
                m.update(excess_loss_db=bd["excess_loss_db"], ah_part=bd["ah_part"],
                         other_part=bd["other_part"], mechanism=bd["mechanism"])
            except Exception as ex:      # noqa: BLE001 - one azimuth must not stop the rest
                log.warning("Excess loss at azimuth %s failed: %s", az, ex)
                m["excess_note"] = f"excess loss failed: {ex}"

        # 6) same at the border distance --------------------------------------------------
        bkm = border_by_az.get(az)
        if bkm is not None:
            m["border_km"] = bkm
            if res.band_ok:
                try:
                    bd = _loss_breakdown(f, params, a, bkm)
                    m.update(border_excess_loss_db=bd["excess_loss_db"],
                             border_ah_part=bd["ah_part"], border_other_part=bd["other_part"])
                except Exception as ex:  # noqa: BLE001
                    log.warning("Border excess loss at azimuth %s failed: %s", az, ex)
        res[float(az)] = m
    return res


# ---------------------------------------------------------------------------
# Summary (badge text) - pure
# ---------------------------------------------------------------------------
def summarize_overlay(metrics: Dict[float, Dict[str, Any]],
                      skipped: Optional[Dict[float, str]] = None) -> Dict[str, Any]:
    """Counts for the badge: how many azimuths changed, max / mean km lost, Mode 2 limits.

    Returns a dict with ``n_total`` (azimuths with metrics), ``n_mode1_changed``,
    ``n_removed`` / ``n_gained`` (Mode 1 range lower / higher with shielding),
    ``max_km_lost`` / ``mean_km_lost`` (over the azimuths where Mode 1 range is REMOVED;
    0.0 when none), ``max_km_gained``, ``n_final_changed``, ``n_mode2``, ``n_mode2_only``
    (Mode 2 sets the final distance and shielding does not change it), ``n_skipped``,
    ``skipped_azimuths`` and the ready-made ``text``.
    """
    ms = list(metrics.values())
    removed = [m["km_lost"] for m in ms if m["km_lost"] > 0.0]
    gained = [-m["km_lost"] for m in ms if m["km_lost"] < 0.0]
    n_final = sum(1 for m in ms if m["final_km_lost"] != 0.0)
    n_mode2 = sum(1 for m in ms if m["set_by"] == "Mode 2")
    n_mode2_only = sum(1 for m in ms if m["set_by"] == "Mode 2" and m["final_km_lost"] == 0.0)
    skipped = dict(skipped or {})
    s = {
        "n_total": len(ms),
        "n_mode1_changed": len(removed) + len(gained),
        "n_removed": len(removed), "n_gained": len(gained),
        "max_km_lost": max(removed) if removed else 0.0,
        "mean_km_lost": (sum(removed) / len(removed)) if removed else 0.0,
        "max_km_gained": max(gained) if gained else 0.0,
        "n_final_changed": n_final, "n_mode2": n_mode2, "n_mode2_only": n_mode2_only,
        "n_skipped": len(skipped),
        "skipped_azimuths": sorted(skipped),
    }
    s["text"] = (
        f"Shielding changes Mode 1 range on {s['n_mode1_changed']} of {s['n_total']} azimuths "
        f"(max {s['max_km_lost']:.1f} km, mean {s['mean_km_lost']:.1f} km removed"
        + (f"; up to {s['max_km_gained']:.1f} km gained on {s['n_gained']}" if gained else "")
        + f"); final contour changed on {n_final}, Mode 2 limits {n_mode2} azimuths."
    )
    return s


# ---------------------------------------------------------------------------
# Small thread-safe cache (module level, max 4 entries)
# ---------------------------------------------------------------------------
_CACHE_MAX = 4
_cache: Dict[Tuple[Any, ...], OverlayResult] = {}
_cache_lock = threading.Lock()


def inputs_hash(*parts: Any) -> str:
    """Stable short hash of arbitrary plain inputs (params, Pt, Gt, ...)."""
    try:
        blob = json.dumps(parts, sort_keys=True, default=str)
    except (TypeError, ValueError):
        blob = repr(parts)
    return hashlib.sha1(blob.encode("utf-8", "replace")).hexdigest()


def cache_key(frequency_ghz: float, lat: float, lon: float, p_percent: Any,
              params_hash: str, map_version: Any) -> Tuple[Any, ...]:
    """(frequency, station lat/lon rounded, p %, inputs hash, state map version)."""
    return (round(float(frequency_ghz), 6), round(float(lat), 5), round(float(lon), 5),
            _num(p_percent), params_hash, map_version)


def cached_overlay(key: Tuple[Any, ...], compute: Callable[[], OverlayResult]) -> OverlayResult:
    """Return the cached result for ``key`` or compute (outside the lock) and store it.
    At most ``_CACHE_MAX`` entries are kept, oldest first out."""
    with _cache_lock:
        hit = _cache.get(key)
    if hit is not None:
        return hit
    value = compute()
    with _cache_lock:
        while len(_cache) >= _CACHE_MAX:
            _cache.pop(next(iter(_cache)))
        _cache[key] = value
    return value


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()