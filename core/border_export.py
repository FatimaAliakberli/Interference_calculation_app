"""
core/border_export.py - pure helpers for the border-analysis results (no UI, no NiceGUI).

* ``border_rows_to_csv(rows, status_fn)``  -> bytes   CSV of the Step 7/8 border table
* ``dem_diagnostics(row)``                 -> dict    DEM coverage / highest point / knife edge of
                                                       one row, as display-ready values (or None)
* ``rows_with_dem_diagnostics(rows, status_fn)``      the FAIL / diffraction-checked rows to list

A "row" is one element of ``FrequencyResults.border_rows`` as built by
``ui.right_pane._analyze_rows``.
"""
from __future__ import annotations

import csv
import io
from typing import Any, Callable, Dict, List, Optional

CSV_COLUMNS = [
    "azimuth_deg", "required_km", "border_km", "overlap", "Gt_dBi",
    "IN_dB", "limit_dB", "margin_dB", "status", "mechanism", "L_path_dB",
    "diffraction_available", "diffraction_loss_dB", "adjusted_IN_dB", "adjusted_status",
    "diffraction_warning",
    "knife_edge_nu", "knife_edge_h_m", "knife_edge_d1_km", "earth_bulge_m", "dem_samples_requested",
    "dem_valid_samples", "dem_samples", "dem_max_elev_m", "dem_max_at_km",
    "los_horizon_km", "earth_curve_loss_dB",
]


def _get(d: Optional[Dict[str, Any]], key: str) -> Any:
    return (d or {}).get(key)


def _round(v: Any, nd: int = 3) -> Any:
    return round(v, nd) if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v else v


def border_row_to_record(row: Dict[str, Any], status_fn: Callable[[Dict[str, Any]], str]) -> Dict[str, Any]:
    """One CSV record (dict keyed by CSV_COLUMNS) for a border-analysis row. Missing values are None."""
    inr = row.get("in_result") or {}
    in_db = inr.get("IN_ratio_dB")
    limit = row.get("limit_db")
    dr = row.get("diffraction_result") or {}
    det = dr.get("detail") or {}
    dem = det.get("diagnostics") or {}
    margin = (in_db - limit) if (in_db is not None and limit is not None) else None
    rec = {
        "azimuth_deg": row.get("azimuth_deg"),
        "required_km": row.get("required_km"),
        "border_km": row.get("border_km"),
        "overlap": row.get("overlap"),
        "Gt_dBi": row.get("Gt_alpha_dBi"),
        "IN_dB": in_db,
        "limit_dB": limit,
        "margin_dB": margin,
        "status": status_fn(row),
        "mechanism": inr.get("mechanism"),
        "L_path_dB": inr.get("L_path_dB"),
        "diffraction_available": dr.get("diffraction_available") if dr else None,
        "diffraction_loss_dB": dr.get("diffraction_loss_dB") if dr.get("diffraction_available") else None,
        "adjusted_IN_dB": dr.get("adjusted_IN_ratio_dB") if dr.get("diffraction_available") else None,
        "adjusted_status": dr.get("adjusted_status") if dr.get("diffraction_available") else None,
        "diffraction_warning": dr.get("diffraction_warning"),
        "knife_edge_nu": det.get("nu"),
        "knife_edge_h_m": det.get("h_m"),
        "knife_edge_d1_km": det.get("d1_km"),
        "earth_bulge_m": det.get("bulge_m"),
        "dem_samples_requested": det.get("num_points"),
        "dem_valid_samples": dem.get("n_valid"),
        "dem_samples": dem.get("n"),
        "dem_max_elev_m": dem.get("max_elev_m"),
        "dem_max_at_km": dem.get("max_at_km"),
        "los_horizon_km": row.get("los_horizon_km"),
        "earth_curve_loss_dB": row.get("spherical_earth_loss_db"),
    }
    return {k: _round(v) for k, v in rec.items()}


def border_rows_to_csv(rows: List[Dict[str, Any]], status_fn: Callable[[Dict[str, Any]], str]) -> bytes:
    """CSV (UTF-8 with BOM so Excel opens it correctly) of every border-analysis row."""
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=CSV_COLUMNS, extrasaction="ignore", lineterminator="\r\n")
    writer.writeheader()
    for r in rows or []:
        writer.writerow(border_row_to_record(r, status_fn))
    return buf.getvalue().encode("utf-8-sig")


def dem_diagnostics(row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Display-ready DEM facts for one row, or None when no diffraction recheck was run for it.

    Keys: ``available`` (bool), ``warning`` (why unavailable), and when available: ``coverage``
    ("n_valid/n"), ``valid_samples``, ``samples``, ``spacing_km``, ``max_elev_m``, ``max_at_km``,
    ``nu``, ``h_m``, ``d1_km``, ``d2_km``, ``bulge_m``, ``loss_db``, ``num_points``,
    ``partial_coverage`` (bool)."""
    dr = row.get("diffraction_result")
    if not dr:
        return None
    if not dr.get("diffraction_available"):
        return {"available": False, "warning": dr.get("diffraction_warning") or "diffraction unavailable"}
    det = dr.get("detail") or {}
    dem = det.get("diagnostics") or {}
    n, nv = dem.get("n"), dem.get("n_valid")
    return {
        "available": True, "warning": None,
        "coverage": f"{nv}/{n}" if (n is not None and nv is not None) else None,
        "valid_samples": nv, "samples": n,
        "partial_coverage": bool(n and nv is not None and nv < n),
        "spacing_km": dem.get("spacing_km"),
        "max_elev_m": dem.get("max_elev_m"), "max_at_km": dem.get("max_at_km"),
        "first_valid_km": dem.get("first_valid_km"), "last_valid_km": dem.get("last_valid_km"),
        "nu": det.get("nu"), "h_m": det.get("h_m"),
        "d1_km": det.get("d1_km"), "d2_km": det.get("d2_km"),
        "bulge_m": det.get("bulge_m"), "num_points": det.get("num_points"),
        "loss_db": dr.get("diffraction_loss_dB"),
    }


def rows_with_dem_diagnostics(rows: List[Dict[str, Any]],
                              status_fn: Callable[[Dict[str, Any]], str]) -> List[Dict[str, Any]]:
    """Rows that went through the diffraction recheck: the FAIL azimuths that are still FAIL and
    the ones the recheck turned into 'PASS (diffraction)', in table order."""
    out = []
    for r in rows or []:
        if r.get("diffraction_result") and status_fn(r) in ("FAIL", "PASS (diffraction)"):
            out.append(r)
    return out
