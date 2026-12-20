"""
core/border_export.py - pure helpers for the border-analysis results (no UI, no NiceGUI).

* ``border_rows_to_csv(rows, status_fn)``  -> bytes   CSV of the Step 7/8 border table
* ``dem_diagnostics(row)``                 -> dict    DEM coverage / highest point / knife edge of
                                                       one row, as display-ready values (or None)
* ``rows_with_dem_diagnostics(rows, status_fn)``      the FAIL / diffraction-checked rows to list
* ``affected_administrations(rows_by_label, fail_fn, status_fn)``
                                                       the list of administrations (countries) whose
                                                       border the coordination contour reaches

A "row" is one element of ``FrequencyResults.border_rows`` as built by
``ui.right_pane._analyze_rows``.
"""
from __future__ import annotations

import csv
import io
from typing import Any, Callable, Dict, List, Optional

CSV_COLUMNS = [
    "azimuth_deg", "required_km", "border_km", "border_country", "overlap", "Gt_dBi",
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
        "border_country": row.get("border_country"),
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


# ---------------------------------------------------------------------------
# Affected administrations (the list RR Appendix 7 / No. 9.17 coordination is about)
# ---------------------------------------------------------------------------
UNKNOWN_ADMINISTRATION = "Unknown (country not identified)"


def _fmt_az(v: float) -> str:
    return f"{v:g}"


def azimuth_ranges(azimuths: List[float], grid: List[float]) -> str:
    """'40-55, 330-5' style text: azimuths that are neighbours on ``grid`` are merged into one
    range (the grid wraps around 360 degrees)."""
    grid = sorted({float(g) for g in grid} | {float(a) for a in azimuths})
    index = {g: i for i, g in enumerate(grid)}
    idx = sorted({index[float(a)] for a in azimuths})
    if not idx:
        return ""
    runs: List[List[int]] = [[idx[0], idx[0]]]
    for i in idx[1:]:
        if i == runs[-1][1] + 1:
            runs[-1][1] = i
        else:
            runs.append([i, i])
    if len(runs) > 1 and runs[0][0] == 0 and runs[-1][1] == len(grid) - 1:
        last = runs.pop()                       # wrap-around: join the last run to the first
        runs[0][0] = last[0]
    parts = []
    for a, b in runs:
        parts.append(_fmt_az(grid[a]) if a == b else f"{_fmt_az(grid[a])}-{_fmt_az(grid[b])}")
    return ", ".join(parts)


def affected_administrations(rows_by_label: List[Any],
                             fail_fn: Callable[[Dict[str, Any]], str],
                             status_fn: Callable[[Dict[str, Any]], str]) -> List[Dict[str, Any]]:
    """One entry per administration (country) whose border the coordination contour reaches.

    ``rows_by_label`` is ``[(frequency label, border rows), ...]``. A row counts when
    ``fail_fn(row) == "FAIL"`` (the contour reaches the border and I/N is above the limit).
    The terrain-diffraction recheck is informational: ``status_fn`` (which may turn a FAIL into
    'PASS (diffraction)') is only used for the "still FAIL after the recheck" count, it never
    removes an administration from the list.

    Each entry: administration, azimuths (text), n_azimuths, nearest_border_km, worst_excess_db
    (largest I/N minus limit), frequencies (labels where it fails), n_still_fail (azimuths that
    still FAIL after the diffraction recheck). Sorted by number of azimuths (most first), the
    unidentified-country entry last.
    """
    grid: set = set()
    agg: Dict[str, Dict[str, Any]] = {}
    for label, rows in rows_by_label:
        for r in rows or []:
            if r.get("azimuth_deg") is not None:
                grid.add(float(r["azimuth_deg"]))
        for r in rows or []:
            if fail_fn(r) != "FAIL" or r.get("azimuth_deg") is None:
                continue
            name = (r.get("border_country") or "").strip() or UNKNOWN_ADMINISTRATION
            a = agg.setdefault(name, {"az": set(), "still": set(), "km": None, "excess": None, "freqs": []})
            az = float(r["azimuth_deg"])
            a["az"].add(az)
            if status_fn(r) == "FAIL":
                a["still"].add(az)
            km = r.get("border_km")
            if km is not None and (a["km"] is None or km < a["km"]):
                a["km"] = km
            in_db = (r.get("in_result") or {}).get("IN_ratio_dB")
            if in_db is not None and r.get("limit_db") is not None:
                ex = in_db - r["limit_db"]
                if a["excess"] is None or ex > a["excess"]:
                    a["excess"] = ex
            if label not in a["freqs"]:
                a["freqs"].append(label)
    out = [{"administration": name, "azimuths": azimuth_ranges(sorted(a["az"]), sorted(grid)),
            "n_azimuths": len(a["az"]), "nearest_border_km": a["km"], "worst_excess_db": a["excess"],
            "frequencies": list(a["freqs"]), "n_still_fail": len(a["still"])}
           for name, a in agg.items()]
    out.sort(key=lambda e: (e["administration"] == UNKNOWN_ADMINISTRATION, -e["n_azimuths"],
                            e["administration"]))
    return out