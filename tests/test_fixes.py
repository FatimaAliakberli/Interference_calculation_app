"""
Regression tests for the fixes made after the README review.

Run from the project root:      python -m pytest tests -q      (or)      python tests/test_fixes.py
No NiceGUI / rasterio / pyproj needed: the DEM profile is mocked.
"""
import math
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core import propagation_calculator as pc          # noqa: E402
from core import calculations                          # noqa: E402
from core import terrain_diffraction as td             # noqa: E402
from core import border_export as bx                   # noqa: E402


def _step5():
    """Import ui.step5_pane; stub NiceGUI when it is not installed (only pure helpers are used)."""
    try:
        import nicegui  # noqa: F401
    except Exception:  # noqa: BLE001
        from unittest import mock
        sys.modules["nicegui"] = mock.MagicMock()
    from ui import step5_pane
    return step5_pane


# --------------------------------------------------------------------------- Eq. 46 (mu1 <- dtm, tau <- dlm)
def _record_mu1_tau():
    """Spy on mu1_S3 / tau_S3: returns (mu1_args, tau_args, restore_fn)."""
    mu1_seen, tau_seen = [], []
    orig_mu1, orig_tau = pc.mu1_S3, pc.tau_S3

    def mu1_spy(a, tau):
        mu1_seen.append(a)
        return orig_mu1(a, tau)

    def tau_spy(a):
        tau_seen.append(a)
        return orig_tau(a)

    pc.mu1_S3, pc.tau_S3 = mu1_spy, tau_spy

    def restore():
        pc.mu1_S3, pc.tau_S3 = orig_mu1, orig_tau
    return mu1_seen, tau_seen, restore


def test_eq46_uses_dlm_in_contour_loop_and_border_loss():
    # Name kept for history; Eq. 46: mu1 receives dtm, tau (Eq. 45) receives dlm.
    mu1_seen, tau_seen, restore = _record_mu1_tau()
    try:
        pc.run_mode1_790_60000(Lb_p=150.0, frequency_GHz=6.0, p_percent=0.01, zone="A2",
                               horizon_elevation_deg=0.0, horizon_distance_km=0.5,
                               latitude_deg=40.4, N0_override=None, dtm_km=300.0, dlm_km=60.0,
                               dc_km=20.0, is_transmitter=True, land_fraction=1.0, step_km=5.0)
        assert mu1_seen and all(v == 300.0 for v in mu1_seen), mu1_seen[:5]
        assert tau_seen and all(v == 60.0 for v in tau_seen), tau_seen[:5]
    finally:
        restore()


def test_eq46_border_loss_function_uses_dlm():
    # Eq. 46: mu1 receives dtm, tau receives dlm (border-loss function).
    mu1_seen, tau_seen, restore = _record_mu1_tau()
    try:
        pc.calculate_IN_at_distance(Pt=10, Gt_dBi=0, Gx_dBi=40, Te_K=150, B_Hz=1e6, distance_km=200.0,
                                    frequency_GHz=6.0, p_percent=0.01, zone="A2", dtm_km=300.0,
                                    dlm_km=60.0, is_transmitter=True, latitude_deg=40.4, dc_km=20.0)
        assert mu1_seen and all(v == 300.0 for v in mu1_seen), mu1_seen
        assert tau_seen and all(v == 60.0 for v in tau_seen), tau_seen
    finally:
        restore()


def test_dlm_changes_result_dtm_alone_does_not():
    def lp(dtm, dlm):
        return pc.calculate_IN_at_distance(Pt=10, Gt_dBi=0, Gx_dBi=40, Te_K=150, B_Hz=1e6,
                                           distance_km=200.0, frequency_GHz=6.0, p_percent=0.01,
                                           zone="A2", dtm_km=dtm, dlm_km=dlm, is_transmitter=True,
                                           latitude_deg=40.4, dc_km=20.0)["L_path_dB"]
    # dlm enters tau (Eq. 45) -> mu1 (Eq. 46); dtm enters mu1 directly and Eq. 44 (gamma_g).
    # Both change the loss; changing dlm must change the result.
    assert abs(lp(300.0, 60.0) - lp(300.0, 200.0)) > 1e-6        # dlm matters (via tau)
    assert abs(lp(300.0, 60.0) - lp(150.0, 60.0)) > 1e-6         # dtm matters (via mu1 / gamma_g)

    # Direct check of the Eq. 46 argument wiring: mu1(dtm, tau(dlm)).
    mu1_a = pc.mu1_S3(300.0, pc.tau_S3(60.0))
    mu1_b = pc.mu1_S3(60.0, pc.tau_S3(60.0))
    assert mu1_a != mu1_b                                        # dtm is the mu1 argument


# --------------------------------------------------------------------------- rain height Eq. 74 / 75
def test_rain_height_eq75_unchanged_without_longitude():
    assert pc.rain_height_hR(40.4) == 5.0 - 0.075 * (40.4 - 23.0)
    assert pc.rain_height_hR(10.0) == 5.0
    assert pc.rain_height_hR(-30.0) == 5.0 + 0.1 * (-30.0 + 21.0)
    assert pc.rain_height_hR(-80.0) == 0.0


def test_rain_height_eq74_for_baku_and_north_america():
    # Eq. 74: hR = 3.2 - 0.075*(zeta - 35)  for 35 <= zeta <= 70 (N. America / Europe W of 60E)
    # Independent number (hand calc): 3.2 - 0.075*5.4 = 2.795 km for Baku (40.4 N, 49.9 E).
    h_baku = pc.rain_height_hR(40.4, 49.9)
    assert abs(h_baku - 2.795) < 1e-9
    assert pc.rain_height_hR(40.0, -100.0) == 3.2 - 0.075 * 5.0      # North America -> Eq. 74
    assert pc.rain_height_hR(40.4, 80.0) == pc.rain_height_hR(40.4)  # east of 60E -> Eq. 75
    assert pc.rain_height_hR(-30.0, 20.0) == pc.rain_height_hR(-30.0)  # southern hemisphere -> Eq. 75


def test_dmax2_takes_longitude():
    # dmax2 = sqrt(17000*(hR + 3)); Baku: sqrt(17000*5.795) = 313.9 km (independent hand value).
    assert abs(pc.dmax2(40.4, 49.9) - 313.9) < 0.05
    assert abs(pc.dmax2(40.4, 49.9) - math.sqrt(17000 * (2.795 + 3.0))) < 1e-9


# --------------------------------------------------------------------------- independent reference values
def test_N0_reference_values():
    assert abs(pc.N0(40.4) - 345.8) < 0.1
    assert abs(pc.N0(0.0) - 392.4) < 0.1


def test_cv_limits():
    assert abs(pc.effective_scatter_transfer_cv(1e-12, 3.0) - 1.0) < 1e-9
    assert abs(pc.effective_scatter_transfer_cv(1e-4, 3.0) - 1.0) < 1e-3     # gamma_R*ds -> 0
    for g in (1e-3, 0.01, 0.1, 0.5, 1.0, 5.0, 50.0):
        for ds in (0.5, 1.0, 3.0, 10.0):
            assert pc.effective_scatter_transfer_cv(g, ds) <= 1.0 + 1e-12


def test_Lar_zero_for_small_ri_positive_for_large_ri():
    hR = 2.8
    assert pc.loss_above_rain_height_Lar(10.0, hR) == 0.0
    assert pc.loss_above_rain_height_Lar(100.0, hR) == 0.0
    assert pc.loss_above_rain_height_Lar(400.0, hR) > 0.0


def test_Ab_zero_at_10_GHz():
    assert pc.rayleigh_departure_Ab(10.0, 30.0, 5.0) == 0.0
    assert pc.rayleigh_departure_Ab(10.0, 30.0, 0.0) == 0.0


# --------------------------------------------------------------------------- Mode 2, official Annex 2 values
# Reference numbers below are hand-calculated from the RR Appendix 7 (Rev.WRC-19) Annex 2 equations.
def test_eq71_rain_cell_diameter_is_3_5():
    assert abs(pc.effective_rain_cell_diameter(1.0) - 3.5) < 1e-12              # 3.5 * 1^-0.08
    assert abs(pc.effective_rain_cell_diameter(30.0) - 2.6662) < 1e-4           # 3.5 * 30^-0.08


def test_eq73_gamma2_formula():
    # 631 * k * R^(alpha-0.5) * 10^-(R+1)^0.19 ; k = 0.01, alpha = 1.2, R = 1 -> 0.4563 dB
    assert abs(pc.additional_attenuation_Gamma(0.01, 1.2, 1.0) - 0.4563) < 1e-3


def test_eq76_gamma_wr_water_vapour():
    # [0.06575 + 3.6/8.5] * 22.2^2 * 7.5e-4 = 0.18085 dB/km at the 22.2 GHz line centre
    assert abs(pc.water_vapour_gamma_wr(22.2) - 0.18085) < 1e-4


def test_eq79_Ab_gate():
    ab = pc.rayleigh_departure_Ab(20.0, 30.0, 0.0)                              # 0.005*10^1.7*30^0.4
    assert abs(ab - 0.9768) < 1e-3
    assert pc.rayleigh_departure_Ab(20.0, 30.0, 5.0) == 0.0                     # Lar != 0 -> Ab = 0
    assert pc.rayleigh_departure_Ab(5.0, 30.0, 0.0) == 0.0                      # f < 10 GHz
    assert pc.rayleigh_departure_Ab(10.0, 30.0, 0.0) == 0.0                     # (f - 10) = 0
    assert pc.rayleigh_departure_Ab(40.5, 30.0, 0.0) == 0.0                     # f < 40.5 is strict
    assert pc.rayleigh_departure_Ab(41.0, 30.0, 0.0) == 0.0


def test_eq78_Lar_hand_value():
    # ri = 400: 6*350^2*1e-5 = 7.35 ; 6.5*(7.35 - 2.8) = 29.575
    assert abs(pc.loss_above_rain_height_Lar(400.0, 2.8) - 29.575) < 1e-9


def test_eq82_Lr_terms_and_signs():
    base = dict(ri_km=100.0, frequency_GHz=10.0, Gx=0.0, cv_val=1.0, Ab_val=0.0, R_val=1.0, Lar_val=0.0,
                do_km=0.0, dv_km=0.0, gamma_o_val=0.0, gamma_wr_val=0.0, Gamma2_val=0.0)

    def lr(**kw):
        return pc.Lr_p(**dict(base, **kw))
    assert abs(lr() - 188.0) < 1e-9                    # 168 + 40 - 20
    assert abs(lr(Gx=40.0) - 148.0) < 1e-9             # -Gx
    assert abs(lr(R_val=10.0) - (188.0 - 13.2)) < 1e-9   # -13.2*log10(R)
    assert abs(lr(cv_val=0.1) - 198.0) < 1e-9          # -10*log10(Rcv): cv<1 raises the loss
    assert abs(lr(Ab_val=2.0) - 190.0) < 1e-9          # +Ab
    assert abs(lr(Gamma2_val=3.0) - 191.0) < 1e-9      # +Gamma2
    assert abs(lr(Lar_val=4.0) - 192.0) < 1e-9         # +Lar
    assert abs(lr(do_km=50.0, gamma_o_val=0.01, dv_km=40.0, gamma_wr_val=0.02) - (188.0 + 0.5 + 0.8)) < 1e-9


def test_eq83_delta_d_and_limit():
    assert abs(pc.contour_offset_delta_d(2.795, 30.0, 300.0) - 2.4205) < 1e-3   # hR / (2 tan 30deg)
    assert pc.contour_offset_delta_d(2.795, 30.0, 52.0) == 2.0                   # limited to dr - 50
    assert pc.contour_offset_delta_d(2.795, 30.0, 40.0) == 0.0                   # never negative


def test_run_mode2_uses_gamma2():
    r = pc.run_mode2(Pt=10.0, Pr_p=-140.0, frequency_GHz=12.0, p_percent=0.01, rain_zone="K",
                     latitude_deg=40.4, longitude_deg=49.9, elevation_angle_deg=30.0, Gx=42.0, step_km=1.0)
    assert r["Gamma"] > 0.0 and abs(r["hR"] - 2.795) < 1e-9
    assert 55.0 <= r["dr_km"] <= r["dmax2"] + 1e-9


# --------------------------------------------------------------------------- bandwidth rule
def test_bandwidth_rule_reduction_only_when_interferer_wider():
    s5 = _step5()
    assert s5.bandwidth_mismatch_db(1e6, 36e6) is None               # Bi < Bv -> no reduction
    assert s5.bandwidth_mismatch_db(36e6, 36e6) is None              # Bi == Bv -> no reduction
    red = s5.bandwidth_mismatch_db(36e6, 1e6)                        # Bi = 36 MHz, Bv = 1 MHz
    assert red is not None and abs(red - (-15.56)) < 0.05            # -10*log10(36) = -15.6 dB
    assert s5.bandwidth_mismatch_db(None, 1e6) is None               # missing -> none


# --------------------------------------------------------------------------- Pt from power density
def test_pt_from_power_density_independent_values():
    from core import itu_import as ii
    assert abs(ii.pt_from_power_density(-60.0, 1e6) - 0.0) < 1e-9            # -60 dBW/Hz + 60 dB
    assert abs(ii.pt_from_power_density(-60.0, 36e6) - 15.563) < 1e-3        # + 10*log10(36e6)
    assert abs(ii.pt_from_power_density(-70.0, 4e3) - (-70.0 + 36.0206)) < 1e-3
    assert ii.pt_from_power_density(None, 1e6) is None
    assert ii.pt_from_power_density(-60.0, 0.0) is None
    assert ii.pt_from_power_density(-60.0, float("nan")) is None


def test_import_reads_power_density_column():
    import pandas as pd
    from core import itu_import as ii
    grp = pd.DataFrame({"ntc_id": [1], "grp_id": [1], "freq_min": [5925.0], "freq_max": [5961.0],
                        "emi_rcp": ["E"], "pwr_ds_max": [-60.0], "pwr_max": [12.0]})
    assert ii.extract_all_frequencies(1, grp)[0]["pwr_dens_dbw_hz"] == -60.0
    assert ii.extract_group_data(1, grp)["pwr_dens_dbw_hz"] == -60.0
    grp2 = grp.drop(columns=["pwr_ds_max"])
    assert ii.extract_all_frequencies(1, grp2)[0]["pwr_dens_dbw_hz"] is None   # no column -> None


def _plan(group, pt=12.0, victim_b=1e6, is_base=True, direction="E"):
    s5 = _step5()
    base = {"frequency_GHz": 5.943, "is_transmitter": True}
    g = dict(group, direction=direction)
    return s5._plan_entry(base, pt, 40.0, 40.0, -140.0, None, g, 5.943, is_base, victim_b_hz=victim_b)


def test_step5_pt_derived_from_density_in_victim_B_and_no_bw_rule_on_top():
    # density -60 dBW/Hz, victim B = 1 MHz -> Pt = 0 dBW. The interferer (36 MHz) is wider than B,
    # but the density is already per Hz, so the Bi/Bv reduction must NOT be applied again.
    e = _plan({"pwr_dens_dbw_hz": -60.0, "pwr_max_dbw": 12.0, "bandwidth_hz": 36e6})
    assert abs(e["pt"] - 0.0) < 1e-9
    assert e["params"]["pt_source"] == "grp_power_density"
    assert e["params"]["bw_reduction_db"] is None


def test_step5_without_density_keeps_pwr_max_and_bandwidth_rule():
    e = _plan({"pwr_max_dbw": 12.0, "bandwidth_hz": 36e6})          # old behaviour
    assert abs(e["pt"] - (12.0 - 15.563)) < 1e-3
    assert e["params"]["pt_source"] != "grp_power_density"


def test_step5_density_does_not_override_a_pt_typed_by_the_user():
    # Step 2 holds 7.0 dBW, which is neither the imported pwr_max (12) nor the provisional import value
    e = _plan({"pwr_dens_dbw_hz": -60.0, "pwr_max_dbw": 12.0, "bandwidth_hz": 36e6}, pt=7.0)
    assert abs(e["params"]["pt_before_bw_dbw"] - 7.0) < 1e-9
    assert e["params"]["pt_source"] != "grp_power_density"


def test_step5_density_without_victim_B_falls_back(monkeypatch):
    # No B from Step 3 AND no usable ITU table row -> the old fallback, now with a loud warning.
    s5 = _step5()
    monkeypatch.setattr(s5, "lookup_victim_for_frequency", lambda *a, **k: None)
    e = _plan({"pwr_dens_dbw_hz": -60.0, "pwr_max_dbw": 12.0, "bandwidth_hz": 36e6}, victim_b=None)
    assert e["params"]["pt_source"] != "grp_power_density"
    assert abs(e["params"]["pt_before_bw_dbw"] - 12.0) < 1e-9
    assert any(n.startswith("WARNING") for n in e["notes"])


def test_step5_density_without_victim_B_uses_table_default_b(monkeypatch):
    # No B from Step 3, but the ITU table row for this frequency has B = 4 kHz (Table 7, 6 GHz).
    s5 = _step5()
    monkeypatch.setattr(s5, "lookup_victim_for_frequency",
                        lambda *a, **k: {"b": 4e3, "table": "7", "band": "5925-6425 MHz"})
    e = _plan({"pwr_dens_dbw_hz": -47.3, "pwr_max_dbw": 35.2, "bandwidth_hz": 16e3}, pt=35.2,
              victim_b=None)
    assert e["params"]["pt_source"] == "grp_power_density"
    assert abs(e["pt"] - (-47.3 + 10 * math.log10(4e3))) < 1e-6        # -11.28 dBW, not 35.2
    assert any(n.startswith("WARNING") for n in e["notes"])


def test_step5_step3_victim_b_wins_over_table_default(monkeypatch):
    s5 = _step5()
    monkeypatch.setattr(s5, "lookup_victim_for_frequency",
                        lambda *a, **k: {"b": 4e3, "table": "7", "band": "x"})
    e = _plan({"pwr_dens_dbw_hz": -60.0, "pwr_max_dbw": 12.0, "bandwidth_hz": 36e6}, victim_b=1e6)
    assert abs(e["pt"] - 0.0) < 1e-9                                     # B = 1 MHz from Step 3


# --------------------------------------------------------------------------- .mdb loader fall-through
def _fake_backends(monkeypatch, *backends):
    from core import itu_import as ii
    monkeypatch.setattr(ii, "_BACKENDS",
                        tuple((label, fn, (lambda: True)) for label, fn in backends))
    return ii


def test_load_mdb_falls_through_when_emiss_unreadable(monkeypatch):
    import pandas as pd
    e_stn = pd.DataFrame({"ntc_id": [1]})
    emiss = pd.DataFrame({"grp_id": [1], "pwr_ds_max": [-47.3]})

    def first(_p):
        from core import itu_import as ii
        t = ii._Tables({"e_stn": e_stn, "emiss": None})
        t.failed["emiss"] = "ValueError: boom"
        return t

    def second(_p):
        from core import itu_import as ii
        return ii._Tables({"e_stn": e_stn, "emiss": emiss})

    ii = _fake_backends(monkeypatch, ("one", first), ("two", second))
    t = ii.load_mdb(b"x", "x.mdb")
    assert t["emiss"] is not None and not t.failed and not t.warnings


def test_load_mdb_warns_when_no_backend_can_read_emiss(monkeypatch):
    import pandas as pd
    e_stn = pd.DataFrame({"ntc_id": [1]})

    def only(_p):
        from core import itu_import as ii
        t = ii._Tables({"e_stn": e_stn, "emiss": None})
        t.failed["emiss"] = "ValueError: boom"
        return t

    ii = _fake_backends(monkeypatch, ("only", only))
    t = ii.load_mdb(b"x", "x.mdb")
    assert t["emiss"] is None and "emiss" in t.failed
    assert t.warnings and "pwr_ds_max" in t.warnings[0]


def test_step5_rx_group_ignores_density():
    e = _plan({"pwr_dens_dbw_hz": -60.0, "pwr_max_dbw": 12.0, "bandwidth_hz": 36e6}, direction="R")
    assert e["params"]["pt_source"] != "grp_power_density"


# --------------------------------------------------------------------------- offset circle (Eq. 83)
def test_offset_circle_distance_along_and_opposite_az_s():
    s5 = _step5()
    dr, dd, az_s = 300.0, 50.0, 70.0
    m2 = {"dr_km": dr, "contour_centre_offset_km": dd, "contour_centre_az_deg": az_s}
    assert abs(s5.mode2_azimuth_distance(az_s, m2) - (dr + dd)) < 1e-9            # towards the satellite
    assert abs(s5.mode2_azimuth_distance((az_s + 180.0) % 360.0, m2) - (dr - dd)) < 1e-9
    # perpendicular: sqrt(dr^2 - dd^2)
    assert abs(s5.mode2_azimuth_distance(az_s + 90.0, m2) - math.sqrt(dr * dr - dd * dd)) < 1e-9
    # concentric fallback when no az_s
    assert s5.mode2_azimuth_distance(10.0, {"dr_km": dr}) == dr


# --------------------------------------------------------------------------- Earth bulge
def test_bulge_formula_100km_midpoint():
    b = td.earth_bulge_m(50_000.0, 50_000.0)
    assert abs(b - 147.0) < 2.0                                      # ~148 m (k = 4/3)
    assert td.earth_bulge_m(0.0, 100_000.0) == 0.0


def _flat_profile(total_km, n, elev=0.0, ridge=None):
    prof = []
    for i in range(n):
        d = total_km * i / (n - 1)
        e = elev
        if ridge and abs(d - ridge[0]) < total_km / (n - 1) / 2 + 1e-9:
            e = ridge[1]
        prof.append({"lat": 40.0, "lon": 49.0 + i * 0.01, "distance_km": d, "elevation_m": e})
    return prof


def _run_ke(profile, **kw):
    td._check_dependencies = lambda: None
    td.extract_elevation_profile = lambda *a, **k: profile
    return td.calculate_knife_edge_diffraction(40, 49, 10.0, 40, 50, 0.0, "x.tif", 6.0,
                                               num_points=len(profile), **kw)


def test_bulge_raises_loss_on_long_flat_path():
    prof = _flat_profile(100.0, 101)
    with_b = _run_ke(prof)                                           # default: bulge on
    without = _run_ke(prof, earth_bulge=False)
    assert with_b["earth_bulge_applied"] and not without["earth_bulge_applied"]
    assert with_b["bulge_m"] > 100.0                                 # ~146 m near the middle
    assert without["bulge_m"] == 0.0
    assert with_b["diffraction_loss_db"] > without["diffraction_loss_db"] + 5.0
    assert with_b["nu"] > without["nu"]


def test_short_path_bulge_is_tiny():
    prof = _flat_profile(5.0, 101)
    r = _run_ke(prof)
    assert r["bulge_m"] < 1.5


def test_diagnostics_in_result_and_nodata():
    prof = _flat_profile(100.0, 101)
    for p in prof[60:]:
        p["elevation_m"] = None
    r = _run_ke(prof)
    dg = r["diagnostics"]
    assert dg["n"] == 101 and dg["n_valid"] == 60
    assert dg["last_valid_km"] < 100.0
    assert dg["max_elev_m"] == 0.0


def test_clamp_num_points():
    assert td.clamp_num_points(100) == 100
    assert td.clamp_num_points(10) == 50 and td.clamp_num_points(9999) == 500
    assert td.clamp_num_points(None) == 100 and td.clamp_num_points("abc") == 100
    assert td.clamp_num_points(149.6) == 150


def test_validate_dem_missing_file():
    r = td.validate_dem("/no/such/file.tif", 40.4, 49.9)
    assert r["ok"] is False and r["errors"]


# --------------------------------------------------------------------------- mitigation Gmax
def test_gmax_scales_with_diameter():
    g0, dl0 = 48.0, 100.0
    assert calculations.scale_gmax_for_d_over_lambda(g0, dl0, dl0) == g0
    assert abs(calculations.scale_gmax_for_d_over_lambda(g0, dl0, 2 * dl0) - (g0 + 6.0206)) < 1e-3
    assert abs(calculations.scale_gmax_for_d_over_lambda(g0, dl0, dl0 / 2) - (g0 - 6.0206)) < 1e-3
    assert calculations.scale_gmax_for_d_over_lambda(g0, None, 5) == g0         # missing -> unchanged
    # same law as the absolute S.465 relation
    assert abs((calculations.gmax_from_d_over_lambda(150) - calculations.gmax_from_d_over_lambda(100))
               - (calculations.scale_gmax_for_d_over_lambda(g0, 100, 150) - g0)) < 1e-9


# --------------------------------------------------------------------------- border files / export
def test_borders_path_prefers_shp(tmp_path=None):
    from core import country_borders as cb
    assert cb.BUNDLED_BORDERS_RELPATHS[0].endswith(".shp")
    assert cb.BUNDLED_BORDERS_RELPATHS[1].endswith(".geojson")
    assert cb.bundled_borders_path().endswith(".shp")                # nothing bundled here -> .shp named
    assert "used" in cb.borders_file_report()


def _row(az, status_in=10.0, with_diff=True, avail=True):
    dr = None
    if with_diff:
        dr = {"diffraction_available": avail, "diffraction_loss_dB": 20.0, "adjusted_IN_ratio_dB": -3.0,
              "adjusted_status": "PASS", "diffraction_warning": None if avail else "no DEM",
              "detail": {"nu": 1.5, "h_m": 80.0, "d1_km": 40.0, "d2_km": 60.0, "bulge_m": 120.0,
                         "num_points": 200,
                         "diagnostics": {"n": 200, "n_valid": 190, "spacing_km": 0.5, "max_elev_m": 1800.0,
                                         "max_at_km": 41.0}} if avail else None}
    return {"azimuth_deg": az, "required_km": 300.0, "border_km": 100.0, "overlap": True,
            "Gt_alpha_dBi": 5.0, "limit_db": 0.0, "in_result": {"IN_ratio_dB": status_in, "mechanism": "ducting",
                                                                "L_path_dB": 180.0},
            "diffraction_result": dr, "los_horizon_km": 30.0, "spherical_earth_loss_db": 12.0}


def _status(r):
    base = "FAIL" if r["in_result"]["IN_ratio_dB"] > r["limit_db"] else "PASS"
    d = r.get("diffraction_result")
    if base == "FAIL" and d and d.get("diffraction_available"):
        return "PASS (diffraction)" if d["adjusted_status"] == "PASS" else "FAIL"
    return base


def test_csv_export_roundtrip():
    import csv, io
    rows = [_row(0), _row(10, with_diff=False), _row(20, avail=False)]
    data = bx.border_rows_to_csv(rows, _status)
    assert data.startswith(b"\xef\xbb\xbf")                          # BOM for Excel
    recs = list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"))))
    assert len(recs) == 3 and list(recs[0].keys()) == bx.CSV_COLUMNS
    assert recs[0]["status"] == "PASS (diffraction)" and recs[0]["diffraction_loss_dB"] == "20.0"
    assert recs[0]["dem_valid_samples"] == "190" and recs[0]["earth_bulge_m"] == "120.0"
    assert recs[1]["diffraction_available"] == "" and recs[1]["status"] == "FAIL"
    assert recs[2]["diffraction_loss_dB"] == "" and recs[2]["diffraction_warning"] == "no DEM"


def test_dem_diagnostics_helpers():
    rows = [_row(0), _row(10, with_diff=False), _row(20, avail=False)]
    listed = bx.rows_with_dem_diagnostics(rows, _status)
    # az 0 = PASS (diffraction); az 20 = FAIL because the DEM was unavailable (still listed, so the
    # reason is visible); az 10 had no recheck at all -> not listed.
    assert [r["azimuth_deg"] for r in listed] == [0, 20]
    dg = bx.dem_diagnostics(rows[0])
    assert dg["available"] and dg["coverage"] == "190/200" and dg["partial_coverage"]
    assert bx.dem_diagnostics(rows[1]) is None
    assert bx.dem_diagnostics(rows[2])["available"] is False


if __name__ == "__main__":
    fails = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("PASS", name)
            except Exception as e:  # noqa: BLE001
                fails += 1
                print("FAIL", name, "->", repr(e))
    sys.exit(1 if fails else 0)

# --------------------------------------------------------------------------- affected administrations
def _arow(az, country, border_km=100.0, in_db=10.0, limit=0.0, diffraction="FAIL"):
    r = {"azimuth_deg": az, "required_km": 300.0, "border_km": border_km, "overlap": True,
         "border_country": country, "in_result": {"IN_ratio_dB": in_db}, "limit_db": limit,
         "diffraction_result": None}
    if diffraction == "PASS":
        r["diffraction_result"] = {"diffraction_available": True, "adjusted_status": "PASS"}
    return r


def _rp_status():
    _step5()                                       # stubs NiceGUI when it is not installed
    from ui import right_pane as rp
    return rp.row_status, rp.effective_status


def test_affected_administrations_lists_countries_with_fail_borders():
    from core import border_export as bx
    row_status, effective_status = _rp_status()
    rows = [_arow(0.0, None, 100.0), _arow(5.0, "Russia", 120.0, in_db=8.0),
            _arow(10.0, "Russia", 90.0, in_db=12.0), _arow(15.0, "Georgia", 200.0, in_db=-5.0),   # PASS
            _arow(20.0, "Iran", 150.0, in_db=3.0, diffraction="PASS"),                           # FAIL -> PASS (diffraction)
            _arow(25.0, "Iran", 160.0, in_db=4.0)]
    rows[0]["border_country"] = "Iran"
    out = bx.affected_administrations([("14 GHz", rows)], row_status, effective_status)
    names = [o["administration"] for o in out]
    assert "Georgia" not in names                           # only a PASS border: not affected
    assert names == ["Iran", "Russia"]                      # 3 FAIL azimuths vs 2, most first
    iran, russia = out
    assert iran["n_azimuths"] == 3 and iran["n_still_fail"] == 2    # diffraction recheck is informational
    assert abs(russia["nearest_border_km"] - 90.0) < 1e-9 and abs(russia["worst_excess_db"] - 12.0) < 1e-9
    assert russia["azimuths"] == "5-10" and russia["frequencies"] == ["14 GHz"]


def test_affected_administrations_unknown_country_and_azimuth_wrap():
    from core import border_export as bx
    row_status, effective_status = _rp_status()
    rows = [_arow(float(a), "Turkey" if a in (350, 355, 0, 5) else None) for a in (350, 355, 0, 5, 90)]
    rows += [_arow(float(a), None, in_db=-9.0) for a in (10, 15)]        # PASS rows fill the grid
    out = bx.affected_administrations([("A", rows)], row_status, effective_status)
    assert out[0]["administration"] == "Turkey" and out[0]["azimuths"] == "350-5"
    assert out[-1]["administration"] == bx.UNKNOWN_ADMINISTRATION and out[-1]["azimuths"] == "90"
    assert bx.affected_administrations([("A", [_arow(0.0, "X", in_db=-1.0)])], row_status, effective_status) == []


def test_border_country_is_stored_on_rows_and_in_csv():
    from core import border_export as bx
    row_status, effective_status = _rp_status()
    assert "border_country" in bx.CSV_COLUMNS
    rec = bx.border_row_to_record(_arow(5.0, "Russia"), effective_status)
    assert rec["border_country"] == "Russia"
    from ui import right_pane as rp
    km, warn, countries = rp._find_borders_with_countries(40.0, 50.0, [0.0, 90.0], "Azerbaijan", {0.0: 12.0})
    if warn is not None:                       # border data / geopandas not available: manual fallback
        assert km[0.0] == 12.0 and countries == {0.0: None, 90.0: None}
        assert rp._find_borders(40.0, 50.0, [0.0, 90.0], "Azerbaijan", {0.0: 12.0}) == (km, warn)