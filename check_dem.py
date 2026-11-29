#!/usr/bin/env python3
"""
check_dem.py - is data_sources/azerbaijan_dem.tif REAL elevation (metres)?

  python check_dem.py                      (uses data_sources\\azerbaijan_dem.tif)
  python check_dem.py --dem path\\to\\other.tif

Samples well-known points whose true height is known to within a few tens of metres and compares them
with the raster. Also prints dtype / nodata / scale-offset tags / value histogram.
A real DEM passes every line (|error| small). A clipped or rescaled 8-bit raster fails on the peaks.
"""
import argparse, os, sys
import numpy as np
import rasterio

ROOT = os.path.dirname(os.path.abspath(__file__))

# (name, lat, lon, approx true height in m, tolerance m)  - broad tolerances: 90 m pixels, peaks are sharp
POINTS = [
    ("Baku centre (Caspian coast)",        40.3777, 49.8920,   10,  80),
    ("Station (user)",                     40.4093, 49.8671,   30, 100),
    ("Caspian Sea off Baku",               40.2000, 50.6000,  -28,  40),   # sea: 0 or nodata is acceptable
    ("Kura lowland near Salyan",           39.6000, 48.9800,  -15,  60),
    ("Ganja",                              40.6828, 46.3606,  400, 150),
    ("Lake Sevan shore (Armenia)",         40.5500, 45.3000, 1900, 200),
    ("Tbilisi",                            41.7151, 44.8271,  490, 150),
    ("Mt Bazarduzu (Azerbaijan, 4466 m)",  41.2167, 47.8517, 4400, 400),
    ("Mt Shahdag (4243 m)",                41.3300, 47.9400, 4100, 450),
    ("Mt Kazbek (Georgia, 5047 m)",        42.6989, 44.5180, 4900, 500),
    ("Mt Elbrus (Russia, 5642 m)",         43.3550, 42.4390, 5500, 500),
]

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dem", default=os.path.join(ROOT, "data_sources", "azerbaijan_dem.tif"))
    a = ap.parse_args()
    src = rasterio.open(a.dem)
    print(f"file     : {a.dem}")
    print(f"size     : {src.width} x {src.height}   res {src.res[0]:.6f} deg (~{src.res[0]*111320:.0f} m)   crs {src.crs}")
    print(f"dtype    : {src.dtypes[0]}   nodata: {src.nodata}   scales: {src.scales}   offsets: {src.offsets}")
    print(f"bounds   : lon {src.bounds.left:.3f}..{src.bounds.right:.3f}  lat {src.bounds.bottom:.3f}..{src.bounds.top:.3f}")
    print(f"tags     : {dict(list(src.tags().items())[:6])}")

    # coarse overview histogram (reads a decimated copy, cheap)
    ov = src.read(1, out_shape=(max(src.height // 20, 1), max(src.width // 20, 1)))
    valid = ov[ov != src.nodata] if src.nodata is not None else ov.ravel()
    print(f"overview : min {valid.min()}  max {valid.max()}  median {np.median(valid):.0f}  "
          f"share at max value {np.mean(valid == valid.max()) * 100:.2f}%")
    if src.dtypes[0] == "uint8":
        print("   !! 8-bit raster: cannot hold metres above 255 -> NOT usable as elevation in the Caucasus.")
    if valid.max() <= 255:
        print("   !! maximum value <= 255 although the area contains 4000-5600 m peaks.")

    print("\nPoint checks (raster value vs real height):")
    bad = 0
    for name, lat, lon, true_h, tol in POINTS:
        if not (src.bounds.left <= lon <= src.bounds.right and src.bounds.bottom <= lat <= src.bounds.top):
            print(f"  {name:<38s} outside raster"); continue
        r, c = src.index(lon, lat)
        v = float(src.read(1, window=((r, r + 1), (c, c + 1)))[0, 0])
        is_nod = src.nodata is not None and v == src.nodata
        ok = abs(v - true_h) <= tol or (is_nod and true_h <= 0)
        bad += (not ok)
        print(f"  {name:<38s} raster {v:8.1f}{' (nodata)' if is_nod else '         '} expected ~{true_h:6d} +-{tol:<4d} {'ok' if ok else 'MISMATCH'}")
    print("\nVERDICT:", "DEM looks like real metres." if bad == 0 else
          f"{bad} mismatches -> this raster is NOT real elevation. Replace it (see build_dem.py).")

if __name__ == "__main__":
    main()