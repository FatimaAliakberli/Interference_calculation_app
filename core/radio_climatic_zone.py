#!/usr/bin/env python3
"""
Radio-climatic zone (A1 / A2) for a land earth station.

Rule used (ITU-R P.2001 Table D.1 / RR Appendix 7 definition of A1 and A2):
  A1 coastal land : land adjacent to the sea, up to 100 m altitude RELATIVE TO THE MEAN SEA OR
                    WATER LEVEL, and at most 50 km from the nearest sea area.
  A2 inland       : all other land.
"Sea" = seas, oceans and other large bodies of water (circle of >= 100 km diameter) - the Natural
Earth coastline includes the Caspian Sea, so it counts.  Zone B / C (a station that is itself at
sea) is not handled here: the tool is meant for land stations.

Public API is unchanged:  determine_radio_climatic_zone(lon, lat, alt, coastline_gdf, dem_path=None)
                          -> (zone_code, zone_name, distance_to_coast_km)
"""
from __future__ import annotations

import math
from typing import Optional, Tuple

import geopandas as gpd
import shapely
from pyproj import CRS, Transformer
from shapely.geometry import Point
from shapely.ops import nearest_points

COASTAL_LIMIT_KM = 50.0       # max distance from the nearest sea for A1
ALT_LIMIT_M = 100.0           # max altitude above the water level for A1 (300 ft = 91.44 m is the
                              # ITU fallback when no precise 100 m data exist; not used by default)

# Water surface of large inland seas whose level is not 0 m (altitude is measured relative to it).
# (lon_min, lon_max, lat_min, lat_max, level_m, name)
_WATER_LEVELS = [
    (46.0, 55.5, 36.0, 47.5, -28.0, "Caspian Sea"),   # about -28 m; change here if you need another value
]


def load_coastline(shapefile_path):
    """Load the coastline shapefile."""
    return gpd.read_file(shapefile_path)


def _aeqd(lon: float, lat: float) -> CRS:
    """Azimuthal-equidistant projection centred on the station: distances from the centre are exact."""
    return CRS.from_proj4(f"+proj=aeqd +lat_0={lat} +lon_0={lon} +datum=WGS84 +units=m +no_defs")


def _water_level_for(lon: float, lat: float) -> Tuple[float, Optional[str]]:
    for x0, x1, y0, y1, level, name in _WATER_LEVELS:
        if x0 <= lon <= x1 and y0 <= lat <= y1:
            return level, name
    return 0.0, None


def nearest_coast(station_lon: float, station_lat: float, coastline_gdf):
    """(distance_km, (lon, lat) of the nearest coastline point). Searches growing windows around the
    station (clipping first), so it stays fast with the global 10 m coastline."""
    crs = _aeqd(station_lon, station_lat)
    fwd = Transformer.from_crs("EPSG:4326", crs, always_xy=True)
    inv = Transformer.from_crs(crs, "EPSG:4326", always_xy=True)
    geoms = coastline_gdf.geometry
    cosl = max(math.cos(math.radians(station_lat)), 0.05)

    for half_deg in (1.0, 3.0, 10.0, None):
        if half_deg is None:
            sub = geoms
        else:
            dlon = half_deg / cosl
            if abs(station_lon) + dlon > 179.0:      # antimeridian: just use everything
                continue
            box = (station_lon - dlon, station_lat - half_deg, station_lon + dlon, station_lat + half_deg)
            sub = geoms.clip_by_rect(*box)
            sub = sub[~(sub.is_empty | sub.isna())]
        if len(sub) == 0:
            continue
        sub = gpd.GeoSeries(sub, crs=coastline_gdf.crs or "EPSG:4326").to_crs(crs)
        dists = sub.distance(Point(0, 0))
        d_m = float(dists.min())
        # Accept only if the nearest point is clearly inside the window (else a closer coast could lie outside).
        if half_deg is None or d_m / 1000.0 <= half_deg * 100.0:
            geom = sub.loc[dists.idxmin()]
            p = nearest_points(Point(0, 0), geom)[1]
            lon, lat = inv.transform(p.x, p.y)
            return d_m / 1000.0, (lon, lat)
    raise RuntimeError("coastline data is empty")


def calculate_distance_to_coast(station_lon, station_lat, coastline_gdf):
    """Distance (km) from the station to the nearest coastline."""
    return nearest_coast(station_lon, station_lat, coastline_gdf)[0]


def determine_radio_climatic_zone(station_lon, station_lat, station_alt, coastline_gdf,
                                  dem_path=None, water_level_m: Optional[float] = None):
    """Returns (zone_code 'A1'|'A2', zone_name, distance_to_coast_km).

    station_alt   altitude of the station above mean sea level (m)
    water_level_m surface level of the adjacent water (m a.m.s.l.); None = automatic
                  (0 m, or the Caspian level near the Caspian Sea)
    """
    dist_km, (clon, clat) = nearest_coast(station_lon, station_lat, coastline_gdf)

    if water_level_m is None:
        # the water that matters is the nearest one, so look at the nearest coast point
        level, water = _water_level_for(clon, clat)
    else:
        level, water = float(water_level_m), None
    alt = float(station_alt or 0.0)
    rel_alt = alt - level                                   # altitude relative to the water level

    coastal = (rel_alt <= ALT_LIMIT_M) and (dist_km <= COASTAL_LIMIT_KM)
    zone = "A1" if coastal else "A2"
    why = (f"alt {alt:.0f} m" + (f" = {rel_alt:.0f} m above the {water} level" if level else "")
           + f", {dist_km:.1f} km from the sea")
    name = ("Coastal land" if coastal else "Inland land") + f" ({why}; A1 needs <= {ALT_LIMIT_M:.0f} m and <= {COASTAL_LIMIT_KM:.0f} km)"
    return zone, name, dist_km


if __name__ == "__main__":
    import sys
    shp = sys.argv[1] if len(sys.argv) > 1 else "ne_10m_coastline/ne_10m_coastline.shp"
    lon, lat, alt = (float(v) for v in (sys.argv[2:5] if len(sys.argv) >= 5 else (49.4797, 40.4678, 0)))
    print(determine_radio_climatic_zone(lon, lat, alt, load_coastline(shp)))