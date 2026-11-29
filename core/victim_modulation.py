"""A / N (analogue / digital) handling for victim-row selection from the ITU tables.

Pure functions, no UI. Row dicts are the ones returned by tables_data.get_victim_parameters().
"""
from __future__ import annotations
from typing import Any, Callable, Dict, List, Optional, Tuple

A, N, WORST = "A", "N", "WORST"


def mod_tokens(value: Any) -> frozenset:
    """'A' -> {A}; 'N' -> {N}; 'A and N' / 'A/N' / 'A, N' -> {A, N}; blank/'-' -> {} (unspecified)."""
    s = str(value or "").strip().upper().replace("/", " ").replace(",", " ").replace("&", " ")
    toks = {t for t in s.split() if t in (A, N)}
    return frozenset(toks)


def row_serves(row: Dict[str, Any], mod: str) -> bool:
    """True if this row may be used for modulation `mod`. 'A and N' rows serve both; rows with no
    modulation stated (many Table 8/9 columns) serve both as well."""
    t = mod_tokens(row.get("Modulation"))
    return (not t) or (mod in t)


def available_modulations(rows: List[Dict[str, Any]]) -> List[str]:
    """Which of A / N are explicitly distinguishable. Returns [] or one letter when there is nothing
    to choose; ['A','N'] only when at least one row is A-only and one is N-only
    (i.e. the A and N values can really differ)."""
    has_a = any(mod_tokens(r.get("Modulation")) == {A} for r in rows)
    has_n = any(mod_tokens(r.get("Modulation")) == {N} for r in rows)
    if has_a and has_n:
        return [A, N]
    return [A] if has_a else [N] if has_n else []


def severity(vals: Dict[str, Optional[float]]) -> float:
    """Worst case for the coordination contour = largest Lb(p) = Pt + Gt + Gr - Pr(p), i.e. the
    largest (Gr - Pr(p)). Larger = more severe."""
    if vals.get("gr") is None or vals.get("pr") is None:
        return float("-inf")
    return vals["gr"] - vals["pr"]


def pick_row(rows: List[Dict[str, Any]], row_values: Callable[[Dict[str, Any]], Dict[str, Optional[float]]],
             modulation: str = WORST, prefer_gso: bool = True) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
    """Choose ONE row (so that Gr, Pr(p), Te and B always come from the same table column).

    rows           candidate rows of ONE table / frequency (already usable: Gr and Pr(p) present)
    modulation     'A', 'N' or 'WORST'
    Returns (row, info) with info = {"modulation": 'A'|'N'|None, "requested": ..., "note": str|None,
                                     "candidates": {mod: row|None}}
    """
    def orbit_rank(r):  # GSO first, as before (the tool only supports GSO)
        return 0 if (not prefer_gso or str(r.get("Orbit")).strip().lower() == "gso") else 1

    def best_of(rs):
        if not rs:
            return None
        return min(rs, key=lambda r: (orbit_rank(r), -severity(row_values(r))))

    cands = {m: best_of([r for r in rows if row_serves(r, m)]) for m in (A, N)}
    info: Dict[str, Any] = {"requested": modulation, "note": None, "candidates": cands, "modulation": None}
    avail = available_modulations(rows)

    if not avail:                       # nothing A/N-specific in these rows: no choice to make
        row = best_of(rows)
        info["note"] = None
        return row, info

    if modulation in (A, N):
        row = cands[modulation]
        if row is None:                 # chosen modulation has no usable row -> say so, do not swap silently
            info["note"] = f"no usable row for modulation {modulation}"
            return None, info
        info["modulation"] = modulation
        return row, info

    # WORST: most severe of the available candidates
    avail_rows = [(m, cands[m]) for m in avail if cands[m] is not None]
    if not avail_rows:
        return None, info
    m, row = max(avail_rows, key=lambda mr: severity(row_values(mr[1])))
    info["modulation"] = m
    if len(avail_rows) < len(avail):
        miss = [x for x in avail if cands[x] is None]
        info["note"] = f"modulation {','.join(miss)} has no usable row (Gr/Pr(p) blank in the table); worst case taken over {m} only"
    return row, info