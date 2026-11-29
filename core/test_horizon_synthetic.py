#!/usr/bin/env python3
"""
KNOWN-ANSWER TESTS for core/horizon_core.py  (your real file, run against synthetic terrain).

Each case builds a tiny fake DEM where the correct horizon angle is known analytically, runs the
ORIGINAL calculate_horizon_in_direction(), and prints PASS / FAIL / INFO with an explanation.
A second column shows what horizon_v2.py returns, so you can see which behaviour you prefer.

Run:   python test_horizon_synthetic.py [--project /path/to/project_root]
No rasterio needed. pyproj is used if present, otherwise a spherical fallback (differences < 0.01 deg).
"""
import argparse
import importlib
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

def _import_local(name):
    """Import a sibling module whether the script is run from its own folder (python script.py)
    or from the project root (python -m core.script / core.<name> package layout).
    Only a genuinely missing sibling gets the friendly message; any other import error is shown as is."""
    import importlib
    for modname in (name, "core." + name):
        try:
            return importlib.import_module(modname)
        except ModuleNotFoundError as ex:
            if ex.name not in (name, "core", modname):
                raise                      # e.g. numpy missing INSIDE the module: show the real error
    sys.exit("Cannot import %s.py (looked in: %s). Keep hz_common.py and horizon_v2.py in the same folder as this script."
             % (name, HERE))

H = _import_local('hz_common')
V2 = _import_local('horizon_v2')

ap = argparse.ArgumentParser()
ap.add_argument("--project", default=None)
args = ap.parse_args()
ROOT = args.project or H.find_project(HERE)
sys.path.insert(0, ROOT)
stubbed = H.install_rasterio_stub()
hc = importlib.import_module("core.horizon_core")

geod, real_geod = H.get_geod()
LAT, LON = 40.4093, 49.8671                              # Baku
print(f"project: {ROOT}\nrasterio stub: {stubbed} | pyproj geodesic: {real_geod}\n")

results = []


def report(name, verdict, old, new, note):
    results.append(verdict)
    print(f"[{verdict:4}] {name}")
    print(f"        original horizon_core : {old}")
    print(f"        horizon_v2 reference  : {new}")
    print(f"        {note}\n")


def fmt(a, d):
    return "n/a" if a is None else f"{a:7.3f} deg @ {d:.1f} km"


def run_old(src, alt, az, max_km, step):
    return hc.calculate_horizon_in_direction(src, LAT, LON, alt, az, geod, max_km, step)


def run_new(src, alt, az, max_km, step, k=None):
    r = V2.horizon_in_direction(src, geod, LAT, LON, alt, az, max_km, step, k_factor=k)
    a = r["elevation_curved"] if k else r["elevation_angle"]
    return a, r["distance_km"], r["status"], r["counts"]


# ---------------------------------------------------------------- A flat land
dem = H.make_flat_dem(LAT, LON, value=100.0)
a, d = run_old(dem, 100.0, 45, 40, 1.0)
n = run_new(dem, 100.0, 45, 40, 1.0)
report("A  flat land (station and terrain 100 m)", "PASS" if abs(a) < 1e-6 else "FAIL", fmt(a, d), fmt(n[0], n[1]),
       "Expected 0.000 deg. Confirms the basic atan2 and the geodesic stepping are sane.")

# ---------------------------------------------------------------- B ridge geometry vs radius
dem = H.make_flat_dem(LAT, LON, half_deg=1.6, value=100.0)
dlat60, _ = H.km_to_deg(60, LAT)
dlat58, _ = H.km_to_deg(58, LAT)
dem.paint(lambda LO, LA: (LA > LAT + dlat58) & (LA < LAT + dlat60 + 0.01), 3100.0)   # 3000 m wall 58-60+ km north
exp = math.degrees(math.atan2(3000.0, 58000.0))
a40, d40 = run_old(dem, 100.0, 0, 40, 1.0)
a100, d100 = run_old(dem, 100.0, 0, 100, 1.0)
n100 = run_new(dem, 100.0, 0, 100, 1.0)
ncv = run_new(dem, 100.0, 0, 100, 1.0, k=4 / 3)
report("B  3000 m ridge 58 km north - search radius effect", "FAIL" if abs(a40) < 1e-6 else "PASS",
       f"r=40km: {fmt(a40, d40)}  |  r=100km: {fmt(a100, d100)}", f"flat {fmt(n100[0], n100[1])} | curved k=4/3 {fmt(ncv[0], ncv[1])}",
       f"Analytic flat-earth angle at 58 km = {exp:.3f} deg. The grid builder's DEFAULT radius is 40 km, so a ridge beyond it is "
       "invisible (FAIL = silently missed at r=40). Check max_distance_km stored in YOUR database. Curvature lowers the angle by ~0.1-0.2 deg.")

# ---------------------------------------------------------------- C sea as nodata (east side)
dem = H.make_flat_dem(LAT, LON, half_deg=1.6, value=100.0, nodata=-32768.0)
_, dlon0 = H.km_to_deg(0.3, LAT)
dem.paint(lambda LO, LA: LO > LON + dlon0, -32768.0)         # everything east of the station = declared nodata (sea)
a, d = run_old(dem, 100.0, 90, 40, 1.0)
n = run_new(dem, 100.0, 90, 40, 1.0)
bad = (a <= -89.0)
report("C  sea east of station stored as DECLARED nodata", "FAIL" if bad else "PASS", fmt(a, d),
       f"{n[2]} (angle None)  counts={ {k: v for k, v in n[3].items() if v} }",
       "If FAIL: the original returns the (-90, 0) sentinel. Step 5 / Step 8 then feed eps_h=-90 to Annex 1 "
       "(A2 -> -758 dB, Ah -> -10 dB, contour -> dmax1). v2 returns None so the caller can decide.")

# ---------------------------------------------------------------- D UNDECLARED nodata code
dem = H.make_flat_dem(LAT, LON, half_deg=1.6, value=100.0, nodata=None)
dem.paint(lambda LO, LA: LO > LON + dlon0, -32768.0)
a, d = run_old(dem, 100.0, 90, 40, 1.0)
n = run_new(dem, 100.0, 90, 40, 1.0)
report("D  sea stored as -32768 but nodata NOT declared in the file", "FAIL" if a < -5 else "PASS", fmt(a, d),
       f"{n[2]}, suspicious samples={n[3]['suspicious']}",
       "If FAIL: the original reads -32768 m as real terrain and returns a meaningless strongly negative angle "
       "(it equals atan(32.9 km / search radius), so it CHANGES with the radius). It is not exactly -90, so a '== -90' "
       "filter would not catch it. v2 counts these as 'suspicious' and drops them.")

# ---------------------------------------------------------------- E sea = 0 m, city below sea level
dem = H.make_flat_dem(LAT, LON, half_deg=1.6, value=0.0, nodata=None)   # DEM stores water as 0 m
a, d = run_old(dem, -28.0, 90, 40, 1.0)
n = run_new(dem, -28.0, 90, 40, 1.0)
nc = run_new(dem, -28.0, 90, 40, 1.0, k=4 / 3)
report("E  Baku station -28 m, Caspian stored as 0 m", "FAIL" if a > 0.5 else "PASS", fmt(a, d),
       f"flat {fmt(n[0], n[1])} | curved {fmt(nc[0], nc[1])}",
       "If FAIL: phantom shielding: 'sea' is 28 m ABOVE the station, so the 1 km sample gives about +1.6 deg and the "
       "model applies positive site shielding Ah on open water. Compare the station altitude in your DB with the value your DEM "
       "returns over the Caspian (dem_probe.py prints both).")

# ---------------------------------------------------------------- F azimuth convention
dem = H.make_flat_dem(LAT, LON, half_deg=1.6, value=100.0)
feats = {0: ("N", 0, 1), 90: ("E", 1, 0), 180: ("S", 0, -1), 270: ("W", -1, 0)}
dlat10, dlon10 = H.km_to_deg(10, LAT)
for az_, (nm, sx, sy) in feats.items():
    cx, cy = LON + sx * dlon10, LAT + sy * dlat10
    dem.paint(lambda LO, LA, cx=cx, cy=cy: (abs(LO - cx) < 0.02) & (abs(LA - cy) < 0.02), 1100.0)
vals = {az_: run_old(dem, 100.0, az_, 40, 1.0) for az_ in (0, 45, 90, 135, 180, 225, 270, 315)}
ok = all(vals[a_][0] > 3 for a_ in (0, 90, 180, 270)) and all(vals[a_][0] < 1 for a_ in (45, 135, 225, 315))
report("F  azimuth convention: 1000 m hills 10 km N/E/S/W", "PASS" if ok else "FAIL",
       " ".join(f"{a_}:{vals[a_][0]:.1f}" for a_ in sorted(vals)), "-",
       "Expected roughly +6 to +7 deg at 0/90/180/270 (nearest edge of each hill is ~8 km away) and ~0 on the diagonals. FAIL would mean azimuth, lat/lon or row/col is swapped.")

# ---------------------------------------------------------------- G step blind spot
dem = H.make_flat_dem(LAT, LON, half_deg=1.6, value=100.0, res_deg=0.0005)
dlat_a, _ = H.km_to_deg(2.1, LAT)
dlat_b, _ = H.km_to_deg(2.4, LAT)
dem.paint(lambda LO, LA: (LA > LAT + dlat_a) & (LA < LAT + dlat_b) & (abs(LO - LON) < 0.05), 500.0)   # 400 m hill, 2.1-2.4 km
a1, d1 = run_old(dem, 100.0, 0, 40, 1.0)
a05, d05 = run_old(dem, 100.0, 0, 40, 0.5)
a025, d025 = run_old(dem, 100.0, 0, 40, 0.25)
report("G  nearby 400 m hill 2.1-2.4 km north - radial step size", "FAIL" if a1 < 0.1 else "PASS",
       f"step 1.0 km: {fmt(a1, d1)} | 0.5 km: {fmt(a05, d05)} | 0.25 km: {fmt(a025, d025)}", "-",
       "True angle about 10 deg. If FAIL: a close obstacle between two radial samples is missed. Close obstacles matter most for "
       "site shielding (Ah grows fast with eps_h). Your DB's step_km is stored per row; the builder default is 1.0 km.")

# ---------------------------------------------------------------- H interpolation across a sentinel
try:
    src_text = open(os.path.join(ROOT, "ui", "left_pane.py"), encoding="utf-8").read()
    import ast                                               # noqa: E402
    tree = ast.parse(src_text)
    fn_src = None
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == "_interp_eps_h":
            fn_src = ast.get_source_segment(src_text, node)
    ns = {"math": math, "Dict": dict}
    exec(fn_src, ns)                                          # your real function, extracted without importing nicegui
    prof = {350: {"elevation_angle": -90.0}, 0: {"elevation_angle": 3.0}, 10: {"elevation_angle": 3.0}}
    e, *_ = ns["_interp_eps_h"](prof, 10, 355.0)
    report("H  _interp_eps_h across a sentinel bin (-90 -> +3)", "FAIL" if e < -20 else "PASS", f"{e:.2f} deg at 355 deg", "-",
           "If FAIL: a single -90 neighbour produces a meaningless interpolated value (-43.5 deg here) that is then used as alpha's eps_h.")

except FileNotFoundError:
    print('[SKIP] H  ui/left_pane.py not found under', ROOT, '- pass --project <root containing ui/ and core/>\n')

print("=" * 78)
print(f"Summary: {results.count('PASS')} PASS, {results.count('FAIL')} FAIL, {results.count('INFO')} INFO")
print("Every FAIL is a place where the ORIGINAL horizon code behaves differently from the physical expectation.")
