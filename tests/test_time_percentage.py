"""
tests/test_time_percentage.py - the time percentage p comes from the SAME Appendix 7 table row
(Table 7 / 8 / 9) as Gr/Gx, Pr(p), Te and B, flows Step 3 -> Step 5 -> every frequency, and is exported.

Reference (RR Appendix 7 Table 7b, 5.725-7.075 GHz; ITU BR GIBC Baku, 6.2875 GHz):
    A row: p0 0.01, n 2, p 0.005,  Pr(p) -131 dBW, B 4 kHz, Gx 46, Te 750
    N row: p0 0.005, n 2, p 0.0025, Pr(p) -103 dBW, B 1 MHz, Gx 46, Te 750
GIBC prints "PERCENTAGE OF TIME 0.0050 %", Mode 1 loss 165.7 dB, Mode 2 loss 119.7 dB (the A row).

Tests that need the real workbook (data_sources/ITU_Coordination_Distance_Parameters.xlsx) skip when it is
missing; the lookup tests ALSO run against a small synthetic workbook with the two rows above.
"""
from __future__ import annotations

import csv
import io
import math

import pytest

from core import propagation_calculator as pc
from core import tables_data as td
from core import time_percentage as tp

HAVE_XLSX = td.DEFAULT_XLSX_PATH.exists()
needs_xlsx = pytest.mark.skipif(not HAVE_XLSX, reason="ITU workbook not in data_sources/")

COLS = ["Table", "Frequency Band", "Space Service Designation", "Terrestrial Service Designation", "Modulation",
        "Orbit", "Gx (dBi)", "Gm (dBi)", "Gr (dBi)", "Emin (deg)", "Te (K)", "B (Hz)", "Pr(p) (dBW)",
        "p0 (%)", "n", "p (%)", "NL (dB)", "Ms (dB)", "W (dB)", "Pt-A (dBW)", "Pt-N (dBW)", "E-A (dBW)",
        "E-N (dBW)", "Notes"]


def _row7b(mod, p0, n, p, pr, b):
    r = dict.fromkeys(COLS)
    r.update({"Table": "7b", "Frequency Band": "5.725-7.075 GHz", "Space Service Designation": "FSS",
              "Terrestrial Service Designation": "Fixed", "Modulation": mod, "Orbit": "GSO", "Gx (dBi)": "46",
              "Te (K)": "750", "B (Hz)": b, "Pr(p) (dBW)": pr, "p0 (%)": p0, "n": n, "p (%)": p})
    return r


@pytest.fixture()
def synth_workbook(tmp_path, monkeypatch):
    """A tiny workbook in the real layout (three sheets, 24 columns) with the Table 7b A and N rows."""
    openpyxl = pytest.importorskip("openpyxl")
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    rows7 = [_row7b("A", 0.01, 2, 0.005, -131, "4x10^3"), _row7b("N", 0.005, 2, 0.0025, -103, "10^6")]
    for name in td.ALL_SHEETS:
        ws = wb.create_sheet(name)
        ws.append(COLS)
        if name == td.SHEET_TABLE_7:
            for r in rows7:
                ws.append([r[c] for c in COLS])
    path = tmp_path / "ITU_Coordination_Distance_Parameters.xlsx"
    wb.save(path)
    td.clear_cache()
    monkeypatch.setattr(td, "DEFAULT_XLSX_PATH", path)
    yield path
    td.clear_cache()


def _step5():
    from ui import step5_pane
    return step5_pane


def _step3():
    from ui import step3_pane
    return step3_pane


# ---------------------------------------------------------------------------
# 1. Table lookup layer
# ---------------------------------------------------------------------------
def test_row_time_percentage_uses_p_column():
    r = td.row_time_percentage({"p (%)": 0.005, "p0 (%)": 0.01, "n": 2})
    assert r == {"p": 0.005, "source": "p (%) column", "note": None}


def test_row_time_percentage_uses_p0_over_n_when_p_blank():
    for blank in (None, "-", "", float("nan")):
        r = td.row_time_percentage({"p (%)": blank, "p0 (%)": 0.01, "n": 2})
        assert r["p"] == pytest.approx(0.005) and r["source"] == "p0 / n"
        assert "p0 / n" in r["note"]
    # engineering / text cells are parsed like the other numeric columns
    assert td.row_time_percentage({"p (%)": "-", "p0 (%)": "0.005", "n": "3 (Note 1)"})["p"] == pytest.approx(0.005 / 3)


def test_row_time_percentage_none_when_missing_or_invalid():
    for row in ({}, {"p (%)": "-"}, {"p0 (%)": 0.01}, {"n": 2}, {"p (%)": 0, "p0 (%)": 0.01, "n": 0},
                {"p (%)": -1.0}):
        r = td.row_time_percentage(row)
        assert r["p"] is None and r["source"] == "missing" and r["note"]


def test_row_p_info_text():
    info = tp.row_p_info(_row7b("A", 0.01, 2, 0.005, -131, "4x10^3"))
    assert info["text"] == "p = 0.005 % from Table 7b 5.725-7.075 GHz, analogue row (p0 0.01 %, n 2)"
    assert tp.row_p_info({"Table": "Table 8c", "Frequency Band": "x", "p (%)": 0.0017})["p"] == 0.0017
    assert tp.row_p_info({})["text"] is None


@needs_xlsx
def test_workbook_table7b_a_and_n_rows():
    rows = td.get_victim_parameters("7", 6.2875)
    by_mod = {r["Modulation"]: r for r in rows if str(r.get("Table")).lower() == "7b"}
    assert td.row_time_percentage(by_mod["A"])["p"] == pytest.approx(0.005)
    assert td.row_time_percentage(by_mod["N"])["p"] == pytest.approx(0.0025)


@needs_xlsx
def test_workbook_p_equals_p0_over_n():
    """For every row with p0, n and p: p ~= p0 / n within 6 % (Tables 8c/9a print 0.0017 for 0.005/3)."""
    bad = []
    for sheet in td.ALL_SHEETS:
        for r in td.load_table(sheet).to_dict("records"):
            p0, n, p = (td.parse_engineering_number(r.get(k)) for k in ("p0 (%)", "n", "p (%)"))
            if p0 and n and p and abs(p - p0 / n) / (p0 / n) > 0.06:
                bad.append((sheet, r.get("Table"), r.get("Frequency Band"), p0, n, p))
    assert not bad, "rows with p != p0/n (> 6 %): " + repr(bad)


# ---------------------------------------------------------------------------
# 2. lookup_victim_for_frequency carries the p of the chosen row
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("mod, p, pr", [("A", 0.005, -131.0), ("N", 0.0025, -103.0), ("WORST", 0.005, -131.0)])
def test_lookup_victim_p_synthetic(synth_workbook, mod, p, pr):
    v = _step5().lookup_victim_for_frequency(6.2875, "E", modulation=mod)
    assert v["p"] == pytest.approx(p) and v["pr"] == pytest.approx(pr)
    assert v["p_source"].startswith(f"p = {p:g} % from Table 7b 5.725-7.075 GHz")
    assert v["modulation"] == ("A" if mod == "WORST" else mod)


@needs_xlsx
@pytest.mark.parametrize("mod, p, pr", [("A", 0.005, -131.0), ("N", 0.0025, -103.0), ("WORST", 0.005, -131.0)])
def test_lookup_victim_p_real_workbook(mod, p, pr):
    v = _step5().lookup_victim_for_frequency(6.2875, "E", modulation=mod)
    assert v["p"] == pytest.approx(p) and v["pr"] == pytest.approx(pr)


def test_selection_rule_unchanged_worst_ignores_p(synth_workbook):
    """WORST ranks by Gr - Pr(p) only (documented, not changed): the A row wins although its p is larger."""
    v = _step5().lookup_victim_for_frequency(6.2875, "E")
    assert v["modulation"] == "A" and v["gr"] - v["pr"] == pytest.approx(177.0)


# ---------------------------------------------------------------------------
# 3. Step 3: _save_victim stores p
# ---------------------------------------------------------------------------
def _state():
    from ui.state import AppState
    return AppState()


def test_save_victim_derives_p_from_row():
    st = _state()
    _step3()._save_victim(st, 46.0, -131.0, 750.0, 4000.0, "(t)", "A", table="7",
                          row=_row7b("A", 0.01, 2, 0.005, -131, "4x10^3"))
    wr = st.wizard_results
    assert wr.victim_p == pytest.approx(0.005) and "analogue row" in wr.victim_p_source
    assert st.get_draft("p_percent") == pytest.approx(0.005)      # Step 5's field follows the row


def test_save_victim_explicit_p_and_old_signature():
    st = _state()
    s3 = _step3()
    s3._save_victim(st, 46.0, -131.0, 750.0, 4000.0, "(t)", "A", "7", None, 0.0025, "explicit")   # positional
    assert st.wizard_results.victim_p == 0.0025 and st.wizard_results.victim_p_source == "explicit"
    s3._save_victim(st, 46.0, -131.0, 750.0, 4000.0, "(typed)")                                      # old call
    assert st.wizard_results.victim_p is None and st.wizard_results.victim_p_source is None


def test_row_without_p_has_no_victim_p():
    st = _state()
    row = _row7b("A", None, None, None, -131, "4x10^3")
    _step3()._save_victim(st, 46.0, -131.0, 750.0, 4000.0, "(t)", "A", table="7", row=row)
    assert st.wizard_results.victim_p is None
    assert st.get_draft("p_percent") is None                       # nothing to follow


def test_new_row_updates_step5_draft_unless_user_override():
    st, s3 = _state(), _step3()
    a, n = _row7b("A", 0.01, 2, 0.005, -131, "4x10^3"), _row7b("N", 0.005, 2, 0.0025, -103, "10^6")
    s3._save_victim(st, 46.0, -131.0, 750.0, 4000.0, "(t)", "A", table="7", row=a)
    s3._save_victim(st, 46.0, -103.0, 750.0, 1e6, "(t)", "N", table="7", row=n)       # re-apply / other row
    assert st.get_draft("p_percent") == pytest.approx(0.0025)
    st.put_draft("p_user_override", True)
    st.put_draft("p_percent", 0.02)                                                    # the user typed p
    s3._save_victim(st, 46.0, -131.0, 750.0, 4000.0, "(t)", "A", table="7", row=a)
    assert st.get_draft("p_percent") == 0.02                                           # override kept
    assert st.wizard_results.victim_p == pytest.approx(0.005)                          # Step 3 still has the row p


def test_step3_row_values_include_p():
    assert _step3()._row_values("7", _row7b("N", 0.005, 2, 0.0025, -103, "10^6"))["p"] == pytest.approx(0.0025)


def test_old_saved_project_without_p_loads(tmp_path):
    st = _state()
    st.wizard_results.gr, st.wizard_results.pr_p = 46.0, -131.0
    f = tmp_path / "proj.json"
    st.save_to_json(f)
    import json
    data = json.loads(f.read_text(encoding="utf-8"))
    for k in ("victim_p", "victim_p_source"):                       # a file written before p existed
        data["state"]["wizard_results"].pop(k, None)
    f.write_text(json.dumps(data), encoding="utf-8")
    st2 = _state()
    st2.load_from_json(f)
    assert st2.wizard_results.gr == 46.0 and st2.wizard_results.victim_p is None
    # and a project saved with p restores it
    st.wizard_results.victim_p, st.wizard_results.victim_p_source = 0.005, "src"
    st.save_to_json(f)
    st3 = _state()
    st3.load_from_json(f)
    assert st3.wizard_results.victim_p == 0.005 and st3.wizard_results.victim_p_source == "src"


# ---------------------------------------------------------------------------
# 4. Step 5 plan entries
# ---------------------------------------------------------------------------
BASE = {"frequency_GHz": 6.2875, "p_percent": 0.01, "is_transmitter": True, "zone": "B", "latitude": 40.4678}


def _entry(base=None, **kw):
    return _step5()._plan_entry(dict(base or BASE), -11.28, 0.0, 46.0, -131.0, None, None, 6.2875, True, **kw)


def test_plan_base_takes_p_from_saved_victim():
    e = _entry(victim_p=0.005, victim_p_source="p = 0.005 % from Table 7b ...")
    p = e["params"]
    assert p["p_percent"] == pytest.approx(0.005) and p["p_from_table"] and not p["p_warnings"]
    assert p["p_source"].startswith("p = 0.005 %")
    assert e["params"]["dmax1"] is not None                        # recomputed for the new p
    assert _step5()._entry_inputs(e)["p_percent"] == pytest.approx(0.005)


def test_plan_base_user_override_wins_and_warns():
    base = dict(BASE, p_percent=0.02, p_user_override=True)
    p = _entry(base, victim_p=0.005, victim_p_source="row")["params"]
    assert p["p_percent"] == pytest.approx(0.02) and not p["p_from_table"]
    assert p["p_warnings"] == [tp.P_DIFFERS_WARNING]
    # typing the row's own p back is not a difference
    p2 = _entry(dict(BASE, p_percent=0.005, p_user_override=True), victim_p=0.005, victim_p_source="row")["params"]
    assert p2["p_warnings"] == [] and p2["p_from_table"]


def test_plan_base_missing_p_falls_back_with_warning():
    p = _entry(dict(BASE, p_percent=None))["params"]
    assert p["p_percent"] == pytest.approx(0.01)
    assert p["p_warnings"] == [tp.P_NOT_FROM_TABLE_WARNING] and not p["p_from_table"]
    assert tp.P_NOT_FROM_TABLE_WARNING == "p not taken from an Appendix 7 table row (default 0.01 %)"
    base = {k: v for k, v in BASE.items() if k != "p_percent"}      # no p at all (old callers)
    assert _entry(base)["params"]["p_percent"] == pytest.approx(0.01)
    # the Step 5 value is kept (with the warning) when Step 3 has no row p
    q = _entry(dict(BASE, p_percent=0.03))["params"]
    assert q["p_percent"] == pytest.approx(0.03) and q["p_warnings"] == [tp.P_NOT_FROM_TABLE_WARNING]


def test_plan_other_frequency_uses_its_own_row_p(synth_workbook):
    """Non-base frequency: the p of the victim row looked up AT that frequency (here the A row, 0.005),
    even when the base frequency's p was typed by the user."""
    base = dict(BASE, frequency_GHz=5.0, p_percent=0.02, p_user_override=True)
    group = {"freq_center_ghz": 6.2875, "direction": "E"}
    e = _step5()._plan_entry(base, -11.28, 0.0, 46.0, -131.0, None, group, 6.2875, False,
                             victim_p=0.0111, victim_p_source="base row")
    p = e["params"]
    assert p["p_percent"] == pytest.approx(0.005) and "Table 7b" in p["p_source"] and p["p_from_table"]
    assert e["pr_p"] == pytest.approx(-131.0)                       # Pr(p) and p from the same row
    assert e["victim"]["p"] == pytest.approx(0.005)
    # N modulation picks the N row's p
    e2 = _step5()._plan_entry(base, -11.28, 0.0, 46.0, -131.0, None, group, 6.2875, False, victim_mod="N")
    assert e2["params"]["p_percent"] == pytest.approx(0.0025) and e2["pr_p"] == pytest.approx(-103.0)


def test_plan_other_frequency_row_without_p_keeps_step5_value(monkeypatch):
    s5 = _step5()
    monkeypatch.setattr(s5, "lookup_victim_for_frequency", lambda *a, **k: {
        "gr": 40.0, "pr": -120.0, "te": 150.0, "b": 1e6, "pt": None, "pt_note": None, "pr_note": None,
        "pt_terrestrial_modulation": None, "table": "Table 7", "band": "x", "orbit": "GSO", "n_rows": 1,
        "modulation": None, "modulation_note": None, "p": None, "p_source": None, "p_note": None})
    group = {"freq_center_ghz": 7.0, "direction": "E"}
    e = s5._plan_entry(dict(BASE, frequency_GHz=5.0, p_percent=0.03), -11.28, 0.0, 46.0, -131.0, None, group,
                       7.0, False)
    assert e["params"]["p_percent"] == pytest.approx(0.03)
    assert e["params"]["p_warnings"] == [tp.P_NOT_FROM_TABLE_WARNING]
    assert any(tp.P_NOT_FROM_TABLE_WARNING in n for n in e["notes"])


def test_build_frequency_plan_passes_victim_p():
    plan, _ = _step5().build_frequency_plan(dict(BASE), -11.28, 0.0, 46.0, -131.0, None, None, None, "WORST",
                                            "WORST", None, None, 0.005, "row text")
    assert len(plan) == 1 and plan[0]["params"]["p_percent"] == pytest.approx(0.005)


def test_params_for_frequency_p_override_and_default():
    s5 = _step5()
    assert s5.params_for_frequency(dict(BASE), 7.0, "E")["p_percent"] == 0.01
    assert s5.params_for_frequency(dict(BASE), 7.0, "E", None, 0.0025)["p_percent"] == 0.0025


# ---------------------------------------------------------------------------
# 5. Resolution rules, outputs
# ---------------------------------------------------------------------------
def test_p_differs_threshold():
    assert not tp.p_differs(0.005, 0.005) and not tp.p_differs(0.005049, 0.005)
    assert tp.p_differs(0.00506, 0.005) and tp.p_differs(0.01, 0.005)
    assert not tp.p_differs(None, 0.005)


def test_resolve_p_cases():
    r = tp.resolve_p(0.01, False, 0.005, "src")
    assert (r["p"], r["from_table"], r["warnings"]) == (0.005, True, [])
    r = tp.resolve_p(0.01, True, 0.005, "src")
    assert (r["p"], r["overridden"], r["warnings"]) == (0.01, True, [tp.P_DIFFERS_WARNING])
    r = tp.resolve_p(None, False, None)
    assert (r["p"], r["warnings"]) == (0.01, [tp.P_NOT_FROM_TABLE_WARNING])
    assert tp.resolve_p(0.01, True, None)["warnings"] == [tp.P_NOT_FROM_TABLE_WARNING]


def test_csv_has_p_column_and_header_lines():
    from core import coordination_profile as cp
    out = cp.compute_mode1_profile(
        {"frequency_GHz": 6.2875, "p_percent": 0.005, "is_transmitter": True, "zone": "B", "N0": 0.0, "eps_h": 0.0,
         "dh": 0.5, "latitude": 40.4678, "longitude": 49.4794, "dtm": 100.0, "dlm": 100.0, "dc": 50.0,
         "land_fraction": 1.0, "step": 1.0, "dmax1": 375.0},
        pt=-11.28, gt=-10.0, gr=46.0, pr_p=-131.0, gt_geometry=None)
    assert out["diag"] and all(r["p_percent"] == pytest.approx(0.005) for r in out["diag"])
    s5 = _step5()
    e = _entry(victim_p=0.005, victim_p_source="p = 0.005 % from Table 7b 5.725-7.075 GHz, analogue row")
    lines = s5.p_info_lines({"inputs": s5._entry_inputs(e)})
    assert lines[0].startswith("p_percent = 0.005 % (source: p = 0.005 % from Table 7b")
    text = s5.diag_to_csv(out["diag"], None, None, lines).decode("utf-8").splitlines()
    assert next(csv.reader([text[0]]))[0].startswith("# p_percent = 0.005 %")
    rows = [r for r in csv.reader(io.StringIO("\n".join(text))) if not (r and r[0].startswith("#"))]
    header = rows[0]
    assert "p_percent" in header and header.index("p_percent") == header.index("Lb_p_dB") - 1
    assert float(rows[1][header.index("p_percent")]) == pytest.approx(0.005)


def test_debug_report_prints_p_source():
    from core import debug_report
    import inspect
    src = inspect.getsource(debug_report)
    assert "p source" in src and "p_source" in src


# ---------------------------------------------------------------------------
# 6. GIBC consistency (Table 7b analogue row, Baku 6.2875 GHz)
# ---------------------------------------------------------------------------
def test_gibc_consistency_a_row(synth_workbook):
    v = _step5().lookup_victim_for_frequency(6.2875, "E", modulation="A")
    pt = -47.30 + 10.0 * math.log10(4000.0)
    assert pt == pytest.approx(-11.28, abs=0.01)
    assert v["p"] == pytest.approx(0.005)
    mode1_loss = pt + v["gr"] - v["pr"]          # Gt = 0 dB toward the horizon reference: Pt + Gx - Pr(p)
    mode2_loss = pt - v["pr"]                    # L(p) = Pt - Pr(p)
    assert mode1_loss == pytest.approx(165.7, abs=0.1)
    assert mode2_loss == pytest.approx(119.7, abs=0.1)
    # the N row has another p AND another Pr(p): it cannot reproduce the GIBC figures
    vn = _step5().lookup_victim_for_frequency(6.2875, "E", modulation="N")
    assert vn["p"] != pytest.approx(0.005) and (pt + vn["gr"] - vn["pr"]) != pytest.approx(165.7, abs=0.1)


# ---------------------------------------------------------------------------
# 7. Regression: p still drives the propagation models
# ---------------------------------------------------------------------------
def test_p_changes_propagation_results():
    a = pc.Lbl_p(6.2875, 0.005, 150.0, 0.0)
    b = pc.Lbl_p(6.2875, 0.01, 150.0, 0.0)
    assert a != b and math.isfinite(a) and math.isfinite(b)
    assert pc.Lbs_p(6.2875, 0.005, 150.0, 0.0, "B") != pc.Lbs_p(6.2875, 0.01, 150.0, 0.0, "B")