"""
core/time_percentage.py - the time percentage p of a coordination run (UI-free).

RR Appendix 7 Tables 7 / 8 / 9 give every row its own p (p = p0 / n). Pr(p), Gx, Te and B come from
that row, so the prediction models must use the SAME p. This module holds the pure rules:

* ``row_p_info``       p of one table row + a readable source text ("Table 7b 5.725-7.075 GHz, ...")
* ``p_differs``        typed p vs the row p (more than 1 % relative)
* ``resolve_p``        which p a calculation uses: the user's override, else the table row's p, else
                       the 0.01 % fallback - always with the warnings the UI must show.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from core import tables_data

DEFAULT_P_PERCENT = 0.01
P_REL_TOL = 0.01          # a typed p differing from the row p by more than 1 % (relative) is flagged

P_NOT_FROM_TABLE_WARNING = "p not taken from an Appendix 7 table row (default 0.01 %)"
P_DIFFERS_WARNING = ("p differs from the Table row p used for Pr(p); "
                     "Pr(p) and p must come from the same row")

_MOD_WORD = {"A": "analogue", "N": "digital"}


def _pos(value: Any) -> Optional[float]:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if (v == v and 0.0 < v < float("inf")) else None


def _table_id(row: Dict[str, Any], table: Optional[str]) -> str:
    """'7b' from the row's Table cell ('7b' or 'Table 7b'), else the table number given."""
    t = str(row.get("Table") or table or "").strip()
    if t.lower().startswith("table"):
        t = t[5:].strip()
    return t


def row_p_info(row: Optional[Dict[str, Any]], table: Optional[str] = None,
               modulation: Optional[str] = None) -> Dict[str, Any]:
    """{"p", "source", "note", "text"} for one table row.

    ``text`` is the human-readable source, e.g.
    "p = 0.005 % from Table 7b 5.725-7.075 GHz, analogue row (p0 0.01 %, n 2)"; None when the row
    has no p. ``modulation`` ("A"/"N") labels the row when it is known from the selection.
    """
    row = row or {}
    info = tables_data.row_time_percentage(row)
    p = info["p"]
    text = None
    if p is not None:
        tid = _table_id(row, table)
        band = str(row.get("Frequency Band") or "").strip()
        label = " ".join(x for x in (f"Table {tid}" if tid else "Appendix 7 table", band) if x)
        mod = modulation
        if mod is None:
            toks = {t for t in str(row.get("Modulation") or "").upper().replace("/", " ").replace(",", " ").split()
                    if t in ("A", "N")}
            mod = next(iter(toks)) if len(toks) == 1 else None
        if mod in _MOD_WORD:
            label += f", {_MOD_WORD[mod]} row"
        extra = []
        p0, n = _pos(tables_data.parse_engineering_number(row.get("p0 (%)"))), \
            _pos(tables_data.parse_engineering_number(row.get("n")))
        if p0 is not None:
            extra.append(f"p0 {p0:g} %")
        if n is not None:
            extra.append(f"n {n:g}")
        text = f"p = {p:g} % from {label}" + (f" ({', '.join(extra)})" if extra else "")
        if info["source"] == "p0 / n":
            text += " [derived: p (%) blank]"
    return {"p": p, "source": info["source"], "note": info["note"], "text": text}


def p_differs(typed_p: Any, row_p: Any) -> bool:
    """True when the typed p differs from the table row's p by more than P_REL_TOL (relative)."""
    t, r = _pos(typed_p), _pos(row_p)
    if t is None or r is None:
        return False
    return abs(t - r) / r > P_REL_TOL


def resolve_p(step5_p: Any, user_override: bool, row_p: Any,
              row_source: Optional[str] = None) -> Dict[str, Any]:
    """The p a calculation uses, its source and the warnings to show.

    * user override (and a valid typed p) -> the typed p wins; warns when it differs from the row p
    * else a table-row p                  -> that p (the SAME row as Gr / Pr(p) / Te / B)
    * else                                -> the Step 5 value, or 0.01 %, with P_NOT_FROM_TABLE_WARNING
    Returns {"p", "source", "from_table", "overridden", "warnings": [str]}.
    """
    typed, row = _pos(step5_p), _pos(row_p)
    warnings: List[str] = []
    if user_override and typed is not None:
        if row is not None:
            if p_differs(typed, row):
                warnings.append(P_DIFFERS_WARNING)
            return {"p": typed, "overridden": True, "from_table": not p_differs(typed, row),
                    "source": f"Step 5 (typed by the user); the Table row p is {row:g} %"
                              + (f" - {row_source}" if row_source else ""),
                    "warnings": warnings}
        warnings.append(P_NOT_FROM_TABLE_WARNING)
        return {"p": typed, "overridden": True, "from_table": False,
                "source": "Step 5 (typed by the user); no Table row p saved", "warnings": warnings}
    if row is not None:
        return {"p": row, "overridden": False, "from_table": True,
                "source": row_source or "Appendix 7 table row (Step 3)", "warnings": warnings}
    warnings.append(P_NOT_FROM_TABLE_WARNING)
    if typed is not None:
        return {"p": typed, "overridden": False, "from_table": False,
                "source": f"Step 5 value {typed:g} % (no Table row p saved)", "warnings": warnings}
    return {"p": DEFAULT_P_PERCENT, "overridden": False, "from_table": False,
            "source": f"default {DEFAULT_P_PERCENT:g} %", "warnings": warnings}