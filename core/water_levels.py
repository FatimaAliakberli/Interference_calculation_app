"""
core/water_levels.py - small helpers shared by the radio-climatic-zone code and the GIS path
composition: the surface level of large inland seas, and the Caspian cold-sea rule.

No heavy imports (numpy only), so it can be used from anywhere.
"""
from __future__ import annotations

from typing import Optional, Tuple

import numpy as np

# Water surface of large inland seas whose level is not 0 m (altitude is measured relative to it).
# (lon_min, lon_max, lat_min, lat_max, level_m, name)
WATER_LEVELS = [
    (46.0, 55.5, 36.0, 47.5, -28.0, "Caspian Sea"),   # about -28 m; change here if you need another value
]

# Caspian Sea: Recommendation says it is a COLD sea (Zone B) north of 30 deg N.
# Same bounding box as the water level above (the Caspian spans roughly 36.5-47.1 N, 46.7-54.8 E).
CASPIAN_BOX = (46.0, 55.5, 36.0, 47.5)       # lon_min, lon_max, lat_min, lat_max
CASPIAN_COLD_MIN_LAT = 30.0


def water_level_for(lon: float, lat: float) -> Tuple[float, Optional[str]]:
    """(level_m, name) of the large water body around this point; (0.0, None) = ordinary sea level."""
    for x0, x1, y0, y1, level, name in WATER_LEVELS:
        if x0 <= lon <= x1 and y0 <= lat <= y1:
            return level, name
    return 0.0, None


def water_level_array(lons: np.ndarray, lats: np.ndarray) -> np.ndarray:
    """Vectorised water_level_for(): surface level (m) for every point."""
    lons = np.asarray(lons, dtype=float)
    lats = np.asarray(lats, dtype=float)
    out = np.zeros(lons.shape, dtype=float)
    for x0, x1, y0, y1, level, _name in WATER_LEVELS:
        out[(lons >= x0) & (lons <= x1) & (lats >= y0) & (lats <= y1)] = level
    return out


def caspian_cold_mask(lons: np.ndarray, lats: np.ndarray) -> np.ndarray:
    """True where the point is inside the Caspian box AND north of 30 deg N (cold sea, Zone B)."""
    lons = np.asarray(lons, dtype=float)
    lats = np.asarray(lats, dtype=float)
    x0, x1, y0, y1 = CASPIAN_BOX
    return (lons >= x0) & (lons <= x1) & (lats >= y0) & (lats <= y1) & (lats > CASPIAN_COLD_MIN_LAT)