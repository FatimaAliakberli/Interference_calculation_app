#!/usr/bin/env python3
"""
Probe YOUR DEM around the station and compare the ORIGINAL horizon code with the reference version.

   python dem_probe.py --dem azerbaijan_dem.tif --lat 40.4093 --lon 49.8671 [--project .] [--radius 100] [--step 0.5]
   python dem_probe.py --selftest            # runs on a synthetic DEM, needs no rasterio

Answers, in order:
  1. Is the DEM in geographic degrees (EPSG:4326)? horizon_core.py ASSUMES so (it calls src.index(lon, lat)).
  2. Is nodata declared? What value do sea / void cells really have (0, -32768, -9999 ...)?
  3. What is the DEM value at the station, and what does it say over the sea?  (station below sea level + sea = 0 -> phantom hill)
  4. For 16 azimuths: original result vs reference (flat / curved) and how many samples were no-data / suspicious.
"""
import argparse
import collections
import importlib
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
ap.add_argument("--dem")
ap.add_argument("--lat", type=float, default=40.4093)
ap.add_argument("--lon", type=float, default=49.8671)
ap.add_argument("--project", default=None)
ap.add_argument("--radius", type=float, default=100.0, help="ray length km")
ap.add_argument("--step", type=float, default=0.5, help="radial step km")
ap.add_argument("--antenna-height", type=float, default=0.0)
ap.add_argument("--selftest", action="store_true")
a = ap.parse_args()

root = a.project or H.find_project(HERE)
sys.path.insert(0, root)
geod, real = H.get_geod()

if a.selftest:
    H.install_rasterio_stub()
    src = H.make_flat_dem(a.lat, a.lon, half_deg=1.6, value=0.0, nodata=None)
    dlat, dlon = H.km_to_deg(0.3, a.lat)
    src.paint(lambda LO, LA: LO > a.lon + dlon, -32768.0)                       # east: undeclared void code
    dl2, _ = H.km_to_deg(30, a.lat)
    src.paint(lambda LO, LA: (LA > a.lat + dl2) & (LA < a.lat + dl2 * 1.1), 1500.0)   # a ridge to the north
    src.paint(lambda LO, LA: (abs(LO - a.lon) < 0.003) & (abs(LA - a.lat) < 0.003), -28.0)  # station pixel below sea level
    crs_txt, driver = "EPSG:4326 (synthetic)", "synthetic"
    print("*** SELFTEST on synthetic data ***")
else:
    if not a.dem:
        ap.error("--dem is required (or use --selftest)")
    import rasterio
    src = rasterio.open(a.dem)
    crs_txt, driver = str(src.crs), src.driver

hc = importlib.import_module("core.horizon_core")

print("=" * 78)
print(f"DEM: {a.dem or 'synthetic'}   driver={driver}")
print(f"CRS: {crs_txt}")
if not a.selftest:
    epsg = src.crs.to_epsg() if src.crs else None
    if epsg != 4326:
        print("  !!! CRS is not EPSG:4326. core/horizon_core.py passes lon/lat DEGREES to src.index(); with a projected CRS "
              "(UTM etc.) every sample lands in the wrong place or outside the raster. Reproject the DEM first.")
    print(f"resolution: {src.res}   shape: {src.height}x{src.width}   dtype: {src.dtypes[0]}   bounds: {tuple(src.bounds)}")
print(f"declared nodata: {src.nodata!r}")
if src.nodata is None:
    print("  ! nodata is NOT declared. Void cells (e.g. -32768, -9999) will be read as real heights by horizon_core.safe_read_dem().")

# ---- station and neighbourhood statistics --------------------------------------------------------
v0, why0 = V2._read(src, a.lon, a.lat)
print(f"\nvalue at station pixel: {v0}  ({why0})")
if v0 is None:
    print("  ! no usable value AT the station: build_horizon_grid would skip this point entirely.")
    station_alt = 0.0
else:
    station_alt = v0

dlat, dlon = H.km_to_deg(25.0, a.lat)
r0, c0 = src.index(a.lon - dlon, a.lat + dlat)
r1, c1 = src.index(a.lon + dlon, a.lat - dlat)
r0, c0 = max(r0, 0), max(c0, 0)
r1, c1 = min(r1, src.height), min(c1, src.width)
step_r = max(1, (r1 - r0) // 600)
step_c = max(1, (c1 - c0) // 600)
win = V2._window(c0, r0)
win.width, win.height = c1 - c0, r1 - r0
arr = src.read(1, window=win)[::step_r, ::step_c]
import numpy as np                                       # noqa: E402
tot = arr.size
vals = arr.astype("float64")
frac = lambda m: 100.0 * float(np.count_nonzero(m)) / tot
print(f"\n50 x 50 km window around the station ({tot} cells sampled):")
print(f"   NaN                : {frac(np.isnan(vals)):5.1f} %")
if src.nodata is not None:
    print(f"   == declared nodata : {frac(vals == src.nodata):5.1f} %")
print(f"   exactly 0 m        : {frac(vals == 0):5.1f} %   <- sea coded as 0 m?")
print(f"   < -500 m           : {frac(vals < -500):5.1f} %   <- void codes read as terrain?")
print(f"   > 9000 m           : {frac(vals > 9000):5.1f} %")
good = vals[(~np.isnan(vals)) & (vals > -500) & (vals < 9000)]
if good.size:
    print(f"   plausible cells    : min {good.min():.1f}  median {np.median(good):.1f}  max {good.max():.1f} m")
common = collections.Counter(vals[~np.isnan(vals)].astype(int).tolist()).most_common(3)
print(f"   most common values : {common}")
if v0 is not None and frac(vals == 0) > 5 and v0 < 0:
    print(f"   !!! station pixel is {v0:.1f} m while {frac(vals == 0):.0f}% of the window is exactly 0 m. If that 0 is water, every sea "
          f"azimuth gets a phantom +{np.degrees(np.arctan2(-v0, 1000)):.1f} deg hill at 1 km (test E).")

# ---- per-azimuth comparison -----------------------------------------------------------------------
print(f"\nRay radius {a.radius:g} km, step {a.step:g} km, antenna height {a.antenna_height:g} m, station altitude used {station_alt:.1f} m")
print(f"{'az':>4} | {'ORIGINAL horizon_core':>24} | {'v2 flat':>16} | {'v2 curved k=4/3':>16} | {'nodata':>6} {'outside':>7} {'suspic.':>7} | verdict")
sent = 0
for az in [0, 22, 45, 67, 90, 112, 135, 157, 180, 202, 225, 247, 270, 292, 315, 337]:
    eo, do = hc.calculate_horizon_in_direction(src, a.lat, a.lon, station_alt, az, geod, a.radius, a.step)
    r = V2.horizon_in_direction(src, geod, a.lat, a.lon, station_alt, az, a.radius, a.step,
                                antenna_height_m=a.antenna_height, k_factor=4 / 3)
    c = r["counts"]
    ef = "n/a" if r["elevation_angle"] is None else f"{r['elevation_angle']:7.2f}"
    ec = "n/a" if r["elevation_curved"] is None else f"{r['elevation_curved']:7.2f}"
    verdict = ""
    if eo <= -89.0 and do == 0.0:
        verdict = "SENTINEL (-90,0) -> breaks Annex 1"; sent += 1
    elif eo < -5.0:
        verdict = "very negative: check void codes"
    elif r["elevation_angle"] is not None and abs(eo - r["elevation_angle"]) > 0.05:
        verdict = "orig differs from v2 (suspicious samples dropped / antenna height)"
    elif do and do <= a.step * 1.01:
        verdict = "dominated by FIRST sample: station/DEM offset?"
    print(f"{az:4d} | {eo:10.2f} deg @ {do:6.1f} km | {ef:>10} deg | {ec:>10} deg | {c['nodata']:6d} {c['outside']:7d} {c['suspicious']:7d} | {verdict}")
print(f"\n{sent} of 16 sampled azimuths return the (-90, 0) sentinel.")
print("Read the verdict column: SENTINEL = test C, 'very negative' = test D, 'dominated by FIRST sample' = test E/G.")
