"""
core/country_borders.py — Natural Earth country-border lookup for the
"Border Analysis & Mitigation" step (Step 8) of the Interference Calculator.

Loads the Natural Earth "Admin 0 - Countries" dataset from the copy bundled
with the app (data_sources/ne_10m_admin_0_countries.shp - the SAME file that
core/path_composition.py prefers - falling back to the .geojson only when the
.shp is absent; resolved with get_resource_path) and ONLY downloads it from naciscdn.org as an absolute last
resort if the bundled file is missing. For a set of azimuths from an earth station,
finds the geodesic distance to the nearest FOREIGN country's border along
each azimuth ray.

This is a screening/planning aid only, not an authoritative border source.
Natural Earth is a public-domain cartographic dataset intended for small/
medium-scale mapping; it is NOT a legal definition of national boundaries
and does not resolve disputed borders. Real coordination requires official
ITU procedures and each administration's own recognized border geometry.

Dependencies: geopandas, shapely, pyproj (plus requests, only needed for the
last-resort download). All are optional at import time — if any are missing, load_country_borders() raises a plain
ImportError with a clear message, which the caller (app.py Step 8) catches
and falls back to manual border-distance entry rather than crashing.
"""
import os
import tempfile
import functools

from core.app_paths import get_resource_path

try:
    import requests
except ImportError:
    requests = None

try:
    import geopandas as gpd
except ImportError:
    gpd = None

try:
    from shapely.geometry import Point, MultiPoint, LineString, MultiLineString, GeometryCollection
except ImportError:
    Point = MultiPoint = LineString = MultiLineString = GeometryCollection = None

try:
    from pyproj import Geod
except ImportError:
    Geod = None

def _cache_resource(func):
    """Plain memoizing decorator (session-long cache) for the borders loader."""
    return functools.lru_cache(maxsize=None)(func)


NATURAL_EARTH_URLS = {
    "110m": "https://naciscdn.org/naturalearth/110m/cultural/ne_110m_admin_0_countries.zip",
    "50m": "https://naciscdn.org/naturalearth/50m/cultural/ne_50m_admin_0_countries.zip",
}

# Bundled (offline) copy of the 10m Admin-0 countries layer. Checked FIRST.
# The .shp is preferred so that border detection (this module) and path composition
# (core/path_composition.py, which also prefers the .shp) always read the SAME dataset.
# The .geojson is only a fallback for installs that ship nothing else.
BUNDLED_BORDERS_RELPATHS = (
    "data_sources/ne_10m_admin_0_countries.shp",
    "data_sources/ne_10m_admin_0_countries.geojson",
)
BUNDLED_BORDERS_RELPATH = BUNDLED_BORDERS_RELPATHS[0]      # kept for older callers


def bundled_borders_path() -> str:
    """Absolute path of the bundled borders file: the first of BUNDLED_BORDERS_RELPATHS
    that exists (.shp before .geojson). When none exists the .shp path is returned, so the
    "file not found" message names the preferred file. Callers check existence."""
    for rel in BUNDLED_BORDERS_RELPATHS:
        p = get_resource_path(rel)
        if os.path.isfile(p):
            return p
    return get_resource_path(BUNDLED_BORDERS_RELPATHS[0])


def borders_file_report() -> dict:
    """Which borders file is used and whether a second, different-format copy also exists.

    Returns {"used": path or None, "ignored": [paths], "warning": str or None}. A non-empty
    ``ignored`` list is only informational (the .shp wins); it flags that an old .geojson
    is lying around and is NOT what the app reads."""
    existing = [get_resource_path(r) for r in BUNDLED_BORDERS_RELPATHS
                if os.path.isfile(get_resource_path(r))]
    if not existing:
        return {"used": None, "ignored": [],
                "warning": "No bundled borders file found - the app would fall back to a coarse "
                           "online download (or no borders). Put ne_10m_admin_0_countries.shp "
                           "(with its .dbf/.shx/.prj) in data_sources/."}
    used, ignored = existing[0], existing[1:]
    warn = None
    if ignored:
        warn = ("Both .shp and .geojson border files exist; the app uses " + os.path.basename(used)
                + " and ignores " + ", ".join(os.path.basename(p) for p in ignored) + ".")
    return {"used": used, "ignored": ignored, "warning": warn}


# Candidate column names Natural Earth's Admin-0 Countries layer uses for a
# country's display name, in order of preference. Checked at runtime since
# the exact set present differs slightly between the 110m and 50m releases.
_NAME_COLUMNS = ("NAME", "NAME_LONG", "ADMIN", "SOVEREIGNT", "NAME_EN")

# Polygons smaller than this (in degrees^2, since the GeoDataFrame is kept
# in EPSG:4326) are dropped as border-analysis candidates. This is a coarse
# filter meant only to suppress tiny island/enclave slivers that would
# otherwise produce spurious "nearest border" hits — it is NOT a legal
# definition of what counts as a neighbouring country, and is deliberately
# small so it never drops a genuine small neighbour (e.g. a small but
# contiguous mainland state).
DEFAULT_MIN_POLYGON_AREA_DEG2 = 0.0005

_REQUIRED_LIBS_MSG = (
    "Border analysis requires geopandas, shapely and pyproj "
    "(`pip install geopandas shapely pyproj`)."
)


def _check_dependencies():
    # `requests` is deliberately NOT required here: the bundled borders file needs no
    # network. It is checked only if the last-resort download is actually attempted.
    missing = [name for name, mod in (
        ("geopandas", gpd),
        ("shapely", LineString), ("pyproj", Geod),
    ) if mod is None]
    if missing:
        raise ImportError(f"{_REQUIRED_LIBS_MSG} Missing: {', '.join(missing)}.")


def _download_natural_earth(resolution: str):
    """LAST RESORT: download the Natural Earth zip from naciscdn.org and read it."""
    if requests is None:
        raise RuntimeError(
            f"Bundled borders file not found ({bundled_borders_path()}) and 'requests' "
            "is not installed, so the online fallback is unavailable."
        )
    url = NATURAL_EARTH_URLS[resolution]
    try:
        resp = requests.get(url, timeout=30)
        resp.raise_for_status()
    except Exception as e:
        raise RuntimeError(
            f"Bundled borders file not found ({bundled_borders_path()}) and the online "
            f"fallback failed: could not download Natural Earth country borders from {url}: {e}"
        ) from e

    # Write to a temp file and hand GDAL's "zip://" virtual-filesystem
    # prefix the path - the well-supported way to get geopandas/fiona/pyogrio
    # to read a shapefile straight out of a zip.
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as tmp:
            tmp.write(resp.content)
            tmp_path = tmp.name
        return gpd.read_file(f"zip://{tmp_path}")
    except Exception as e:
        raise RuntimeError(
            f"Downloaded Natural Earth data from {url} but could not parse it "
            f"as a shapefile: {e}"
        ) from e
    finally:
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


@_cache_resource
def load_country_borders(resolution: str = "110m", min_area_deg2: float = DEFAULT_MIN_POLYGON_AREA_DEG2):
    """
    Return the Natural Earth "Admin 0 - Countries" dataset as a GeoDataFrame in
    EPSG:4326 (longitude/latitude, degrees), with tiny sliver polygons dropped.
    Cached for the session.

    Source order:
      1. The bundled ``data_sources/ne_10m_admin_0_countries.shp`` (or, only if that is
         absent, the ``.geojson``; located with
         get_resource_path, so it also works inside a PyInstaller build). When it
         exists it is ALWAYS used - fully offline - and ``resolution`` is ignored,
         because the bundled file is the 10m layer.
      2. ONLY if that file is missing: download the ``resolution`` zip from
         naciscdn.org.

    Parameters
    ----------
    resolution : "110m" (default) or "50m" - used only by the download fallback.
    min_area_deg2 : polygons smaller than this (deg^2) are excluded.

    Raises
    ------
    ImportError
        if geopandas/shapely/pyproj aren't installed.
    RuntimeError
        if the bundled file cannot be parsed, or it is missing and the download or
        parse fails (no internet, firewall, bad response, ...).

    Callers (app.py Step 8) should catch both and fall back to manual
    border-distance entry rather than letting the app crash.
    """
    _check_dependencies()
    if resolution not in NATURAL_EARTH_URLS:
        raise ValueError(f"resolution must be one of {list(NATURAL_EARTH_URLS)}")

    bundled = bundled_borders_path()
    if os.path.isfile(bundled):
        try:
            gdf = gpd.read_file(bundled)
        except Exception as e:
            raise RuntimeError(
                f"Could not read the bundled country borders file {bundled}: {e}"
            ) from e
    else:
        gdf = _download_natural_earth(resolution)

    if gdf.crs is None:
        gdf = gdf.set_crs(epsg=4326)
    elif gdf.crs.to_epsg() != 4326:
        gdf = gdf.to_crs(epsg=4326)

    if min_area_deg2 and min_area_deg2 > 0:
        gdf = gdf[gdf.geometry.area > min_area_deg2].reset_index(drop=True)

    return gdf


def _resolve_name_columns(gdf):
    cols = [c for c in _NAME_COLUMNS if c in gdf.columns]
    if not cols:
        raise RuntimeError(
            "Natural Earth GeoDataFrame has none of the expected name columns "
            f"({', '.join(_NAME_COLUMNS)}) — dataset format may have changed."
        )
    return cols


def _extract_points(geom):
    """Flatten a shapely geometry (the result of intersecting a ray with a
    country's boundary) into a flat list of (lon, lat) tuples, regardless of
    whether it came back as a Point, MultiPoint, LineString (ray briefly
    running along a border segment), or a GeometryCollection mixing those."""
    pts = []
    if geom is None or geom.is_empty:
        return pts
    if isinstance(geom, Point):
        pts.append((geom.x, geom.y))
    elif isinstance(geom, MultiPoint):
        pts.extend((p.x, p.y) for p in geom.geoms)
    elif isinstance(geom, LineString):
        pts.extend(list(geom.coords))
    elif isinstance(geom, MultiLineString):
        for line in geom.geoms:
            pts.extend(list(line.coords))
    elif isinstance(geom, GeometryCollection):
        for g in geom.geoms:
            pts.extend(_extract_points(g))
    else:
        # Unexpected geometry type (e.g. a Polygon, if a ray were coincident
        # with a boundary in a degenerate way) — fall back to its coordinates.
        try:
            pts.extend(list(geom.exterior.coords))
        except Exception:
            pass
    return pts


def _country_name(row, name_cols):
    """Display name of one Natural Earth row: the first non-empty of the name columns."""
    for c in name_cols:
        v = str(row.get(c, "") or "").strip()
        if v:
            return v
    return None


def find_border_distances(lat, lon, azimuths_deg, home_country_name,
                           max_distance_km: float = 2000.0, resolution: str = "110m",
                           return_countries: bool = False):
    """
    For each azimuth (degrees, 0=North, clockwise — same convention used
    elsewhere in this app), find the geodesic distance (km) from
    (lat, lon) to the first FOREIGN country's border crossed along that
    direction.

    Algorithm, per azimuth alpha:
      1. Project a point max_distance_km away along alpha using
         pyproj.Geod.fwd(lon, lat, alpha, max_distance_km * 1000).
      2. Build a LineString "ray" from (lon, lat) to that far point.
      3. For every country polygon that is NOT the home country (matched
         case-insensitively against whichever of NAME/NAME_LONG/ADMIN/
         SOVEREIGNT/NAME_EN columns are present), intersect the ray with
         that polygon's BOUNDARY (not its interior) to get the exact
         border-crossing point(s). A spatial index (GeoDataFrame.sindex)
         is used to skip the large majority of polygons the ray obviously
         can't reach, which is what keeps ~250 polygons x ~72 azimuths
         fast.
      4. Among all crossing points found (across all candidate countries),
         keep the one closest to the origin, via Geod.inv geodesic
         distance — this is the border distance for that azimuth.
      5. If no country polygon's boundary intersects the ray within
         max_distance_km, that azimuth's border distance is None (no
         neighbour in that direction within range).

    Parameters
    ----------
    lat, lon : float
        Earth station latitude/longitude (degrees).
    azimuths_deg : iterable of float
        Azimuths (degrees, 0-360, 0=North) to test.
    home_country_name : str
        Country to exclude from the search (case-insensitive, matched
        against NAME/NAME_LONG/ADMIN/SOVEREIGNT/NAME_EN).
    max_distance_km : float
        Ray length / search radius (km). Default 2000 km.
    resolution : "110m" or "50m", passed through to load_country_borders().
    return_countries : bool
        When True the value for each azimuth is ``(distance_km, country_name)`` instead of
        just the distance: the name of the foreign country whose border is crossed first
        (``None`` when no border was found). Used for the "affected administrations" result.

    Returns
    -------
    dict {azimuth_deg: border_distance_km_or_None}
    (or {azimuth_deg: (border_distance_km_or_None, country_name_or_None)} with
    ``return_countries=True``)

    Raises
    ------
    ImportError / RuntimeError — see load_country_borders(). Callers should
    catch these and fall back to manual entry.
    """
    _check_dependencies()
    if max_distance_km <= 0:
        raise ValueError("max_distance_km must be > 0")

    gdf = load_country_borders(resolution)
    name_cols = _resolve_name_columns(gdf)

    home_lower = (home_country_name or "").strip().lower()
    if not home_lower:
        raise ValueError("home_country_name must not be empty")

    def _is_home(row):
        return any(str(row.get(c, "") or "").strip().lower() == home_lower for c in name_cols)

    is_home_mask = gdf.apply(_is_home, axis=1)
    foreign = gdf[~is_home_mask].reset_index(drop=True)
    if len(foreign) == len(gdf):
        # Nothing matched home_country_name — likely a typo. Not fatal (the
        # analysis can still run, just without excluding the home country),
        # but worth telling the caller so it can warn the user.
        pass

    sindex = foreign.sindex
    geod = Geod(ellps="WGS84")

    results = {}
    for az in azimuths_deg:
        far_lon, far_lat, _ = geod.fwd(lon, lat, az, max_distance_km * 1000.0)
        ray = LineString([(lon, lat), (far_lon, far_lat)])

        try:
            candidate_idx = list(sindex.query(ray, predicate="intersects"))
        except TypeError:
            # Older shapely/geopandas sindex signatures don't accept
            # predicate= for query(); fall back to a manual bbox filter.
            candidate_idx = list(sindex.query(ray))

        best_km = None
        best_name = None
        for idx in candidate_idx:
            poly = foreign.geometry.iloc[idx]
            try:
                inter = ray.intersection(poly.boundary)
            except Exception:
                continue
            for px, py in _extract_points(inter):
                _, _, dist_m = geod.inv(lon, lat, px, py)
                dist_km = dist_m / 1000.0
                if best_km is None or dist_km < best_km:
                    best_km = dist_km
                    best_name = _country_name(foreign.iloc[idx], name_cols)
        results[az] = (best_km, best_name) if return_countries else best_km

    return results