"""Share and restore analysis inputs without sharing cached observations."""

from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

from agronomy import GROWTH_STAGE_GUIDANCE
from location import LocationError, validate_rectangle
from models import AnalysisRequest


SETUP_KEYS = ("cs_s", "cs_w", "cs_n", "cs_e", "cs_crop", "cs_stage")


def _validate_crop_and_stage(crop_raw: str, stage: str) -> tuple[str, str]:
    crop = crop_raw.strip()
    if not crop or len(crop) > 60 or not crop.isprintable() or "<" in crop or ">" in crop:
        raise ValueError("The shared crop name is invalid.")
    if stage not in GROWTH_STAGE_GUIDANCE:
        raise ValueError("The shared growth stage is invalid.")
    return crop, stage


def build_setup_summary(request: AnalysisRequest) -> str:
    """Return a concise plain-text summary of a shareable setup without observations."""
    crop, stage = _validate_crop_and_stage(request.crop, request.growth_stage)
    area = request.area
    return (
        f"{crop} ({stage}) · {area.formatted_area()} · "
        f"S {area.south:.5f}°, W {area.west:.5f}°, N {area.north:.5f}°, E {area.east:.5f}°"
    )


def setup_params_dict(request: AnalysisRequest) -> dict[str, str]:
    """Return validated shareable query parameters for an AnalysisRequest."""
    try:
        area = validate_rectangle(request.area.south, request.area.west, request.area.north, request.area.east)
    except LocationError as exc:
        raise ValueError("The shared rectangle is invalid.") from exc
    crop, stage = _validate_crop_and_stage(request.crop, request.growth_stage)
    return {
        "cs_s": f"{area.south:.8f}",
        "cs_w": f"{area.west:.8f}",
        "cs_n": f"{area.north:.8f}",
        "cs_e": f"{area.east:.8f}",
        "cs_crop": crop,
        "cs_stage": stage,
    }


def build_setup_url(base_url: str, request: AnalysisRequest) -> str:
    """Build a link to the same CropScope deployment with only validated input values."""
    parts = urlsplit(base_url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError("A browser URL is needed to share this setup.")
    query = urlencode(setup_params_dict(request))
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
    crop, stage = _validate_crop_and_stage(params["cs_crop"], params["cs_stage"])
    return AnalysisRequest(area, crop, stage)


def parse_setup_url(url: str) -> AnalysisRequest:
    """Validate and extract an AnalysisRequest directly from a shared CropScope URL."""
    parts = urlsplit(url.strip() if isinstance(url, str) else "")
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError("The shared setup link is not a valid HTTP(S) URL.")
    raw_query = parse_qs(parts.query, keep_blank_values=True)
    params = {key: values[-1] for key, values in raw_query.items() if values}
    return parse_setup_params(params)
