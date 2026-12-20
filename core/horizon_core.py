#!/usr/bin/env python3
"""
Core horizon-profile calculation functions for EPSG:4326 / WGS84 DEMs.

Refactored from the original single-station script so the DEM is opened
ONCE per station point (or once per worker process, for batch jobs)
instead of once per elevation sample. The original per-sample
rasterio.open() call is far too slow once you need thousands of
profiles for a grid.
"""
import math
import os

import numpy as np
from rasterio.windows import Window

R_EARTH_KM = 6371.0          # mean Earth radius used for the curvature drop
K_STANDARD = 4.0 / 3.0       # standard-atmosphere effective Earth-radius factor


def safe_read_dem(src, lon, lat):
    """Read elevation from an ALREADY-OPEN EPSG:4326 rasterio dataset."""
    try:
        if (lon < src.bounds.left or lon > src.bounds.right or
                lat < src.bounds.bottom or lat > src.bounds.top):
            return None

        row, col = src.index(lon, lat)

        if row < 0 or row >= src.height or col < 0 or col >= src.width:
            return None

        window = Window(col, row, 1, 1)
        elevation = src.read(1, window=window)

        if elevation.size == 0:
            return None

        elev_value = elevation[0, 0]

        if src.nodata is not None and elev_value == src.nodata:
            return None
        if np.isnan(elev_value):
            return None
        if elev_value < -500:       # undeclared void code (-32768, -9999 ...)
            return None

        return float(elev_value)

    except Exception:
        return None


def _scan_direction(src, lat, lon, h0_m, azimuth, geod, max_distance_km, step_km,
                    start_km=None, k_factor=None):
    """
    Walk one radial and return (best_angle_deg | None, best_distance_km | None, valid_points).

    Samples are taken at start_km, start_km + step_km, start_km + 2*step_km ... <= max_distance_km
    (start_km defaults to step_km, i.e. the original behaviour).  ``h0_m`` is the height the
    angle is measured from (ground altitude + antenna height).

    k_factor is None / 0  -> flat-earth angle, atan2(h - h0, d)          (the original definition)
    k_factor > 0          -> the terrain is lowered by the Earth bulge d^2 / (2 k R) first
                             (k = 4/3 is the standard atmosphere), so the returned angle is
                             the curvature-corrected one.
    None is returned when no sample of the radial had usable DEM data.
    """
    max_m = max_distance_km * 1000.0
    step_m = step_km * 1000.0
    first_m = (start_km if start_km else step_km) * 1000.0

    best_angle, best_dist_km, valid = None, None, 0
    i = 0
    while True:
        distance = first_m + i * step_m
        i += 1
        if distance > max_m + 1e-6:
            break

        lon2, lat2, _ = geod.fwd(lon, lat, azimuth, distance)
        terrain_elev = safe_read_dem(src, lon2, lat2)
        if terrain_elev is None:
            continue

        valid += 1
        delta_h = terrain_elev - h0_m
        if k_factor:
            d_km = distance / 1000.0
            delta_h -= (d_km ** 2) / (2.0 * k_factor * R_EARTH_KM) * 1000.0
        angle = math.degrees(math.atan2(delta_h, distance))

        if best_angle is None or angle > best_angle:
            best_angle = angle
            best_dist_km = distance / 1000.0

    return best_angle, best_dist_km, valid


def calculate_horizon_in_direction(src, station_lat, station_lon,
                                    station_alt, azimuth, geod,
                                    max_distance_km=100, step_km=0.5,
                                    start_km=None, antenna_height_m=0.0,
                                    k_factor=None):
    """
    Horizon elevation angle and distance for one azimuth.  Returns (angle_deg, distance_km), or
    the legacy sentinel (-90.0, 0.0) when the radial has no usable data at all (kept so that
    build_horizon_grid.py behaves exactly as before; compute_site_horizon() reports such
    azimuths as None instead).

    New optional arguments (all default to the old behaviour):
      start_km          first sample distance (default: step_km)
      antenna_height_m  added to station_alt, the angle is seen from the antenna
      k_factor          Earth-curvature + refraction factor (4/3 = standard); None = flat earth
    """
    angle, dist_km, valid = _scan_direction(
        src, station_lat, station_lon, station_alt + antenna_height_m, azimuth, geod,
        max_distance_km, step_km, start_km, k_factor)
    if angle is None:
        return -90.0, 0.0
    return angle, dist_km


def calculate_horizon_profile(src, geod, station_lat, station_lon,
                               station_alt=0, max_distance_km=100,
                               step_km=0.5, azimuth_increment=5,
                               verbose=False, start_km=None,
                               antenna_height_m=0.0, k_factor=None):
    """
    Compute the full azimuth horizon profile for one station point using
    an already-open rasterio dataset `src` and a reusable pyproj Geod
    object `geod`. Returns (results_dict, resolved_station_alt).

    station_alt == 0 means "read it from the DEM".  The returned altitude is the GROUND
    altitude; antenna_height_m is only added when the angles are measured.
    """
    results = {}

    if station_alt == 0:
        dem_elev = safe_read_dem(src, station_lon, station_lat)
        if dem_elev is not None:
            station_alt = dem_elev

    for azimuth in range(0, 360, azimuth_increment):
        elev_angle, distance = calculate_horizon_in_direction(
            src, station_lat, station_lon, station_alt,
            azimuth, geod, max_distance_km, step_km,
            start_km=start_km, antenna_height_m=antenna_height_m, k_factor=k_factor
        )
        results[azimuth] = {
            'elevation_angle': elev_angle,
            'distance_km': distance
        }
        if verbose:
            print(f"  Azimuth {azimuth:3.0f}°: elev={elev_angle:6.2f}°, dist={distance:6.2f} km")

    return results, station_alt


# ---------------------------------------------------------------------------
# Exact-site computation (replaces the precomputed horizon_grid.db lookup)
# ---------------------------------------------------------------------------
DEFAULT_MAX_DISTANCE_KM = 100.0
DEFAULT_STEP_KM = 0.5
DEFAULT_AZIMUTH_INCREMENT = 5


def _open_dem(dem_path):
    """Open the DEM (EPSG:4326 / geographic CRS) and return (dataset, Geod)."""
    import rasterio
    from pyproj import Geod

    if not dem_path or not os.path.isfile(dem_path):
        raise FileNotFoundError(f"DEM file not found: {dem_path}")
    src = rasterio.open(dem_path)
    if src.crs is not None and not src.crs.is_geographic:
        crs = src.crs
        src.close()
        raise ValueError(
            f"The DEM is in a projected CRS ({crs}); the horizon calculation needs a geographic "
            "(EPSG:4326) DEM.")
    return src, Geod(ellps="WGS84")


def _check_scan_params(max_distance_km, step_km, start_km, antenna_height_m, k_factor):
    if not (step_km and step_km > 0):
        raise ValueError(f"step_km must be > 0, got {step_km}")
    if not (max_distance_km and max_distance_km >= step_km):
        raise ValueError(f"max_distance_km ({max_distance_km}) must be >= step_km ({step_km})")
    if start_km is not None and start_km < 0:
        raise ValueError(f"start_km must be >= 0, got {start_km}")
    if antenna_height_m is not None and antenna_height_m < 0:
        raise ValueError(f"antenna_height_m must be >= 0, got {antenna_height_m}")
    if k_factor is not None and k_factor < 0:
        raise ValueError(f"k_factor must be >= 0 (0 / None = flat earth), got {k_factor}")


def _station_ground_alt(src, lat, lon):
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        raise ValueError(f"Latitude/longitude out of range: {lat}, {lon}")
    alt = safe_read_dem(src, lon, lat)
    if alt is None:
        raise ValueError(
            f"The DEM has no elevation at the station ({lat:.5f}, {lon:.5f}): the point is outside "
            f"the DEM coverage {tuple(round(v, 4) for v in src.bounds)} or on a nodata cell.")
    return alt


def compute_site_horizon(dem_path, lat, lon, *,
                         max_distance_km=DEFAULT_MAX_DISTANCE_KM,
                         step_km=DEFAULT_STEP_KM,
                         azimuth_increment=DEFAULT_AZIMUTH_INCREMENT,
                         start_km=None, antenna_height_m=0.0, k_factor=None):
    """
    Horizon profile computed AT the exact station (lat, lon) straight from the DEM.

    Returns a record with the same keys the old grid-DB lookup (query_horizon.query_location)
    returned - lat, lon, station_alt, altitude, profile {az: {...}}, max_distance_km, step_km,
    azimuth_increment, query_lat, query_lon, offset_km (= 0.0), grid_id (= None) - plus:
      source 'dem', dem_path, start_km, antenna_height_m, k_factor, no_data_azimuths.

    Every profile entry has elevation_angle, distance_km and status ('ok' | 'no_data').  An
    azimuth without any usable DEM sample has elevation_angle = distance_km = None (NOT -90 / 0),
    which the Step 5 calculation already treats as "use the manual eps_h / dh".
    station_alt is the ground altitude read from the DEM at the station (not grid-snapped).

    Raises FileNotFoundError (DEM missing) or ValueError (bad parameters, CRS, station outside
    the DEM / on a nodata cell).
    """
    lat, lon = float(lat), float(lon)
    _check_scan_params(max_distance_km, step_km, start_km, antenna_height_m, k_factor)
    azimuth_increment = int(azimuth_increment)
    if azimuth_increment < 1 or 360 % azimuth_increment:
        raise ValueError(f"azimuth_increment must divide 360 evenly, got {azimuth_increment}")
    antenna_height_m = float(antenna_height_m or 0.0)

    src, geod = _open_dem(dem_path)
    try:
        ground_alt = _station_ground_alt(src, lat, lon)
        h0 = ground_alt + antenna_height_m
        profile, missing = {}, []
        for az in range(0, 360, azimuth_increment):
            angle, dist_km, _valid = _scan_direction(
                src, lat, lon, h0, az, geod, max_distance_km, step_km, start_km, k_factor)
            if angle is None:
                profile[az] = {'elevation_angle': None, 'distance_km': None, 'status': 'no_data'}
                missing.append(az)
            else:
                profile[az] = {'elevation_angle': angle, 'distance_km': dist_km, 'status': 'ok'}
    finally:
        src.close()

    return {
        'lat': lat, 'lon': lon, 'station_alt': ground_alt, 'altitude': ground_alt,
        'profile': profile,
        'max_distance_km': float(max_distance_km), 'step_km': float(step_km),
        'azimuth_increment': azimuth_increment,
        'query_lat': lat, 'query_lon': lon, 'offset_km': 0.0, 'grid_id': None,
        'source': 'dem', 'dem_path': dem_path,
        'start_km': None if start_km is None else float(start_km),
        'antenna_height_m': antenna_height_m,
        'k_factor': None if not k_factor else float(k_factor),
        'no_data_azimuths': missing,
    }


def compute_horizon_toward(dem_path, lat, lon, azimuth_deg, *,
                           max_distance_km=DEFAULT_MAX_DISTANCE_KM,
                           step_km=DEFAULT_STEP_KM, start_km=None,
                           antenna_height_m=0.0, k_factor=None):
    """
    Horizon elevation at the station in ONE exact direction (one radial, ~0.1 s) - what the
    Step 1 "auto-calculate alpha and eps_h" button needs; no 5-degree bins, no interpolation.

    Returns {'azimuth_deg', 'elevation_angle', 'distance_km', 'station_alt', 'status', ...}.
    elevation_angle / distance_km are None (status 'no_data') when the radial has no DEM data.
    """
    lat, lon = float(lat), float(lon)
    _check_scan_params(max_distance_km, step_km, start_km, antenna_height_m, k_factor)
    antenna_height_m = float(antenna_height_m or 0.0)

    src, geod = _open_dem(dem_path)
    try:
        ground_alt = _station_ground_alt(src, lat, lon)
        angle, dist_km, valid = _scan_direction(
            src, lat, lon, ground_alt + antenna_height_m, float(azimuth_deg) % 360.0, geod,
            max_distance_km, step_km, start_km, k_factor)
    finally:
        src.close()

    return {
        'azimuth_deg': float(azimuth_deg) % 360.0,
        'elevation_angle': angle, 'distance_km': dist_km, 'valid_points': valid,
        'status': 'ok' if angle is not None else 'no_data',
        'station_alt': ground_alt, 'dem_path': dem_path,
        'max_distance_km': float(max_distance_km), 'step_km': float(step_km),
        'antenna_height_m': antenna_height_m,
        'k_factor': None if not k_factor else float(k_factor),
    }


def export_to_table(results, output_file=None):
    print("\n" + "=" * 80)
    print("HORIZON ELEVATION PROFILE (ITU Appendix 7 Format)")
    print("=" * 80)
    print(f"{'Azimuth (°)':<15} {'Elevation (°)':<20} {'Distance (km)':<20}")
    print("-" * 80)

    lines = []
    for az in sorted(results.keys()):
        data = results[az]
        line = f"{az:<15.1f} {data['elevation_angle']:<20.4f} {data['distance_km']:<20.4f}"
        print(line)
        lines.append(f"azm={az:.1f}\nelev_ang={data['elevation_angle']:.4f}\nhor_dist={data['distance_km']:.4f}\n")

    print("=" * 80)

    if output_file:
        with open(output_file, 'w') as f:
            f.writelines(lines)
        print(f"Results saved to {output_file}")