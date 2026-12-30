"""Read selected-area Sentinel-2 bands and calculate cloud-masked NDVI."""

import io
import json
import math
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import numpy as np
import rasterio
from PIL import Image
from rasterio.errors import RasterioError
from rasterio.enums import Resampling
from rasterio.vrt import WarpedVRT
from rasterio.warp import transform_bounds
from rasterio.windows import from_bounds

from models import AnalysisArea, SatelliteResult


SEARCH_URL = "https://earth-search.aws.element84.com/v1/search"
COLLECTION = "sentinel-2-c1-l2a"
LOOKBACK_DAYS = 35
MAX_SCENE_CLOUD_PERCENT = 60.0
MAX_CANDIDATES = 4
SATELLITE_BUDGET_SECONDS = 90
MIN_VALID_PIXEL_PERCENT = 10.0
MIN_QUADRANT_VALID_PERCENT = 10.0
# SCL: vegetation, bare soil, water. All remaining classes are uncertain,
# shadows, clouds, snow, saturated/defective, or no data.
CLEAR_SCL_CLASSES = (4, 5, 6)


class SatelliteError(Exception):
    """Satellite metadata or pixels could not be retrieved safely."""


class NoSceneError(SatelliteError):
    """No usable recent scene was found for this rectangle."""


@dataclass(frozen=True)
class BandWindow:
    pixels: np.ma.MaskedArray
    transform: rasterio.Affine
    crs: rasterio.crs.CRS


@dataclass(frozen=True)
class ObservationCoverage:
    usable_area_ha: float
    masked_area_ha: float
    scene_age_days: int


@dataclass(frozen=True)
class PixelGridSummary:
    total_pixels: int
    usable_pixels_approx: int
    masked_pixels_approx: int
    pixel_width_m: float
    pixel_height_m: float


def pixel_grid_summary(result: SatelliteResult) -> PixelGridSummary | None:
    """Estimate pixel counts and ground spacing across the cropped scene window."""
    if result.width <= 0 or result.height <= 0:
        return None
    total = result.width * result.height
    usable_fraction = min(100.0, max(0.0, result.valid_pixel_percent)) / 100.0
    usable = round(total * usable_fraction)
    return PixelGridSummary(
        total_pixels=total,
        usable_pixels_approx=usable,
        masked_pixels_approx=total - usable,
        pixel_width_m=round((result.area.width_km * 1000.0) / result.width, 1),
        pixel_height_m=round((result.area.height_km * 1000.0) / result.height, 1),
    )


def scene_age_days(result: SatelliteResult, *, as_of: datetime | None = None) -> int:
    """Return non-negative whole days between acquisition UTC date and reference date."""
    now = as_of or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    acq = result.acquired_at_utc
    if acq.tzinfo is None:
        acq = acq.replace(tzinfo=timezone.utc)
    return max(0, (now.astimezone(timezone.utc).date() - acq.astimezone(timezone.utc).date()).days)


def scene_is_aged(result: SatelliteResult, *, max_days: int = 14, as_of: datetime | None = None) -> bool:
    """Return True when a satellite scene is older than max_days relative to as_of."""
    return scene_age_days(result, as_of=as_of) > max_days


def observation_coverage(result: SatelliteResult, *, as_of: datetime | None = None) -> ObservationCoverage:
    """Estimate represented area and scene age from the selected rectangle."""
    age = scene_age_days(result, as_of=as_of)
    usable_ha = valid_area_ha(result)
    return ObservationCoverage(usable_ha, result.area.area_ha - usable_ha, age)


def valid_area_ha(result: SatelliteResult) -> float:
    """Return approximate cloud-free observed area in hectares within the rectangle."""
    usable_fraction = min(100.0, max(0.0, result.valid_pixel_percent)) / 100.0
    return result.area.area_ha * usable_fraction


def search_scenes(area: AnalysisArea, *, now: datetime | None = None) -> list[dict]:
    """Search the whole rectangle, then rank recent scenes by cloud and age."""
    now = now or datetime.now(timezone.utc)
    start = now - timedelta(days=LOOKBACK_DAYS)
    body = {
        "collections": [COLLECTION],
        "bbox": [area.west, area.south, area.east, area.north],
        "datetime": f"{start:%Y-%m-%dT%H:%M:%SZ}/{now:%Y-%m-%dT%H:%M:%SZ}",
        "limit": 100,
        "sortby": [{"field": "properties.datetime", "direction": "desc"}],
    }
    request = Request(
        SEARCH_URL,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": "CropScope/0.2 (student satellite demo)"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=20) as response:
            payload = json.load(response)
    except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
        raise SatelliteError("Could not search Sentinel-2 scenes. Try again later.") from exc

    if not isinstance(payload, dict) or not isinstance(payload.get("features"), list):
        raise SatelliteError("The satellite catalog returned an invalid scene list.")

    candidates = []
    for item in payload["features"]:
        try:
            if item["collection"] != COLLECTION:
                continue
            if not isinstance(item["id"], str) or not item["id"]:
                continue
            acquired = datetime.fromisoformat(item["properties"]["datetime"].replace("Z", "+00:00"))
            cloud = float(item["properties"]["eo:cloud_cover"])
            assets = item["assets"]
            if not all(isinstance(assets[band]["href"], str) and assets[band]["href"].startswith("https://") for band in ("red", "nir", "scl")):
                continue
            _reflectance_scale_offset(assets["red"])
            _reflectance_scale_offset(assets["nir"])
            if not (acquired.tzinfo and start <= acquired <= now and math.isfinite(cloud) and 0 <= cloud <= MAX_SCENE_CLOUD_PERCENT):
                continue
            candidates.append(item)
        except (KeyError, TypeError, ValueError, OverflowError, SatelliteError):
            continue

    candidates.sort(key=lambda item: (
        float(item["properties"]["eo:cloud_cover"]) +
        (now - datetime.fromisoformat(item["properties"]["datetime"].replace("Z", "+00:00"))).total_seconds() / 86400 * 0.4,
        item["id"],
    ))
    return candidates[:MAX_CANDIDATES]


def _reflectance_scale_offset(asset: dict) -> tuple[float, float]:
    """Use the STAC asset's radiometric conversion; never guess the offset."""
    try:
        band = asset["raster:bands"][0]
        scale, offset = float(band["scale"]), float(band["offset"])
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise SatelliteError("A scene is missing red or NIR reflectance scale/offset metadata.") from exc
    if not (math.isfinite(scale) and scale > 0 and math.isfinite(offset)):
        raise SatelliteError("A scene has invalid reflectance scale/offset metadata.")
    return scale, offset


def _read_band(href: str, area: AnalysisArea) -> BandWindow:
    """Read a bounded native-resolution COG window; reject partial tile coverage."""
    with rasterio.Env(
        GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
        GDAL_HTTP_TIMEOUT="15",
        GDAL_HTTP_MAX_RETRY="1",
        AWS_NO_SIGN_REQUEST="YES",
    ):
        with rasterio.open(href) as src:
            if src.crs is None or src.count < 1:
                raise SatelliteError("A scene band has no usable coordinate system or pixels.")
            left, bottom, right, top = transform_bounds(
                "EPSG:4326", src.crs, area.west, area.south, area.east, area.north,
                densify_pts=21,
            )
            floating = from_bounds(left, bottom, right, top, transform=src.transform)
            window = floating.round_offsets().round_lengths()
            if (window.width < 1 or window.height < 1 or window.width > 1024 or window.height > 1024):
                raise SatelliteError("The selected area's image window is outside the supported size.")
            if (window.col_off < 0 or window.row_off < 0 or
                    window.col_off + window.width > src.width or
                    window.row_off + window.height > src.height):
                raise SatelliteError("This scene covers only part of the selected rectangle.")
            pixels = src.read(1, window=window, masked=True)
            if pixels.size == 0 or np.ma.count(pixels) < pixels.size * 0.95:
                raise SatelliteError("This scene has incomplete band coverage over the rectangle.")
            return BandWindow(pixels, src.window_transform(window), src.crs)


def _read_aligned_band(href: str, reference: BandWindow) -> np.ma.MaskedArray:
    """Resample only the selected window onto the 10 m red grid."""
    height, width = reference.pixels.shape
    with rasterio.Env(
        GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", GDAL_HTTP_TIMEOUT="15",
        GDAL_HTTP_MAX_RETRY="1", AWS_NO_SIGN_REQUEST="YES",
    ):
        with rasterio.open(href) as src:
            if src.crs is None or src.count < 1:
                raise SatelliteError("A scene layer has no usable coordinate system or pixels.")
            with WarpedVRT(
                src, crs=reference.crs, transform=reference.transform,
                width=width, height=height, resampling=Resampling.nearest,
            ) as aligned:
                return aligned.read(1, masked=True)


def _read_true_color(href: str, reference: BandWindow) -> np.ma.MaskedArray:
    """Read a 3-band (RGB) true-color COG window aligned with the reference band."""
    height, width = reference.pixels.shape
    with rasterio.Env(
        GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", GDAL_HTTP_TIMEOUT="15",
        GDAL_HTTP_MAX_RETRY="1", AWS_NO_SIGN_REQUEST="YES",
    ):
        with rasterio.open(href) as src:
            if src.crs is None or src.count < 3:
                raise SatelliteError("A scene visual layer has no usable coordinate system or 3-band pixels.")
            with WarpedVRT(
                src, crs=reference.crs, transform=reference.transform,
                width=width, height=height, resampling=Resampling.nearest,
            ) as aligned:
                return aligned.read([1, 2, 3], masked=True)


def _true_color_png(data: np.ma.MaskedArray) -> bytes:
    """Encode (3, H, W) RGB masked array to RGBA PNG preserving true colors."""
    if data.shape[0] != 3:
        raise SatelliteError("Expected 3-band RGB data for true-color image.")
    rgb = np.transpose(data.filled(0), (1, 2, 0)).astype(np.uint8)
    if np.ma.is_masked(data):
        alpha = (~np.ma.getmaskarray(data).any(axis=0)).astype(np.uint8) * 255
    else:
        alpha = np.full(rgb.shape[:2], 255, dtype=np.uint8)
    rgba = np.dstack((rgb, alpha))
    output = io.BytesIO()
    Image.fromarray(rgba, mode="RGBA").save(output, format="PNG")
    return output.getvalue()


def _fetch_thumbnail(href: str) -> bytes | None:
    """Safely fetch a quicklook/thumbnail image of the satellite scene."""
    try:
        req = Request(href, headers={"User-Agent": "CropScope/0.2 (satellite demo)"})
        with urlopen(req, timeout=8) as resp:
            return resp.read()
    except (HTTPError, URLError, TimeoutError, OSError, ValueError):
        return None


def _ndvi(red: np.ma.MaskedArray, nir: np.ma.MaskedArray,
          scl: np.ma.MaskedArray, red_scale: tuple[float, float],
          nir_scale: tuple[float, float]) -> np.ma.MaskedArray:
    """Calculate NDVI from reflectance where both bands and SCL are valid."""
    if red.shape != nir.shape or red.shape != scl.shape:
        raise SatelliteError("The scene layers could not be aligned for NDVI.")
    red_values = red.astype(np.float32).filled(np.nan) * red_scale[0] + red_scale[1]
    nir_values = nir.astype(np.float32).filled(np.nan) * nir_scale[0] + nir_scale[1]
    scl_values = scl.filled(0)
    denominator = nir_values + red_values
    valid = (
        ~np.ma.getmaskarray(red) & ~np.ma.getmaskarray(nir) &
        ~np.ma.getmaskarray(scl) & np.isin(scl_values, CLEAR_SCL_CLASSES) &
        np.isfinite(red_values) & np.isfinite(nir_values) &
        (red_values >= 0) & (nir_values >= 0) & (denominator > 0)
    )
    values = np.zeros(red.shape, dtype=np.float32)
    np.divide(nir_values - red_values, denominator, out=values, where=valid)
    valid &= np.isfinite(values) & (values >= -1) & (values <= 1)
    return np.ma.array(values, mask=~valid)


def _savi(red: np.ma.MaskedArray, nir: np.ma.MaskedArray,
          scl: np.ma.MaskedArray, red_scale: tuple[float, float],
          nir_scale: tuple[float, float], l_factor: float = 0.5) -> np.ma.MaskedArray:
    """Calculate Soil-Adjusted Vegetation Index (SAVI) with soil factor L (default 0.5)."""
    if red.shape != nir.shape or red.shape != scl.shape:
        raise SatelliteError("The scene layers could not be aligned for SAVI.")
    red_values = red.astype(np.float32).filled(np.nan) * red_scale[0] + red_scale[1]
    nir_values = nir.astype(np.float32).filled(np.nan) * nir_scale[0] + nir_scale[1]
    scl_values = scl.filled(0)
    denominator = nir_values + red_values + l_factor
    valid = (
        ~np.ma.getmaskarray(red) & ~np.ma.getmaskarray(nir) &
        ~np.ma.getmaskarray(scl) & np.isin(scl_values, CLEAR_SCL_CLASSES) &
        np.isfinite(red_values) & np.isfinite(nir_values) &
        (red_values >= 0) & (nir_values >= 0) & (denominator > 0)
    )
    values = np.zeros(red.shape, dtype=np.float32)
    np.divide((nir_values - red_values) * (1.0 + l_factor), denominator, out=values, where=valid)
    valid &= np.isfinite(values) & (values >= -1.5) & (values <= 1.5)
    return np.ma.array(values, mask=~valid)


def active_vegetation_pct(canopy_zones: dict[str, float] | None) -> float | None:
    """Return combined percentage of Dense + Moderate canopy cover (NDVI > 0.35)."""
    if not isinstance(canopy_zones, dict) or len(canopy_zones) < 2:
        return None
    values = list(canopy_zones.values())
    dense, moderate = values[0], values[1]
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in (dense, moderate)):
        return None
    return round(min(100.0, max(0.0, float(dense) + float(moderate))), 1)


def ndvi_band_label(value: float | None) -> str | None:
    """Map a single finite NDVI reading in [-1, 1] to its agronomic greenness band."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    ndvi = float(value)
    if ndvi < -1.0 or ndvi > 1.0:
        return None
    if ndvi < 0.0:
        return "Water / negative"
    if ndvi < 0.20:
        return "Bare soil / non-vegetated"
    if ndvi < 0.35:
        return "Sparse / emerging"
    if ndvi <= 0.60:
        return "Moderate canopy"
    return "Dense canopy"


def dominant_canopy_zone(canopy_zones: dict[str, float] | None) -> tuple[str, float] | None:
    """Return the single canopy tier holding the largest share of clear pixels."""
    if not isinstance(canopy_zones, dict) or not canopy_zones:
        return None
    valid = [
        (str(name), float(pct))
        for name, pct in canopy_zones.items()
        if not isinstance(pct, bool) and isinstance(pct, (int, float)) and math.isfinite(pct)
    ]
    if not valid:
        return None
    label, value = max(valid, key=lambda item: item[1])
    return label, round(value, 1)


def canopy_cover_summary(canopy_zones: dict[str, float] | None) -> dict[str, float | int | str | None] | None:
    """Summarize active vegetation cover, dominant tier, and tier count from canopy zones."""
    dom = dominant_canopy_zone(canopy_zones)
    if dom is None:
        return None
    return {
        "active_pct": active_vegetation_pct(canopy_zones),
        "dominant_tier": dom[0],
        "dominant_pct": dom[1],
        "tier_count": len(canopy_zones or {}),
    }


def compute_canopy_zones(ndvi: np.ma.MaskedArray) -> dict[str, float]:
    """Calculate the percentage of valid pixels within agronomic vegetation tiers."""
    valid_pixels = ndvi.compressed()
    total = len(valid_pixels)
    if total == 0:
        return {
            "Dense Canopy (>0.60)": 0.0,
            "Moderate Canopy (0.35-0.60)": 0.0,
            "Sparse / Emerging (0.20-0.35)": 0.0,
            "Bare Soil / Non-Vegetated (0.00-0.20)": 0.0,
            "Water / Negative Index (<0.00)": 0.0,
        }
    dense = float(np.count_nonzero(valid_pixels > 0.60)) / total * 100.0
    moderate = float(np.count_nonzero((valid_pixels >= 0.35) & (valid_pixels <= 0.60))) / total * 100.0
    sparse = float(np.count_nonzero((valid_pixels >= 0.20) & (valid_pixels < 0.35))) / total * 100.0
    bare = float(np.count_nonzero((valid_pixels >= 0.00) & (valid_pixels < 0.20))) / total * 100.0
    water_neg = float(np.count_nonzero(valid_pixels < 0.00)) / total * 100.0

    return {
        "Dense Canopy (>0.60)": round(dense, 1),
        "Moderate Canopy (0.35-0.60)": round(moderate, 1),
        "Sparse / Emerging (0.20-0.35)": round(sparse, 1),
        "Bare Soil / Non-Vegetated (0.00-0.20)": round(bare, 1),
        "Water / Negative Index (<0.00)": round(water_neg, 1),
    }


def compute_spatial_scouting_metrics(
    ndvi: np.ma.MaskedArray,
) -> tuple[float | None, float | None, dict[str, dict[str, float]] | None]:
    """Compute canopy spatial uniformity and NW/NE/SW/SE quadrant health breakdown."""
    valid_pixels = ndvi.compressed()
    if len(valid_pixels) == 0:
        return None, None, None

    ndvi_std = round(float(np.std(valid_pixels)), 4)
    # Map dispersion (0.0..0.5) to an intuitive 0-100% uniformity index.
    uniformity = round(max(0.0, min(100.0, (1.0 - min(ndvi_std, 0.5) / 0.5) * 100.0)), 1)

    height, width = ndvi.shape
    if height < 2 or width < 2:
        return ndvi_std, uniformity, None

    mid_r, mid_c = height // 2, width // 2
    slices = {
        "North-West": ndvi[:mid_r, :mid_c],
        "North-East": ndvi[:mid_r, mid_c:],
        "South-West": ndvi[mid_r:, :mid_c],
        "South-East": ndvi[mid_r:, mid_c:],
    }
    quadrants: dict[str, dict[str, float]] = {}
    for label, sub in slices.items():
        q_valid = sub.compressed()
        if len(q_valid) == 0:
            continue
        quadrants[label] = {
            "mean_ndvi": round(float(np.mean(q_valid)), 3),
            "low_vigor_pct": round(float(np.count_nonzero(q_valid < 0.35)) / len(q_valid) * 100.0, 1),
            "valid_pct": round(len(q_valid) / sub.size * 100.0, 1),
        }
    return ndvi_std, uniformity, (quadrants or None)


def rank_scouting_quadrants(quadrant_stats: dict[str, dict[str, float]] | None) -> list[dict[str, float | str | int]]:
    """Order quadrants with enough clear pixels by relative canopy greenness."""
    if not isinstance(quadrant_stats, dict):
        return []
    eligible = []
    for label, values in quadrant_stats.items():
        if not isinstance(values, dict):
            continue
        try:
            mean = float(values["mean_ndvi"])
            sparse = float(values["low_vigor_pct"])
            valid = float(values["valid_pct"])
        except (KeyError, TypeError, ValueError):
            continue
        if not (math.isfinite(mean) and -1 <= mean <= 1
                and math.isfinite(sparse) and 0 <= sparse <= 100
                and math.isfinite(valid) and MIN_QUADRANT_VALID_PERCENT <= valid <= 100):
            continue
        eligible.append({"quadrant": label, "mean_ndvi": mean,
                         "low_vigor_pct": sparse, "valid_pct": valid})
    eligible.sort(key=lambda row: (row["mean_ndvi"], -row["low_vigor_pct"], row["quadrant"]))
    return [{"rank": index, **row} for index, row in enumerate(eligible, 1)]


def excluded_scouting_quadrants(
    quadrant_stats: dict[str, dict[str, float]] | None,
) -> list[dict[str, float | str | None]]:
    """List quadrants omitted from scouting ranking due to insufficient usable pixels."""
    if not isinstance(quadrant_stats, dict):
        return []
    excluded = []
    for label, values in quadrant_stats.items():
        if not isinstance(values, dict):
            continue
        raw_valid = values.get("valid_pct")
        try:
            valid = float(raw_valid)
        except (TypeError, ValueError):
            excluded.append({"quadrant": label, "valid_pct": None})
            continue
        if not math.isfinite(valid) or valid < MIN_QUADRANT_VALID_PERCENT:
            excluded.append({"quadrant": label, "valid_pct": round(valid, 1) if math.isfinite(valid) else None})
    excluded.sort(key=lambda row: str(row["quadrant"]))
    return excluded


def quadrant_spread_summary(
    quadrant_stats: dict[str, dict[str, float]] | None,
) -> tuple[str, str, float] | None:
    """Return lowest/highest eligible quadrants and their mean NDVI spread."""
    ranked = rank_scouting_quadrants(quadrant_stats)
    if len(ranked) < 2:
        return None
    weakest, strongest = ranked[0], ranked[-1]
    spread = round(float(strongest["mean_ndvi"]) - float(weakest["mean_ndvi"]), 3)
    return str(weakest["quadrant"]), str(strongest["quadrant"]), spread


def compare_quadrant_ndvi(
    quadrant_stats: dict[str, dict[str, float]] | None,
    field_mean_ndvi: float | None,
) -> list[dict[str, float | str | int | None]]:
    """Compare adequately observed quadrant means with the whole-area mean."""
    field_mean = (
        float(field_mean_ndvi)
        if isinstance(field_mean_ndvi, (int, float)) and not isinstance(field_mean_ndvi, bool)
        and math.isfinite(field_mean_ndvi) and -1 <= field_mean_ndvi <= 1
        else None
    )
    return [
        {**row, "delta_vs_field_ndvi": round(row["mean_ndvi"] - field_mean, 3) if field_mean is not None else None}
        for row in rank_scouting_quadrants(quadrant_stats)
    ]


def summarize_scouting_hotspot(
    quadrant_stats: dict[str, dict[str, float]] | None,
    uniformity_score_pct: float | None,
) -> str:
    """Summarize which field quadrant to inspect first based on spatial NDVI spread."""
    if not quadrant_stats:
        return ""
    ranked = rank_scouting_quadrants(quadrant_stats)
    if not ranked:
        return "Quadrant coverage is too limited for a reliable scouting order; inspect the field on site."
    weakest_data = ranked[0]
    spread = ranked[-1]["mean_ndvi"] - weakest_data["mean_ndvi"]
    if spread >= 0.04 or weakest_data["low_vigor_pct"] >= 25.0:
        return (
            f"Priority scouting zone: {weakest_data['quadrant']} quadrant "
            f"(mean NDVI {weakest_data['mean_ndvi']:.3f}; "
            f"{weakest_data['low_vigor_pct']:.1f}% sparse/bare)."
        )
    if uniformity_score_pct is not None and uniformity_score_pct >= 80.0:
        return f"High canopy uniformity ({uniformity_score_pct:.1f}%) across all field quadrants."
    return "Canopy greenness is broadly comparable across quadrants; verify borders on site."


def sun_elevation_note(sun_elevation_deg: float | None) -> str | None:
    """Explain how solar elevation at acquisition can affect shadow and NDVI consistency."""
    if (
        isinstance(sun_elevation_deg, bool)
        or not isinstance(sun_elevation_deg, (int, float))
        or not math.isfinite(sun_elevation_deg)
    ):
        return None
    angle = float(sun_elevation_deg)
    if angle < 25.0:
        return (
            f"Low sun angle ({angle:.1f}°): shadows and viewing geometry can shift NDVI; "
            "cross-check dark patches against the optical photo."
        )
    if angle < 35.0:
        return f"Moderate sun angle ({angle:.1f}°): mild canopy or terrain shadowing may be present."
    return f"High sun angle ({angle:.1f}°): favorable illumination for comparing NDVI."


def ndvi_skew_note(
    mean_ndvi: float | None,
    median_ndvi: float | None,
) -> tuple[float, str] | None:
    """Flag when extreme patches pull the area mean away from the median NDVI."""
    for value in (mean_ndvi, median_ndvi):
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or not (-1.0 <= value <= 1.0)
        ):
            return None
    delta = round(float(mean_ndvi) - float(median_ndvi), 3)
    if delta <= -0.05:
        return (
            delta,
            "Mean is lower than median: a smaller patch of bare soil, water, roads, or low greenness is pulling the average down. Inspect low-NDVI spots alongside the optical image.",
        )
    if delta >= 0.05:
        return (
            delta,
            "Mean is higher than median: a smaller dense-green patch (such as trees or border cover) is pulling the average up. Compare with the median and true-color photo.",
        )
    return (
        delta,
        "Mean and median NDVI are closely aligned across clear pixels.",
    )


def ndvi_variability_note(ndvi_std: float | None) -> str | None:
    """Describe pixel-level NDVI spread honestly without claiming disease or crop cause."""
    if (
        isinstance(ndvi_std, bool)
        or not isinstance(ndvi_std, (int, float))
        or not math.isfinite(ndvi_std)
        or ndvi_std < 0.0
    ):
        return None
    std = float(ndvi_std)
    if std < 0.08:
        return f"Low NDVI variability (σ={std:.3f}): greenness appears broadly even across clear pixels."
    if std < 0.15:
        return (
            f"Moderate NDVI variability (σ={std:.3f}): some uneven patches or field-edge mix may be present."
        )
    return (
        f"High NDVI variability (σ={std:.3f}): greenness differs strongly across the rectangle; "
        "check for mixed borders, soil, roads, or patchy growth on site."
    )


def _ndvi_png(ndvi: np.ma.MaskedArray, colormap: str = "agronomic") -> bytes:
    """RGBA map: support standard agronomic, viridis, and rdylgn palettes."""
    if colormap == "viridis":
        stops = np.array([-1.0, -0.2, 0.2, 0.6, 1.0])
        colors = np.array([[68, 1, 84], [59, 82, 139], [33, 145, 140],
                           [94, 201, 98], [253, 231, 37]], dtype=np.float32)
    elif colormap == "rdylgn":
        stops = np.array([-1.0, 0.0, 0.3, 0.6, 1.0])
        colors = np.array([[215, 25, 28], [253, 174, 97], [255, 255, 191],
                           [166, 217, 106], [26, 150, 65]], dtype=np.float32)
    else:
        stops = np.array([-1.0, 0.0, 0.3, 0.6, 1.0])
        colors = np.array([[117, 72, 43], [221, 209, 164], [187, 215, 126],
                           [64, 148, 78], [15, 78, 44]], dtype=np.float32)
    values = np.clip(ndvi.filled(0), -1, 1)
    rgb = np.stack([np.interp(values, stops, colors[:, channel]) for channel in range(3)], axis=-1).astype(np.uint8)
    alpha = (~np.ma.getmaskarray(ndvi)).astype(np.uint8) * 255
    output = io.BytesIO()
    Image.fromarray(np.dstack((rgb, alpha)), mode="RGBA").save(output, format="PNG")
    return output.getvalue()


def _preview_png(pixels: np.ma.MaskedArray) -> bytes:
    """Make a visual grayscale preview; the stretch is not a measurement."""
    valid = pixels.compressed().astype(np.float32)
    if valid.size == 0:
        raise SatelliteError("The scene contains no readable band pixels here.")
    low, high = np.percentile(valid, (2, 98))
    if high <= low:
        high = low + 1
    image = np.clip((pixels.filled(low).astype(np.float32) - low) / (high - low) * 255, 0, 255).astype(np.uint8)
    alpha = (~np.ma.getmaskarray(pixels)).astype(np.uint8) * 255
    output = io.BytesIO()
    Image.fromarray(np.dstack((image, alpha)), mode="LA").save(output, format="PNG")
    return output.getvalue()


def fetch_satellite(area: AnalysisArea, *, now: datetime | None = None) -> SatelliteResult:
    """Try a bounded set of scenes; never substitute another area's image."""
    deadline = time.monotonic() + SATELLITE_BUDGET_SECONDS
    if area.south < -56 or area.north > 84:
        raise NoSceneError("This area is outside Sentinel-2's systematic land coverage (about 56°S to 84°N).")
    candidates = search_scenes(area, now=now)
    if not candidates:
        raise NoSceneError("No recent Sentinel-2 scene with suitable scene-wide cloud metadata was found for this rectangle.")

    best_low_quality = None
    for item in candidates:
        if time.monotonic() >= deadline:
            break
        try:
            red = _read_band(item["assets"]["red"]["href"], area)
            nir = _read_aligned_band(item["assets"]["nir"]["href"], red)
            scl = _read_aligned_band(item["assets"]["scl"]["href"], red)
            if np.ma.count(nir) < nir.size * 0.95:
                raise SatelliteError("This scene has incomplete NIR coverage over the rectangle.")
            ndvi = _ndvi(
                red.pixels, nir, scl,
                _reflectance_scale_offset(item["assets"]["red"]),
                _reflectance_scale_offset(item["assets"]["nir"]),
            )
            valid_count = np.ma.count(ndvi)
            valid_percent = valid_count / ndvi.size * 100
            good_quality = valid_percent >= MIN_VALID_PIXEL_PERCENT
            acquired = datetime.fromisoformat(item["properties"]["datetime"].replace("Z", "+00:00"))
            savi = _savi(
                red.pixels, nir, scl,
                _reflectance_scale_offset(item["assets"]["red"]),
                _reflectance_scale_offset(item["assets"]["nir"]),
            ) if good_quality else None
            canopy_zones = compute_canopy_zones(ndvi) if good_quality else None
            mean_savi = float(np.ma.mean(savi)) if (good_quality and savi is not None and np.ma.count(savi) > 0) else None
            ndvi_viridis_png = _ndvi_png(ndvi, colormap="viridis") if good_quality else None
            ndvi_std, uniformity_score_pct, quadrant_stats = (
                compute_spatial_scouting_metrics(ndvi) if good_quality else (None, None, None)
            )

            # Actual true-color RGB photograph (TCI)
            true_color_png = None
            visual_asset = item.get("assets", {}).get("visual")
            if visual_asset and isinstance(visual_asset.get("href"), str):
                try:
                    visual_pixels = _read_true_color(visual_asset["href"], red)
                    true_color_png = _true_color_png(visual_pixels)
                except (SatelliteError, RasterioError, OSError, ValueError):
                    true_color_png = None

            # Pass overview quicklook / thumbnail
            scene_thumbnail_url = None
            scene_thumbnail_png = None
            thumb_asset = item.get("assets", {}).get("thumbnail")
            if thumb_asset and isinstance(thumb_asset.get("href"), str):
                scene_thumbnail_url = thumb_asset["href"]
                scene_thumbnail_png = _fetch_thumbnail(scene_thumbnail_url)

            # Metadata attributes
            props = item.get("properties", {})
            platform_raw = props.get("platform")
            platform = None
            if isinstance(platform_raw, str):
                import re
                m = re.match(r"(?i)sentinel-?2([a-d])?", platform_raw.strip())
                if m:
                    letter = m.group(1).upper() if m.group(1) else ""
                    platform = f"Sentinel-2{letter}"
                else:
                    platform = platform_raw.strip().title()
            sun_elevation = None
            if "view:sun_elevation" in props:
                try:
                    sun_elevation = float(props["view:sun_elevation"])
                except (ValueError, TypeError):
                    pass
            sun_azimuth = None
            if "view:sun_azimuth" in props:
                try:
                    sun_azimuth = float(props["view:sun_azimuth"])
                except (ValueError, TypeError):
                    pass
            mgrs_tile = props.get("grid:code") or props.get("s2:tile_id")

            result = SatelliteResult(
                area=area,
                scene_id=item["id"],
                acquired_at_utc=acquired,
                scene_cloud_percent=float(item["properties"]["eo:cloud_cover"]),
                catalog_url=f"https://earth-search.aws.element84.com/v1/collections/{COLLECTION}/items/{item['id']}",
                fetched_at_utc=datetime.now(timezone.utc),
                red_preview_png=_preview_png(red.pixels),
                nir_preview_png=_preview_png(nir),
                ndvi_png=_ndvi_png(ndvi) if good_quality else None,
                mean_ndvi=float(np.ma.mean(ndvi)) if good_quality else None,
                median_ndvi=float(np.ma.median(ndvi)) if good_quality else None,
                valid_pixel_percent=valid_percent,
                quality_message=None if good_quality else
                    "Too few clear, valid pixels in this rectangle for a reliable NDVI summary.",
                width=red.pixels.shape[1],
                height=red.pixels.shape[0],
                mean_savi=mean_savi,
                canopy_zones=canopy_zones,
                true_color_png=true_color_png,
                scene_thumbnail_png=scene_thumbnail_png,
                scene_thumbnail_url=scene_thumbnail_url,
                platform=platform,
                sun_elevation=sun_elevation,
                sun_azimuth=sun_azimuth,
                mgrs_tile=mgrs_tile,
                ndvi_viridis_png=ndvi_viridis_png,
                ndvi_std=ndvi_std,
                uniformity_score_pct=uniformity_score_pct,
                quadrant_stats=quadrant_stats,
            )
            if good_quality:
                return result
            if best_low_quality is None or result.valid_pixel_percent > best_low_quality.valid_pixel_percent:
                best_low_quality = result
        except (SatelliteError, RasterioError, OSError, ValueError):
            continue
    if best_low_quality is not None:
        return best_low_quality
    raise NoSceneError("Recent scenes were found, but none fully covered this rectangle with readable red, NIR, and classification pixels. Try again later or select another area.")
