#!/usr/bin/env python3
"""
Data-loading module for ITU_Coordination_Distance_Parameters.xlsx.

That workbook is a transcription of RR Appendix 7 Tables 7a-7c, 8a-8d and
9a-9b (coordination-distance link-budget parameters), organised as three
sheets:

    "Transmitting Earth Station"   -> Tables 7a, 7b, 7c
    "Receiving Earth Station"      -> Tables 8a, 8b, 8c, 8d
    "Bidirectional Transmitting ES"-> Tables 9a, 9b

All three sheets share the same 26 columns (see the workbook's README sheet
for the full column glossary). This module replaces the small hand-picked
example rows previously hardcoded in VictimDialog.java's buildLookupData()
with a pandas-backed loader over the FULL digitized dataset, plus a set of
lookup helpers (get_gx, get_pr_p, lookup_entries, ...) that filter it.

Values are returned as plain dicts (JSON/Streamlit friendly), not DataFrame
rows, so callers don't need a pandas dependency mindset to use them.

Usage:
    from core.tables_data import lookup_entries, get_gx

    rows = lookup_entries("Transmitting Earth Station", frequency_ghz=1.6)
    gx_values = get_gx("Transmitting Earth Station", frequency_ghz=1.6)

This module has no `__main__` CLI of its own (it is a pure data-access
layer for the other core/ modules and the Streamlit app), but every public
function is a plain importable function per the project's function-based
refactor convention.
"""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Optional

import pandas as pd

# ---------------------------------------------------------------------------
# Paths / sheet names
# ---------------------------------------------------------------------------

# core/tables_data.py -> core/ -> link_budget_app/ -> data_sources/
DATA_SOURCES_DIR = Path(__file__).resolve().parent.parent / "data_sources"
DEFAULT_XLSX_PATH = DATA_SOURCES_DIR / "ITU_Coordination_Distance_Parameters.xlsx"

SHEET_TABLE_7 = "Transmitting Earth Station"     # Tables 7a-7c
SHEET_TABLE_8 = "Receiving Earth Station"        # Tables 8a-8d
SHEET_TABLE_9 = "Bidirectional Transmitting ES"  # Tables 9a-9b

ALL_SHEETS = (SHEET_TABLE_7, SHEET_TABLE_8, SHEET_TABLE_9)

# Table 8 (receiving earth station) lists the power of the TERRESTRIAL transmitter that would
# interfere with the earth station. In the workbook it sits in two columns (see its README sheet:
# "Pt-A / Pt-N (dBW): Terrestrial station power in B, for modulation A / N (Tables 8)"), next to
# the terrestrial e.i.r.p. "E-A / E-N". RR Appendix 7: the A / N sub-rows of E and Pt describe the
# TERRESTRIAL station (A = analogue, N = digital); they are NOT the earth station's modulation,
# which is the separate "Modulation at earth station" row (workbook column "Modulation").
PT_A_COLUMN = "Pt-A (dBW)"
PT_N_COLUMN = "Pt-N (dBW)"
E_A_COLUMN = "E-A (dBW)"
E_N_COLUMN = "E-N (dBW)"
# The terrestrial station's modulation policy used to pick Pt-A or Pt-N (see terrestrial_pt()).
TERRESTRIAL_MODULATIONS = ("WORST", "A", "N")

# Short aliases so callers can say "7", "8", "9" instead of the full sheet name.
_SHEET_ALIASES = {
    "7": SHEET_TABLE_7, "table 7": SHEET_TABLE_7, "tx": SHEET_TABLE_7,
    "8": SHEET_TABLE_8, "table 8": SHEET_TABLE_8, "rx": SHEET_TABLE_8,
    "9": SHEET_TABLE_9, "table 9": SHEET_TABLE_9, "bidirectional": SHEET_TABLE_9,
}


def resolve_sheet_name(sheet_name: str) -> str:
    """Accepts either the exact sheet name or a short alias ('7', 'table 8',
    'rx', ...) and returns the exact sheet name. Raises ValueError if it
    doesn't match anything."""
    if sheet_name in ALL_SHEETS:
        return sheet_name
    key = sheet_name.strip().lower()
    if key in _SHEET_ALIASES:
        return _SHEET_ALIASES[key]
    raise ValueError(
        f"Unknown sheet/table {sheet_name!r}. Expected one of {ALL_SHEETS} "
        f"or an alias like '7', '8', '9', 'tx', 'rx', 'bidirectional'."
    )


# ---------------------------------------------------------------------------
# Workbook loading (cached so the xlsx is only read from disk once)
# ---------------------------------------------------------------------------

@lru_cache(maxsize=4)
def _load_workbook(xlsx_path: Optional[str] = None) -> dict:
    """Reads all three sheets into a {sheet_name: DataFrame} dict. Cached by
    path so repeated lookups (e.g. from Streamlit reruns) don't re-parse the
    xlsx every time."""
    path = Path(xlsx_path) if xlsx_path else DEFAULT_XLSX_PATH
    if not path.exists():
        raise FileNotFoundError(
            f"ITU coordination-distance parameter workbook not found at {path}. "
            f"See DATA_SETUP.md."
        )
    sheets = pd.read_excel(path, sheet_name=list(ALL_SHEETS), engine="openpyxl")
    return sheets


def clear_cache() -> None:
    """Drop the cached workbook (e.g. after the user replaces the xlsx file
    on disk mid-session)."""
    _load_workbook.cache_clear()


def load_table(sheet_name: str, xlsx_path: Optional[str] = None) -> pd.DataFrame:
    """Returns a full copy of one sheet as a DataFrame, for callers that
    want to work with pandas directly (e.g. a future Streamlit data
    explorer page)."""
    sheet_name = resolve_sheet_name(sheet_name)
    sheets = _load_workbook(xlsx_path)
    return sheets[sheet_name].copy()


# ---------------------------------------------------------------------------
# Frequency-band parsing
# ---------------------------------------------------------------------------

# Matches tokens like "148.0-149.9 MHz", "0.272-0.273 GHz", "401-403 MHz".
# The source "Frequency Band" column sometimes lists several comma-separated
# ranges in one cell (e.g. "2025-2110 MHz, 2110-2120 MHz (Deep space)"), so
# this is applied with re.finditer to pull out every range in the cell.
_BAND_RE = re.compile(
    r"(?P<lo>\d+(?:\.\d+)?)\s*-\s*(?P<hi>\d+(?:\.\d+)?)\s*(?P<unit>MHz|GHz)",
    re.IGNORECASE,
)

# Several numeric-looking columns in the source workbook aren't plain
# numbers: reference bandwidths are written in engineering notation
# ("4x10^3", "10^6", "150x10^3"), and several Gx/Te cells carry an inline
# footnote reference ("49 (Note 2)", "500 (Note 2)"). A blank/not-applicable
# cell is written as a literal "-". This regex handles the "<mantissa>x10^
# <exp>" and bare "10^<exp>" forms (after footnote text has been stripped).
_ENG_NUM_RE = re.compile(
    r"^(?:(?P<mantissa>\d+(?:\.\d+)?)\s*[x\u00d7]\s*)?10\s*\^\s*(?P<exp>-?\d+)$",
    re.IGNORECASE,
)


def parse_engineering_number(val):
    """Parses one of this workbook's numeric-ish cell values into a float,
    or returns None if it's blank/'-'/genuinely unparseable.

    Handles:
      * plain numbers (already numeric, or a numeric string)
      * engineering notation: "4x10^3" -> 4000.0, "10^6" -> 1e6,
        "150x10^3" -> 150000.0
      * inline footnotes: "49 (Note 2)" -> 49.0, "500 (Note 2)" -> 500.0
      * not-applicable markers: "-" -> None

    This is applied to Gx/Gm/Gr (dBi), Te (K), B (Hz), and Pr(p) (dBW) by
    get_gx()/get_pr_p()/get_victim_parameters() below so callers (e.g.
    app.py's Step 3 victim-parameter dialog) get clean floats/None instead
    of having to separately handle each of these string formats themselves.
    """
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return None if pd.isna(val) else float(val)
    s = str(val).strip()
    if not s or s == "-":
        return None
    # Strip inline footnote references, e.g. "49 (Note 2)" -> "49"
    s = re.sub(r"\(.*?\)", "", s).strip()
    if not s or s == "-":
        return None
    m = _ENG_NUM_RE.match(s)
    if m:
        mantissa = float(m.group("mantissa")) if m.group("mantissa") else 1.0
        return mantissa * (10.0 ** int(m.group("exp")))
    try:
        return float(s)
    except ValueError:
        return None


def parse_frequency_ranges_ghz(freq_band_str) -> list[tuple[float, float]]:
    """Parses a "Frequency Band" cell into a list of (lo_ghz, hi_ghz)
    tuples. A cell may contain multiple ranges (comma-separated); every one
    found is returned. Returns an empty list if the cell is blank/unparseable
    (this happens for a handful of rows where the source table's "Notes"
    column is used instead, e.g. "No numeric parameters listed in source
    table")."""
    if freq_band_str is None or (isinstance(freq_band_str, float) and pd.isna(freq_band_str)):
        return []
    ranges = []
    for m in _BAND_RE.finditer(str(freq_band_str)):
        lo, hi, unit = float(m.group("lo")), float(m.group("hi")), m.group("unit").upper()
        if unit == "MHZ":
            lo, hi = lo / 1000.0, hi / 1000.0
        ranges.append((lo, hi))
    return ranges


def _frequency_matches(freq_band_str, frequency_ghz: float) -> bool:
    for lo, hi in parse_frequency_ranges_ghz(freq_band_str):
        if lo <= frequency_ghz <= hi:
            return True
    return False


# ---------------------------------------------------------------------------
# Generic filtered lookup
# ---------------------------------------------------------------------------

def _row_to_dict(row: pd.Series) -> dict:
    d = row.to_dict()
    # Convert NaN -> None for clean JSON/Streamlit consumption.
    for k, v in list(d.items()):
        if isinstance(v, float) and pd.isna(v):
            d[k] = None
    return d


def lookup_entries(
    sheet_name: str,
    frequency_ghz: Optional[float] = None,
    table_id: Optional[str] = None,
    service_contains: Optional[str] = None,
    terrestrial_service_contains: Optional[str] = None,
    modulation: Optional[str] = None,
    orbit: Optional[str] = None,
    xlsx_path: Optional[str] = None,
) -> list[dict]:
    """General-purpose filtered lookup over one sheet. Every filter argument
    is optional and AND-combined; omit a filter to not constrain on it.

        sheet_name                  "7"/"8"/"9", an alias, or the exact sheet name
        frequency_ghz                matches rows whose parsed frequency band contains this value
        table_id                     exact match on the 'Table' column (e.g. "7a", "9b"), case-insensitive
        service_contains             case-insensitive substring match on 'Space Service Designation'
        terrestrial_service_contains case-insensitive substring match on 'Terrestrial Service Designation'
        modulation                   exact match on 'Modulation' ("A", "N", "A and N", ...)
        orbit                        exact match on 'Orbit' ("GSO", "Non-GSO")

    Returns a list of row dicts (NaN cells become None).
    """
    df = load_table(sheet_name, xlsx_path)

    if frequency_ghz is not None:
        mask = df["Frequency Band"].apply(lambda s: _frequency_matches(s, frequency_ghz))
        df = df[mask]

    if table_id is not None:
        df = df[df["Table"].astype(str).str.lower() == table_id.strip().lower()]

    if service_contains is not None:
        needle = service_contains.strip().lower()
        df = df[df["Space Service Designation"].astype(str).str.lower().str.contains(needle, na=False)]

    if terrestrial_service_contains is not None:
        needle = terrestrial_service_contains.strip().lower()
        df = df[df["Terrestrial Service Designation"].astype(str).str.lower().str.contains(needle, na=False)]

    if modulation is not None:
        df = df[df["Modulation"].astype(str).str.lower() == modulation.strip().lower()]

    if orbit is not None:
        df = df[df["Orbit"].astype(str).str.lower() == orbit.strip().lower()]

    return [_row_to_dict(row) for _, row in df.iterrows()]


def list_bands(sheet_name: str, xlsx_path: Optional[str] = None) -> list[str]:
    """Distinct, source-order 'Frequency Band' strings for a sheet - handy
    for populating a Streamlit selectbox."""
    df = load_table(sheet_name, xlsx_path)
    seen = []
    for v in df["Frequency Band"]:
        if isinstance(v, str) and v not in seen:
            seen.append(v)
    return seen


def get_all_distinct_bands(sheet_name: str, xlsx_path: Optional[str] = None) -> list[str]:
    """Returns every unique 'Frequency Band' string present in a sheet,
    sorted by the band's parsed lowest frequency (GHz) so the list reads in
    ascending frequency order for a selectbox - not alphabetically, which
    would scatter '2025-2110 MHz' away from '0.272-0.273 GHz'. Bands whose
    cell text couldn't be parsed into a numeric range (e.g. rows where the
    'Notes' column is used instead) are sorted to the end, in their
    original source-sheet order among themselves.
    """
    df = load_table(sheet_name, xlsx_path)
    seen = []
    for v in df["Frequency Band"]:
        if isinstance(v, str) and v not in seen:
            seen.append(v)

    def _sort_key(band_str):
        ranges = parse_frequency_ranges_ghz(band_str)
        return ranges[0][0] if ranges else float("inf")

    return sorted(seen, key=_sort_key)


def get_rows_by_band(sheet_name: str, frequency_band_str: str,
                      xlsx_path: Optional[str] = None) -> list[dict]:
    """Returns every row in a sheet whose 'Frequency Band' column is an
    exact (case-sensitive) match for `frequency_band_str` - the counterpart
    to get_all_distinct_bands(), for when the user has already picked one
    of the exact band strings that function returned (e.g. from a
    Streamlit selectbox) rather than an arbitrary frequency value.
    """
    df = load_table(sheet_name, xlsx_path)
    matched = df[df["Frequency Band"].astype(str) == frequency_band_str]
    return [_row_to_dict(row) for _, row in matched.iterrows()]


def list_services(sheet_name: str, frequency_ghz: Optional[float] = None,
                   xlsx_path: Optional[str] = None) -> list[str]:
    """Distinct 'Space Service Designation' values, optionally narrowed to
    rows matching a given frequency - handy for a dependent Streamlit
    selectbox (pick a band, then pick a service within that band)."""
    entries = lookup_entries(sheet_name, frequency_ghz=frequency_ghz, xlsx_path=xlsx_path)
    seen = []
    for e in entries:
        v = e.get("Space Service Designation")
        if v and v not in seen:
            seen.append(v)
    return seen


# ---------------------------------------------------------------------------
# Narrow convenience lookups for the specific values the Java UI needed
# (Gx for GainWorkflowDialog/PropagationParamsDialog, Pr(p) for VictimDialog)
# ---------------------------------------------------------------------------

def get_gx(sheet_name: str, frequency_ghz: float, **filters) -> list[dict]:
    """Returns matching rows' Gx (dBi) values plus enough context (Table,
    Frequency Band, Space/Terrestrial Service, Modulation, Orbit) to
    disambiguate when a frequency band maps to more than one row. Any of
    lookup_entries()'s optional filter kwargs (table_id, service_contains,
    modulation, orbit, ...) can be passed through to narrow the match.

    Rows where Gx is blank in the source table ('-' or empty cell) are
    dropped, since there is nothing to return.
    """
    entries = lookup_entries(sheet_name, frequency_ghz=frequency_ghz, **filters)
    keep_cols = ["Table", "Frequency Band", "Space Service Designation",
                 "Terrestrial Service Designation", "Modulation", "Orbit", "Gx (dBi)", "Notes"]
    out = []
    for e in entries:
        gx = parse_engineering_number(e.get("Gx (dBi)"))
        if gx is None:  # blank/'-'/unparseable in the source table
            continue
        row = {k: e.get(k) for k in keep_cols}
        row["Gx (dBi)"] = gx
        out.append(row)
    return out


def get_pr_p(sheet_name: str, frequency_ghz: float, **filters) -> list[dict]:
    """Same idea as get_gx(), but for the permissible interference power
    Pr(p) (dBW) column, plus the reference bandwidth B (Hz) it's defined in."""
    entries = lookup_entries(sheet_name, frequency_ghz=frequency_ghz, **filters)
    keep_cols = ["Table", "Frequency Band", "Space Service Designation",
                 "Terrestrial Service Designation", "Modulation", "Orbit",
                 "B (Hz)", "Pr(p) (dBW)", "Notes"]
    out = []
    for e in entries:
        pr = parse_engineering_number(e.get("Pr(p) (dBW)"))
        if pr is None:  # blank/'-'/unparseable in the source table
            continue
        row = {k: e.get(k) for k in keep_cols}
        row["Pr(p) (dBW)"] = pr
        row["B (Hz)"] = parse_engineering_number(e.get("B (Hz)"))
        out.append(row)
    return out


def get_victim_parameters(sheet_name: str, frequency_ghz: float, **filters) -> list[dict]:
    """Convenience combining get_gx()-style Gx (or Gm/Gr for Table 9) with
    Pr(p) in one row set, matching what VictimDialog.java's auto-lookup
    (Choice 1) used to hand back as (Gr, Pr(p)). For Table 9 rows, 'Gm'
    (on-axis) and 'Gr' (horizon) are both included since which one is
    "the" horizon gain depends on the Annex 5 off-axis procedure, not on
    this lookup alone - the caller decides which column applies.

    In Tables 7 and 8 "Gx (dBi)" is the gain of the TERRESTRIAL station (not of the earth
    station). Rows also carry the Table 8 terrestrial transmitter powers "Pt-A (dBW)" /
    "Pt-N (dBW)" (and the e.i.r.p.s "E-A" / "E-N"), plus the criteria NL, Ms, W (and p0, n, p)
    needed to derive a blank Pr(p). Pick the Pt of a row with terrestrial_pt(): it is the Pt that
    belongs in Lb(p) and L(p) for a RECEIVING earth station - the earth station's own transmit
    power does not.
    """
    entries = lookup_entries(sheet_name, frequency_ghz=frequency_ghz, **filters)
    keep_cols = ["Table", "Frequency Band", "Space Service Designation",
                 "Terrestrial Service Designation", "Modulation", "Orbit",
                 "Gx (dBi)", "Gm (dBi)", "Gr (dBi)", "Emin (deg)",
                 "Te (K)", "B (Hz)", "Pr(p) (dBW)",
                 "p0 (%)", "n", "p (%)", "NL (dB)", "Ms (dB)", "W (dB)",
                 PT_A_COLUMN, PT_N_COLUMN, E_A_COLUMN, E_N_COLUMN, "Notes"]
    numeric_cols = ("Gx (dBi)", "Gm (dBi)", "Gr (dBi)", "Emin (deg)",
                    "Te (K)", "B (Hz)", "Pr(p) (dBW)",
                    "p0 (%)", "n", "p (%)", "NL (dB)", "Ms (dB)", "W (dB)",
                    PT_A_COLUMN, PT_N_COLUMN, E_A_COLUMN, E_N_COLUMN)
    out = []
    for e in entries:
        row = {k: e.get(k) for k in keep_cols}
        for k in numeric_cols:
            row[k] = parse_engineering_number(row.get(k))
        out.append(row)
    return out


def row_time_percentage(row: dict) -> dict:
    """The time percentage p (%) of ONE Appendix 7 table row (Table 7 / 8 / 9).

    RR Appendix 7 gives every row its own p, with p = p0 / n, and Pr(p) and the prediction models
    must use that SAME p. Returns {"p": float | None, "source": str, "note": str | None}:

      * the "p (%)" cell when it is a positive number           -> source "p (%) column"
      * else p0 / n when "p0 (%)" and "n" are present and > 0   -> source "p0 / n" (``note`` says so)
      * else                                                     -> p None, source "missing"

    Cells are read with parse_engineering_number(), like the other numeric columns, so raw workbook
    rows and rows from get_victim_parameters() both work.
    """
    def _pos(key):
        v = parse_engineering_number((row or {}).get(key))
        return v if (v is not None and v == v and 0.0 < v < float("inf")) else None

    p = _pos("p (%)")
    if p is not None:
        return {"p": p, "source": "p (%) column", "note": None}
    p0, n = _pos("p0 (%)"), _pos("n")
    if p0 is not None and n is not None:
        return {"p": p0 / n, "source": "p0 / n",
                "note": f"p (%) is blank in the table; p = p0 / n = {p0:g} / {n:g} = {p0 / n:g} %"}
    return {"p": None, "source": "missing",
            "note": "the table row gives no p (%), and no p0 (%) / n to derive it from"}


def terrestrial_pt(row: dict, terrestrial_modulation: str = "WORST") -> dict:
    """The terrestrial transmitter power Pt (dBW, in the reference bandwidth B) of one Table 8 row.

    RR Appendix 7 Table 8 gives Pt (and E) separately for ANALOGUE (A) and DIGITAL (N)
    TERRESTRIAL stations. That choice is a property of the interfering terrestrial system, not of
    the earth station's own modulation (the row's "Modulation" column), so it is made here:

      "A" / "N"  the terrestrial station is known to be analogue / digital: that column only.
                 When the table gives no value for it the result has pt = None (no silent swap).
      "WORST"    the terrestrial modulation is not known (the usual case when the coordination
                 area is drawn): the LARGER of Pt-A / Pt-N - the largest Lb(p) and so the largest
                 coordination distance. When only one of them is printed, that one.

    Pt is NOT derived as E - Gx: the tables are not always consistent that way (e.g. 4.5-4.8 GHz
    has a reduced E, see its Note 4). Pt is read from its own column.

    Returns {"pt": float | None, "terrestrial_modulation": "A" | "N" | "A+N" | None,
             "pt_a": ..., "pt_n": ..., "note": str | None}
    """
    pt_a = parse_engineering_number(row.get(PT_A_COLUMN))
    pt_n = parse_engineering_number(row.get(PT_N_COLUMN))
    mode = str(terrestrial_modulation or "WORST").strip().upper()
    if mode not in TERRESTRIAL_MODULATIONS:
        mode = "WORST"
    res = {"pt": None, "terrestrial_modulation": None, "pt_a": pt_a, "pt_n": pt_n, "note": None}

    if mode in ("A", "N"):
        val = pt_a if mode == "A" else pt_n
        if val is None:
            res["note"] = (f"Table 8 gives no Pt for {'analogue' if mode == 'A' else 'digital'} "
                           "terrestrial stations in this band")
            return res
        res.update(pt=val, terrestrial_modulation=mode)
        return res

    if pt_a is None and pt_n is None:
        res["note"] = "Table 8 gives no terrestrial transmitter Pt for this band"
        return res
    if pt_a is None or pt_n is None:
        only = "A" if pt_n is None else "N"
        res.update(pt=pt_a if pt_n is None else pt_n, terrestrial_modulation=only,
                   note=f"only Pt-{only} is given in Table 8 for this band")
        return res
    if pt_a == pt_n:
        res.update(pt=pt_a, terrestrial_modulation="A+N")
        return res
    res.update(pt=max(pt_a, pt_n), terrestrial_modulation="A" if pt_a > pt_n else "N",
               note=(f"Pt-A = {pt_a:g} dBW, Pt-N = {pt_n:g} dBW: the larger (worst case, "
                     "terrestrial modulation unknown) is used"))
    return res


def table8_pr_p(row: dict, te_k) -> dict:
    """Permissible interference power Pr(p) of a Table 8 row whose Pr(p) cell is blank.

    RR Appendix 7 / Rec. ITU-R SF.1006 Eq. 4 (the same equation as Rec. ITU-R S.1430 Eq. 3 in
    core.Pr_calculations):   Pr(p) = 10 log(k Te B) + NL + 10 log(10^(Ms/10) - 1) - W   [dBW].
    B, NL, Ms and W come from the SAME table row; Te is the noise temperature of the earth
    station itself (it is not in Table 8), so it must be passed in.

    Returns {"pr": float | None, "note": str | None, "reason": str | None}. ``pr`` is None with a
    ``reason`` when Te (or a table value) is missing - nothing is guessed.
    """
    te = None
    try:
        te = float(te_k) if te_k is not None else None
    except (TypeError, ValueError):
        te = None
    if te is None or not (te == te) or te <= 0:
        return {"pr": None, "note": None,
                "reason": "Pr(p) is blank in Table 8 and the earth station's noise temperature "
                          "Te is not known, so Pr(p) cannot be derived"}
    b = parse_engineering_number(row.get("B (Hz)"))
    nl = parse_engineering_number(row.get("NL (dB)"))
    ms = parse_engineering_number(row.get("Ms (dB)"))
    w = parse_engineering_number(row.get("W (dB)"))
    missing = [n for n, v in (("B", b), ("NL", nl), ("Ms", ms), ("W", w)) if v is None]
    if missing:
        return {"pr": None, "note": None,
                "reason": "Pr(p) is blank in Table 8 and the row has no " + ", ".join(missing)
                          + " to derive it from"}
    from core import Pr_calculations          # lazy: keeps this module's import light
    try:
        pr = Pr_calculations.pr_p(te, b, nl, ms, w)["Pr_p"]
    except ValueError as ex:
        return {"pr": None, "note": None, "reason": f"Pr(p) could not be derived: {ex}"}
    return {"pr": pr, "reason": None,
            "note": (f"Pr(p) = {pr:.2f} dBW derived (Table 8 leaves it blank): "
                     f"10log(k*{te:g} K*{b:g} Hz) + NL {nl:g} + 10log(10^({ms:g}/10)-1) - W {w:g}")}


def with_computed_pr(row: dict, te_k) -> dict:
    """``row`` with a blank Table 8 Pr(p) filled in by table8_pr_p() (Te of the earth station).

    Rows that already have a printed Pr(p) are returned unchanged. When it cannot be derived the
    row is returned unchanged too (Pr(p) stays None). A derived value is flagged with
    row["_pr_calc"] = the explanation, and row["_pr_reason"] holds why it could not be derived."""
    if parse_engineering_number(row.get("Pr(p) (dBW)")) is not None:
        return row
    res = table8_pr_p(row, te_k)
    if res["pr"] is None:
        return {**row, "_pr_reason": res["reason"]}
    return {**row, "Pr(p) (dBW)": res["pr"], "_pr_calc": res["note"]}