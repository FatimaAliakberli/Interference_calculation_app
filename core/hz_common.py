"""
Shared helpers for the horizon debugging kit.

* find_project()          -> locate the folder that contains core/horizon_core.py
* install_rasterio_stub() -> lets core/horizon_core.py import without rasterio (only needed for self-tests)
* SyntheticDEM            -> in-memory EPSG:4326 raster with the same tiny API that horizon_core uses
                             (bounds, index, height, width, nodata, read(1, window=Window(...)))
* Window                  -> stand-in for rasterio.windows.Window
"""
import math
import os
import sys
import types

import numpy as np


def find_project(start=None):
    """Return the project root (folder containing core/horizon_core.py), searching upward and in ../"""
    here = os.path.abspath(start or os.path.dirname(__file__))
    for _ in range(5):
        for cand in (here, os.path.join(here, "implementation"), os.path.dirname(here)):
            if os.path.exists(os.path.join(cand, "core", "horizon_core.py")):
                return cand
        here = os.path.dirname(here)
    raise SystemExit("Cannot find core/horizon_core.py. Pass --project /path/to/project_root")


class Window:                                   # mimics rasterio.windows.Window(col_off, row_off, width, height)
    def __init__(self, col_off, row_off, width, height):
        self.col_off, self.row_off, self.width, self.height = col_off, row_off, width, height


def install_rasterio_stub():
    """Only used when rasterio is missing (self-tests on a machine without it)."""
    try:
        import rasterio.windows  # noqa: F401
        return False
    except Exception:
        rio = types.ModuleType("rasterio")
        win = types.ModuleType("rasterio.windows")
        win.Window = Window
        rio.windows = win
        sys.modules["rasterio"] = rio
        sys.modules["rasterio.windows"] = win
        return True


class _Bounds:
    def __init__(self, left, bottom, right, top):
        self.left, self.bottom, self.right, self.top = left, bottom, right, top


class SyntheticDEM:
    """
    Array-backed fake of an open rasterio dataset in EPSG:4326.
    data[row, col]: row 0 is the NORTH edge (like a GeoTIFF).
    """
    def __init__(self, data, left, top, res_deg, nodata=None):
        self.data = np.asarray(data, dtype="float32")
        self.height, self.width = self.data.shape
        self.res = res_deg
        self.nodata = nodata
        self.bounds = _Bounds(left, top - self.height * res_deg, left + self.width * res_deg, top)
        self._left, self._top = left, top

    def index(self, lon, lat):
        return (int(math.floor((self._top - lat) / self.res)), int(math.floor((lon - self._left) / self.res)))

    def read(self, band, window=None):
        r0, c0 = int(window.row_off), int(window.col_off)
        return self.data[r0:r0 + int(window.height), c0:c0 + int(window.width)]

    # convenience used by tests
    def paint(self, mask_fn, value):
        """Set cells where mask_fn(lon_grid, lat_grid) is True."""
        lons = self._left + (np.arange(self.width) + 0.5) * self.res
        lats = self._top - (np.arange(self.height) + 0.5) * self.res
        LON, LAT = np.meshgrid(lons, lats)
        self.data[mask_fn(LON, LAT)] = value


def make_flat_dem(lat0, lon0, half_deg=1.6, res_deg=0.001, value=100.0, nodata=None):
    """Square DEM centred on (lat0, lon0)."""
    n = int(round(2 * half_deg / res_deg))
    return SyntheticDEM(np.full((n, n), value, "float32"), lon0 - half_deg, lat0 + half_deg, res_deg, nodata)


def km_to_deg(km, lat):
    dlat = km / 111.19
    dlon = km / (111.19 * math.cos(math.radians(lat)))
    return dlat, dlon


class SphereGeod:
    """Fallback when pyproj is missing (self-tests only): spherical fwd/inv with the same call signature."""
    R = 6371008.8

    def fwd(self, lon, lat, az, dist):
        la1, lo1, th = math.radians(lat), math.radians(lon), math.radians(az)
        d = dist / self.R
        la2 = math.asin(math.sin(la1) * math.cos(d) + math.cos(la1) * math.sin(d) * math.cos(th))
        lo2 = lo1 + math.atan2(math.sin(th) * math.sin(d) * math.cos(la1), math.cos(d) - math.sin(la1) * math.sin(la2))
        return math.degrees(lo2), math.degrees(la2), 0.0

    def inv(self, lon1, lat1, lon2, lat2):
        p1, p2 = math.radians(lat1), math.radians(lat2)
        dl = math.radians(lon2 - lon1)
        a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
        dist = 2 * self.R * math.asin(min(1, math.sqrt(a)))
        y = math.sin(dl) * math.cos(p2)
        x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
        return math.degrees(math.atan2(y, x)), 0.0, dist


def get_geod():
    """Real WGS84 geodesic if pyproj exists, otherwise the spherical fallback (flagged)."""
    try:
        from pyproj import Geod
        return Geod(ellps="WGS84"), True
    except Exception:
        return SphereGeod(), False
