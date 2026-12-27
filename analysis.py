"""Independent source outcomes and recommendation fallback for one request."""

from dataclasses import dataclass
from typing import Callable

from ai import AIError, rank_with_gemini
from cache import CacheStore
from models import AnalysisRequest, SatelliteResult, WeatherResult
from recommendations import Suggestion, build_candidates, rule_based_suggestions
from satellite import SatelliteError, fetch_satellite
from weather import WeatherError, fetch_weather


@dataclass(frozen=True)
class SourceState:
    result: WeatherResult | SatelliteResult | None
    cached: bool
    error: str | None


@dataclass(frozen=True)
class AnalysisOutcome:
    request: AnalysisRequest
    weather: SourceState
    satellite: SourceState
    suggestions: tuple[Suggestion, ...]
    suggestion_source: str | None


def source_status_rows(outcome: AnalysisOutcome) -> tuple[dict[str, str], dict[str, str]]:
    """Summarize independent source availability without changing their provenance."""
    weather = outcome.weather.result
    satellite = outcome.satellite.result
    weather_dates = (
        f"{weather.days[0].day.isoformat()} to {weather.days[-1].day.isoformat()} ({weather.timezone})"
        if isinstance(weather, WeatherResult) and weather.days else "—"
    )
    return (
        {
            "Source": "Weather forecast",
            "Status": "Saved" if outcome.weather.cached and isinstance(weather, WeatherResult) else "Live" if isinstance(weather, WeatherResult) else "Unavailable",
            "Source date": weather_dates,
            "Fetched (UTC)": weather.fetched_at_utc.isoformat() if isinstance(weather, WeatherResult) else "—",
            "Issue": outcome.weather.error or "—",
        },
        {
            "Source": "Satellite observation",
            "Status": "Saved" if outcome.satellite.cached and isinstance(satellite, SatelliteResult) else "Live" if isinstance(satellite, SatelliteResult) else "Unavailable",
            "Source date": satellite.acquired_at_utc.isoformat() if isinstance(satellite, SatelliteResult) else "—",
            "Fetched (UTC)": satellite.fetched_at_utc.isoformat() if isinstance(satellite, SatelliteResult) else "—",
            "Issue": outcome.satellite.error or "—",
        },
    )


def source_alignment_warnings(outcome: AnalysisOutcome) -> tuple[str, ...]:
    """Flag mixed live/saved provenance or wide gaps between imagery and forecast."""
    weather = outcome.weather.result
    satellite = outcome.satellite.result
    if not (isinstance(weather, WeatherResult) and isinstance(satellite, SatelliteResult)):
        return ()
    warnings: list[str] = []
    if outcome.weather.cached != outcome.satellite.cached:
        weather_kind = "saved" if outcome.weather.cached else "live"
        sat_kind = "saved" if outcome.satellite.cached else "live"
        warnings.append(
            f"Mixed source provenance: weather is {weather_kind} while satellite imagery is {sat_kind}. "
            "Check both source dates before comparing them."
        )
    if weather.days:
        first_forecast_date = weather.days[0].day
        scene_date = satellite.acquired_at_utc.date()
        gap_days = (first_forecast_date - scene_date).days
        if gap_days > 14:
            warnings.append(
                f"Satellite imagery was acquired {gap_days} days before the forecast window starts "
                f"({scene_date.isoformat()} vs {first_forecast_date.isoformat()}). "
                "Field greenness may have changed since that pass."
            )
    return tuple(warnings)


_SATELLITE_EVIDENCE_IDS = frozenset({"ndvi_mean", "valid_pixels", "canopy_uniformity", "scene_age"})


def suggestion_evidence_summary(outcome: AnalysisOutcome) -> dict[str, str | int]:
    """Summarize which source families actually back the displayed suggestions."""
    evidence_ids = {
        piece.id
        for suggestion in outcome.suggestions
        for piece in suggestion.evidence
    }
    if not outcome.suggestions or not evidence_ids:
        return {
            "basis": "none",
            "suggestion_count": len(outcome.suggestions),
            "evidence_count": 0,
            "label": "No active evidence",
        }
    has_sat = any(item_id in _SATELLITE_EVIDENCE_IDS for item_id in evidence_ids)
    has_weather = any(item_id not in _SATELLITE_EVIDENCE_IDS for item_id in evidence_ids)
    if has_sat and has_weather:
        basis, label = "combined", "Grounded in weather + satellite evidence"
    elif has_sat:
        basis, label = "satellite_only", "Grounded in satellite evidence only"
    else:
        basis, label = "weather_only", "Grounded in weather evidence only"
    return {
        "basis": basis,
        "suggestion_count": len(outcome.suggestions),
        "evidence_count": len(evidence_ids),
        "label": label,
    }


def outcome_headline(outcome: AnalysisOutcome) -> dict[str, str | int | float]:
    """Return a compact canonical status snapshot for one completed analysis outcome."""
    def _status(state: SourceState, expected_type) -> str:
        if not isinstance(state.result, expected_type):
            return "unavailable"
        return "saved" if state.cached else "live"

    return {
        "crop": outcome.request.crop,
        "growth_stage": outcome.request.growth_stage,
        "area_ha": round(outcome.request.area.area_ha, 3),
        "weather_status": _status(outcome.weather, WeatherResult),
        "satellite_status": _status(outcome.satellite, SatelliteResult),
        "suggestion_count": len(outcome.suggestions),
        "alignment_warning_count": len(source_alignment_warnings(outcome)),
    }


def _fetch_source(area, fetcher, loader, saver, error_type, *, cached_only: bool) -> SourceState:
    if cached_only:
        cached = loader(area)
        return SourceState(cached, cached is not None,
                           None if cached is not None else "No saved result exists for this exact rectangle.")
    try:
        result = fetcher(area)
        try:
            saver(result)
        except OSError:
            pass  # Live data remains usable even if local storage is unavailable.
        return SourceState(result, False, None)
    except error_type as exc:
        cached = loader(area)
        return SourceState(cached, cached is not None, str(exc))


def analyze(
    request: AnalysisRequest,
    cache: CacheStore,
    *,
    cached_only: bool = False,
    on_weather: Callable[[SourceState], None] | None = None,
    on_satellite: Callable[[SourceState], None] | None = None,
    weather_fetcher=fetch_weather,
    satellite_fetcher=fetch_satellite,
    ai_ranker=rank_with_gemini,
) -> AnalysisOutcome:
    """Never borrow another rectangle's data or cite an unavailable source."""
    weather = _fetch_source(request.area, weather_fetcher, cache.load_weather,
                            cache.save_weather, WeatherError, cached_only=cached_only)
    if on_weather:
        on_weather(weather)
    satellite = _fetch_source(request.area, satellite_fetcher, cache.load_satellite,
                              cache.save_satellite, SatelliteError, cached_only=cached_only)
    if on_satellite:
        on_satellite(satellite)
    weather_result = weather.result if isinstance(weather.result, WeatherResult) else None
    satellite_result = satellite.result if isinstance(satellite.result, SatelliteResult) else None
    evidence, candidates = build_candidates(request, weather_result, satellite_result)
    if not candidates:
        return AnalysisOutcome(request, weather, satellite, (), None)
    try:
        suggestions = ai_ranker(request, evidence, candidates)
        source = "Gemini-ranked, evidence-checked"
    except Exception:
        suggestions = rule_based_suggestions(evidence, candidates)
        source = "Rule-based fallback (Gemini unavailable or response rejected)"
    return AnalysisOutcome(request, weather, satellite, suggestions, source)
