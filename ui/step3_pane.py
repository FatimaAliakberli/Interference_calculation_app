"""
Left Pane content (Phase 4A): Step 3 (Gr and Pr(p) - victim station) and Step 4 (Lb(p)).

Public entry points
-------------------
``step3_form(state)``
    Refreshable form for Step 3. Three ways to determine the victim station's Gr and Pr(p):
      1. Auto-lookup from the ITU tables (RR Appendix 7 Tables 7/8/9, ``core.tables_data``).
      2. Calculate from station specs: the Gr calculator (Eq. 84-97, shared with Step 1's Gt
         calculator) and the Pr(p) calculator (Rec. ITU-R S.1430 Eq. 3,
         ``core.Pr_calculations``).
      3. From a beam of an imported ITU .mdb station, chosen by the user: the beam's emi_rcp
         (R / E) selects Table 8 / Table 7, and the beam's own frequency, Gmax, D and noise
         temperature seed the Gr / Pr(p) calculators.

``step4_form(state, on_cleared=None)``
    Lb(p) = Pt + Gt + Gr - Pr(p), plus the "Clear all" button.

State used
----------
    * committed results  -> ``state.wizard_results`` (gr, pr_p, final_te, final_b, gr_pr_source,
                            prd_result, lb_p)
    * band selection     -> ``state.step3`` (selected_band, selected_freq, band_freq_map)
    * lookup scratch     -> ``state.victim_lookup`` (rows, freq, gr_calculated, pr_calculated)
    * ITU import         -> ``state.itu_import`` (all_frequencies, victim_beam_key, victim_freq_ghz)
    * remembered fields  -> ``state.get_draft / put_draft`` ("s3_*" and "prd_*" keys)

Nothing in ``core/`` is modified; it is only imported.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

from nicegui import ui

from core import Pr_calculations, itu_import, tables_data, time_percentage, victim_modulation
from ui.left_pane import (
    _draft,
    _drafted_number,
    _f,
    _fmt,
    _readonly_field,
    _result_number,
    _section_title,
    _status,
    _autofill_antenna_defaults,
    open_gain_calculator,
)
from ui.state import AppState

# ===========================================================================
# Constants
# ===========================================================================
METHODS = {
    "lookup": "Auto-lookup from ITU tables (Tables 7/8/9)",
    "calc": "Calculate from station specs",
    "itu": "Choose a beam of the imported ITU MDB station",
}
TABLE_CHOICES = {
    "7": "Table 7 (transmitting ES)",
    "8": "Table 8 (receiving ES)",
    "9": "Table 9 (bidirectional ES)",
}
ANY = "Any"


# ===========================================================================
# Table helpers (pure functions - no UI)
# ===========================================================================
def _num(value: Any) -> Optional[float]:
    """Parse a workbook cell ("4x10^3", "49 (Note 2)", "-", NaN, ...) into a float or None."""
    return tables_data.parse_engineering_number(value)


def _row_values(table: str, row: Dict[str, Any]) -> Dict[str, Optional[float]]:
    """Gr, Pr(p), Te, B and the time percentage p of one table row (works on raw rows and on
    parsed rows). p comes from the "p (%)" cell, or p0 / n when that is blank.

    In Tables 7 and 8 "Gx (dBi)" is the gain of the TERRESTRIAL station (the victim / interferer
    that works with the earth station), NOT the earth-station gain; it is returned here under
    the key "gr" because it is the terrestrial-station gain term of Lb(p). Table 9 has both
    "Gm" (on-axis) and "Gr" (horizon): the horizon gain is the one that belongs in Lb(p), so Gr
    is preferred there. The on-axis Gm is never used as a fallback.

    The terrestrial transmitter power of Table 8 ("Pt-A (dBW)" / "Pt-N (dBW)", see
    tables_data.terrestrial_pt) is not part of this result: Step 3 saves it with the row
    (``_save_victim``) and Step 5 reads it for receiving-earth-station groups.
    """
    gx, gr_h = _num(row.get("Gx (dBi)")), _num(row.get("Gr (dBi)"))
    if table == "9":
        gr = gr_h if gr_h is not None else gx
    else:
        gr = gx if gx is not None else gr_h
    return {
        "gr": gr,
        "pr": _num(row.get("Pr(p) (dBW)")),
        "te": _num(row.get("Te (K)")),
        "b": _num(row.get("B (Hz)")),
        # Time percentage of the SAME row (p = p0 / n): Pr(p) is valid for this p only.
        "p": tables_data.row_time_percentage(row)["p"],
    }


def _band_center_ghz(band: Optional[str]) -> Optional[float]:
    """Centre (GHz) of the first range in a "Frequency Band" string, or None if unparseable."""
    ranges = tables_data.parse_frequency_ranges_ghz(band) if band else []
    return (ranges[0][0] + ranges[0][1]) / 2.0 if ranges else None


def _distinct(rows: List[Dict[str, Any]], key: str) -> List[str]:
    seen: List[str] = []
    for r in rows:
        v = r.get(key)
        if v is not None and str(v).strip() and str(v) not in seen:
            seen.append(str(v))
    return seen


def _filter_rows(rows: List[Dict[str, Any]], orbit: str, modulation: str) -> List[Dict[str, Any]]:
    out = rows
    if orbit != ANY:
        out = [r for r in out if str(r.get("Orbit")) == orbit]
    if modulation != ANY:
        out = [r for r in out if str(r.get("Modulation")) == modulation]
    return out


def _cell(value: Optional[float], fmt: str = "{:.2f}") -> str:
    return "—" if value is None else fmt.format(value)


def _remember_band(state: AppState, band: Optional[str], freq: Optional[float]) -> None:
    """Save the accepted band in ``state.step3`` (feeds frequency / p auto-fill in Step 5)."""
    s3 = state.step3
    s3.selected_band = band
    if freq is not None:
        s3.selected_freq = freq
        if band:
            s3.band_freq_map[band] = freq
    state.victim_lookup.freq = freq


_TERR_MOD_TEXT = {"A": "terrestrial analogue station, Pt-A", "N": "terrestrial digital station, Pt-N",
                  "A+N": "terrestrial A and N stations (same Pt)"}


def _update_terrestrial_pt(state: AppState) -> Optional[str]:
    """(Re)derive ``wizard_results.pt_terr`` - the TERRESTRIAL transmitter's Pt of the Table 8 row
    saved with the victim - from the row's Pt-A / Pt-N and the terrestrial-modulation policy
    (``state.step3.terrestrial_modulation``). Does nothing unless the saved victim is a Table 8
    row. Returns a note / warning about the choice (None when there is nothing to say)."""
    wr = state.wizard_results
    snap = wr.pt_terr_row
    if wr.victim_table != "8" or not snap:
        return None
    info = tables_data.terrestrial_pt(snap, state.step3.terrestrial_modulation)
    wr.lb_p = None  # derived: Step 4 recomputes it
    if info["pt"] is None:
        wr.pt_terr, wr.pt_terr_source = None, None
        return (info["note"] or "Table 8 gives no terrestrial Pt for this band") + \
            " - Pt of the terrestrial transmitter is missing; the earth station's own Pt is NOT used."
    wr.pt_terr = info["pt"]
    how = _TERR_MOD_TEXT.get(info["terrestrial_modulation"] or "", "")
    wr.pt_terr_source = (f"(terrestrial transmitter, ITU Table 8, {snap.get('Frequency Band')}"
                         + (f", {how}" if how else "") + ")")
    return info["note"]


def _sync_p_draft(state: AppState) -> None:
    """Step 5's "p_percent" draft follows the p of the saved table row - unless the user typed a
    different p there (draft ``p_user_override``)."""
    p = state.wizard_results.victim_p
    if p is not None and not state.get_draft("p_user_override"):
        state.put_draft("p_percent", p)


def _p_text(p: Optional[float]) -> str:
    return "" if p is None else f"p = {p:g} %"


def _save_victim(state: AppState, gr: float, pr: float, te: Optional[float],
                 b: Optional[float], source: str, modulation: Optional[str] = None,
                 table: Optional[str] = None, row: Optional[Dict[str, Any]] = None,
                 p: Optional[float] = None, p_source: Optional[str] = None) -> Optional[str]:
    """Commit Gr / Pr(p) (+ Te, B for the I/N steps) to ``state.wizard_results``.

    The time percentage p of the SAME table row is saved with them (``wizard_results.victim_p``
    and ``victim_p_source``): taken from ``p`` / ``p_source`` when given, else derived from ``row``
    (p (%) cell, or p0 / n). Typed / calculated values (no row) have no p. Step 5's p field follows
    it unless the user typed a different p (draft ``p_user_override``).

    ``table`` ("7" / "8" / "9") and ``row`` are the ITU table row they came from (None for typed /
    calculated values). For Table 8 - a RECEIVING earth station - the terrestrial transmitter's
    Pt is saved with them, from the same row: it is the Pt of Lb(p) (Step 4, Step 5, Step 8).
    Returns the note / warning about that Pt, if any."""
    wr = state.wizard_results
    wr.gr, wr.pr_p = gr, pr
    wr.final_te, wr.final_b = te, b
    wr.gr_pr_source = source
    wr.victim_modulation = modulation
    wr.victim_table = table
    if p is None and row is not None:
        _pi = time_percentage.row_p_info(row, table, modulation)
        p, p_source = _pi["p"], p_source or _pi["text"]
    wr.victim_p, wr.victim_p_source = p, (p_source if p is not None else None)
    _sync_p_draft(state)
    wr.pt_terr = wr.pt_terr_source = wr.pt_terr_row = None
    wr.lb_p = None  # derived: Step 4 recomputes it
    if table == "8" and row is not None:
        wr.pt_terr_row = {k: row.get(k) for k in (tables_data.PT_A_COLUMN, tables_data.PT_N_COLUMN,
                                                  tables_data.E_A_COLUMN, tables_data.E_N_COLUMN,
                                                  "Frequency Band")}
        return _update_terrestrial_pt(state)
    return None


def _notify_pt_note(note: Optional[str], state: AppState) -> None:
    """Tell the user how the terrestrial Pt of a Table 8 row was chosen (or that it is missing)."""
    wr = state.wizard_results
    if wr.victim_table != "8":
        return
    if wr.pt_terr is None:
        ui.notify("⚠ " + (note or "No terrestrial Pt for this Table 8 row."), type="warning",
                  multi_line=True, timeout=0, close_button=True)
        return
    ui.notify(f"Terrestrial transmitter Pt = {wr.pt_terr:.2f} dBW (Table 8)."
              + (f" {note}" if note else ""), type="info", multi_line=True, timeout=8000)


def _pt_choice_exists(state: AppState) -> bool:
    """True when the Table 8 rows at hand give different Pt-A / Pt-N, i.e. the terrestrial
    modulation matters."""
    cands = [r for r in (state.victim_lookup.rows or []) if str(r.get("Table") or "")[:1] == "8"]
    if state.wizard_results.pt_terr_row:
        cands.append(state.wizard_results.pt_terr_row)
    for r in cands:
        a, n = _num(r.get(tables_data.PT_A_COLUMN)), _num(r.get(tables_data.PT_N_COLUMN))
        if a is not None and n is not None and a != n:
            return True
    return False


def _terrestrial_modulation_chooser(state: AppState, on_change: Callable[[], None]) -> None:
    """A / N / Worst-case toggle for the TERRESTRIAL station of Table 8 (receiving earth station).

    Table 8 prints the terrestrial transmitter's Pt for analogue (A) and digital (N) terrestrial
    stations. Which one interferes is a property of the terrestrial system, not of the earth
    station's modulation, and it is normally unknown when the coordination area is drawn, so the
    default is the worst case (the larger Pt = the largest coordination distance)."""
    if not _pt_choice_exists(state):
        return
    ui.label("Table 8 gives different terrestrial transmitter powers Pt for ANALOGUE (A) and "
             "DIGITAL (N) TERRESTRIAL stations (this is the terrestrial station's modulation, not "
             "the earth station's). Choose the one that applies, or the worst case (the larger Pt, "
             "i.e. the largest coordination distance).").classes("text-caption text-grey-7")

    def _set(e) -> None:
        state.step3.terrestrial_modulation = e.value
        on_change()

    ui.toggle({"A": "A (analogue)", "N": "N (digital)", "WORST": "Worst case"},
              value=state.step3.terrestrial_modulation, on_change=_set).props("no-caps dense")
    r = next((x for x in ([*(state.victim_lookup.rows or []), state.wizard_results.pt_terr_row or {}])
              if _num(x.get(tables_data.PT_A_COLUMN)) is not None
              and _num(x.get(tables_data.PT_N_COLUMN)) is not None
              and _num(x.get(tables_data.PT_A_COLUMN)) != _num(x.get(tables_data.PT_N_COLUMN))), None)
    if r is not None:
        ui.label(f"Pt-A {_cell(_num(r.get(tables_data.PT_A_COLUMN)), '{:g}')} dBW · "
                 f"Pt-N {_cell(_num(r.get(tables_data.PT_N_COLUMN)), '{:g}')} dBW").classes("text-caption")


# ===========================================================================
# Method 3 - victim beam chosen by the user from the imported ITU .mdb station
# ===========================================================================
# The beam's emi_rcp (grp table) decides which ITU table describes the victim:
#   'R' (receive)  -> Table 8 (receiving ES);  'E' (transmit) -> Table 7 (transmitting ES);
# Table 9 (bidirectional) is the only fallback, for either direction.
_TABLES_BY_DIRECTION = {
    "R": [("8", "Table 8 (receiving ES)"), ("9", "Table 9 (bidirectional ES)")],
    "E": [("7", "Table 7 (transmitting ES)"), ("9", "Table 9 (bidirectional ES)")],
}
_DIR_WORD = {"R": "Receive (R)", "E": "Transmit (E)"}
_SOURCE_NOTE = {"emi_rcp": "from emi_rcp", "e_ant": "from e_ant",
                "heuristic": "guessed from the frequency - please verify",
                "unknown": "not in the file"}


def _itu_beams(state: AppState) -> List[Dict[str, Any]]:
    return itu_import.list_beams(state.itu_import.all_frequencies)


def _chosen_beam(state: AppState) -> Optional[Dict[str, Any]]:
    key = state.itu_import.victim_beam_key
    return next((b for b in _itu_beams(state) if b["key"] == key), None) if key else None


def _chosen_group(state: AppState, beam: Dict[str, Any]) -> Dict[str, Any]:
    """Frequency group of ``beam`` the user picked (the first one by default)."""
    idx = state.itu_import.victim_group_index
    return next((g for g in beam["groups"] if g.get("index") == idx), beam["groups"][0])


def _beam_direction(state: AppState, beam: Dict[str, Any]) -> Optional[str]:
    """'R' / 'E': the beam's emi_rcp, or the user's choice when the file has none."""
    return beam["direction"] or state.itu_import.victim_beam_direction


def _seed_victim_calculators(state: AppState, beam: Dict[str, Any], group: Dict[str, Any]) -> None:
    """Hand the chosen beam's own data (frequency, Gmax, D, noise temperature) to the Gr and
    Pr(p) calculators, so they never run on another beam's numbers."""
    freq = float(group["freq_center_ghz"])
    state.itu_import.victim_freq_ghz = freq
    state.put_draft("vd_freq_hint2", freq)
    state.put_draft("prd_freq", freq)
    noise = group.get("noise_t") or beam.get("noise_t")
    state.put_draft("prd_Te", float(noise) if noise else Pr_calculations.lookup_te(freq))

    state.step1.reset_gain_results("gw_Gr")
    state.victim_lookup.gr_calculated = None
    state.victim_lookup.pr_calculated = None
    gmax = group.get("ant_gain_dbi") or beam.get("ant_gain_dbi")
    diam = group.get("ant_diam_m") or beam.get("ant_diam_m")
    state.put_draft("gw_Gr_gmax", float(gmax) if gmax else 0.0)
    state.put_draft("gw_Gr_D", float(diam) if diam and diam > 0 else 0.0)
    state.put_draft("gw_Gr_dl", 0.0)
    state.put_draft("gw_Gr_lambda", 0.0)
    _autofill_antenna_defaults(state, "gw_Gr", freq)


def _apply_beam(state: AppState) -> bool:
    """Look up Gr / Pr(p) for the chosen beam in the table that matches its direction and save
    the best row. Returns True when Gr / Pr(p) were saved."""
    beam = _chosen_beam(state)
    if beam is None:
        ui.notify("Choose a beam first.", type="warning")
        return False
    direction = _beam_direction(state, beam)
    if direction not in _TABLES_BY_DIRECTION:
        ui.notify("This beam has no emi_rcp direction in the file - choose Receive or Transmit "
                  "for it first.", type="warning", multi_line=True)
        return False

    group = _chosen_group(state, beam)
    _seed_victim_calculators(state, beam, group)
    freq = float(group["freq_center_ghz"])
    state.itu_import.victim_beam_direction = direction
    # The beam's own noise temperature: Table 8 leaves Pr(p) blank in many bands, and ITU derives
    # it from the earth station's Te (SF.1006 Eq. 4) together with the row's B, NL, Ms and W.
    te_k = _f(group.get("noise_t") or beam.get("noise_t")) or None

    rows, alias, label = [], None, None
    for a, lbl in _TABLES_BY_DIRECTION[direction]:
        try:
            rows = tables_data.get_victim_parameters(a, freq)
        except Exception:  # noqa: BLE001 - e.g. workbook missing
            rows = []
        if a == "8":
            rows = [tables_data.with_computed_pr(r, te_k) for r in rows]
        usable = [r for r in rows
                  if _row_values(a, r)["gr"] is not None and _row_values(a, r)["pr"] is not None]
        if usable:
            alias, label, rows = a, lbl, usable
            break
    if alias is None:
        ui.notify(f"No usable row (with both Gr and Pr(p)) for the {_DIR_WORD[direction]} beam "
                  f"'{beam['label']}' at {freq:.4f} GHz in "
                  f"{' or '.join(l for _a, l in _TABLES_BY_DIRECTION[direction])}. Use the Auto-lookup "
                  "method to pick a band manually, or calculate Gr and Pr(p).",
                  type="warning", multi_line=True)
        return False

    state.victim_lookup.rows = rows
    # GSO first (this tool only supports GSO); between A and N rows: the user's choice
    # (A / N / WORST). WORST = largest Gr - Pr(p). Gr, Pr(p), Te and B always come from ONE row.
    best, minfo = victim_modulation.pick_row(
        rows, lambda r: _row_values(alias, r), state.step3.victim_modulation)
    if best is None:
        ui.notify(f"No usable {state.step3.victim_modulation} row for beam '{beam['label']}' at "
                  f"{freq:.4f} GHz ({minfo.get('note') or 'no row'}). Choose another modulation.",
                  type="warning", multi_line=True)
        return False
    v = _row_values(alias, best)
    band = best.get("Frequency Band")
    mod = minfo["modulation"]
    mod_txt = ""
    if mod:
        mod_txt = f", modulation {mod}" + (" (worst case)" if minfo["requested"] == "WORST" else "")
    pr_calc = best.get("_pr_calc")
    pt_note = _save_victim(state, v["gr"], v["pr"], v["te"], v["b"],
                           f"(ITU {label}, {band}{mod_txt}, beam {beam['label']}, {freq:.4f} GHz"
                           + (f", Pr(p) derived from Te = {te_k:g} K" if pr_calc else "") + ")",
                           mod, table=alias, row=best)
    _remember_band(state, band, freq)
    ui.notify(f"✅ {beam['label']} @ {freq:.4f} GHz → {label}{mod_txt}: Gr = {v['gr']:.4f} dBi, "
              f"Pr(p) = {v['pr']:.4f} dBW" + (f", {_p_text(v['p'])}" if v["p"] is not None else "")
              + ".", type="positive", multi_line=True)
    if v["p"] is None:
        ui.notify("This table row gives no time percentage p: Step 5 keeps its own p "
                  f"(default {time_percentage.DEFAULT_P_PERCENT:g} %) and shows a warning.",
                  type="warning", multi_line=True, timeout=8000)
    if minfo.get("note"):
        ui.notify(minfo["note"], type="warning", multi_line=True, timeout=8000)
    if pr_calc:
        ui.notify(pr_calc, type="info", multi_line=True, timeout=8000)
    _notify_pt_note(pt_note, state)
    if len(rows) > 1 and not mod:
        ui.notify(f"{len(rows)} rows match; the best one (GSO first) was used. Use “Auto-lookup” "
                  "to choose a different row.", type="info", multi_line=True, timeout=8000)
    return True


def _modulation_chooser(state: AppState, on_change: Callable[[], None]) -> None:
    """A / N / Worst-case toggle. Shown only when the matching table rows really contain separate
    A and N value sets (rows marked "A and N" or without a modulation need no choice)."""
    rows = state.victim_lookup.rows or []
    if len(victim_modulation.available_modulations(rows)) < 2:
        return
    ui.label("This band has different values for analogue (A) and digital (N) systems. Choose "
             "which one the victim uses, or the worst case (largest Gr − Pr(p), i.e. the largest "
             "coordination distance).").classes("text-caption text-grey-7")

    def _set(e) -> None:
        state.step3.victim_modulation = e.value
        on_change()

    ui.toggle({"A": "A (analogue)", "N": "N (digital)", "WORST": "Worst case"},
              value=state.step3.victim_modulation, on_change=_set).props("no-caps dense")
    for m in ("A", "N"):   # side-by-side preview of what each option would give
        r = next((x for x in rows if victim_modulation.mod_tokens(x.get("Modulation")) == {m}), None)
        if r is None:
            continue
        v = _row_values(str(r.get("Table") or "8")[:1], r)
        ui.label(f"{m}: Gr {_cell(v['gr'])} dBi · Pr(p) {_cell(v['pr'])} dBW · "
                 f"Te {_cell(v['te'], '{:g}')} K · B {_cell(v['b'], '{:g}')} Hz · "
                 f"p {_cell(v['p'], '{:g}')} %").classes("text-caption")


def _itu_panel(state: AppState) -> None:
    beams = _itu_beams(state)
    if not beams:
        ui.label("No ITU .mdb station with frequency groups / beams has been imported. Import one "
                 "in the section above, or use another method.").classes("text-warning")
        return

    ui.label(f"Station: {(state.itu_import.freqs or {}).get('label', 'imported station')}") \
        .classes("text-caption text-grey-7")
    ui.label("Choose the beam the victim station works over. Its emi_rcp decides the table: "
             "Receive (R) → Table 8, Transmit (E) → Table 7.").classes("text-caption text-grey-7")

    current = _chosen_beam(state)

    def _on_beam(e) -> None:
        ii = state.itu_import
        ii.victim_beam_key, ii.victim_group_index, ii.victim_beam_direction = e.value, None, None
        state.wizard_results.gr = state.wizard_results.pr_p = None  # old beam's values are void
        state.wizard_results.victim_p = state.wizard_results.victim_p_source = None
        _apply_beam(state)
        step3_form.refresh()

    ui.select({b["key"]: b["label"] for b in beams}, value=current["key"] if current else None,
              label="Victim beam", on_change=_on_beam).props("dense outlined").classes("w-full")

    if current is None:
        ui.label("No beam chosen yet - Gr and Pr(p) stay undetermined until you pick one.") \
            .classes("text-caption text-warning")
        return

    # Direction (emi_rcp) - asked only when the file does not say.
    if current["direction"] is None:
        def _on_dir(e) -> None:
            state.itu_import.victim_beam_direction = e.value
            _apply_beam(state)
            step3_form.refresh()
        ui.select({"R": "Receive (R) → Table 8", "E": "Transmit (E) → Table 7"},
                  value=state.itu_import.victim_beam_direction,
                  label="Direction of this beam (not in the file)", on_change=_on_dir) \
            .props("dense outlined").classes("w-full")
    direction = _beam_direction(state, current)
    if direction:
        ui.label(f"Direction: {_DIR_WORD[direction]} ({_SOURCE_NOTE.get(current['direction_source'], '')})") \
            .classes("text-caption " + ("text-warning" if current["direction_source"] == "heuristic"
                                        else "text-grey-7"))

    # Frequency group - only a choice when the beam has more than one.
    group = _chosen_group(state, current)
    if len(current["groups"]) > 1:
        def _grp_label(g: Dict[str, Any]) -> str:
            return (f"{g['freq_center_ghz']:.4f} GHz  ({g['freq_min_mhz']:g}–{g['freq_max_mhz']:g} MHz)")

        def _on_group(e) -> None:
            state.itu_import.victim_group_index = e.value
            _apply_beam(state)
            step3_form.refresh()
        ui.select({g["index"]: _grp_label(g) for g in current["groups"]}, value=group["index"],
                  label="Frequency group of this beam", on_change=_on_group) \
            .props("dense outlined").classes("w-full")

    bits = [f"Frequency {group['freq_center_ghz']:.4f} GHz"]
    gmax = group.get("ant_gain_dbi") or current.get("ant_gain_dbi")
    diam = group.get("ant_diam_m") or current.get("ant_diam_m")
    noise = group.get("noise_t") or current.get("noise_t")
    if gmax:
        bits.append(f"Gmax {gmax:.2f} dBi")
    if diam:
        bits.append(f"D {diam:g} m")
    if noise:
        bits.append(f"Te {noise:g} K")
    ui.label(" · ".join(bits)).classes("text-caption text-grey-7")

    _modulation_chooser(state, lambda: (_apply_beam(state), step3_form.refresh()))
    _terrestrial_modulation_chooser(state, lambda: (_apply_beam(state), step3_form.refresh()))

    ui.button("Re-apply for this beam", icon="refresh",
              on_click=lambda: (_apply_beam(state), step3_form.refresh())).props("outline no-caps")


# ===========================================================================
# Method 1 - auto-lookup from the ITU tables
# ===========================================================================
@ui.refreshable
def _lookup_results(state: AppState) -> None:
    """Orbit / modulation filters + the matching-rows table for the selected table and band."""
    table = str(_draft(state, "s3_table", "8"))
    band = state.get_draft("s3_band")
    if not band:
        ui.label("Select a frequency band to see the matching rows.").classes("text-caption text-grey-7")
        return
    try:
        band_rows = tables_data.get_rows_by_band(table, band)
    except Exception as ex:  # noqa: BLE001
        ui.label(f"Could not read Table {table}: {ex}").classes("text-negative")
        return

    orbits, mods = _distinct(band_rows, "Orbit"), _distinct(band_rows, "Modulation")
    orbit = _draft(state, "s3_orbit", ANY)
    mod = _draft(state, "s3_mod", ANY)
    orbit = orbit if orbit in orbits else ANY
    mod = mod if mod in mods else ANY

    def _set_orbit(e) -> None:
        state.put_draft("s3_orbit", e.value)
        _lookup_results.refresh()

    def _set_mod(e) -> None:
        state.put_draft("s3_mod", e.value)
        _lookup_results.refresh()

    with ui.row().classes("w-full no-wrap q-gutter-sm"):
        ui.select([ANY] + orbits, value=orbit, label="Orbit", on_change=_set_orbit) \
            .props("dense outlined").classes("col")
        ui.select([ANY] + mods, value=mod, label="Modulation", on_change=_set_mod) \
            .props("dense outlined").classes("col")

    rows = _filter_rows(band_rows, orbit, mod)
    # Table 8 leaves Pr(p) blank in many bands. ITU derives it from the earth station's Te and the
    # row's B, NL, Ms, W (SF.1006 Eq. 4): done here when a Te is known (the Te field of the Pr(p)
    # calculator, or the chosen beam's noise temperature). Never with an assumed default.
    te_k = (_f(state.get_draft("prd_Te")) or None) if table == "8" else None
    if table == "8":
        rows = [tables_data.with_computed_pr(r, te_k) for r in rows]
    state.victim_lookup.rows = rows
    state.victim_lookup.freq = _band_center_ghz(band)
    if not rows:
        ui.label("No rows match these filters.").classes("text-warning")
        return
    if table == "8" and any(r.get("_pr_calc") for r in rows):
        ui.label(f"* Pr(p) derived from Te = {te_k:g} K (Table 8 leaves it blank): "
                 "10log(k·Te·B) + NL + 10log(10^(Ms/10) − 1) − W with B, NL, Ms, W of the row.") \
            .classes("text-caption text-grey-7")
    elif table == "8" and any(r.get("_pr_reason") for r in rows):
        ui.label("Some rows have a blank Pr(p) in Table 8. It is derived from the earth station's "
                 "Te: enter Te in the Pr(p) calculator (or choose an imported beam), then pick the "
                 "row again.").classes("text-caption text-warning")

    ui_rows = []
    for i, r in enumerate(rows):
        v = _row_values(table, r)
        ui_rows.append({
            "id": i,
            "table": str(r.get("Table") or table),
            "service": str(r.get("Space Service Designation") or "—"),
            "mod": str(r.get("Modulation") or "—"),
            "orbit": str(r.get("Orbit") or "—"),
            "gr": _cell(v["gr"]),
            "pr": _cell(v["pr"]) + (" *" if r.get("_pr_calc") else ""),
            "te": _cell(v["te"], "{:g}"),
            "b": _cell(v["b"], "{:g}"),
            "p": _cell(v["p"], "{:g}"),
        })
    columns = [
        {"name": "table", "label": "Table", "field": "table", "align": "left"},
        {"name": "service", "label": "Service", "field": "service", "align": "left"},
        {"name": "mod", "label": "Mod.", "field": "mod", "align": "left"},
        {"name": "orbit", "label": "Orbit", "field": "orbit", "align": "left"},
        {"name": "gr", "label": "Gr (dBi)", "field": "gr", "align": "right"},
        {"name": "pr", "label": "Pr(p) (dBW)", "field": "pr", "align": "right"},
        {"name": "te", "label": "Te (K)", "field": "te", "align": "right"},
        {"name": "b", "label": "B (Hz)", "field": "b", "align": "right"},
        {"name": "p", "label": "p (%)", "field": "p", "align": "right"},
    ]

    chosen: Dict[str, Optional[int]] = {"id": None}

    def _on_select(e) -> None:
        sel = e.selection
        chosen["id"] = sel[0]["id"] if sel else None

    ui.label(f"{len(rows)} matching row(s). Tick one, then click “Use this row”.") \
        .classes("text-caption text-grey-7")
    ui.table(columns=columns, rows=ui_rows, row_key="id", selection="single",
             on_select=_on_select).props("dense flat bordered").classes("w-full")

    def use_row() -> None:
        idx = chosen["id"]
        if idx is None and len(rows) == 1:
            idx = 0  # only one candidate: no need to tick it
        if idx is None:
            ui.notify("Tick a row in the table first.", type="negative")
            return
        row = rows[idx]
        v = _row_values(table, row)
        if v["gr"] is None or v["pr"] is None:
            missing = " and ".join(n for n, k in (("Gr", "gr"), ("Pr(p)", "pr")) if v[k] is None)
            ui.notify(f"This row has no {missing} in the source table"
                      + (f" and it cannot be derived: {row.get('_pr_reason')}" if row.get("_pr_reason") else "")
                      + " — choose another row, or use “Calculate from station specs”.",
                      type="negative", multi_line=True)
            return
        freq = _band_center_ghz(band)
        toks = victim_modulation.mod_tokens(row.get("Modulation"))
        mod = next(iter(toks)) if len(toks) == 1 else None
        pt_note = _save_victim(state, v["gr"], v["pr"], v["te"], v["b"],
                               f"(ITU Table {row.get('Table') or table}, {band}"
                               + (f", modulation {mod}" if mod else "")
                               + (f", Pr(p) derived from Te = {te_k:g} K" if row.get("_pr_calc") else "")
                               + ")", mod, table=table, row=row)
        _remember_band(state, band, freq)
        ui.notify(f"Gr = {v['gr']:.4f} dBi, Pr(p) = {v['pr']:.4f} dBW"
                  + (f", {_p_text(v['p'])}" if v["p"] is not None else "") + " saved.", type="positive")
        _notify_pt_note(pt_note, state)
        step3_form.refresh()

    def use_worst() -> None:
        usable = [r for r in rows if _row_values(table, r)["gr"] is not None
                  and _row_values(table, r)["pr"] is not None]
        row, info = victim_modulation.pick_row(usable, lambda r: _row_values(table, r), "WORST")
        if row is None:
            ui.notify("No row with both Gr and Pr(p) among the rows shown.", type="negative")
            return
        v = _row_values(table, row)
        mod = info["modulation"]
        pt_note = _save_victim(state, v["gr"], v["pr"], v["te"], v["b"],
                               f"(ITU Table {row.get('Table') or table}, {band}"
                               + (f", modulation {mod} (worst case)" if mod else "")
                               + (f", Pr(p) derived from Te = {te_k:g} K" if row.get("_pr_calc") else "")
                               + ")", mod, table=table, row=row)
        _remember_band(state, band, _band_center_ghz(band))
        _notify_pt_note(pt_note, state)
        ui.notify(f"Worst case{f' ({mod})' if mod else ''}: Gr = {v['gr']:.4f} dBi, "
                  f"Pr(p) = {v['pr']:.4f} dBW"
                  + (f", {_p_text(v['p'])}" if v["p"] is not None else "") + " saved."
                  + (f" {info['note']}" if info.get("note") else ""),
                  type="positive", multi_line=True)
        step3_form.refresh()

    if table == "8":
        _terrestrial_modulation_chooser(
            state, lambda: (_update_terrestrial_pt(state), step3_form.refresh()))

    with ui.row().classes("q-gutter-sm"):
        ui.button("Use this row", icon="check", on_click=use_row).props("unelevated no-caps color=primary")
        if len(victim_modulation.available_modulations(rows)) == 2:
            ui.button("Use worst case (A vs N)", icon="warning_amber", on_click=use_worst) \
                .props("outline no-caps")


def _lookup_panel(state: AppState) -> None:
    table = str(_draft(state, "s3_table", "8"))
    if table not in TABLE_CHOICES:
        table = "8"

    def _set_table(e) -> None:
        state.put_draft("s3_table", e.value)
        for k in ("s3_band", "s3_orbit", "s3_mod"):  # the old band belongs to the old table
            state.put_draft(k, None)
        step3_form.refresh()

    ui.radio(TABLE_CHOICES, value=table, on_change=_set_table).props("dense")

    try:
        bands = tables_data.get_all_distinct_bands(table)
    except Exception as ex:  # noqa: BLE001 - e.g. the workbook is missing
        ui.label(f"Could not load Table {table}: {ex}").classes("text-negative").style("white-space: pre-wrap")
        return
    band = state.get_draft("s3_band")
    band = band if band in bands else None

    def _set_band(e) -> None:
        state.put_draft("s3_band", e.value)
        state.put_draft("s3_orbit", None)  # filters belong to the previous band's rows
        state.put_draft("s3_mod", None)
        _lookup_results.refresh()

    ui.select(bands, value=band, label="Frequency band", with_input=True, on_change=_set_band) \
        .props("dense outlined").classes("w-full")
    _lookup_results(state)


# ===========================================================================
# Method 2 - calculate from station specs
# ===========================================================================
def open_pr_calculator(state: AppState,
                       on_accept: Callable[[float, float, float], None]) -> None:
    """Pr(p) calculator dialog (Rec. ITU-R S.1430 Annex 1 §2.3, Eq. 3).
    ``on_accept(pr_p, te, b)`` runs after the dialog has closed."""
    freq0 = (_f(state.itu_import.victim_freq_ghz) or _f(state.victim_lookup.freq)
             or _f(state.get_draft("vd_freq_hint2")) or _f(state.step3.selected_freq))
    te0 = Pr_calculations.lookup_te(freq0) if freq0 > 0 else 150.0
    ms0 = Pr_calculations.lookup_ms_default(freq0) if freq0 > 0 else 4.0

    result: Dict[str, Optional[Dict[str, float]]] = {"r": None}

    with ui.dialog() as dialog, ui.card().style(
            "width: 560px; max-width: 95vw; max-height: 92vh; overflow-y: auto;"):
        ui.label("Determine Pr(p) — victim station threshold interference level").classes("text-h6")
        ui.label("Rec. ITU-R S.1430, Annex 1 §2.3, Eq. 3:  Pr(p) = 10·log₁₀(k·Te·B) + NL + "
                 "10·log₁₀(10^(Ms/10) − 1) − W").classes("text-caption text-grey-7")

        _section_title("Frequency-based defaults")
        ui.label("Te and Ms have recommended values by frequency band when the station's actual "
                 "characteristics are unknown. They are pre-filled and stay editable.") \
            .classes("text-caption text-grey-7")
        freq_in = _drafted_number(state, "Victim operating frequency (GHz)", "prd_freq", freq0) \
            .classes("w-full")

        _section_title("Eq. 3 inputs")
        with ui.row().classes("w-full no-wrap q-gutter-sm"):
            te_in = _drafted_number(state, "Te — receiving system noise temp. (K)", "prd_Te", te0) \
                .classes("col")
            b_in = _drafted_number(state, "B — reference bandwidth (Hz)", "prd_B", 12500.0, fmt="%.1f") \
                .classes("col")
            
            # --- NEW: Eq. 128 Te calculation inputs ---
        ui.label("Optional: Calculate Te from antenna/receiver specs (AP7 Annex 7 Eq. 128)").classes("text-caption text-grey-7")
        with ui.row().classes("w-full no-wrap q-gutter-sm"):
            ta_in = _drafted_number(state, "Ta — antenna noise temp. (K)", "prd_Ta", 290.0).classes("col")
            lt1_in = _drafted_number(state, "Lt1 — waveguide loss (dB)", "prd_Lt1", 0.0).classes("col")
            tr_in = _drafted_number(state, "Tr — receiver noise temp. (K)", "prd_Tr", 150.0).classes("col")

        def calc_te_eq128() -> None:
            ta = _f(ta_in.value, 290.0)
            lt1_db = _f(lt1_in.value, 0.0)
            tr = _f(tr_in.value, 150.0)
            lt1_linear = 10.0 ** (lt1_db / 10.0)
            # Te = Ta + (lt1 - 1)*290 + Tr/lt1
            te_calc = ta + (lt1_linear - 1.0) * 290.0 + tr / lt1_linear
            te_in.value = te_calc
            ui.notify(f"Te calculated via Eq. 128: {te_calc:.2f} K (Lt1 linear = {lt1_linear:.4f})", type="positive")

        ui.button("Calculate Te from Eq. 128", icon="calculate", on_click=calc_te_eq128) \
            .props("outline no-caps dense").classes("q-mb-sm")
    # ------------------------------------------
        with ui.row().classes("w-full no-wrap q-gutter-sm"):
            nl_in = _drafted_number(state, "NL — link noise contribution (dB)", "prd_NL",
                                    Pr_calculations.NL_DEFAULT).classes("col")
            ms_in = _drafted_number(state, "Ms — link performance margin (dB)", "prd_Ms", ms0) \
                .classes("col")
            w_in = _drafted_number(state, "W — equivalence factor (dB)", "prd_W", 0.0).classes("col")

        thermal_lbl = ui.label().classes("text-caption text-grey-7")

        def _pr_edited(v: Optional[float]) -> None:
            """The user typed Pr(p): that value is what “Use this value” accepts."""
            if v is None:
                result["r"] = None
                thermal_lbl.set_text("")
            else:
                result["r"] = {**(result["r"] or {}), "Pr_p": v}
                thermal_lbl.set_text("Pr(p) entered manually.")

        # Editable: shows the calculated Pr(p), the user may overwrite it.
        pr_field = _result_number("Pr(p) (dBW) — calculated, editable", None, "dBW", on_edit=_pr_edited)

        def _invalidate(_e=None) -> None:
            """An input changed after the last calculation: that result is stale."""
            result["r"] = None
            pr_field.set_silent(None)
            thermal_lbl.set_text("")

        def fill_defaults() -> None:
            f = _f(freq_in.value)
            if f <= 0:
                ui.notify("Enter the victim operating frequency first.", type="negative")
                return
            te_in.value = Pr_calculations.lookup_te(f)       # also saved as drafts
            ms_in.value = Pr_calculations.lookup_ms_default(f)
            ui.notify(f"Te = {te_in.value:g} K and Ms = {ms_in.value:g} dB filled in for {f:g} GHz.",
                      type="info")

        def calc() -> None:
            try:
                r = Pr_calculations.pr_p(_f(te_in.value), _f(b_in.value),
                                         _f(nl_in.value, Pr_calculations.NL_DEFAULT),
                                         _f(ms_in.value), _f(w_in.value))
            except Exception as ex:  # noqa: BLE001
                _invalidate()
                ui.notify(f"Error: {ex}", type="negative", multi_line=True)
                return
            result["r"] = r
            pr_field.set_silent(r["Pr_p"])
            thermal_lbl.set_text(f"10·log₁₀(k·Te·B) = {r['thermal_noise_dBW']:.4f} dBW;  "
                                 f"10·log₁₀(10^(Ms/10) − 1) = {r['margin_term_dB']:.4f} dB")
            ui.notify(f"Pr(p) = {r['Pr_p']:.4f} dBW calculated.", type="positive")

        for el in (te_in, b_in, nl_in, ms_in, w_in):
            el.on_value_change(_invalidate)

        with ui.row().classes("w-full q-gutter-sm"):
            ui.button("Fill Te and Ms from frequency", on_click=fill_defaults).props("outline no-caps")
            ui.button("Calculate Pr(p)", on_click=calc).props("outline no-caps")

        ui.separator()

        def use_value() -> None:
            r = result["r"]
            if r is None:
                ui.notify("Calculate Pr(p) first.", type="negative")
                return
            te, b = _f(te_in.value), _f(b_in.value)
            dialog.close()
            on_accept(r["Pr_p"], te, b)  # after close: it refreshes the form that owns this dialog

        with ui.row().classes("w-full justify-end q-gutter-sm"):
            ui.button("Cancel", on_click=dialog.close).props("flat no-caps")
            ui.button("Use this value as Pr(p)", on_click=use_value).props("unelevated no-caps color=primary")

    dialog.open()


def _calc_panel(state: AppState) -> None:
    vl, wr = state.victim_lookup, state.wizard_results

    def accept_gr(gain: float, _geometry: Dict[str, Any]) -> None:
        vl.gr_calculated = gain
        ui.notify(f"Gr = {gain:.4f} dBi calculated (Eq. 84-97).", type="positive")
        step3_form.refresh()

    def accept_pr(pr: float, te: float, b: float) -> None:
        vl.pr_calculated = pr
        wr.prd_result = pr
        state.put_draft("vd_te_calc", te)  # saved with Pr(p) when both are accepted
        state.put_draft("vd_b_calc", b)
        ui.notify(f"Pr(p) = {pr:.4f} dBW calculated (S.1430 Eq. 3).", type="positive")
        step3_form.refresh()

    ui.label("Work out Gr and Pr(p) from the victim station's specifications, then accept both.") \
        .classes("text-caption text-grey-7")
    with ui.row().classes("w-full q-gutter-sm"):
        ui.button("Gr calculator…", icon="calculate",
                  on_click=lambda: open_gain_calculator(state, "gw_Gr", accept_gr)) \
            .props("outline no-caps color=primary")
        ui.button("Pr(p) calculator…", icon="calculate",
                  on_click=lambda: open_pr_calculator(state, accept_pr)) \
            .props("outline no-caps color=primary")

    def _gr_edited(v: Optional[float]) -> None:
        vl.gr_calculated = v

    def _pr_edited(v: Optional[float]) -> None:
        vl.pr_calculated = v
        wr.prd_result = v

    # Editable: they show the calculated values, the user may overwrite them (or type them directly).
    _result_number("Gr (dBi) — calculated, editable", vl.gr_calculated, "dBi", on_edit=_gr_edited)
    _result_number("Pr(p) (dBW) — calculated, editable", vl.pr_calculated, "dBW", on_edit=_pr_edited)

    def use_calculated() -> None:
        missing = [n for n, v in (("Gr", vl.gr_calculated), ("Pr(p)", vl.pr_calculated)) if v is None]
        if missing:
            ui.notify(f"Calculate {' and '.join(missing)} first.", type="negative")
            return
        te, b = state.get_draft("vd_te_calc"), state.get_draft("vd_b_calc")
        _save_victim(state, vl.gr_calculated, vl.pr_calculated, te, b,
                     "(calculated: Gr via Eq. 84-97, Pr(p) via S.1430 Eq. 3)")
        ui.notify(f"Gr = {wr.gr:.4f} dBi, Pr(p) = {wr.pr_p:.4f} dBW saved.", type="positive")
        step3_form.refresh()

    ui.button("Use these values as Gr and Pr(p)", icon="check", on_click=use_calculated) \
        .props("unelevated no-caps color=primary")


# ===========================================================================
# Step 3 form
# ===========================================================================
@ui.refreshable
def step3_form(state: AppState) -> None:
    wr = state.wizard_results
    ui.label("RR Appendix 7 Tables 7/8/9; Rec. ITU-R S.1430 Eq. 3; AP7 Annex 3 Eq. 84-97") \
        .classes("text-caption text-grey-7")

    # With an imported ITU station that has beams, the beam-based method is the default.
    method = _draft(state, "s3_method", "itu" if _itu_beams(state) else "lookup")
    if method not in METHODS:
        method = "lookup"

    def _set_method(e) -> None:
        state.put_draft("s3_method", e.value)
        if e.value == "itu" and _chosen_beam(state) is not None:
            _apply_beam(state)  # a beam was already chosen: apply it again
        step3_form.refresh()

    ui.radio(METHODS, value=method, on_change=_set_method).props("dense")
    ui.separator()

    if method == "lookup":
        _lookup_panel(state)
    elif method == "calc":
        _calc_panel(state)
    else:
        _itu_panel(state)

    ui.separator()
    if wr.gr is not None and wr.pr_p is not None:
        _status(True, f"Gr = {wr.gr:.4f} dBi, Pr(p) = {wr.pr_p:.4f} dBW"
                      + (f", {_p_text(wr.victim_p)}" if wr.victim_p is not None else "")
                      + f" {wr.gr_pr_source or ''}".rstrip())
        if wr.victim_p is not None:
            ui.label((wr.victim_p_source or _p_text(wr.victim_p)) + ". Step 5 uses this p (same table "
                     "row as Pr(p)).").classes("text-caption text-grey-7")
        else:
            ui.label("p is not taken from an Appendix 7 table row (typed / calculated values, or the row "
                     f"has no p): Step 5 uses its own p (default {time_percentage.DEFAULT_P_PERCENT:g} %) "
                     "and shows a warning.").classes("text-caption text-warning")
        if wr.final_te is not None or wr.final_b is not None:
            ui.label(f"Te = {_cell(wr.final_te, '{:g}')} K, B = {_cell(wr.final_b, '{:g}')} Hz "
                     "(used by the I/N steps).").classes("text-caption text-grey-7")
        if state.step3.selected_band:
            ui.label(f"Band: {state.step3.selected_band}").classes("text-caption text-grey-7")
    else:
        _status(False, "Not yet determined.")


# ===========================================================================
# Step 4 - Lb(p)
# ===========================================================================
def step4_form(state: AppState, on_cleared: Optional[Callable[[], None]] = None) -> None:
    """Lb(p) = Pt + Gt + Gr - Pr(p), plus "Clear all".

    For a RECEIVING earth station (Table 8 victim) Pt is the power of the TERRESTRIAL transmitter
    saved in Step 3 with the same Table 8 row as Gr (= the terrestrial station's gain Gx) and
    Pr(p); the earth station's own Step 2 Pt is not used and is never substituted when the Table 8
    value is missing.

    ``on_cleared`` is called after ``state.clear_all()`` so the caller can re-render. Without it
    the page is reloaded, which rebuilds every pane from the (now blank) AppState.
    """
    wr = state.wizard_results
    pt_val, pt_src, pt_terrestrial = wr.lb_pt()
    ui.label("Lb(p) = Pt + Gt + Gr − Pr(p)").classes("text-subtitle1")
    ui.label("Minimum required basic transmission loss, from the terms of Steps 1-3.") \
        .classes("text-caption text-grey-7")
    if pt_terrestrial:
        ui.label("Receiving earth station (Table 8): Pt is the TERRESTRIAL transmitter's power and "
                 "Gr is the TERRESTRIAL station's gain Gx, both from the Table 8 row chosen in "
                 "Step 3. The earth station's own Pt (Step 2) is not used"
                 + ("" if wr.pt is None else f" ({wr.pt:.2f} dBW ignored)") + ".") \
            .classes("text-caption text-grey-7")

    terms = [  # (name, unit, value, source, step, sign)
        ("Pt (terrestrial transmitter)" if pt_terrestrial else "Pt", "dBW", pt_val, pt_src,
         "3, Table 8" if pt_terrestrial else "2", "+"),
        ("Gt", "dBi", wr.gt, wr.gt_source, "1", "+"),
        ("Gr", "dBi", wr.gr, wr.gr_pr_source, "3", "+"),
        ("Pr(p)", "dBW", wr.pr_p, wr.gr_pr_source, "3", "−"),
    ]
    missing = [f"{name} (Step {step})" for name, _u, v, _s, step, _sg in terms if v is None]

    if missing:
        wr.lb_p = None  # derived value: don't leave a stale one behind
        ui.label("Lb(p) can't be calculated yet. Still missing: " + ", ".join(missing) + ".") \
            .classes("text-warning")
    else:
        lb_p = pt_val + wr.gt + wr.gr - wr.pr_p
        wr.lb_p = lb_p
        with ui.card().classes("w-full"):
            ui.label("Lb(p)").classes("text-caption text-grey-7")
            ui.label(f"{lb_p:.2f} dB").classes("text-h4 text-primary")
            ui.separator()
            for name, unit, value, source, _step, sign in terms:
                with ui.row().classes("w-full no-wrap justify-between items-baseline"):
                    ui.label(f"{sign} {name} {source or ''}".rstrip()).classes("text-body2")
                    ui.label(f"{value:.4f} {unit}").classes("text-body2")
            ui.label(f"= {pt_val:.4f} + {wr.gt:.4f} + {wr.gr:.4f} − ({wr.pr_p:.4f}) = {lb_p:.4f} dB") \
                .classes("text-caption text-grey-7")

    ui.separator()

    def _do_clear(dialog: ui.dialog) -> None:
        dialog.close()
        state.clear_all()
        if on_cleared is not None:
            on_cleared()
        else:
            ui.navigate.reload()

    with ui.dialog() as confirm, ui.card():
        ui.label("Clear every input and result and start over from Step 1?")
        with ui.row().classes("w-full justify-end q-gutter-sm"):
            ui.button("Cancel", on_click=confirm.close).props("flat no-caps")
            ui.button("Clear all", on_click=lambda: _do_clear(confirm)) \
                .props("unelevated no-caps color=negative")

    ui.button("Clear all", icon="delete_sweep", on_click=confirm.open).props("outline no-caps color=negative")