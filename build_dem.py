#!/usr/bin/env python3
"""
build_dem.py - merge real DEM tiles into ONE Int16 GeoTIFF the app can use (metres, sea = 0).

1) Download Copernicus GLO-30 tiles (free, no login) covering lat 35..44, lon 41..57, e.g.
     https://copernicus-dem-30m.s3.amazonaws.com/Copernicus_DSM_COG_10_N40_00_E049_00_DEM/Copernicus_DSM_COG_10_N40_00_E049_00_DEM.tif
   (change N40 / E049 for each 1-degree tile; or use SRTM 1-arcsec from USGS EarthExplorer).
2) python build_dem.py --out data_sources\\azerbaijan_dem_16bit.tif tiles\\*.tif
   Options: --res 0.000833333  (3 arcsec ~ 90 m, same grid as your current file; default)
            --bounds 41.4 35.8 56.2 43.8   (west south east north)
3) python check_dem.py --dem data_sources\\azerbaijan_dem_16bit.tif     <- must say "looks like real metres"
4) Back up the old file, then rename the new one to data_sources\\azerbaijan_dem.tif
5) REBUILD the horizon database from it (eps_h / dh / station altitude come from the DEM):
     python core\\build_horizon_grid.py --dem data_sources\\azerbaijan_dem.tif --db data_sources\\horizon_grid.db

Sea is written as 0 m and NOT as nodata, so a path over the Caspian is sea level (not "skipped").
Real voids (-32768, rare in Copernicus) are also set to 0 and counted in the report.
"""
import argparse, glob, sys
import numpy as np
import rasterio
from rasterio.merge import merge
from rasterio.enums import Resampling

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("tiles", nargs="+", help="input GeoTIFF tiles (wildcards allowed)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--res", type=float, default=0.000833333333333)
    ap.add_argument("--bounds", type=float, nargs=4, metavar=("W", "S", "E", "N"), default=None)
    a = ap.parse_args()
    files = sorted({f for t in a.tiles for f in glob.glob(t)})
    if not files:
        sys.exit("no input tiles found for: %s\n"
                 "-> the tiles folder is empty or the pattern is wrong. Run  python download_dem_tiles.py  first,\n"
                 "   then:  python build_dem.py --out data_sources\\azerbaijan_dem_16bit.tif tiles\\*.tif\n"
                 "   (in PowerShell type a SINGLE backslash)" % a.tiles)
    print(f"{len(files)} tiles")
    srcs = [rasterio.open(f) for f in files]
    data, tr = merge(srcs, res=(a.res, a.res), bounds=tuple(a.bounds) if a.bounds else None,
                     resampling=Resampling.average, nodata=-32768, dtype="float32")
    arr = data[0]
    voids = int(np.sum(~np.isfinite(arr) | (arr <= -32000)))
    arr = np.where(~np.isfinite(arr) | (arr <= -32000), 0, arr)
    arr = np.clip(np.rint(arr), -500, 9000).astype("int16")
    prof = dict(driver="GTiff", height=arr.shape[0], width=arr.shape[1], count=1, dtype="int16",
                crs="EPSG:4326", transform=tr, nodata=None, compress="deflate", predictor=2,
                tiled=True, blockxsize=256, blockysize=256, BIGTIFF="IF_SAFER")
    with rasterio.open(a.out, "w", **prof) as dst:
        dst.write(arr, 1)
    print(f"written {a.out}  {arr.shape[1]}x{arr.shape[0]}  min {arr.min()} max {arr.max()} m  voids->0: {voids}")

if __name__ == "__main__":
    main()