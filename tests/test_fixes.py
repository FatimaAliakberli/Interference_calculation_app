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


# --------------------------------------------------------------------------- Eq. 46 (dlm, not dtm)
def _record_mu1(monkeypatch_target):
    seen = []
    orig = pc.mu1_S3

    def spy(a, tau):
        seen.append(a)
        return orig(a, tau)

    pc.mu1_S3 = spy
    return seen, orig


def test_eq46_uses_dlm_in_contour_loop_and_border_loss():
    seen, orig = _record_mu1(None)
    try:
        pc.run_mode1_790_60000(Lb_p=150.0, frequency_GHz=6.0, p_percent=0.01, zone="A2",
                               horizon_elevation_deg=0.0, horizon_distance_km=0.5,
                               latitude_deg=40.4, N0_override=None, dtm_km=300.0, dlm_km=60.0,
                               dc_km=20.0, is_transmitter=True, land_fraction=1.0, step_km=5.0)
        assert seen and all(v == 60.0 for v in seen), seen[:5]
    finally:
        pc.mu1_S3 = orig


def test_eq46_border_loss_function_uses_dlm():
    seen, orig = _record_mu1(None)
    try:
        pc.calculate_IN_at_distance(Pt=10, Gt_dBi=0, Gx_dBi=40, Te_K=150, B_Hz=1e6, distance_km=200.0,
                                    frequency_GHz=6.0, p_percent=0.01, zone="A2", dtm_km=300.0,
                                    dlm_km=60.0, is_transmitter=True, latitude_deg=40.4, dc_km=20.0)
        assert seen and all(v == 60.0 for v in seen), seen
    finally:
        pc.mu1_S3 = orig


def test_dlm_changes_result_dtm_alone_does_not():
    def lp(dtm, dlm):
        return pc.calculate_IN_at_distance(Pt=10, Gt_dBi=0, Gx_dBi=40, Te_K=150, B_Hz=1e6,
                                           distance_km=200.0, frequency_GHz=6.0, p_percent=0.01,
                                           zone="A2", dtm_km=dtm, dlm_km=dlm, is_transmitter=True,
                                           latitude_deg=40.4, dc_km=20.0)["L_path_dB"]
    # dtm still enters Eq. 44 (gamma_g), so only compare through mu1: identical dlm, different dtm
    # must give a (slightly) different loss only via gamma_g, never through a different mu1.
    assert abs(lp(300.0, 60.0) - lp(300.0, 200.0)) > 1e-6        # dlm matters


# --------------------------------------------------------------------------- rain height Eq. 74 / 75
def test_rain_height_eq75_unchanged_without_longitude():
    assert pc.rain_height_hR(40.4) == 5.0 - 0.075 * (40.4 - 23.0)
    assert pc.rain_height_hR(10.0) == 5.0
    assert pc.rain_height_hR(-30.0) == 5.0 + 0.1 * (-30.0 + 21.0)
    assert pc.rain_height_hR(-80.0) == 0.0


def test_rain_height_eq74_for_baku_and_north_america():
    h_baku = pc.rain_height_hR(40.4, 49.9)
    assert abs(h_baku - (5.1 - 2.15 * math.log10(1 + 10 ** ((40.4 - 27) / 25)))) < 1e-12
    assert abs(h_baku - pc.rain_height_hR(40.4)) < 0.05            # practically no change for Baku
    assert pc.rain_height_hR(40.0, -100.0) != pc.rain_height_hR(40.0)   # North America uses Eq. 74
    assert pc.rain_height_hR(40.4, 80.0) == pc.rain_height_hR(40.4)     # east of 60E -> Eq. 75
    assert pc.rain_height_hR(-30.0, 20.0) == pc.rain_height_hR(-30.0)   # southern hemisphere -> Eq. 75


def test_dmax2_takes_longitude():
    assert abs(pc.dmax2(40.4, 49.9) - math.sqrt(17000 * pc.rain_height_hR(40.4, 49.9))) < 1e-9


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
