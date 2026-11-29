"""
Reference implementation of the horizon calculation, written to be compared with core/horizon_core.py.

Differences from the original (each one is switchable so you can see its effect):
  1. 'No usable data' is reported as status="no_data" and elevation_angle=None - NOT as (-90, 0).
  2. Every sample is classified: ok / outside raster / nodata / suspicious (implausible value, e.g. -32768).
  3. antenna_height_m is added to the ground altitude (the AP7 horizon angle is seen from the antenna).
  4. Optional Earth-curvature (+ refraction through k) correction:  drop(d) = d^2 / (2 k R)   (k=4/3 standard).
  5. The first radial sample can start closer than 1 km (start_km) so near obstacles are not skipped.

NOTHING here claims to be the ITU-mandated method. It is a transparent reference for experiments.
"""
import math

R_EARTH_KM = 6371.0
SUSPICIOUS_LOW_M = -500.0        # land below this is almost certainly a nodata code (e.g. -32768, -9999)
SUSPICIOUS_HIGH_M = 9000.0


def _read(src, lon, lat):
    """Return (value | None, reason) with reason in ok/outside/nodata/nan/error."""
    try:
        if lon < src.bounds.left or lon > src.bounds.right or lat < src.bounds.bottom or lat > src.bounds.top:
            return None, "outside"
        row, col = src.index(lon, lat)
        if row < 0 or row >= src.height or col < 0 or col >= src.width:
            return None, "outside"
        from_window = _window(col, row)
        arr = src.read(1, window=from_window)
        if arr.size == 0:
            return None, "outside"
        v = float(arr[0, 0])
        if src.nodata is not None and v == src.nodata:
            return None, "nodata"
        if v != v:
            return None, "nan"
        return v, "ok"
    except Exception:
        return None, "error"


def _window(col, row):
    try:
        from rasterio.windows import Window
    except Exception:                                   # synthetic self-test path
        try:
            from hz_common import Window
        except ModuleNotFoundError:
            from core.hz_common import Window
    return Window(col, row, 1, 1)


def horizon_in_direction(src, geod, lat, lon, station_alt_m, azimuth_deg, max_km=100.0, step_km=0.5,
                         start_km=None, antenna_height_m=0.0, k_factor=None):
    """
    Returns dict:
      elevation_angle  : float deg | None      (flat-earth atan, the original definition)
      elevation_curved : float deg | None      (with curvature/refraction; None unless k_factor given)
      distance_km      : horizon distance | None
      status           : 'ok' | 'no_data'
      counts           : {'ok':n, 'outside':n, 'nodata':n, 'nan':n, 'error':n, 'suspicious':n}
    """
    counts = {"ok": 0, "outside": 0, "nodata": 0, "nan": 0, "error": 0, "suspicious": 0}
    best_flat, best_flat_d = None, None
    best_curv, best_curv_d = None, None
    h0 = station_alt_m + antenna_height_m
    d = start_km if start_km else step_km
    while d <= max_km + 1e-9:
        lon2, lat2, _ = geod.fwd(lon, lat, azimuth_deg, d * 1000.0)
        v, why = _read(src, lon2, lat2)
        counts[why] += 1
        if v is not None:
            if v < SUSPICIOUS_LOW_M or v > SUSPICIOUS_HIGH_M:
                counts["suspicious"] += 1
            else:
                dh_m = v - h0
                ang = math.degrees(math.atan2(dh_m, d * 1000.0))
                if best_flat is None or ang > best_flat:
                    best_flat, best_flat_d = ang, d
                if k_factor:
                    drop_m = (d ** 2) / (2.0 * k_factor * R_EARTH_KM) * 1000.0
                    angc = math.degrees(math.atan2(dh_m - drop_m, d * 1000.0))
                    if best_curv is None or angc > best_curv:
                        best_curv, best_curv_d = angc, d
        d += step_km
    status = "ok" if best_flat is not None else "no_data"
    return {"elevation_angle": best_flat, "elevation_curved": best_curv,
            "distance_km": best_curv_d if (k_factor and best_curv is not None) else best_flat_d,
            "status": status, "counts": counts}


def horizon_profile(src, geod, lat, lon, station_alt_m=None, max_km=100.0, step_km=0.5, increment=5,
                    start_km=None, antenna_height_m=0.0, k_factor=None):
    if station_alt_m is None:
        v, _ = _read(src, lon, lat)
        station_alt_m = v if v is not None else 0.0
    out = {}
    for az in range(0, 360, increment):
        out[az] = horizon_in_direction(src, geod, lat, lon, station_alt_m, az, max_km, step_km,
                                       start_km, antenna_height_m, k_factor)
    return out, station_alt_m
