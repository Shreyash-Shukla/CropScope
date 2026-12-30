"""Fetch and validate a seven-day Open-Meteo forecast."""

import json
import math
from dataclasses import dataclass
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from models import AnalysisArea, ForecastDay, WeatherResult


API_URL = "https://api.open-meteo.com/v1/forecast"
DAILY_FIELDS = (
    "rain_sum",
    "temperature_2m_max",
    "et0_fao_evapotranspiration",
    "temperature_2m_min",
    "wind_speed_10m_max",
    "precipitation_probability_max",
    "relative_humidity_2m_mean",
    "wind_direction_10m_dominant",
    "sunrise",
    "sunset",
    "daylight_duration",
)
OPTIONAL_UNIT_SPECS = {
    "temperature_2m_min": ("min temperature", "°C", None, None),
    "wind_speed_10m_max": ("wind speed", "km/h", 0.0, None),
    "precipitation_probability_max": ("rain probability", "%", 0.0, 100.0),
    "relative_humidity_2m_mean": ("relative humidity", "%", 0.0, 100.0),
    "wind_direction_10m_dominant": ("dominant wind direction", "°", 0.0, 360.0),
    "daylight_duration": ("daylight duration", "s", 0.0, 86400.0),
}


def wind_compass(degrees: float) -> str:
    """Map meteorological direction degrees to an eight-point compass label."""
    labels = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")
    return labels[int(((degrees % 360.0) + 22.5) // 45.0) % 8]


def wind_beaufort_label(kmh: float) -> str:
    """Map a wind speed in km/h to a plain-language Beaufort scale descriptor."""
    thresholds = (
        (1.0, "Calm"),
        (6.0, "Light air"),
        (12.0, "Light breeze"),
        (20.0, "Gentle breeze"),
        (29.0, "Moderate breeze"),
        (39.0, "Fresh breeze"),
        (50.0, "Strong breeze"),
        (62.0, "Near gale"),
    )
    for limit, label in thresholds:
        if kmh < limit:
            return label
    return "Gale or stronger"


def wind_direction_summary(weather: WeatherResult) -> tuple[str, int, dict[str, int], int] | None:
    """Count daily dominant compass directions across available forecast dates."""
    counts: dict[str, int] = {}
    missing = 0
    for day in weather.days:
        if day.wind_direction_deg is None:
            missing += 1
            continue
        label = wind_compass(day.wind_direction_deg)
        counts[label] = counts.get(label, 0) + 1
    if not counts:
        return None
    ordered = dict(sorted(counts.items(), key=lambda item: (-item[1], item[0])))
    top_label, top_count = next(iter(ordered.items()))
    return top_label, top_count, ordered, missing


def daylight_label(seconds: float) -> str:
    """Format an astronomical daylight duration to the nearest minute."""
    minutes = round(seconds / 60.0)
    hours, remaining = divmod(minutes, 60)
    return f"{hours} h {remaining:02d} min"


def daylight_outlook(weather: WeatherResult) -> tuple[date, float, date, float, float, int] | None:
    """Summarize shortest/longest daylight and first-to-last change in minutes."""
    available = [(day.day, day.daylight_seconds) for day in weather.days if day.daylight_seconds is not None]
    if not available:
        return None
    shortest_day, shortest_sec = min(available, key=lambda item: item[1])
    longest_day, longest_sec = max(available, key=lambda item: item[1])
    change_minutes = round((available[-1][1] - available[0][1]) / 60.0, 1) if len(available) >= 2 else 0.0
    polar_days = sum(1 for _, sec in available if sec <= 0 or sec >= 86400)
    return shortest_day, shortest_sec, longest_day, longest_sec, change_minutes, polar_days


def mean_daylight_seconds(weather: WeatherResult) -> float | None:
    """Average valid finite daylight durations in seconds across available forecast days."""
    values = [
        day.daylight_seconds
        for day in weather.days
        if day.daylight_seconds is not None and math.isfinite(day.daylight_seconds)
    ]
    if not values:
        return None
    return round(sum(values) / len(values), 1)


def sunrise_sunset_range(weather: WeatherResult) -> tuple[str, str, str, str] | None:
    """Return earliest/latest local sunrise and sunset HH:MM, skipping polar and missing days."""
    sunrises: list[str] = []
    sunsets: list[str] = []
    for day in weather.days:
        if day.daylight_seconds is not None and (day.daylight_seconds <= 0 or day.daylight_seconds >= 86400):
            continue
        if day.sunrise_local is not None:
            try:
                sunrises.append(datetime.fromisoformat(day.sunrise_local).strftime("%H:%M"))
            except ValueError:
                pass
        if day.sunset_local is not None:
            try:
                sunsets.append(datetime.fromisoformat(day.sunset_local).strftime("%H:%M"))
            except ValueError:
                pass
    if not sunrises or not sunsets:
        return None
    return min(sunrises), max(sunrises), min(sunsets), max(sunsets)


def optional_data_coverage(weather: WeatherResult) -> dict[str, int]:
    """Count how many forecast dates include each optional microclimate or daylight field."""
    return {
        "total_days": len(weather.days),
        "min_temp_days": sum(day.min_temp_c is not None for day in weather.days),
        "wind_speed_days": sum(day.wind_speed_max_kmh is not None for day in weather.days),
        "wind_direction_days": sum(day.wind_direction_deg is not None for day in weather.days),
        "rain_probability_days": sum(day.rain_probability_pct is not None for day in weather.days),
        "humidity_days": sum(day.humidity_mean_pct is not None for day in weather.days),
        "daylight_days": sum(day.daylight_seconds is not None for day in weather.days),
    }


def forecast_date_span(weather: WeatherResult) -> dict[str, str | int] | None:
    """Return canonical start/end ISO dates, count, and timezone for a forecast."""
    if not weather.days:
        return None
    return {
        "start": min(day.day for day in weather.days).isoformat(),
        "end": max(day.day for day in weather.days).isoformat(),
        "days": len(weather.days),
        "timezone": weather.timezone,
    }


def temperature_extremes(weather: WeatherResult) -> tuple[date, float, date | None, float | None] | None:
    """Return hottest max date/temp and coldest available min date/temp."""
    if not weather.days:
        return None
    hottest = max(weather.days, key=lambda day: day.max_temp_c)
    with_min = [day for day in weather.days if day.min_temp_c is not None]
    if with_min:
        coldest = min(with_min, key=lambda day: day.min_temp_c)
        return hottest.day, hottest.max_temp_c, coldest.day, coldest.min_temp_c
    return hottest.day, hottest.max_temp_c, None, None


def rain_and_et0_totals(weather: WeatherResult) -> dict[str, float]:
    """Return cumulative forecast rain, reference ET₀, and net P − ET₀ totals in mm."""
    rain_total = round(sum(day.rain_mm for day in weather.days), 2)
    et0_total = round(sum(day.et0_mm for day in weather.days), 2)
    return {
        "rain_total_mm": rain_total,
        "et0_total_mm": et0_total,
        "net_balance_mm": round(rain_total - et0_total, 2),
    }


def wettest_day(weather: WeatherResult) -> tuple[date, float] | None:
    """Return the forecast date and rainfall (mm) for the wettest day."""
    if not weather.days:
        return None
    peak = max(weather.days, key=lambda day: day.rain_mm)
    return peak.day, peak.rain_mm


def windiest_day(weather: WeatherResult) -> tuple[date, float] | None:
    """Return the forecast date and peak wind (km/h) for the windiest available day."""
    available = [day for day in weather.days if day.wind_speed_max_kmh is not None]
    if not available:
        return None
    peak = max(available, key=lambda day: day.wind_speed_max_kmh)
    return peak.day, peak.wind_speed_max_kmh


def highest_et0_day(weather: WeatherResult) -> tuple[date, float] | None:
    """Return the forecast date and ET₀ (mm) for the highest evaporative-demand day."""
    if not weather.days:
        return None
    peak = max(weather.days, key=lambda day: day.et0_mm)
    return peak.day, peak.et0_mm


def mean_temp_max_c(weather: WeatherResult) -> float | None:
    """Return mean daily maximum temperature (°C), or None if no forecast days exist."""
    if not weather.days:
        return None
    return round(sum(day.max_temp_c for day in weather.days) / len(weather.days), 1)


def mean_temp_min_c(weather: WeatherResult) -> float | None:
    """Return mean available daily minimum temperature (°C), or None if all are missing."""
    values = [day.min_temp_c for day in weather.days if day.min_temp_c is not None]
    if not values:
        return None
    return round(sum(values) / len(values), 1)


class WeatherError(Exception):
    """A forecast could not be fetched or safely displayed."""


@dataclass(frozen=True)
class ForecastFreshness:
    first_date: date
    last_date: date
    current_date: date
    days_after_end: int
    days_until_start: int
    hours_since_fetch: float
    timezone_label: str


def forecast_freshness(weather: WeatherResult, now_utc: datetime | None = None) -> ForecastFreshness | None:
    """Compare dated forecast coverage and fetch time with the present."""
    if not weather.days:
        return None
    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    try:
        local_zone = ZoneInfo(weather.timezone)
        timezone_label = weather.timezone
    except (ZoneInfoNotFoundError, TypeError, ValueError):
        local_zone = timezone.utc
        timezone_label = "UTC (forecast time zone unavailable)"
    current_date = now.astimezone(local_zone).date()
    first_date = min(day.day for day in weather.days)
    last_date = max(day.day for day in weather.days)
    fetched = weather.fetched_at_utc
    if fetched.tzinfo is None:
        fetched = fetched.replace(tzinfo=timezone.utc)
    hours_since_fetch = max(0.0, (now.astimezone(timezone.utc) - fetched.astimezone(timezone.utc)).total_seconds() / 3600)
    return ForecastFreshness(
        first_date, last_date, current_date,
        max(0, (current_date - last_date).days),
        max(0, (first_date - current_date).days),
        round(hours_since_fetch, 1), timezone_label,
    )


def forecast_is_stale(
    weather: WeatherResult,
    max_age_hours: float = 24.0,
    now_utc: datetime | None = None,
) -> bool:
    """Return True if the forecast window has ended or was fetched at least max_age_hours ago."""
    freshness = forecast_freshness(weather, now_utc=now_utc)
    if freshness is None:
        return True
    return freshness.days_after_end > 0 or freshness.hours_since_fetch >= max_age_hours


def _number(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise WeatherError(f"The forecast has a missing or invalid {name} value.")
    number = float(value)
    if not math.isfinite(number):
        raise WeatherError(f"The forecast has a non-finite {name} value.")
    return number


def _optional_series(daily: dict, units: dict, key: str) -> list[float | None] | None:
    """Validate an optional seven-day microclimate series when included in payload."""
    if key not in daily or daily.get(key) is None:
        return None
    label, expected_unit, min_val, max_val = OPTIONAL_UNIT_SPECS[key]
    if units.get(key) != expected_unit:
        raise WeatherError(f"The weather service returned unexpected units for {label}.")
    values = daily[key]
    if not isinstance(values, list) or len(values) != 7:
        raise WeatherError(f"The weather service did not return seven days of {label}.")
    parsed: list[float | None] = []
    for raw in values:
        if raw is None:
            parsed.append(None)
            continue
        val = _number(raw, label)
        if min_val is not None and val < min_val:
            raise WeatherError(f"The forecast contains an out-of-range {label} value.")
        if max_val is not None and val > max_val:
            raise WeatherError(f"The forecast contains an out-of-range {label} value.")
        parsed.append(val)
    return parsed


def _optional_local_times(daily: dict, units: dict, key: str, dates: list[str]) -> list[str | None] | None:
    if key not in daily or daily.get(key) is None:
        return None
    if units.get(key) != "iso8601":
        raise WeatherError(f"The weather service returned unexpected units for {key}.")
    values = daily[key]
    if not isinstance(values, list) or len(values) != 7:
        raise WeatherError(f"The weather service did not return seven days of {key}.")
    parsed = []
    for index, raw in enumerate(values):
        if raw is None:
            parsed.append(None)
            continue
        if not isinstance(raw, str):
            raise WeatherError(f"The forecast contains an invalid {key} time.")
        try:
            timestamp = datetime.fromisoformat(raw)
            expected_date = date.fromisoformat(dates[index])
        except ValueError as exc:
            raise WeatherError(f"The forecast contains an invalid {key} time.") from exc
        if timestamp.date() != expected_date:
            raise WeatherError(f"The forecast contains an invalid {key} date.")
        parsed.append(raw)
    return parsed


def _meaningful_solar_time(series: list[str | None] | None, index: int, duration: float | None) -> str | None:
    if duration is not None and (duration <= 0 or duration >= 86400):
        return None
    return series[index] if series else None


def parse_weather(
    payload: dict,
    area: AnalysisArea,
    source_url: str,
    fetched_at_utc: datetime,
) -> WeatherResult:
    """Reject incomplete data instead of displaying partial or misleading rows."""
    try:
        daily = payload["daily"]
        units = payload["daily_units"]
        timezone_name = payload["timezone"]
        dates = daily["time"]
        rain = daily["rain_sum"]
        temperatures = daily["temperature_2m_max"]
        et0 = daily["et0_fao_evapotranspiration"]
    except (KeyError, TypeError) as exc:
        raise WeatherError("The weather service returned an incomplete forecast.") from exc

    if (
        not isinstance(units, dict)
        or not isinstance(timezone_name, str)
        or not timezone_name
        or not all(isinstance(values, list) and len(values) == 7 for values in (dates, rain, temperatures, et0))
    ):
        raise WeatherError("The weather service did not return seven complete days.")

    expected_units = {
        "rain_sum": "mm",
        "temperature_2m_max": "°C",
        "et0_fao_evapotranspiration": "mm",
    }
    if any(units.get(key) != unit for key, unit in expected_units.items()):
        raise WeatherError("The weather service returned unexpected measurement units.")

    min_temps = _optional_series(daily, units, "temperature_2m_min")
    wind_speeds = _optional_series(daily, units, "wind_speed_10m_max")
    rain_probs = _optional_series(daily, units, "precipitation_probability_max")
    humidities = _optional_series(daily, units, "relative_humidity_2m_mean")
    wind_directions = _optional_series(daily, units, "wind_direction_10m_dominant")
    sunrises = _optional_local_times(daily, units, "sunrise", dates)
    sunsets = _optional_local_times(daily, units, "sunset", dates)
    daylight_durations = _optional_series(daily, units, "daylight_duration")

    try:
        rows = tuple(
            ForecastDay(
                day=date.fromisoformat(dates[index]),
                rain_mm=_number(rain[index], "rain"),
                max_temp_c=_number(temperatures[index], "temperature"),
                et0_mm=_number(et0[index], "ET₀"),
                min_temp_c=min_temps[index] if min_temps else None,
                wind_speed_max_kmh=wind_speeds[index] if wind_speeds else None,
                rain_probability_pct=rain_probs[index] if rain_probs else None,
                humidity_mean_pct=humidities[index] if humidities else None,
                wind_direction_deg=wind_directions[index] if wind_directions else None,
                sunrise_local=_meaningful_solar_time(sunrises, index, daylight_durations[index] if daylight_durations else None),
                sunset_local=_meaningful_solar_time(sunsets, index, daylight_durations[index] if daylight_durations else None),
                daylight_seconds=daylight_durations[index] if daylight_durations else None,
            )
            for index in range(7)
        )
    except (TypeError, ValueError) as exc:
        raise WeatherError("The weather service returned an invalid forecast date.") from exc

    if any((rows[index + 1].day - rows[index].day).days != 1 for index in range(6)):
        raise WeatherError("The forecast dates are not seven consecutive days.")
    if any(row.rain_mm < 0 or row.et0_mm < 0 for row in rows):
        raise WeatherError("The forecast contains a negative rain or ET₀ value.")

    return WeatherResult(area, rows, timezone_name, fetched_at_utc, source_url)


def fetch_weather(area: AnalysisArea) -> WeatherResult:
    latitude, longitude = area.center

    query = urlencode(
        {
            "latitude": latitude,
            "longitude": longitude,
            "daily": ",".join(DAILY_FIELDS),
            "timezone": "auto",
            "forecast_days": 7,
        }
    )
    url = f"{API_URL}?{query}"
    request = Request(url, headers={"User-Agent": "CropScope/0.1 (student weather demo)"})
    try:
        with urlopen(request, timeout=20) as response:
            payload = json.load(response)
    except (HTTPError, URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        raise WeatherError("Could not reach Open-Meteo. Check the connection and try again.") from exc

    if not isinstance(payload, dict) or payload.get("error"):
        raise WeatherError("Open-Meteo could not provide a forecast for this area.")

    return parse_weather(payload, area, url, datetime.now(timezone.utc))
