"""Validate drawn or typed field-analysis rectangles."""

import json
import io
import hashlib
import math
import re
import zipfile
from xml.etree import ElementTree as ET
from functools import lru_cache
from typing import Optional

from models import AnalysisArea


# About a 100 m square to a 3 km square. The upper bound keeps future 10 m
# satellite window reads small enough for an interactive classroom demo.
MIN_AREA_KM2 = 0.01
MAX_AREA_KM2 = 9.0
MAX_SIDE_KM = 5.0
SENTINEL2_MIN_LAT = -56.0
SENTINEL2_MAX_LAT = 84.0
ELONGATED_ASPECT_RATIO = 4.0


def area_shape_note(area: AnalysisArea) -> str | None:
    """Advise when a very narrow rectangle increases 10 m border-pixel mixing."""
    if area.aspect_ratio >= ELONGATED_ASPECT_RATIO:
        return (
            f"This rectangle is elongated ({area.aspect_ratio:.1f}:1). "
            "Narrow strips carry more border/mixed pixels at 10 m satellite resolution; "
            "draw tightly around one block if possible."
        )
    return None


def sentinel2_coverage_note(area: AnalysisArea) -> str | None:
    """Warn when a rectangle extends outside Sentinel-2 systematic land coverage."""
    if area.south < SENTINEL2_MIN_LAT or area.north > SENTINEL2_MAX_LAT:
        return (
            "This rectangle lies outside or crosses Sentinel-2's approximate "
            "systematic land coverage (56°S–84°N). Weather forecasts may still load, "
            "but recent satellite imagery may be unavailable."
        )
    return None

SAMPLE_PRESETS = {
    "Karnal, Haryana, India": AnalysisArea(south=29.748, west=77.048, north=29.752, east=77.052),
    "Beauce Region, France": AnalysisArea(south=48.248, west=1.698, north=48.252, east=1.702),
    "Riverina, NSW, Australia": AnalysisArea(south=-34.452, west=146.048, north=-34.448, east=146.052),
}
SAMPLE_AREA = SAMPLE_PRESETS["Karnal, Haryana, India"]


class LocationError(ValueError):
    """The selected rectangle cannot be used for this analysis."""


def validate_rectangle(south: float, west: float, north: float, east: float) -> AnalysisArea:
    values = (south, west, north, east)
    if any(isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) for value in values):
        raise LocationError("Enter four finite numeric coordinates.")
    if not (-90 <= south < north <= 90 and -180 <= west < east <= 180):
        raise LocationError("South must be below north, and west must be left of east. Rectangles crossing the 180° meridian are not supported; draw one side at a time.")

    area = AnalysisArea(float(south), float(west), float(north), float(east))
    north_south_km = 111.195 * (north - south)
    east_west_km = 111.195 * math.cos(math.radians(area.center[0])) * (east - west)
    if area.area_km2 < MIN_AREA_KM2:
        raise LocationError("This rectangle is too small for useful 10 m imagery. Enlarge it to at least 0.01 km² (about 1 hectare).")
    if area.area_km2 > MAX_AREA_KM2 or max(north_south_km, east_west_km) > MAX_SIDE_KM:
        raise LocationError("This rectangle is too large for a quick analysis. Reduce it to at most 9 km² and 5 km on each side.")
    return area


def rectangle_from_geojson(drawing: dict) -> AnalysisArea:
    """Accept only an axis-aligned GeoJSON rectangle from Folium Draw."""
    try:
        geometry = drawing.get("geometry", drawing)
        if geometry["type"] != "Polygon":
            raise LocationError("Use the rectangle tool to select an area.")
        ring = geometry["coordinates"][0]
        if len(ring) != 5 or any(len(point) < 2 for point in ring):
            raise LocationError("Draw one simple rectangle, then try again.")
        points = [(float(point[0]), float(point[1])) for point in ring]
    except LocationError:
        raise
    except (AttributeError, KeyError, IndexError, TypeError, ValueError) as exc:
        raise LocationError("The map returned an invalid rectangle. Clear it and draw again.") from exc

    if any(not math.isfinite(value) for point in points for value in point):
        raise LocationError("The map returned invalid coordinates. Clear the rectangle and draw again.")
    if points[0] != points[-1]:
        raise LocationError("The selected rectangle is not closed. Clear it and draw again.")

    corners = points[:-1]
    west, east = min(lon for lon, _ in corners), max(lon for lon, _ in corners)
    south, north = min(lat for _, lat in corners), max(lat for _, lat in corners)
    expected = {(west, south), (west, north), (east, south), (east, north)}
    if set(corners) != expected:
        raise LocationError("The selected shape is not a rectangle. Clear it and use Draw rectangle.")
    return validate_rectangle(south, west, north, east)


def import_geojson_rectangle(raw: bytes) -> AnalysisArea:
    """Read one valid analysis rectangle from a small GeoJSON file."""
    if not isinstance(raw, bytes) or len(raw) > 1_000_000:
        raise LocationError("Choose a GeoJSON file smaller than 1 MB.")
    try:
        document = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise LocationError("This file is not valid UTF-8 GeoJSON.") from exc
    if not isinstance(document, dict):
        raise LocationError("The GeoJSON must contain one rectangle.")
    if document.get("type") == "FeatureCollection":
        features = document.get("features")
        if not isinstance(features, list):
            raise LocationError("The GeoJSON feature collection is invalid.")
        polygons = [
            feature for feature in features
            if isinstance(feature, dict)
            and isinstance(feature.get("geometry"), dict)
            and feature["geometry"].get("type") == "Polygon"
        ]
        if len(polygons) != 1:
            raise LocationError("The GeoJSON must contain exactly one rectangle polygon.")
        candidate = polygons[0]
    elif document.get("type") in ("Feature", "Polygon"):
        candidate = document
    else:
        raise LocationError("Choose a GeoJSON Polygon, Feature, or FeatureCollection with one rectangle.")
    geometry = candidate.get("geometry", candidate)
    if not isinstance(geometry, dict) or not isinstance(geometry.get("coordinates"), list) or len(geometry["coordinates"]) != 1:
        raise LocationError("The imported polygon must be one simple rectangle without holes.")
    return rectangle_from_geojson(candidate)


def import_kml_rectangle(raw: bytes) -> AnalysisArea:
    """Read one simple rectangle polygon from a small KML document."""
    if not isinstance(raw, bytes) or len(raw) > 1_000_000:
        raise LocationError("Choose a KML file smaller than 1 MB.")
    if b"<!doctype" in raw.lower() or b"<!entity" in raw.lower():
        raise LocationError("KML document declarations and entities are not supported.")
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise LocationError("This file is not valid KML XML.") from exc
    if root.tag.split("}")[-1] != "kml":
        raise LocationError("Choose a KML document containing one rectangle polygon.")
    polygons = root.findall(".//{*}Polygon")
    if len(polygons) != 1:
        raise LocationError("The KML must contain exactly one rectangle polygon.")
    polygon = polygons[0]
    if polygon.findall("{*}innerBoundaryIs"):
        raise LocationError("The imported polygon must be one rectangle without holes.")
    boundaries = polygon.findall("{*}outerBoundaryIs")
    if len(boundaries) != 1:
        raise LocationError("The imported polygon needs one outer boundary.")
    coordinates = boundaries[0].find("{*}LinearRing/{*}coordinates")
    if coordinates is None or not coordinates.text:
        raise LocationError("The KML rectangle has no coordinates.")
    points = []
    try:
        for tuple_text in coordinates.text.split():
            values = tuple_text.split(",")
            if len(values) not in (2, 3) or not all(values):
                raise ValueError("Invalid coordinate tuple")
            lon, lat = float(values[0]), float(values[1])
            if len(values) == 3 and not math.isfinite(float(values[2])):
                raise ValueError("Invalid altitude")
            points.append([lon, lat])
    except ValueError as exc:
        raise LocationError("The KML rectangle has invalid coordinates.") from exc
    return rectangle_from_geojson({"type": "Polygon", "coordinates": [points]})


def import_bundle_rectangle(raw: bytes) -> AnalysisArea:
    """Restore only the rectangle from a CropScope offline ZIP bundle."""
    if not isinstance(raw, bytes) or len(raw) > 25_000_000:
        raise LocationError("Choose a CropScope ZIP bundle smaller than 25 MB.")
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            entries = archive.infolist()
            manifests = [item for item in entries if item.filename == "manifest.json"]
            boundaries = [item for item in entries if item.filename == "boundary.geojson"]
            if len(manifests) != 1 or len(boundaries) != 1:
                raise LocationError("The ZIP must contain one CropScope manifest and one boundary.geojson file.")
            if manifests[0].file_size > 100_000 or boundaries[0].file_size > 1_000_000:
                raise LocationError("The ZIP manifest or boundary is too large.")
            with archive.open(manifests[0]) as manifest_file:
                manifest_raw = manifest_file.read(100_001)
            manifest = json.loads(manifest_raw.decode("utf-8-sig"))
            if not isinstance(manifest, dict) or not isinstance(manifest.get("files"), list) or "boundary.geojson" not in manifest["files"]:
                raise LocationError("The ZIP does not have a valid CropScope file manifest.")
            with archive.open(boundaries[0]) as boundary_file:
                boundary = boundary_file.read(1_000_001)
            checksums = manifest.get("sha256")
            if checksums is not None:
                expected = checksums.get("boundary.geojson") if isinstance(checksums, dict) else None
                if not isinstance(expected, str) or len(expected) != 64 or expected != hashlib.sha256(boundary).hexdigest():
                    raise LocationError("The ZIP boundary does not match its manifest checksum.")
    except LocationError:
        raise
    except (zipfile.BadZipFile, RuntimeError, ValueError, UnicodeDecodeError, json.JSONDecodeError, KeyError, OSError) as exc:
        raise LocationError("This file is not a readable CropScope ZIP bundle.") from exc
    return import_geojson_rectangle(boundary)


def area_to_geojson(area: AnalysisArea, name: str | None = None) -> dict:
    """Export an AnalysisArea as standard RFC 7946 GeoJSON Feature."""
    coordinates = [
        [round(area.west, 6), round(area.south, 6)],
        [round(area.east, 6), round(area.south, 6)],
        [round(area.east, 6), round(area.north, 6)],
        [round(area.west, 6), round(area.north, 6)],
        [round(area.west, 6), round(area.south, 6)],
    ]
    return {
        "type": "Feature",
        "properties": {
            "name": name or "CropScope Analysis Area",
            "area_km2": round(area.area_km2, 4),
            "area_ha": round(area.area_ha, 3),
            "area_acres": round(area.area_acres, 3),
            "approx_width_km": round(area.width_km, 3),
            "approx_height_km": round(area.height_km, 3),
            "approx_perimeter_km": round(area.perimeter_km, 3),
            "aspect_ratio": round(area.aspect_ratio, 2),
            "center_latitude": round(area.center[0], 6),
            "center_longitude": round(area.center[1], 6),
            "center_dms": format_dms(*area.center),
            "bounds": {
                "south": round(area.south, 6),
                "west": round(area.west, 6),
                "north": round(area.north, 6),
                "east": round(area.east, 6),
            },
        },
        "geometry": {
            "type": "Polygon",
            "coordinates": [coordinates],
        },
    }


def _to_dms(value: float, pos_hemi: str, neg_hemi: str) -> str:
    hemi = pos_hemi if value >= 0 else neg_hemi
    total_seconds = round(abs(value) * 3600.0, 1)
    degrees = int(total_seconds // 3600)
    remaining = total_seconds - degrees * 3600
    minutes = int(remaining // 60)
    seconds = round(remaining - minutes * 60, 1)
    if seconds >= 60.0:
        seconds = 0.0
        minutes += 1
    if minutes >= 60:
        minutes = 0
        degrees += 1
    return f'{degrees}°{minutes:02d}\'{seconds:04.1f}"{hemi}'


def format_dms(latitude: float, longitude: float) -> str:
    """Format a WGS84 decimal coordinate pair in degrees, minutes, and seconds."""
    return f"{_to_dms(latitude, 'N', 'S')}, {_to_dms(longitude, 'E', 'W')}"


def format_area_bounds(area: AnalysisArea, decimals: int = 4) -> str:
    """Return a concise S/W/N/E coordinate summary string for an analysis rectangle."""
    return (
        f"S {area.south:.{decimals}f}°, W {area.west:.{decimals}f}°, "
        f"N {area.north:.{decimals}f}°, E {area.east:.{decimals}f}°"
    )


def distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle Haversine distance in kilometers between two WGS84 points."""
    coords = (lat1, lon1, lat2, lon2)
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in coords):
        raise LocationError("Distance calculation requires four finite numeric coordinates.")
    if not (-90 <= lat1 <= 90 and -90 <= lat2 <= 90 and -180 <= lon1 <= 180 and -180 <= lon2 <= 180):
        raise LocationError("Coordinates must be within valid latitude/longitude bounds.")
    earth_radius_km = 6371.0088
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)
    a = math.sin(d_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    return 2.0 * earth_radius_km * math.asin(min(1.0, math.sqrt(a)))


def distance_from_center_km(area: AnalysisArea, latitude: float, longitude: float) -> float:
    """Return great-circle distance in kilometers from the rectangle center to a point."""
    return distance_km(area.center[0], area.center[1], latitude, longitude)


def bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Initial great-circle forward bearing in degrees [0, 360) from point 1 to point 2."""
    coords = (lat1, lon1, lat2, lon2)
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in coords):
        raise LocationError("Bearing calculation requires four finite numeric coordinates.")
    if not (-90 <= lat1 <= 90 and -90 <= lat2 <= 90 and -180 <= lon1 <= 180 and -180 <= lon2 <= 180):
        raise LocationError("Coordinates must be within valid latitude/longitude bounds.")
    if lat1 == lat2 and lon1 == lon2:
        return 0.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_lambda = math.radians(lon2 - lon1)
    y = math.sin(d_lambda) * math.cos(phi2)
    x = math.cos(phi1) * math.sin(phi2) - math.sin(phi1) * math.cos(phi2) * math.cos(d_lambda)
    return round((math.degrees(math.atan2(y, x)) + 360.0) % 360.0, 1)


def compass_bearing(lat1: float, lon1: float, lat2: float, lon2: float) -> str:
    """Return an 8-point compass direction (N..NW) from point 1 to point 2."""
    labels = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")
    deg = bearing_deg(lat1, lon1, lat2, lon2)
    return labels[int(((deg % 360.0) + 22.5) // 45.0) % 8]


def edge_midpoints(area: AnalysisArea) -> dict[str, tuple[float, float]]:
    """Return (lat, lon) midpoints along the north, south, east, and west rectangle edges."""
    lat_mid, lon_mid = area.center
    return {
        "north": (round(area.north, 6), round(lon_mid, 6)),
        "south": (round(area.south, 6), round(lon_mid, 6)),
        "east": (round(lat_mid, 6), round(area.east, 6)),
        "west": (round(lat_mid, 6), round(area.west, 6)),
    }


def rectangle_corners(area: AnalysisArea) -> dict[str, tuple[float, float]]:
    """Return named (lat, lon) corner pairs for an analysis rectangle."""
    return {
        "south_west": (round(area.south, 6), round(area.west, 6)),
        "south_east": (round(area.south, 6), round(area.east, 6)),
        "north_east": (round(area.north, 6), round(area.east, 6)),
        "north_west": (round(area.north, 6), round(area.west, 6)),
    }


def area_contains_point(area: AnalysisArea, latitude: float, longitude: float) -> bool:
    """Return True when a finite WGS84 point falls inside or on the rectangle boundary."""
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in (latitude, longitude)):
        return False
    return area.south <= float(latitude) <= area.north and area.west <= float(longitude) <= area.east


def areas_overlap(first: AnalysisArea, second: AnalysisArea) -> bool:
    """Return True when two analysis rectangles share positive interior area."""
    return (
        min(first.north, second.north) > max(first.south, second.south)
        and min(first.east, second.east) > max(first.west, second.west)
    )


def area_overlap_ratio(first: AnalysisArea, second: AnalysisArea) -> float:
    """Return approximate intersection-over-union (IoU) in [0.0, 1.0] for two rectangles."""
    lat_ov = max(0.0, min(first.north, second.north) - max(first.south, second.south))
    lon_ov = max(0.0, min(first.east, second.east) - max(first.west, second.west))
    inter = lat_ov * lon_ov
    if inter <= 0.0:
        return 0.0
    a1 = (first.north - first.south) * (first.east - first.west)
    a2 = (second.north - second.south) * (second.east - second.west)
    union = a1 + a2 - inter
    return round(min(1.0, inter / union), 4) if union > 0.0 else 0.0


def validate_point(latitude: float, longitude: float) -> tuple[float, float]:
    """Validate a single finite WGS84 latitude/longitude coordinate pair."""
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in (latitude, longitude)):
        raise LocationError("Enter two finite numeric coordinates.")
    lat, lon = float(latitude), float(longitude)
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        raise LocationError("Latitude must be in [-90, 90] and longitude in [-180, 180].")
    return lat, lon


def area_summary_dict(area: AnalysisArea) -> dict[str, object]:
    """Return canonical geometry metadata and shape/coverage notes for an analysis area."""
    return {
        "south": area.south,
        "west": area.west,
        "north": area.north,
        "east": area.east,
        "center": [round(area.center[0], 6), round(area.center[1], 6)],
        "center_dms": format_dms(*area.center),
        "area_km2": round(area.area_km2, 4),
        "area_ha": round(area.area_ha, 3),
        "area_acres": round(area.area_acres, 3),
        "approx_width_km": round(area.width_km, 3),
        "approx_height_km": round(area.height_km, 3),
        "approx_perimeter_km": round(area.perimeter_km, 3),
        "aspect_ratio": round(area.aspect_ratio, 2),
        "shape_note": area_shape_note(area),
        "sentinel2_coverage_note": sentinel2_coverage_note(area),
    }


def generate_area_geojson_str(area: AnalysisArea, name: str | None = None) -> str:
    """Serialize the GeoJSON feature representation as formatted JSON string."""
    return json.dumps(area_to_geojson(area, name), indent=2)


def area_from_coordinates(latitude: float, longitude: float, side_km: float = 0.5) -> AnalysisArea:
    """Create an AnalysisArea square centered on (latitude, longitude) with side length in km.

    Default 0.5 km creates an approximate 25 ha field square, suitable for agricultural analysis.
    """
    if not isinstance(latitude, (int, float)) or not isinstance(longitude, (int, float)):
        raise LocationError("Latitude and longitude must be numeric.")
    if not math.isfinite(latitude) or not math.isfinite(longitude):
        raise LocationError("Latitude and longitude must be finite numbers.")
    if not (-90.0 <= latitude <= 90.0):
        raise LocationError(f"Latitude must be between -90 and 90 degrees (got {latitude}).")
    if not (-180.0 <= longitude <= 180.0):
        raise LocationError(f"Longitude must be between -180 and 180 degrees (got {longitude}).")
    if not (0.1 <= side_km <= MAX_SIDE_KM):
        raise LocationError(f"Field extent side must be between 0.1 km and {MAX_SIDE_KM} km.")

    half_side = side_km / 2.0
    delta_lat = half_side / 111.195
    cos_lat = math.cos(math.radians(latitude))
    delta_lon = half_side / (111.195 * max(cos_lat, 1e-4))

    south = max(-90.0, latitude - delta_lat)
    north = min(90.0, latitude + delta_lat)
    west = longitude - delta_lon
    east = longitude + delta_lon

    if west < -180.0 or east > 180.0:
        raise LocationError("Field rectangle crosses the 180° meridian, which is not supported; enter custom bounds.")

    return validate_rectangle(south, west, north, east)


def parse_coordinate_string(coord_str: str) -> tuple[float, float]:
    """Parse common coordinate string formats like '29.748, 77.048', '29.748° N, 77.048° E', etc.

    Returns (latitude, longitude) or raises LocationError.
    """
    if not coord_str or not coord_str.strip():
        raise LocationError("Enter coordinate text, e.g. '29.749, 77.050'.")
    cleaned = coord_str.strip()

    # Pattern for lat/lon with optional hemisphere letters N/S/E/W and degree symbols
    match = re.search(
        r"^\s*([+-]?\d+(?:\.\d+)?)\s*°?\s*([NSns])?\s*[,;/ ]\s*([+-]?\d+(?:\.\d+)?)\s*°?\s*([EWew])?\s*$",
        cleaned,
    )
    if match:
        lat_val = float(match.group(1))
        lat_dir = match.group(2)
        lon_val = float(match.group(3))
        lon_dir = match.group(4)
        if lat_dir and lat_dir.upper() == "S":
            lat_val = -abs(lat_val)
        elif lat_dir and lat_dir.upper() == "N":
            lat_val = abs(lat_val)
        if lon_dir and lon_dir.upper() == "W":
            lon_val = -abs(lon_val)
        elif lon_dir and lon_dir.upper() == "E":
            lon_val = abs(lon_val)
        if not (-90.0 <= lat_val <= 90.0):
            raise LocationError(f"Latitude {lat_val}° is out of bounds (-90° to 90°).")
        if not (-180.0 <= lon_val <= 180.0):
            raise LocationError(f"Longitude {lon_val}° is out of bounds (-180° to 180°).")
        return (lat_val, lon_val)

    # Standard comma or whitespace separated numbers
    parts = re.split(r"[,;\s]+", cleaned)
    if len(parts) == 2:
        try:
            lat_val, lon_val = float(parts[0]), float(parts[1])
            if not (-90.0 <= lat_val <= 90.0):
                raise LocationError(f"Latitude {lat_val}° is out of bounds (-90° to 90°).")
            if not (-180.0 <= lon_val <= 180.0):
                raise LocationError(f"Longitude {lon_val}° is out of bounds (-180° to 180°).")
            return (lat_val, lon_val)
        except ValueError:
            pass

    raise LocationError("Could not recognize coordinates. Examples: '29.7495, 77.0502' or '48.25 N, 1.70 E'.")


def parse_boundary_string(bound_str: str) -> tuple[float, float, float, float]:
    """Parse four boundary coordinates from a text string.

    Accepts:
    - Labeled format: 'N: 29.752, S: 29.748, W: 77.048, E: 77.052' or '29.752 N, 29.748 S, 77.048 W, 77.052 E'
    - Four numbers: UI order 'North, South, West, East' (e.g. '29.752, 29.748, 77.048, 77.052')
      or standard bounding box formats.
    - GeoJSON polygon coordinates (e.g. '[[77.048, 29.748], ...]')

    Returns (north, south, west, east) as floats or raises LocationError.
    """
    if not bound_str or not bound_str.strip():
        raise LocationError("Enter boundary coordinates, e.g. '29.752, 29.748, 77.048, 77.052'.")

    text = bound_str.strip()

    # 1. Labeled format with N, S, W, E
    labeled = {}
    for direction in ["north", "south", "west", "east"]:
        m = re.search(rf"\b{direction}\s*[:=]?\s*([+-]?\d+(?:\.\d+)?)", text, re.IGNORECASE)
        if m:
            labeled[direction[0].upper()] = float(m.group(1))

    if len(labeled) < 4:
        for d in ["N", "S", "W", "E"]:
            if d not in labeled:
                m = re.search(rf"\b{d}\s*[:=]\s*([+-]?\d+(?:\.\d+)?)", text, re.IGNORECASE)
                if not m:
                    m = re.search(rf"([+-]?\d+(?:\.\d+)?)\s*°?\s*{d}\b", text, re.IGNORECASE)
                if m:
                    labeled[d] = float(m.group(1))

    if len(labeled) == 4:
        north, south, west, east = labeled["N"], labeled["S"], labeled["W"], labeled["E"]
    else:
        # Extract numbers
        numbers = [float(x) for x in re.findall(r"[+-]?\d+(?:\.\d+)?", text)]

        if len(numbers) == 4:
            n1, n2, n3, n4 = numbers
            diff_adj = max(abs(n1 - n2), abs(n3 - n4))
            diff_alt = max(abs(n1 - n3), abs(n2 - n4))

            if diff_alt < diff_adj:
                # Alternating pairs: (n1, n3) and (n2, n4)
                if abs(n1) > 90 or abs(n3) > 90:
                    west, east = min(n1, n3), max(n1, n3)
                    south, north = min(n2, n4), max(n2, n4)
                elif abs(n2) > 90 or abs(n4) > 90:
                    south, north = min(n1, n3), max(n1, n3)
                    west, east = min(n2, n4), max(n2, n4)
                else:
                    south, north = min(n1, n3), max(n1, n3)
                    west, east = min(n2, n4), max(n2, n4)
            else:
                # Adjacent pairs: (n1, n2) and (n3, n4)
                south, north = min(n1, n2), max(n1, n2)
                west, east = min(n3, n4), max(n3, n4)
        elif len(numbers) >= 8:
            pairs_x = numbers[0::2]
            pairs_y = numbers[1::2]
            if any(abs(x) > 90 for x in pairs_x):
                lons, lats = pairs_x, pairs_y
            elif any(abs(y) > 90 for y in pairs_y):
                lats, lons = pairs_x, pairs_y
            else:
                lons, lats = pairs_x, pairs_y
            north, south, west, east = max(lats), min(lats), min(lons), max(lons)
        else:
            raise LocationError(
                f"Could not parse 4 boundary coordinates from '{bound_str}'. "
                "Provide North, South, West, East (e.g. '29.752, 29.748, 77.048, 77.052') or labeled 'N:..., S:..., W:..., E:...'"
            )

    if not (-90.0 <= south <= 90.0 and -90.0 <= north <= 90.0):
        raise LocationError(f"Latitude must be between -90 and 90 degrees (got South={south}, North={north}).")
    if not (-180.0 <= west <= 180.0 and -180.0 <= east <= 180.0):
        raise LocationError(f"Longitude must be between -180 and 180 degrees (got West={west}, East={east}).")
    if south >= north:
        raise LocationError(f"South latitude ({south}) must be strictly less than North latitude ({north}).")
    if west >= east:
        raise LocationError(f"West longitude ({west}) must be strictly less than East longitude ({east}).")

    return north, south, west, east


def get_ip_location(ip: Optional[str] = None, timeout: float = 3.0) -> tuple[float, float, str]:
    """Detect approximate location from public IP geolocation.

    Returns (latitude, longitude, display_name).
    Raises LocationError if geolocation fails or is unreachable.
    """
    from urllib.error import HTTPError, URLError
    from urllib.request import Request, urlopen

    endpoint = f"http://ip-api.com/json/{ip}" if ip else "http://ip-api.com/json/"
    req = Request(
        endpoint,
        headers={"User-Agent": "CropScope/1.0 (Agricultural Remote Sensing)"},
    )
    try:
        with urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            if data.get("status") == "success":
                lat = float(data["lat"])
                lon = float(data["lon"])
                city = data.get("city", "")
                region = data.get("regionName", "")
                country = data.get("country", "")
                parts = [p for p in (city, region, country) if p]
                label = ", ".join(parts) or "Current Network Location"
                return lat, lon, label
            raise LocationError("IP geolocation service did not return coordinates.")
    except (URLError, HTTPError, TimeoutError, ValueError, KeyError) as exc:
        raise LocationError(f"Could not automatically detect location: {exc}") from exc


@lru_cache(maxsize=128)
def search_locations(query: str, count: int = 5, timeout: float = 6.0) -> list[dict]:
    """Search global locations by name using Open-Meteo Geocoding API.

    Returns a list of dictionaries with keys:
    'name', 'latitude', 'longitude', 'admin1', 'country', 'label'.
    """
    if not query or not query.strip():
        return []

    from urllib.error import HTTPError, URLError
    from urllib.parse import urlencode
    from urllib.request import Request, urlopen

    params = {
        "name": query.strip(),
        "count": max(1, min(count, 10)),
        "language": "en",
        "format": "json",
    }
    url = f"https://geocoding-api.open-meteo.com/v1/search?{urlencode(params)}"
    req = Request(url, headers={"User-Agent": "CropScope/1.0 (Agricultural Remote Sensing)"})
    try:
        with urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            raw_results = data.get("results", [])
            output = []
            for item in raw_results:
                name = item.get("name", "")
                admin1 = item.get("admin1", "")
                country = item.get("country", "")
                parts = [p for p in (name, admin1, country) if p]
                label = ", ".join(parts) or name
                output.append({
                    "name": name,
                    "latitude": float(item["latitude"]),
                    "longitude": float(item["longitude"]),
                    "admin1": admin1,
                    "country": country,
                    "label": label,
                })
            return output
    except (URLError, HTTPError, TimeoutError, ValueError, KeyError) as exc:
        raise LocationError(f"Location search failed: {exc}") from exc
