"""
Receiving earth stations (ITU Table 8): Pt of Lb(p) is the TERRESTRIAL transmitter's power.

Covers the supervisor's review point: for Rx groups Pt must come from Table 8 (the terrestrial
transmitter), never from the earth station's own grp.pwr_max / Step 2 Pt; Gx is the terrestrial
station's gain. Every scenario deliberately uses DIFFERENT earth-station and terrestrial powers,
so a leak of the wrong Pt changes Lb(p) by a visible amount.

Run from the project root:      python -m pytest tests/test_table8_pt.py -q
Tests that need the real workbook (data_sources/ITU_Coordination_Distance_Parameters.xlsx) are
skipped when it is not there. No NiceGUI needed (it is stubbed).
"""
import math
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core import tables_data as td                      # noqa: E402

HAVE_XLSX = td.DEFAULT_XLSX_PATH.exists()
needs_xlsx = pytest.mark.skipif(not HAVE_XLSX, reason="ITU workbook not in data_sources/")

K = 1.380649e-23


def _stub_nicegui():
    try:
        import nicegui  # noqa: F401
    except Exception:  # noqa: BLE001
        from unittest import mock
        sys.modules["nicegui"] = mock.MagicMock()


def _step5():
    _stub_nicegui()
    from ui import step5_pane
    return step5_pane


def _step3():
    _stub_nicegui()
    from ui import step3_pane
    return step3_pane


def _row(**kw):
    """A parsed Table 8 row (the shape get_victim_parameters returns)."""
    base = {"Table": "8b", "Frequency Band": "9.000-9.100 GHz", "Space Service Designation": "x",
            "Terrestrial Service Designation": "Fixed", "Modulation": "N", "Orbit": None,
            "Gx (dBi)": 40.0, "Gm (dBi)": None, "Gr (dBi)": None, "Emin (deg)": None,
            "Te (K)": None, "B (Hz)": 1e6, "Pr(p) (dBW)": -140.0,
            "p0 (%)": 0.01, "n": 2.0, "p (%)": 0.005, "NL (dB)": 1.0, "Ms (dB)": 2.0, "W (dB)": 0.0,
            "Pt-A (dBW)": None, "Pt-N (dBW)": None, "E-A (dBW)": None, "E-N (dBW)": None,
            "Notes": None}
    base.update(kw)
    return base


def _patch_table8(monkeypatch, s5, rows):
    monkeypatch.setattr(s5.tables_data, "get_victim_parameters",
                        lambda alias, f, **kw: list(rows) if str(alias) == "8" else [])


def _plan(s5, group, pt_step2=10.0, is_base=False, freq=9.05, **kw):
    base = {"frequency_GHz": 5.943, "is_transmitter": True}
    return s5._plan_entry(base, pt_step2, 30.0, 25.0, -100.0, None, group, freq, is_base, **kw)


def _lb(e):
    return e["pt"] + e["gt"] + e["gr"] - e["pr_p"]


# --------------------------------------------------------------------------- terrestrial_pt()
def test_terrestrial_pt_policies():
    r = _row(**{"Pt-A (dBW)": 40.0, "Pt-N (dBW)": 0.0})
    assert td.terrestrial_pt(r, "WORST")["pt"] == 40.0         # larger = largest Lb
    assert td.terrestrial_pt(r, "A")["pt"] == 40.0
    assert td.terrestrial_pt(r, "N")["pt"] == 0.0
    assert td.terrestrial_pt(r, "WORST")["note"]                # says which one was taken


def test_terrestrial_pt_missing_is_none_not_a_swap():
    only_a = _row(**{"Pt-A (dBW)": 40.0, "Pt-N (dBW)": None})
    assert td.terrestrial_pt(only_a, "N")["pt"] is None         # asked for digital: no silent A
    assert td.terrestrial_pt(only_a, "WORST")["pt"] == 40.0     # worst case of what is printed
    assert td.terrestrial_pt(_row(), "WORST")["pt"] is None


def test_terrestrial_pt_parses_footnoted_cells_and_equal_values():
    r = _row(**{"Pt-A (dBW)": "40 (Note 3)", "Pt-N (dBW)": "40"})
    res = td.terrestrial_pt(r, "WORST")
    assert res["pt"] == 40.0 and res["terrestrial_modulation"] == "A+N"


def test_pt_is_read_from_its_column_not_derived_from_E_minus_Gx():
    # 4.5-4.8 GHz digital: E = 42 but Gx = 52 (Note 4 reduces E): E - Gx = -10, Pt-N is 0.
    r = _row(**{"Gx (dBi)": 52.0, "E-N (dBW)": 42.0, "Pt-N (dBW)": 0.0})
    assert td.terrestrial_pt(r, "N")["pt"] == 0.0


# --------------------------------------------------------------------------- real workbook
@needs_xlsx
def test_real_workbook_has_pt_a_pt_n_columns_and_old_guess_is_gone():
    cols = list(td.load_table(td.SHEET_TABLE_8).columns)
    assert td.PT_A_COLUMN in cols and td.PT_N_COLUMN in cols
    assert not hasattr(td, "PT_COLUMN_CANDIDATES")


@needs_xlsx
def test_real_workbook_values_match_the_printed_table_8():
    rows = td.get_victim_parameters("8", 4.6)                   # Table 8c, 4.500-4.800 GHz
    assert rows and all(td.terrestrial_pt(r, "A")["pt"] == 40.0 for r in rows)
    assert all(td.terrestrial_pt(r, "N")["pt"] == 0.0 for r in rows)
    assert all(td.terrestrial_pt(r, "WORST")["pt"] == 40.0 for r in rows)
    assert all(r["Gx (dBi)"] == 52.0 for r in rows)             # terrestrial gain Gx
    r = td.get_victim_parameters("8", 3.8)[0]                   # 3.4-4.2 GHz: Pt 13, Pr(p) blank
    assert td.terrestrial_pt(r)["pt"] == 13.0 and r["Pr(p) (dBW)"] is None


@needs_xlsx
def test_real_workbook_E_equals_Pt_plus_Gx_except_the_documented_rows():
    odd = []
    for _i, r in td.load_table(td.SHEET_TABLE_8).iterrows():
        gx = td.parse_engineering_number(r["Gx (dBi)"])
        for m in ("A", "N"):
            e = td.parse_engineering_number(r[f"E-{m} (dBW)"])
            pt = td.parse_engineering_number(r[f"Pt-{m} (dBW)"])
            if None not in (gx, e, pt) and abs(e - (pt + gx)) > 0.01:
                odd.append((r["Frequency Band"].split(" ")[0], m))
    # E = Pt + Gx everywhere except where the table itself differs (4.5-4.8 GHz Note 4, 14.8-15.35 GHz)
    assert {b for b, _m in odd} <= {"4.500-4.800", "14.8-15.35"}


# --------------------------------------------------------------------------- blank Pr(p) (ITU)
def test_blank_pr_p_is_derived_from_te_and_the_rows_own_criteria():
    r = _row(**{"Pr(p) (dBW)": None, "B (Hz)": 1e6, "NL (dB)": 1.0, "Ms (dB)": 2.0, "W (dB)": 0.0})
    expected = 10 * math.log10(K * 75.0 * 1e6) + 1.0 + 10 * math.log10(10 ** 0.2 - 1) - 0.0
    res = td.table8_pr_p(r, 75.0)
    assert abs(res["pr"] - expected) < 1e-9
    assert abs(td.with_computed_pr(r, 75.0)["Pr(p) (dBW)"] - expected) < 1e-9


def test_blank_pr_p_without_te_is_not_guessed():
    r = _row(**{"Pr(p) (dBW)": None})
    res = td.table8_pr_p(r, None)
    assert res["pr"] is None and "Te" in res["reason"]
    assert td.with_computed_pr(r, None)["Pr(p) (dBW)"] is None


def test_printed_pr_p_is_never_overridden():
    r = _row(**{"Pr(p) (dBW)": -154.0})
    assert td.with_computed_pr(r, 75.0)["Pr(p) (dBW)"] == -154.0


# --------------------------------------------------------------------------- Step 5 plan (Rx)
def test_rx_group_uses_terrestrial_pt_not_earth_station_pt(monkeypatch):
    """The supervisor's test: earth-station Tx power +10 dBW, terrestrial Pt -20 dBW."""
    s5 = _step5()
    _patch_table8(monkeypatch, s5, [_row(**{"Pt-A (dBW)": -20.0, "Pt-N (dBW)": -20.0})])
    g = {"direction": "R", "pwr_max_dbw": 10.0, "freq_center_ghz": 9.05, "bandwidth_hz": 36e6}
    e = _plan(s5, g, pt_step2=10.0)
    assert e["pt"] == -20.0
    assert e["params"]["pt_source"] == "table8"
    assert e["skip_reason"] is None and not e["pt_missing"]
    assert e["gr"] == 40.0                                      # Gx of the TERRESTRIAL station (table)
    # Lb(p) = Pt + Gt + Gx - Pr(p) = -20 + 30 + 40 + 140 = 190 dB  (NOT 220 with the earth station's +10)
    assert abs(_lb(e) - 190.0) < 1e-9


def test_rx_pt_is_not_reduced_by_the_group_bandwidth_rule(monkeypatch):
    s5 = _step5()
    _patch_table8(monkeypatch, s5, [_row(**{"Pt-A (dBW)": -20.0, "Pt-N (dBW)": -20.0})])
    g = {"direction": "R", "pwr_max_dbw": 10.0, "freq_center_ghz": 9.05, "bandwidth_hz": 36e6}
    e = _plan(s5, g)
    assert e["pt"] == -20.0 and e["params"]["bw_reduction_db"] is None      # "Pt in B" already


def test_tx_group_still_uses_its_own_power(monkeypatch):
    s5 = _step5()
    _patch_table8(monkeypatch, s5, [_row(**{"Pt-A (dBW)": -20.0, "Pt-N (dBW)": -20.0})])
    g = {"direction": "E", "pwr_max_dbw": 10.0, "freq_center_ghz": 9.05}
    e = _plan(s5, g, pt_step2=7.0)
    assert e["pt"] == 10.0 and e["params"]["pt_source"] == "grp_pwr_max"


def test_rx_terrestrial_modulation_policy_is_applied(monkeypatch):
    s5 = _step5()
    _patch_table8(monkeypatch, s5, [_row(**{"Pt-A (dBW)": 40.0, "Pt-N (dBW)": 0.0})])
    g = {"direction": "R", "pwr_max_dbw": 10.0, "freq_center_ghz": 9.05}
    assert _plan(s5, g)["pt"] == 40.0                                   # default: worst case
    assert _plan(s5, g, terrestrial_mod="N")["pt"] == 0.0
    assert _plan(s5, g, terrestrial_mod="A")["pt"] == 40.0


def test_rx_without_table8_pt_is_skipped_never_falls_back(monkeypatch):
    s5 = _step5()
    _patch_table8(monkeypatch, s5, [_row()])                           # row has Gx, Pr(p) but no Pt
    g = {"direction": "R", "pwr_max_dbw": 10.0, "freq_center_ghz": 9.05}
    e = _plan(s5, g, pt_step2=10.0)
    assert e["pt_missing"] and e["skip_reason"].startswith("Pt missing")
    assert e["params"]["pt_source"] == "missing"


def test_rx_blank_pr_is_derived_from_the_groups_noise_temperature(monkeypatch):
    s5 = _step5()
    _patch_table8(monkeypatch, s5, [_row(**{"Pr(p) (dBW)": None, "Pt-A (dBW)": -20.0, "Pt-N (dBW)": -20.0})])
    g = {"direction": "R", "pwr_max_dbw": 10.0, "freq_center_ghz": 9.05, "noise_t": 75.0}
    e = _plan(s5, g)
    expected = 10 * math.log10(K * 75.0 * 1e6) + 1.0 + 10 * math.log10(10 ** 0.2 - 1)
    assert e["skip_reason"] is None and e["pt"] == -20.0
    assert abs(e["pr_p"] - expected) < 1e-9
    assert any("derived" in n for n in e["notes"])


def test_rx_blank_pr_without_te_is_skipped_with_a_clear_reason(monkeypatch):
    s5 = _step5()
    _patch_table8(monkeypatch, s5, [_row(**{"Pr(p) (dBW)": None, "Pt-A (dBW)": -20.0, "Pt-N (dBW)": -20.0})])
    g = {"direction": "R", "pwr_max_dbw": 10.0, "freq_center_ghz": 9.05}      # no noise_t
    e = _plan(s5, g)
    assert e["pt_missing"] and "Te" in e["skip_reason"]


def test_rx_base_frequency_uses_the_pt_saved_with_the_step3_row(monkeypatch):
    s5 = _step5()
    _patch_table8(monkeypatch, s5, [_row(**{"Pt-A (dBW)": 5.0, "Pt-N (dBW)": 5.0})])   # another row
    g = {"direction": "R", "pwr_max_dbw": 10.0, "freq_center_ghz": 9.05, "bandwidth_hz": 36e6}
    e = _plan(s5, g, pt_step2=10.0, is_base=True, base_rx_pt=-20.0, base_victim_table="8")
    assert e["pt"] == -20.0 and e["params"]["pt_source"] == "table8_step3"


def test_base_frequency_outside_the_itu_groups_is_still_rx_when_step3_chose_table8(monkeypatch):
    s5 = _step5()
    _patch_table8(monkeypatch, s5, [])
    e = _plan(s5, None, pt_step2=10.0, is_base=True, base_rx_pt=-20.0, base_victim_table="8")
    assert e["pt"] == -20.0 and e["direction"] == "R"


def test_non_rx_base_frequency_is_unchanged():
    s5 = _step5()
    e = _plan(s5, None, pt_step2=10.0, is_base=True)
    assert e["pt"] == 10.0 and e["direction"] is None


# --------------------------------------------------------------------------- Step 5 with the real workbook
@needs_xlsx
def test_real_workbook_rx_lookup_returns_pt_and_derives_blank_pr():
    s5 = _step5()
    v = s5.lookup_victim_for_frequency(4.6, "R", te_k=75.0)             # Pr(p) blank in the table
    assert v is not None and v["pt"] == 40.0 and v["gr"] == 52.0 and v["pr_note"]
    assert s5.lookup_victim_for_frequency(4.6, "R", terrestrial_modulation="N", te_k=75.0)["pt"] == 0.0
    assert s5.lookup_victim_for_frequency(4.6, "R") is None             # blank Pr(p), no Te: unusable
    assert "Te" in s5.table8_gap_reason(4.6, None)
    v = s5.lookup_victim_for_frequency(2.25, "R")                       # Pr(p) printed: no Te needed
    assert v["pt"] in (32.0, -71.0) and v["pr_note"] is None


@needs_xlsx
def test_real_workbook_rx_plan_entry_is_no_longer_skipped():
    s5 = _step5()
    g = {"direction": "R", "pwr_max_dbw": 10.0, "freq_center_ghz": 12.6, "bandwidth_hz": 27e6}
    e = _plan(s5, g, pt_step2=3.0, freq=12.6)                  # Step 2 Pt differs from Table 8's
    assert e["skip_reason"] is None and e["params"]["pt_source"] == "table8"
    assert e["pt"] == 10.0                                      # 12.5-12.75 GHz: Pt-A 10 / Pt-N -3, worst case


# --------------------------------------------------------------------------- Step 3 / Step 4 state
def _state():
    _stub_nicegui()
    from ui.state import AppState
    return AppState()


def test_wizard_lb_pt_never_falls_back_for_a_table8_victim():
    st = _state()
    wr = st.wizard_results
    wr.pt = 10.0
    assert wr.lb_pt()[0] == 10.0 and wr.lb_pt()[2] is False            # no victim table: Step 2 Pt
    wr.victim_table = "8"
    assert wr.lb_pt()[0] is None and wr.lb_pt()[2] is True             # Table 8 but no Pt: missing
    wr.pt_terr = -20.0
    assert wr.lb_pt()[0] == -20.0


def test_step3_saves_the_terrestrial_pt_with_the_table8_row_and_follows_the_policy():
    s3 = _step3()
    st = _state()
    row = _row(**{"Pt-A (dBW)": 40.0, "Pt-N (dBW)": 0.0})
    s3._save_victim(st, 40.0, -140.0, None, 1e6, "(test)", "N", table="8", row=row)
    wr = st.wizard_results
    assert wr.victim_table == "8" and wr.pt_terr == 40.0               # worst case by default
    st.step3.terrestrial_modulation = "N"
    s3._update_terrestrial_pt(st)
    assert wr.pt_terr == 0.0 and "Table 8" in wr.pt_terr_source
    st.step3.terrestrial_modulation = "A"
    s3._update_terrestrial_pt(st)
    assert wr.pt_terr == 40.0


def test_step3_table8_row_without_pt_leaves_pt_missing_not_step2():
    s3 = _step3()
    st = _state()
    st.wizard_results.pt = 10.0                                         # the earth station's own Pt
    note = s3._save_victim(st, 40.0, -140.0, None, 1e6, "(test)", None, table="8", row=_row())
    wr = st.wizard_results
    assert wr.pt_terr is None and wr.lb_pt()[0] is None and "NOT used" in note


def test_step3_non_table8_victim_keeps_step2_pt():
    s3 = _step3()
    st = _state()
    st.wizard_results.pt = 10.0
    s3._save_victim(st, 40.0, -140.0, None, 1e6, "(test)", None, table="7", row=_row())
    wr = st.wizard_results
    assert wr.victim_table == "7" and wr.pt_terr is None and wr.lb_pt()[0] == 10.0


def test_step4_lb_with_different_powers_uses_the_terrestrial_pt():
    """Same numbers as the supervisor's scenario, through the state the Step 4 form reads."""
    s3 = _step3()
    st = _state()
    wr = st.wizard_results
    wr.pt, wr.gt = 10.0, 30.0                                           # earth station's own Pt, Gt
    s3._save_victim(st, 40.0, -140.0, None, 1e6, "(test)", "N",
                    table="8", row=_row(**{"Pt-A (dBW)": -20.0, "Pt-N (dBW)": -20.0}))
    pt, _src, terr = wr.lb_pt()
    assert terr and abs((pt + wr.gt + wr.gr - wr.pr_p) - 190.0) < 1e-9  # -20 + 30 + 40 + 140