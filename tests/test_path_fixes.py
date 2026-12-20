"""Tests for: per-direction dc, the 100 m altitude rule for zone A1 land, Caspian cold sea (Zone B)."""
import json
import math
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import path_composition as pcm            # noqa: E402
from core import propagation_calculator as pc       # noqa: E402
from core import water_levels as wl                 # noqa: E402

# Synthetic world: one land block, lon 44..50.5, lat 36.5..44. Its east edge (lon 50.5) is a
# "Caspian" coast - the water east of it lies inside the Caspian box (lon 46..55.5).
LAND = [[44.0, 36.5], [50.5, 36.5], [50.5, 44.0], [44.0, 44.0], [44.0, 36.5]]
KM_PER_DEG_LON_40 = 85.4


def _setup(tmp_path):
    land = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {}, "geometry": {"type": "Polygon", "coordinates": [LAND]}}]}
    coast = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {}, "geometry": {"type": "LineString", "coordinates": LAND}}]}
    lp, cp = tmp_path / "land.geojson", tmp_path / "coast.geojson"
    lp.write_text(json.dumps(land))
    cp.write_text(json.dumps(coast))
    pcm.set_data_paths(land=str(lp), coast=str(cp))


def _run(az, length, lon=50.0, lat=40.0, **kw):
    return pcm.calculate_path_params_by_azimuth(lat, lon, [az], length, **kw)[float(az)]


def test_dc_is_measured_in_the_direction_of_the_path(tmp_path):
    _setup(tmp_path)
    east = _run(90, 200)
    west = _run(270, 100)
    expected_east = 0.5 * KM_PER_DEG_LON_40
    assert abs(east["dc"] - expected_east) < 2.0              # to the coast it points at
    assert abs(west["dc"] - 100.0) < 1.5                       # never reaches water: path length
    assert abs(west["dc_nearest"] - expected_east) < 2.0       # old any-direction value kept for info
    assert east["dc"] != west["dc"]


def test_dc_is_zero_when_start_is_at_sea(tmp_path):
    _setup(tmp_path)
    assert _run(90, 100, lon=51.5)["dc"] == 0.0


def test_a1_altitude_rule_makes_high_coastal_land_inland(tmp_path):
    _setup(tmp_path)
    kw = dict(inland_threshold_km=300.0)                       # everything is "near the coast"
    no_dem = _run(270, 100, **kw)
    assert no_dem["dlm"] == 0.0 and no_dem["alt_rule"].startswith("distance only")

    # 50 m east of lon 49.5, 150 m west of it -> only the high part is inland
    elev = lambda lons, lats: np.where(np.asarray(lons) < 49.5, 150.0, 50.0)
    with_dem = _run(270, 100, elevation_fn=elev, **kw)
    assert with_dem["alt_rule"] == "DEM"
    assert 54.0 < with_dem["dlm"] < 60.0                       # 100 km - ~42.7 km of low land


def test_a1_altitude_is_relative_to_the_caspian_level(tmp_path):
    _setup(tmp_path)
    kw = dict(inland_threshold_km=300.0)
    # 75 m a.m.s.l. is only 47 m above 0 m sea level but 103 m above the Caspian (-28 m) -> inland
    high = _run(270, 60, elevation_fn=lambda lo, la: np.full(len(lo), 75.0), **kw)
    assert high["dlm"] > 55.0
    # 70 m a.m.s.l. = 98 m above the Caspian -> still coastal
    low = _run(270, 60, elevation_fn=lambda lo, la: np.full(len(lo), 70.0), **kw)
    assert low["dlm"] == 0.0


def test_unknown_elevation_falls_back_to_the_distance_rule(tmp_path):
    _setup(tmp_path)
    res = _run(270, 60, elevation_fn=lambda lo, la: np.full(len(lo), np.nan), inland_threshold_km=300.0)
    assert res["dlm"] == 0.0


def test_missing_dem_file_is_reported_not_silent(tmp_path):
    _setup(tmp_path)
    res = _run(270, 60, dem_path=str(tmp_path / "nope.tif"), inland_threshold_km=300.0)
    assert res["alt_rule"].startswith("distance only (DEM not found")


def test_sea_zone_caspian_is_cold(tmp_path):
    _setup(tmp_path)
    assert _run(90, 200)["sea_zone"] == "B"                    # all water is Caspian, north of 30 N
    assert _run(270, 100)["sea_zone"] is None                  # no water on the path
    # water west of the block is outside the Caspian box -> not cold-Caspian
    assert _run(270, 100, lon=44.5)["sea_zone"] is None


def test_caspian_cold_mask_respects_30_north():
    lons = np.array([50.0, 50.0, 40.0])
    lats = np.array([40.0, 29.0, 40.0])
    assert caspian(lons, lats).tolist() == [True, False, False]


def caspian(lons, lats):
    return wl.caspian_cold_mask(lons, lats)


def test_cold_sea_formula_used_when_sea_zone_is_B():
    f, p, d = 0.3, 10.0, 150.0
    base = pc.predicted_path_loss(f, p, d, 0.0, "A1", 0.0)
    cold = pc.predicted_path_loss(f, p, d, 0.0, "A1", 0.0, "B")
    assert math.isclose(base["Lbs_p"], pc.Lbs_p(f, p, d, 0.0, "C"))
    assert math.isclose(cold["Lbs_p"], pc.Lbs_p(f, p, d, 0.0, "B"))
    assert cold["Lbs_p"] != base["Lbs_p"]


def test_run_mode1_100_790_accepts_sea_zone():
    args = (170.0, 0.3, 10.0, "A1", 0.0, 0.5, 40.4, None, 0.0, 0.0, 0.0, True, 0.0, 1.0)
    warm = pc.run_mode1_100_790(*args)
    cold = pc.run_mode1_100_790(*args, sea_zone="B")
    assert cold["sea_zone_used"] == "B" and warm["sea_zone_used"] == "A1"
    assert cold["required_distance_km"] != warm["required_distance_km"]