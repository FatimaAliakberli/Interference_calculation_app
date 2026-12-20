"""
Tests for Appendix 7's Pt derived from the filing's maximum power density.

ITU SNS schema: grp.pwr_max = total power (dBW), grp.bdwdth = assigned band (kHz),
emiss.pwr_ds_max = max power density (dBW/Hz), emiss.pep_max = peak power (dBW).
Pt = pwr_ds_max + 10*log10(B_victim)          (literal formula, no cap)

Run from the project root:   python -m pytest tests/test_pt_density.py -q
(or)                         python tests/test_pt_density.py
"""
import math
import os
import sys

import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core import itu_import as ii  # noqa: E402


def _step5():
    try:
        import nicegui  # noqa: F401
    except Exception:  # noqa: BLE001
        from unittest import mock
        sys.modules["nicegui"] = mock.MagicMock()
    from ui import step5_pane
    return step5_pane


def _sns(bdwdth_khz, psd, pep, pwr_max=None):
    """Synthetic SNS tables for one Tx group: grp (bdwdth in kHz) + emiss (density, peak power)."""
    grp = pd.DataFrame({"ntc_id": [1], "grp_id": [10], "freq_min": [5925.0], "freq_max": [5961.0],
                        "emi_rcp": ["E"], "bdwdth": [bdwdth_khz],
                        "pwr_max": [pep if pwr_max is None else pwr_max]})
    emiss = pd.DataFrame({"grp_id": [10], "seq_emiss": [1], "pwr_ds_max": [psd], "pep_max": [pep]})
    return grp, emiss


def _run(grp, emiss, victim_b_hz, step2_pt=None):
    """Import the synthetic group and run Step 5's per-frequency plan on it."""
    g = ii.extract_all_frequencies(1, grp, None, emiss)[0]
    pt = g["pwr_max_dbw"] if step2_pt is None else step2_pt
    base = {"frequency_GHz": 5.943, "is_transmitter": True}
    return g, _step5()._plan_entry(base, pt, 40.0, 40.0, -140.0, None, g, 5.943, True,
                                   victim_b_hz=victim_b_hz)


# ------------------------------------------------------------------ schema handling
def test_density_and_peak_power_come_from_emiss_not_grp():
    grp, emiss = _sns(1000, -60.0, 0.0)
    assert "pwr_ds_max" not in grp.columns                       # as in the real SNS schema
    g = ii.extract_all_frequencies(1, grp, None, emiss)[0]
    assert g["pwr_dens_dbw_hz"] == -60.0 and g["pep_max_dbw"] == 0.0
    assert g["pwr_dens_source"] == "emiss"
    assert ii.extract_all_frequencies(1, grp)[0]["pwr_dens_dbw_hz"] is None      # no emiss -> None


def test_bdwdth_is_read_as_khz():
    grp, emiss = _sns(36000, -60.0, 15.56)                       # 36 000 kHz = 36 MHz
    assert ii.extract_all_frequencies(1, grp, None, emiss)[0]["bandwidth_hz"] == 36e6
    grp, emiss = _sns(500, -60.0, -33.0)                         # 500 kHz, not 500 MHz
    g = ii.extract_all_frequencies(1, grp, None, emiss)[0]
    assert g["bandwidth_hz"] == 500e3 and g["bandwidth_source"] == "grp_bandwidth"


def test_several_emissions_use_worst_case():
    emiss = pd.DataFrame({"grp_id": [10, 10, 11], "pwr_ds_max": [-70.0, -55.0, -10.0],
                          "pep_max": [5.0, 9.0, 99.0]})
    r = ii.emission_power_for_group(emiss, 10)
    assert r["pwr_dens_dbw_hz"] == -55.0 and r["pep_max_dbw"] == 9.0 and r["emiss_rows"] == 2
    assert ii.emission_power_for_group(emiss, 12)["pwr_dens_dbw_hz"] is None


def test_extract_group_data_reads_emiss():
    grp, emiss = _sns(1000, -60.0, 0.0)
    d = ii.extract_group_data(1, grp, emiss_df=emiss)
    assert d["pwr_dens_dbw_hz"] == -60.0 and d["pep_max_dbw"] == 0.0


def test_grp_column_is_only_a_fallback():
    grp, emiss = _sns(1000, -60.0, 0.0)
    grp["pwr_ds_max"] = -99.0
    assert ii.extract_all_frequencies(1, grp, None, emiss)[0]["pwr_dens_dbw_hz"] == -60.0   # emiss wins
    g = ii.extract_all_frequencies(1, grp)[0]
    assert g["pwr_dens_dbw_hz"] == -99.0 and g["pwr_dens_source"] == "grp"


# ------------------------------------------------------------------ the formula
def test_pt_from_power_density():
    assert abs(ii.pt_from_power_density(-60.0, 1e6) - 0.0) < 1e-9
    assert abs(ii.pt_from_power_density(-60.0, 36e6) - 15.563) < 1e-3
    assert abs(ii.pt_from_power_density(-70.0, 4e3) - (-70.0 + 36.0206)) < 1e-3
    assert ii.pt_from_power_density(None, 1e6) is None
    assert ii.pt_from_power_density(-60.0, 0.0) is None
    assert ii.pt_from_power_density(-60.0, float("nan")) is None


# ------------------------------------------------------------------ interferer bandwidth vs victim B
# Pt = pwr_ds_max + 10*log10(B_victim): it depends on the victim's reference bandwidth B and on the
# filed density only - NOT on the interferer's own bandwidth, and no Bi/Bv reduction is applied on top.
def _pt_for(bdwdth_khz, psd=-60.0, pwr_max=15.0, victim_b=1e6):
    grp, emiss = _sns(bdwdth_khz, psd, pwr_max)
    g, e = _run(grp, emiss, victim_b)
    return g, e


def test_interferer_narrower_than_B():
    g, e = _pt_for(100)                                   # Bi = 100 kHz < B = 1 MHz
    assert abs(e["pt"] - 0.0) < 1e-9
    assert e["params"]["pt_source"] == "grp_power_density"
    assert e["params"]["bw_reduction_db"] is None


def test_interferer_equal_to_B():
    g, e = _pt_for(1000)                                  # Bi = B = 1 MHz
    assert abs(e["pt"] - 0.0) < 1e-9
    assert e["params"]["bw_reduction_db"] is None


def test_interferer_wider_than_B():
    g, e = _pt_for(36000)                                 # Bi = 36 MHz > B = 1 MHz
    assert abs(e["pt"] - 0.0) < 1e-9                      # same Pt: the density is already per Hz
    assert e["params"]["bw_reduction_db"] is None         # Bi/Bv rule NOT applied on top


def test_pt_follows_victim_B_only():
    for b_hz, expected in ((4e3, -60.0 + 10 * math.log10(4e3)), (1e6, 0.0), (36e6, 15.563)):
        g, e = _pt_for(36000, victim_b=b_hz)
        assert abs(e["pt"] - expected) < 1e-3


def test_pwr_max_is_not_used_as_pt_when_density_exists():
    g, e = _pt_for(36000, pwr_max=12.0)                   # pwr_max (12 dBW total) must NOT become Pt
    assert abs(e["pt"] - 0.0) < 1e-9 and abs(g["pwr_max_dbw"] - 12.0) < 1e-9


def test_without_emiss_falls_back_to_pwr_max_and_bi_bv_rule():
    grp, _ = _sns(36000, -60.0, 15.563)
    g = ii.extract_all_frequencies(1, grp)[0]
    e = _step5()._plan_entry({"frequency_GHz": 5.943, "is_transmitter": True}, g["pwr_max_dbw"],
                             40.0, 40.0, -140.0, None, g, 5.943, True, victim_b_hz=1e6)
    assert e["params"]["pt_source"] != "grp_power_density"
    assert abs(e["pt"] - (15.563 - 10 * math.log10(36.0))) < 1e-3


def test_pt_typed_by_user_is_not_overridden():
    grp, emiss = _sns(36000, -60.0, 15.563)
    g, e = _run(grp, emiss, 1e6, step2_pt=7.0)
    assert e["params"]["pt_source"] != "grp_power_density"
    assert abs(e["params"]["pt_before_bw_dbw"] - 7.0) < 1e-9


if __name__ == "__main__":
    import pytest
    sys.exit(pytest.main([__file__, "-q"]))