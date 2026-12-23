"""Share and restore analysis inputs without sharing cached observations."""

from urllib.parse import urlencode, urlsplit, urlunsplit

from agronomy import GROWTH_STAGE_GUIDANCE
from location import LocationError, validate_rectangle
from models import AnalysisRequest


SETUP_KEYS = ("cs_s", "cs_w", "cs_n", "cs_e", "cs_crop", "cs_stage")


def build_setup_url(base_url: str, request: AnalysisRequest) -> str:
    """Build a link to the same CropScope deployment with only input values."""
    parts = urlsplit(base_url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError("A browser URL is needed to share this setup.")
    area = request.area
    query = urlencode({
        "cs_s": f"{area.south:.8f}",
        "cs_w": f"{area.west:.8f}",
        "cs_n": f"{area.north:.8f}",
        "cs_e": f"{area.east:.8f}",
        "cs_crop": request.crop,
        "cs_stage": request.growth_stage,
    })
    return urlunsplit((parts.scheme, parts.netloc, parts.path, query, ""))


def parse_setup_params(params: dict[str, str]) -> AnalysisRequest:
    """Validate every shared input before it can populate app widgets."""
    if any(key not in params or not isinstance(params[key], str) for key in SETUP_KEYS):
        raise ValueError("The shared setup link is incomplete.")
    try:
        area = validate_rectangle(
            float(params["cs_s"]), float(params["cs_w"]),
            float(params["cs_n"]), float(params["cs_e"]),
        )
    except (ValueError, LocationError) as exc:
        raise ValueError("The shared rectangle is invalid.") from exc
    crop = params["cs_crop"].strip()
    stage = params["cs_stage"]
    if not crop or len(crop) > 60 or not crop.isprintable() or "<" in crop or ">" in crop:
        raise ValueError("The shared crop name is invalid.")
    if stage not in GROWTH_STAGE_GUIDANCE:
        raise ValueError("The shared growth stage is invalid.")
    return AnalysisRequest(area, crop, stage)
