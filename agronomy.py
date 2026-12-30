"""Agro-climatic water balance and fieldwork suitability indicators."""

from dataclasses import dataclass
from datetime import date

from models import ForecastDay, WeatherResult
from weather import wind_compass


COMMON_CROPS: tuple[str, ...] = (
    "Wheat",
    "Rice / Paddy",
    "Corn / Maize",
    "Soybean",
    "Cotton",
    "Barley",
    "Canola / Mustard",
    "Sugarcane",
    "Potato",
)

GROWTH_STAGE_GUIDANCE: dict[str, str] = {
    "Seedling": "Early emergence & root establishment; vulnerable to soil crusting, flooding, and topsoil desiccation.",
    "Vegetative": "Active foliage expansion & canopy closure; critical period for weed scouting and canopy uniformity monitoring.",
    "Flowering": "Peak reproductive & pollination window; highly vulnerable to thermal stress (>35°C) and moisture deficits.",
    "Fruit or grain filling": "Nutrient & carbohydrate translocation; water balance impacts final yield; plan harvest access windows.",
    "Maturity": "Crop dry-down and ripening; track dry weather windows for machinery and harvesting operations.",
    "Other or unknown": "General field scouting and crop observation.",
}


def get_growth_stage_guidance(stage: str | None) -> str:
    """Return operational guidance for a selected growth stage."""
    if not stage:
        return ""
    return GROWTH_STAGE_GUIDANCE.get(stage, "General field scouting and crop observation.")


@dataclass(frozen=True)
class WaterBalanceDay:
    day: date
    rain_mm: float
    max_temp_c: float
    et0_mm: float
    net_balance_mm: float  # rain - et0
    suitability: str       # "Favorable", "Caution: Heat", "Caution: Wet", "Caution: Wind", "Caution: Frost", "Restricted: Rain", "Restricted: Heat", "Restricted: Wind"
    reason: str
    min_temp_c: float | None = None
    wind_speed_max_kmh: float | None = None
    rain_probability_pct: float | None = None
    humidity_mean_pct: float | None = None
    wind_direction_deg: float | None = None
    sunrise_local: str | None = None
    sunset_local: str | None = None
    daylight_seconds: float | None = None
    gdd_base10: float | None = None


@dataclass(frozen=True)
class AgroClimaticSummary:
    total_rain_mm: float
    total_et0_mm: float
    net_balance_mm: float
    status_label: str
    favorable_days_count: int
    days: tuple[WaterBalanceDay, ...]
    total_gdd_base10: float | None = None
    min_temp_c: float | None = None
    max_wind_kmh: float | None = None
    avg_humidity_pct: float | None = None


def evaluate_fieldwork_suitability(day: ForecastDay) -> tuple[str, str]:
    """Classify fieldwork suitability based on weather thresholds.

    This provides guidance for field accessibility, crop scouting, and spraying operations.
    """
    if day.rain_mm >= 10.0:
        return "Restricted: Rain", f"Forecast rain ({day.rain_mm:.1f} mm) risks runoff, soil compaction, and machinery immobility."
    if day.max_temp_c >= 38.0:
        return "Restricted: Heat", f"Forecast high ({day.max_temp_c:.1f} °C) presents extreme thermal stress and rapid spray evaporation."
    if day.wind_speed_max_kmh is not None and day.wind_speed_max_kmh >= 25.0:
        return "Restricted: Wind", f"High wind ({day.wind_speed_max_kmh:.1f} km/h) causes severe spray drift and lodging risk."
    if day.min_temp_c is not None and day.min_temp_c <= 2.0:
        return "Caution: Frost", f"Near-freezing minimum ({day.min_temp_c:.1f} °C) threatens seedlings and sensitive flowering tissue."
    if day.rain_mm >= 2.0:
        return "Caution: Wet", f"Light to moderate rain ({day.rain_mm:.1f} mm) may wash off chemical applications or dampen access."
    if day.wind_speed_max_kmh is not None and day.wind_speed_max_kmh >= 15.0:
        return "Caution: Wind", f"Breezy wind ({day.wind_speed_max_kmh:.1f} km/h) increases foliar spray drift risk."
    if day.max_temp_c >= 32.0:
        return "Caution: Heat", f"Elevated temperature ({day.max_temp_c:.1f} °C) increases droplet volatilization and plant stress."
    return "Favorable", "Conditions forecast to be favorable for routine field inspection and operations."


def compute_agro_climatic_summary(weather: WeatherResult) -> AgroClimaticSummary:
    """Calculate 7-day cumulative water balance (P - ET0), microclimate stats, and suitability."""
    daily_records: list[WaterBalanceDay] = []
    total_rain = sum(day.rain_mm for day in weather.days)
    total_et0 = sum(day.et0_mm for day in weather.days)
    net_balance = total_rain - total_et0

    favorable_count = 0
    gdd_values: list[float] = []
    min_temps: list[float] = []
    wind_speeds: list[float] = []
    humidities: list[float] = []

    for day in weather.days:
        suitability, reason = evaluate_fieldwork_suitability(day)
        if suitability == "Favorable":
            favorable_count += 1
        gdd = None
        if day.min_temp_c is not None:
            gdd = round(max(0.0, (day.max_temp_c + day.min_temp_c) / 2.0 - 10.0), 1)
            gdd_values.append(gdd)
            min_temps.append(day.min_temp_c)
        if day.wind_speed_max_kmh is not None:
            wind_speeds.append(day.wind_speed_max_kmh)
        if day.humidity_mean_pct is not None:
            humidities.append(day.humidity_mean_pct)
        daily_records.append(WaterBalanceDay(
            day=day.day,
            rain_mm=day.rain_mm,
            max_temp_c=day.max_temp_c,
            et0_mm=day.et0_mm,
            net_balance_mm=round(day.rain_mm - day.et0_mm, 2),
            suitability=suitability,
            reason=reason,
            min_temp_c=day.min_temp_c,
            wind_speed_max_kmh=day.wind_speed_max_kmh,
            rain_probability_pct=day.rain_probability_pct,
            humidity_mean_pct=day.humidity_mean_pct,
            wind_direction_deg=day.wind_direction_deg,
            sunrise_local=day.sunrise_local,
            sunset_local=day.sunset_local,
            daylight_seconds=day.daylight_seconds,
            gdd_base10=gdd,
        ))

    if net_balance <= -15.0:
        status = "Net Atmospheric Deficit (Drying Trend)"
    elif net_balance >= 15.0:
        status = "Net Atmospheric Surplus (Moisture Accumulation)"
    else:
        status = "Near-Neutral Atmospheric Balance"

    return AgroClimaticSummary(
        total_rain_mm=round(total_rain, 2),
        total_et0_mm=round(total_et0, 2),
        net_balance_mm=round(net_balance, 2),
        status_label=status,
        favorable_days_count=favorable_count,
        days=tuple(daily_records),
        total_gdd_base10=round(sum(gdd_values), 1) if gdd_values else None,
        min_temp_c=round(min(min_temps), 1) if min_temps else None,
        max_wind_kmh=round(max(wind_speeds), 1) if wind_speeds else None,
        avg_humidity_pct=round(sum(humidities) / len(humidities), 1) if humidities else None,
    )


def cumulative_gdd_base10(weather: WeatherResult) -> tuple[float, ...] | None:
    """Return dated cumulative heat units only for a complete min/max series."""
    if not weather.days or any(day.min_temp_c is None for day in weather.days):
        return None
    cumulative = 0.0
    values = []
    for day in weather.days:
        daily = max(0.0, (day.max_temp_c + day.min_temp_c) / 2.0 - 10.0)
        cumulative += round(daily, 1)
        values.append(round(cumulative, 1))
    return tuple(values)


def cooling_degree_days_base18(weather: WeatherResult) -> tuple[float, ...] | None:
    """Return dated daily cooling degree days (base 18 °C) for a complete min/max series."""
    if not weather.days or any(day.min_temp_c is None for day in weather.days):
        return None
    return tuple(
        round(max(0.0, (day.max_temp_c + day.min_temp_c) / 2.0 - 18.0), 1)
        for day in weather.days
    )


def gdd_summary(weather: WeatherResult) -> dict[str, float | int | str] | None:
    """Summarize base-10 °C growing degree days across days with min/max temps."""
    pairs = [
        (day.day, round(max(0.0, (day.max_temp_c + day.min_temp_c) / 2.0 - 10.0), 1))
        for day in weather.days
        if day.min_temp_c is not None
    ]
    if not pairs:
        return None
    peak_day, peak_val = max(pairs, key=lambda item: item[1])
    total = round(sum(val for _, val in pairs), 1)
    return {
        "total_gdd": total,
        "mean_daily_gdd": round(total / len(pairs), 1),
        "peak_date": peak_day.isoformat(),
        "peak_gdd": peak_val,
        "missing_days": len(weather.days) - len(pairs),
    }


def rain_chance_outlook(weather: WeatherResult) -> tuple[date, float, int] | None:
    """Summarize available daily maximum precipitation probabilities."""
    available = [day for day in weather.days if day.rain_probability_pct is not None]
    if not available:
        return None
    highest = max(available, key=lambda day: day.rain_probability_pct)
    return highest.day, highest.rain_probability_pct, sum(
        day.rain_probability_pct >= 60.0 for day in available
    )


def wind_drift_outlook(weather: WeatherResult) -> tuple[date, float, int, int] | None:
    """Summarize daily peak winds against the app's 15 km/h spray rule."""
    available = [day for day in weather.days if day.wind_speed_max_kmh is not None]
    if not available:
        return None
    highest = max(available, key=lambda day: day.wind_speed_max_kmh)
    return (
        highest.day, highest.wind_speed_max_kmh,
        sum(day.wind_speed_max_kmh >= 15.0 for day in available),
        len(weather.days) - len(available),
    )


def wind_speed_summary(weather: WeatherResult) -> tuple[float, float, float, int, int] | None:
    """Summarize mean, min, and max of daily peak winds plus calm (<15 km/h) count."""
    values = [day.wind_speed_max_kmh for day in weather.days if day.wind_speed_max_kmh is not None]
    if not values:
        return None
    mean_v = round(sum(values) / len(values), 1)
    min_v = round(min(values), 1)
    max_v = round(max(values), 1)
    calm = sum(1 for v in values if v < 15.0)
    return mean_v, min_v, max_v, calm, len(weather.days) - len(values)


def wind_direction_on_calm_days(weather: WeatherResult) -> dict[str, int] | None:
    """Count dominant wind compass directions specifically on calm days (<15 km/h peak wind)."""
    counts: dict[str, int] = {}
    for day in weather.days:
        if (
            day.wind_speed_max_kmh is not None
            and day.wind_speed_max_kmh < 15.0
            and day.wind_direction_deg is not None
        ):
            label = wind_compass(day.wind_direction_deg)
            counts[label] = counts.get(label, 0) + 1
    if not counts:
        return None
    return dict(sorted(counts.items(), key=lambda item: (-item[1], item[0])))


def humidity_outlook(weather: WeatherResult) -> tuple[date, float, int, int] | None:
    """Summarize daily mean relative humidity against the 80% humid-watch rule."""
    available = [day for day in weather.days if day.humidity_mean_pct is not None]
    if not available:
        return None
    highest = max(available, key=lambda day: day.humidity_mean_pct)
    return (
        highest.day, highest.humidity_mean_pct,
        sum(day.humidity_mean_pct >= 80.0 for day in available),
        len(weather.days) - len(available),
    )


def humidity_range_summary(weather: WeatherResult) -> tuple[float, float, float, int, int] | None:
    """Summarize min, mean, and max daily humidity plus dry (<40%) date count."""
    values = [day.humidity_mean_pct for day in weather.days if day.humidity_mean_pct is not None]
    if not values:
        return None
    return (
        round(min(values), 1),
        round(sum(values) / len(values), 1),
        round(max(values), 1),
        sum(1 for v in values if v < 40.0),
        len(weather.days) - len(values),
    )


def diurnal_temp_range_outlook(weather: WeatherResult) -> tuple[date, float, float, int, int] | None:
    """Summarize day-minus-night temperature spread when minimum temps are present."""
    swings = [
        (day.day, round(day.max_temp_c - day.min_temp_c, 1))
        for day in weather.days
        if day.min_temp_c is not None
    ]
    if not swings:
        return None
    widest_day, widest_swing = max(swings, key=lambda item: item[1])
    mean_swing = round(sum(value for _, value in swings) / len(swings), 1)
    wide_days = sum(value >= 15.0 for _, value in swings)
    return widest_day, widest_swing, mean_swing, wide_days, len(weather.days) - len(swings)


def heat_stress_outlook(weather: WeatherResult) -> tuple[date, float, int, int] | None:
    """Summarize dates reaching elevated (≥35 °C) or extreme (≥38 °C) forecast highs."""
    if not weather.days:
        return None
    warm = [day for day in weather.days if day.max_temp_c >= 32.0]
    if not warm:
        return None
    peak = max(weather.days, key=lambda day: day.max_temp_c)
    elevated = sum(day.max_temp_c >= 35.0 for day in weather.days)
    extreme = sum(day.max_temp_c >= 38.0 for day in weather.days)
    return peak.day, peak.max_temp_c, elevated, extreme


def frost_risk_outlook(weather: WeatherResult) -> tuple[date, float, int, int, int] | None:
    """Summarize cold-night (≤5 °C) and frost-hazard (≤2 °C) forecast dates."""
    available = [day for day in weather.days if day.min_temp_c is not None]
    if not available or all(day.min_temp_c > 5.0 for day in available):
        return None
    coldest = min(available, key=lambda day: day.min_temp_c)
    cold_days = sum(day.min_temp_c <= 5.0 for day in available)
    frost_days = sum(day.min_temp_c <= 2.0 for day in available)
    return coldest.day, coldest.min_temp_c, cold_days, frost_days, len(weather.days) - len(available)


def thermal_risk_summary(weather: WeatherResult) -> dict[str, int]:
    """Count heat, extreme-heat, cold, frost, and missing min-temp forecast days."""
    return {
        "heat_warning_days": sum(day.max_temp_c >= 35.0 for day in weather.days),
        "extreme_heat_days": sum(day.max_temp_c >= 38.0 for day in weather.days),
        "cold_advisory_days": sum(day.min_temp_c is not None and day.min_temp_c <= 5.0 for day in weather.days),
        "frost_hazard_days": sum(day.min_temp_c is not None and day.min_temp_c <= 2.0 for day in weather.days),
        "missing_min_temp_days": sum(day.min_temp_c is None for day in weather.days),
    }


def evaporative_demand_tier(et0_mm_day: float) -> str:
    """Classify average daily reference ET₀ demand into plain-language FAO-56 bands."""
    if et0_mm_day < 2.0:
        return "Low"
    if et0_mm_day < 4.0:
        return "Moderate"
    if et0_mm_day < 6.0:
        return "High"
    return "Very high"


def deficit_severity_tier(net_balance_mm: float) -> str:
    """Classify 7-day atmospheric P − ETc balance without implying measured soil moisture."""
    if net_balance_mm >= 10.0:
        return "Surplus"
    if net_balance_mm >= -5.0:
        return "Near-balanced"
    if net_balance_mm >= -15.0:
        return "Mild deficit"
    if net_balance_mm >= -30.0:
        return "Moderate deficit"
    return "High deficit"


def daily_water_rates(weather: WeatherResult) -> tuple[float, float, int, date, float] | None:
    """Compute average daily rain and ET₀ rates plus count of ≥1 mm rain days."""
    if not weather.days:
        return None
    n = len(weather.days)
    avg_rain = round(sum(day.rain_mm for day in weather.days) / n, 2)
    avg_et0 = round(sum(day.et0_mm for day in weather.days) / n, 2)
    wet_days = sum(day.rain_mm >= 1.0 for day in weather.days)
    peak = max(weather.days, key=lambda day: day.rain_mm)
    return avg_rain, avg_et0, wet_days, peak.day, peak.rain_mm


def rain_days_summary(weather: WeatherResult, threshold_mm: float = 1.0) -> dict[str, float | int] | None:
    """Count wet (≥threshold) vs dry (<threshold) forecast dates and wet-day share."""
    if not weather.days:
        return None
    wet_days = sum(day.rain_mm >= threshold_mm for day in weather.days)
    dry_days = len(weather.days) - wet_days
    return {
        "wet_days": wet_days,
        "dry_days": dry_days,
        "wet_share_pct": round((wet_days / len(weather.days)) * 100.0, 1),
        "threshold_mm": float(threshold_mm),
    }


def heavy_rain_days(weather: WeatherResult, threshold_mm: float = 10.0) -> tuple[date, ...]:
    """Return forecast dates reaching or exceeding the heavy-rain access threshold."""
    return tuple(day.day for day in weather.days if day.rain_mm >= threshold_mm)


def dry_days(weather: WeatherResult, threshold_mm: float = 1.0) -> tuple[date, ...]:
    """Return forecast dates strictly below threshold_mm of forecast rainfall."""
    return tuple(day.day for day in weather.days if day.rain_mm < threshold_mm)


def frost_days(weather: WeatherResult, threshold_c: float = 2.0) -> tuple[date, ...]:
    """Return forecast dates whose minimum temperature is at or below threshold_c."""
    return tuple(
        day.day for day in weather.days
        if day.min_temp_c is not None and day.min_temp_c <= threshold_c
    )


def heat_days(weather: WeatherResult, threshold_c: float = 35.0) -> tuple[date, ...]:
    """Return forecast dates reaching or exceeding the heat-stress threshold_c."""
    return tuple(day.day for day in weather.days if day.max_temp_c >= threshold_c)


def windy_days(weather: WeatherResult, threshold_kmh: float = 15.0) -> tuple[date, ...]:
    """Return forecast dates with peak wind speed at or above the spray-drift threshold."""
    return tuple(
        day.day for day in weather.days
        if day.wind_speed_max_kmh is not None and day.wind_speed_max_kmh >= threshold_kmh
    )


def humid_days(weather: WeatherResult, threshold_pct: float = 80.0) -> tuple[date, ...]:
    """Return forecast dates with mean relative humidity at or above threshold_pct."""
    return tuple(
        day.day for day in weather.days
        if day.humidity_mean_pct is not None and day.humidity_mean_pct >= threshold_pct
    )


def best_spray_dates(weather: WeatherResult, limit: int = 3) -> tuple[date, ...]:
    """Rank spray-eligible forecast dates by calmest known wind, least rain, and mildest high."""
    if limit <= 0:
        return ()
    candidates = [day for day in weather.days if evaluate_operation_day(day).spraying_candidate]
    candidates.sort(
        key=lambda day: (
            1 if day.wind_speed_max_kmh is None else 0,
            day.wind_speed_max_kmh if day.wind_speed_max_kmh is not None else 0.0,
            day.rain_mm,
            day.max_temp_c,
        )
    )
    return tuple(day.day for day in candidates[:limit])


def water_balance_extremes(weather: WeatherResult) -> tuple[date, float, date, float] | None:
    """Return the most drying (lowest P−ET₀) and wettest (highest P−ET₀) forecast dates."""
    if not weather.days:
        return None
    scored = [(day.day, round(day.rain_mm - day.et0_mm, 2)) for day in weather.days]
    driest_day, driest_bal = min(scored, key=lambda item: item[1])
    wettest_day, wettest_bal = max(scored, key=lambda item: item[1])
    return driest_day, driest_bal, wettest_day, wettest_bal


def weekly_temp_summary(weather: WeatherResult) -> dict[str, float | date | None] | None:
    """Summarize mean highs/lows and overall weekly temperature envelope."""
    if not weather.days:
        return None
    peak = max(weather.days, key=lambda day: day.max_temp_c)
    mean_max = round(sum(day.max_temp_c for day in weather.days) / len(weather.days), 1)
    min_days = [day for day in weather.days if day.min_temp_c is not None]
    if min_days:
        coldest = min(min_days, key=lambda day: day.min_temp_c)
        mean_min: float | None = round(sum(day.min_temp_c for day in min_days) / len(min_days), 1)
        spread: float | None = round(peak.max_temp_c - coldest.min_temp_c, 1)
        coldest_day: date | None = coldest.day
    else:
        mean_min, spread, coldest_day = None, None, None
    return {
        "mean_max_c": mean_max,
        "mean_min_c": mean_min,
        "overall_spread_c": spread,
        "peak_max_day": peak.day,
        "coldest_min_day": coldest_day,
    }


def longest_low_rain_run(weather: WeatherResult) -> tuple[date, date, int] | None:
    """Find the longest forecast run with less than 1 mm rain per day."""
    best = None
    start = None
    end = None
    length = 0
    previous = None
    for day in weather.days:
        if day.rain_mm < 1.0:
            if start is None or previous is None or (day.day - previous).days != 1:
                start, length = day.day, 0
            end = day.day
            length += 1
            if best is None or length > best[2]:
                best = (start, end, length)
        else:
            start = None
            length = 0
        previous = day.day
    return best


def compare_forecast_days(
    weather: WeatherResult, first_date: date, second_date: date,
) -> dict[str, tuple[float, float, float] | None] | None:
    """Return metric values and second-minus-first changes for two distinct dates."""
    if first_date == second_date:
        return None
    by_date = {day.day: day for day in weather.days}
    first, second = by_date.get(first_date), by_date.get(second_date)
    if first is None or second is None:
        return None
    comparison = {}
    for name, left, right in (
        ("rain_mm", first.rain_mm, second.rain_mm),
        ("max_temp_c", first.max_temp_c, second.max_temp_c),
        ("min_temp_c", first.min_temp_c, second.min_temp_c),
        ("et0_mm", first.et0_mm, second.et0_mm),
        ("wind_speed_max_kmh", first.wind_speed_max_kmh, second.wind_speed_max_kmh),
        ("rain_probability_pct", first.rain_probability_pct, second.rain_probability_pct),
    ):
        comparison[name] = (
            (left, right, round(right - left, 2))
            if left is not None and right is not None else None
        )
    return comparison


@dataclass(frozen=True)
class OperationDay:
    day: date
    spraying_candidate: bool
    machinery_candidate: bool
    scouting_candidate: bool
    spraying_reason: str
    machinery_reason: str
    scouting_reason: str


def evaluate_operation_day(day: ForecastDay) -> OperationDay:
    """Explain the same all-day thresholds used by the operations planner."""
    machinery = day.rain_mm < 10.0
    machinery_reason = (
        "Forecast rain below 10 mm; actual soil access is unverified."
        if machinery else f"Forecast rain {day.rain_mm:.1f} mm reaches the 10 mm access threshold."
    )

    spray_limits = []
    if day.rain_mm >= 2.0:
        spray_limits.append(f"rain {day.rain_mm:.1f} mm ≥ 2 mm")
    if day.max_temp_c >= 32.0:
        spray_limits.append(f"high {day.max_temp_c:.1f} °C ≥ 32 °C")
    if day.wind_speed_max_kmh is not None and day.wind_speed_max_kmh >= 15.0:
        spray_limits.append(f"wind {day.wind_speed_max_kmh:.1f} km/h ≥ 15 km/h")
    spraying = not spray_limits
    spraying_reason = (
        "Forecast threshold reached: " + "; ".join(spray_limits) + "."
        if spray_limits else
        ("Rain and heat are below thresholds; wind speed is unavailable, so verify it on site."
         if day.wind_speed_max_kmh is None else
         "Forecast rain, heat, and wind are below thresholds; verify conditions on site.")
    )

    scout_limits = []
    if day.rain_mm >= 5.0:
        scout_limits.append(f"rain {day.rain_mm:.1f} mm ≥ 5 mm")
    if day.max_temp_c >= 36.0:
        scout_limits.append(f"high {day.max_temp_c:.1f} °C ≥ 36 °C")
    scouting = not scout_limits
    scouting_reason = (
        "Forecast threshold reached: " + "; ".join(scout_limits) + "."
        if scout_limits else "Forecast rain and heat are below thresholds; verify field access on site."
    )
    return OperationDay(day.day, spraying, machinery, scouting,
                        spraying_reason, machinery_reason, scouting_reason)


@dataclass(frozen=True)
class OperationalWindows:
    spraying_favorable_days: tuple[date, ...]
    machinery_accessible_days: tuple[date, ...]
    scouting_recommended_days: tuple[date, ...]


def evaluate_operational_windows(weather: WeatherResult) -> OperationalWindows:
    """Identify dedicated operational windows for farm management."""
    spraying = []
    machinery = []
    scouting = []

    for day in weather.days:
        detail = evaluate_operation_day(day)
        if detail.machinery_candidate:
            machinery.append(day.day)
        if detail.spraying_candidate:
            spraying.append(day.day)
        if detail.scouting_candidate:
            scouting.append(day.day)

    return OperationalWindows(
        spraying_favorable_days=tuple(spraying),
        machinery_accessible_days=tuple(machinery),
        scouting_recommended_days=tuple(scouting),
    )


def all_clear_operation_days(weather: WeatherResult) -> tuple[date, ...]:
    """Return local forecast dates passing machinery, spraying, and scouting rules."""
    return tuple(
        detail.day
        for day in weather.days
        for detail in (evaluate_operation_day(day),)
        if detail.machinery_candidate and detail.spraying_candidate and detail.scouting_candidate
    )


def spray_window_summary(weather: WeatherResult) -> tuple[int, int, float, int] | None:
    """Summarize spray-candidate share and missing wind dates across the forecast."""
    if not weather.days:
        return None
    details = [evaluate_operation_day(day) for day in weather.days]
    candidates = sum(1 for item in details if item.spraying_candidate)
    total = len(weather.days)
    missing_wind = sum(1 for day in weather.days if day.wind_speed_max_kmh is None)
    return candidates, total, round((candidates / total) * 100.0, 1), missing_wind


def operation_windows_summary(weather: WeatherResult) -> dict[str, dict[str, float | int]] | None:
    """Return candidate day counts and percentages for machinery, spraying, scouting, and all-clear."""
    if not weather.days:
        return None
    details = [evaluate_operation_day(day) for day in weather.days]
    total = len(details)
    counts = {
        "machinery": sum(1 for d in details if d.machinery_candidate),
        "spraying": sum(1 for d in details if d.spraying_candidate),
        "scouting": sum(1 for d in details if d.scouting_candidate),
        "all_clear": sum(1 for d in details if d.machinery_candidate and d.spraying_candidate and d.scouting_candidate),
    }
    return {
        key: {"days": count, "total": total, "pct": round((count / total) * 100.0, 1)}
        for key, count in counts.items()
    }


def summarize_canopy_health(canopy_zones: dict[str, float] | None) -> str:
    """Provide a user-friendly high-level takeaway of the canopy distribution."""
    if not canopy_zones:
        return ""
    values = list(canopy_zones.values())
    if len(values) < 5:
        return ""
    dense, moderate, sparse, bare, water = values[0], values[1], values[2], values[3], values[4]
    active_veg = dense + moderate
    if active_veg >= 70.0:
        return f"🌿 High canopy density: {active_veg:.1f}% of the analysis area displays healthy, active vegetative cover."
    if active_veg >= 40.0:
        return f"🌱 Moderate canopy coverage: {active_veg:.1f}% active vegetation, with {sparse + bare:.1f}% sparse or exposed soil."
    if bare + sparse >= 60.0:
        return f"🍂 Low canopy cover: {bare + sparse:.1f}% of the area is bare soil or early sparse emergence."
    if water >= 20.0:
        return f"💧 Notable moisture / water presence: {water:.1f}% of area indicates standing water or high moisture."
    return f"Canopy distribution: {active_veg:.1f}% active vegetative cover."


@dataclass(frozen=True)
class WeatherAlert:
    level: str  # "danger", "warning", "info", "success"
    category: str
    message: str


def generate_weather_alerts(weather: WeatherResult) -> tuple[WeatherAlert, ...]:
    """Generate high-priority operational and risk alerts for farm management."""
    if not weather.days:
        return ()

    alerts: list[WeatherAlert] = []
    highest_rain = max(weather.days, key=lambda d: d.rain_mm)
    highest_heat = max(weather.days, key=lambda d: d.max_temp_c)
    summary = compute_agro_climatic_summary(weather)
    windows = evaluate_operational_windows(weather)

    # Precipitation alerts
    if highest_rain.rain_mm >= 10.0:
        alerts.append(WeatherAlert(
            level="danger",
            category="Rain",
            message=f"🌧️ Heavy Rain Alert: {highest_rain.rain_mm:.1f} mm forecast on {highest_rain.day.strftime('%a, %d %b')}. High risk of soil runoff and restricted machinery access.",
        ))
    elif highest_rain.rain_mm >= 5.0:
        alerts.append(WeatherAlert(
            level="warning",
            category="Rain",
            message=f"🌦️ Moderate Rain Expected: {highest_rain.rain_mm:.1f} mm forecast on {highest_rain.day.strftime('%a, %d %b')}. May wash off contact chemical applications.",
        ))

    # Thermal alerts
    if highest_heat.max_temp_c >= 38.0:
        alerts.append(WeatherAlert(
            level="danger",
            category="Heat",
            message=f"🔥 Extreme Heat Hazard: Peak {highest_heat.max_temp_c:.1f} °C on {highest_heat.day.strftime('%a, %d %b')}. Severe thermal stress risk; avoid midday spraying and machinery operation.",
        ))
    elif highest_heat.max_temp_c >= 35.0:
        alerts.append(WeatherAlert(
            level="warning",
            category="Heat",
            message=f"☀️ Elevated Temperature Warning: Peak {highest_heat.max_temp_c:.1f} °C on {highest_heat.day.strftime('%a, %d %b')}. High droplet volatilization risk.",
        ))

    # Frost / Cold-wave alerts
    cold_days = [d for d in weather.days if d.min_temp_c is not None]
    if cold_days:
        coldest = min(cold_days, key=lambda d: d.min_temp_c)  # type: ignore[arg-type]
        if coldest.min_temp_c is not None and coldest.min_temp_c <= 2.0:
            alerts.append(WeatherAlert(
                level="danger",
                category="Frost",
                message=f"❄️ Frost Hazard: Minimum temperature forecast at {coldest.min_temp_c:.1f} °C on {coldest.day.strftime('%a, %d %b')}. Protect sensitive seedlings and tender crops.",
            ))
        elif coldest.min_temp_c is not None and coldest.min_temp_c <= 5.0:
            alerts.append(WeatherAlert(
                level="warning",
                category="Frost",
                message=f"🌡️ Cold Night Advisory: Forecast low of {coldest.min_temp_c:.1f} °C on {coldest.day.strftime('%a, %d %b')}. Monitor cold-sensitive vegetables and young plants.",
            ))

    # Wind / Spray drift alerts
    windy_days = [d for d in weather.days if d.wind_speed_max_kmh is not None]
    if windy_days:
        windiest = max(windy_days, key=lambda d: d.wind_speed_max_kmh)  # type: ignore[arg-type]
        if windiest.wind_speed_max_kmh is not None and windiest.wind_speed_max_kmh >= 25.0:
            alerts.append(WeatherAlert(
                level="warning",
                category="Wind",
                message=f"💨 High Wind Alert: Winds up to {windiest.wind_speed_max_kmh:.1f} km/h on {windiest.day.strftime('%a, %d %b')}. Avoid spraying due to severe chemical drift risk.",
            ))
        elif windiest.wind_speed_max_kmh is not None and windiest.wind_speed_max_kmh >= 15.0:
            alerts.append(WeatherAlert(
                level="info",
                category="Wind",
                message=f"🌬️ Moderate Spray Drift Risk: Winds up to {windiest.wind_speed_max_kmh:.1f} km/h on {windiest.day.strftime('%a, %d %b')}. Prefer calm early-morning spray windows.",
            ))

    # Warm-humid fungal scouting alert
    humid_warm_days = sum(
        1
        for d in weather.days
        if d.humidity_mean_pct is not None and d.humidity_mean_pct >= 80.0 and d.max_temp_c >= 18.0
    )
    if humid_warm_days >= 3:
        alerts.append(WeatherAlert(
            level="info",
            category="Humidity",
            message=f"🍄 Humid Microclimate Watch: {humid_warm_days} days forecast with ≥80% mean humidity. Inspect lower canopy leaves for early fungal spots (scouting cue, not a diagnosis).",
        ))

    # Water balance trends
    if summary.net_balance_mm <= -20.0:
        alerts.append(WeatherAlert(
            level="warning",
            category="Water Balance",
            message=f"⚠️ Atmospheric Moisture Deficit: 7-day cumulative net balance is {summary.net_balance_mm:+.1f} mm. Drying trend indicates increased crop water demand.",
        ))
    elif summary.net_balance_mm >= 25.0:
        alerts.append(WeatherAlert(
            level="info",
            category="Water Balance",
            message=f"💧 Moisture Surplus: 7-day net accumulation of {summary.net_balance_mm:+.1f} mm. Subsoil recharging expected; verify drainage.",
        ))

    # Spray window alerts
    if len(windows.spraying_favorable_days) >= 4:
        alerts.append(WeatherAlert(
            level="success",
            category="Spraying",
            message=f"✨ Favorable Spray Window: {len(windows.spraying_favorable_days)} days forecast with calm conditions and low rain wash-off risk.",
        ))
    elif len(windows.spraying_favorable_days) == 0:
        alerts.append(WeatherAlert(
            level="warning",
            category="Spraying",
            message="⚠️ Limited Spraying Window: Rain or high temperatures restrict chemical applications across the forecast week.",
        ))

    if not alerts:
        alerts.append(WeatherAlert(
            level="success",
            category="General",
            message="🟢 Stable Field Conditions: No severe rainfall or extreme thermal anomalies forecast for the upcoming 7 days.",
        ))

    return tuple(alerts)


# Standard FAO-56 single crop coefficients (Kc) by crop and growth stage.
FAO_KC_TABLE: dict[str, dict[str, float]] = {
    "Wheat": {
        "Seedling": 0.40,
        "Vegetative": 0.85,
        "Flowering": 1.15,
        "Fruit or grain filling": 1.05,
        "Maturity": 0.40,
        "Other or unknown": 0.85,
    },
    "Rice / Paddy": {
        "Seedling": 1.05,
        "Vegetative": 1.15,
        "Flowering": 1.20,
        "Fruit or grain filling": 1.10,
        "Maturity": 0.75,
        "Other or unknown": 1.10,
    },
    "Corn / Maize": {
        "Seedling": 0.40,
        "Vegetative": 0.85,
        "Flowering": 1.20,
        "Fruit or grain filling": 1.10,
        "Maturity": 0.55,
        "Other or unknown": 0.85,
    },
    "Soybean": {
        "Seedling": 0.40,
        "Vegetative": 0.80,
        "Flowering": 1.15,
        "Fruit or grain filling": 1.00,
        "Maturity": 0.50,
        "Other or unknown": 0.80,
    },
    "Cotton": {
        "Seedling": 0.35,
        "Vegetative": 0.75,
        "Flowering": 1.15,
        "Fruit or grain filling": 1.05,
        "Maturity": 0.60,
        "Other or unknown": 0.80,
    },
    "Barley": {
        "Seedling": 0.40,
        "Vegetative": 0.80,
        "Flowering": 1.15,
        "Fruit or grain filling": 1.00,
        "Maturity": 0.35,
        "Other or unknown": 0.80,
    },
    "Canola / Mustard": {
        "Seedling": 0.35,
        "Vegetative": 0.75,
        "Flowering": 1.10,
        "Fruit or grain filling": 0.95,
        "Maturity": 0.35,
        "Other or unknown": 0.75,
    },
    "Sugarcane": {
        "Seedling": 0.40,
        "Vegetative": 0.90,
        "Flowering": 1.25,
        "Fruit or grain filling": 1.20,
        "Maturity": 0.75,
        "Other or unknown": 0.95,
    },
    "Potato": {
        "Seedling": 0.50,
        "Vegetative": 0.85,
        "Flowering": 1.15,
        "Fruit or grain filling": 1.05,
        "Maturity": 0.75,
        "Other or unknown": 0.85,
    },
}

_CUSTOM_CROP_ALIASES: dict[str, str] = {
    "wheat": "Wheat",
    "gehu": "Wheat",
    "rice": "Rice / Paddy",
    "paddy": "Rice / Paddy",
    "dhan": "Rice / Paddy",
    "corn": "Corn / Maize",
    "maize": "Corn / Maize",
    "makka": "Corn / Maize",
    "soybean": "Soybean",
    "soya": "Soybean",
    "cotton": "Cotton",
    "kapas": "Cotton",
    "barley": "Barley",
    "jau": "Barley",
    "canola": "Canola / Mustard",
    "mustard": "Canola / Mustard",
    "sarson": "Canola / Mustard",
    "sugarcane": "Sugarcane",
    "ganna": "Sugarcane",
    "potato": "Potato",
    "aloo": "Potato",
}

_GENERIC_STAGE_KC: dict[str, float] = {
    "Seedling": 0.45,
    "Vegetative": 0.80,
    "Flowering": 1.10,
    "Fruit or grain filling": 0.95,
    "Maturity": 0.50,
    "Other or unknown": 0.85,
}


def get_crop_coefficient(crop: str | None, growth_stage: str | None) -> tuple[float, str]:
    """Return FAO-56 single crop coefficient (Kc) and provenance label."""
    stage_key = growth_stage if growth_stage in _GENERIC_STAGE_KC else "Other or unknown"
    if crop:
        clean = crop.strip()
        if clean in FAO_KC_TABLE:
            return FAO_KC_TABLE[clean][stage_key], f"FAO-56 table ({clean} · {stage_key})"
        lowered = clean.lower()
        for token, canonical in _CUSTOM_CROP_ALIASES.items():
            if token in lowered:
                return FAO_KC_TABLE[canonical][stage_key], f"FAO-56 table ({canonical} · {stage_key})"
    return _GENERIC_STAGE_KC[stage_key], f"Generic FAO-56 stage baseline ({stage_key})"


@dataclass(frozen=True)
class CropWaterDay:
    day: date
    rain_mm: float
    et0_mm: float
    etc_mm: float
    crop_balance_mm: float
    cumulative_rain_mm: float
    cumulative_etc_mm: float
    cumulative_balance_mm: float


@dataclass(frozen=True)
class CropWaterPlan:
    crop: str
    growth_stage: str
    kc: float
    kc_source: str
    total_rain_mm: float
    total_et0_mm: float
    total_etc_mm: float
    crop_net_balance_mm: float
    estimated_deficit_mm: float
    field_area_ha: float
    field_area_acres: float
    deficit_m3: float
    deficit_liters_per_acre: float
    status_label: str
    guidance_note: str
    days: tuple[CropWaterDay, ...]


def longest_crop_deficit_run(plan: CropWaterPlan) -> tuple[date, date, int, float] | None:
    """Find the longest consecutive run where forecast rain is below estimated ETc."""
    best = None
    start = None
    length = 0
    gap_mm = 0.0
    previous = None
    for day in plan.days:
        if day.crop_balance_mm < 0:
            if start is None or previous is None or (day.day - previous).days != 1:
                start, length, gap_mm = day.day, 0, 0.0
            length += 1
            gap_mm += -day.crop_balance_mm
            candidate = (start, day.day, length, round(gap_mm, 2))
            if best is None or (length, candidate[3]) > (best[2], best[3]):
                best = candidate
        else:
            start = None
            length = 0
        previous = day.day
    return best


def largest_daily_crop_gap(plan: CropWaterPlan) -> tuple[date, float, int] | None:
    """Find the largest single-day rain-minus-ETc shortfall and deficit-day count."""
    deficit_days = [day for day in plan.days if day.crop_balance_mm < 0]
    if not deficit_days:
        return None
    largest = min(deficit_days, key=lambda day: day.crop_balance_mm)
    return largest.day, largest.crop_balance_mm, len(deficit_days)


def rain_coverage_pct(plan: CropWaterPlan) -> float | None:
    """Percentage of estimated 7-day crop demand (ETc) covered by forecast rain, capped at 100%."""
    if plan.total_etc_mm <= 0:
        return None
    return round(min(100.0, max(0.0, (plan.total_rain_mm / plan.total_etc_mm) * 100.0)), 1)


def crop_etc_summary(plan: CropWaterPlan) -> tuple[float, float, float, date] | None:
    """Summarize min, mean, and peak daily crop ETc demand plus peak date."""
    if not plan.days:
        return None
    values = [day.etc_mm for day in plan.days]
    peak = max(plan.days, key=lambda day: day.etc_mm)
    return round(min(values), 2), round(sum(values) / len(values), 2), round(max(values), 2), peak.day


def compute_crop_water_plan(
    weather: WeatherResult,
    crop: str,
    growth_stage: str,
) -> CropWaterPlan:
    """Compute FAO-56 crop evapotranspiration (ETc = Kc * ET0) and field volume context."""
    kc, kc_source = get_crop_coefficient(crop, growth_stage)
    daily_rows: list[CropWaterDay] = []
    total_rain = 0.0
    total_et0 = 0.0
    total_etc = 0.0

    for d in weather.days:
        etc = round(d.et0_mm * kc, 2)
        bal = round(d.rain_mm - etc, 2)
        total_rain += d.rain_mm
        total_et0 += d.et0_mm
        total_etc += etc
        daily_rows.append(CropWaterDay(
            day=d.day,
            rain_mm=round(d.rain_mm, 2),
            et0_mm=round(d.et0_mm, 2),
            etc_mm=etc,
            crop_balance_mm=bal,
            cumulative_rain_mm=round(total_rain, 2),
            cumulative_etc_mm=round(total_etc, 2),
            cumulative_balance_mm=round(total_rain - total_etc, 2),
        ))

    total_rain = round(total_rain, 2)
    total_et0 = round(total_et0, 2)
    total_etc = round(total_etc, 2)
    net_bal = round(total_rain - total_etc, 2)
    deficit_mm = round(max(0.0, total_etc - total_rain), 2)

    area_ha = weather.area.area_ha
    area_acres = weather.area.area_acres
    # 1 mm over 1 ha = 10 m³ = 10,000 L; 1 mm over 1 acre ≈ 4,046.86 L
    deficit_m3 = round(deficit_mm * area_ha * 10.0, 1)
    deficit_l_per_acre = round(deficit_mm * 4046.856, 0)

    if net_bal <= -20.0:
        status = "High Crop Water Deficit"
        note = "Crop water demand strongly exceeds forecast rainfall; inspect root-zone soil moisture before scheduling irrigation."
    elif net_bal <= -8.0:
        status = "Moderate Crop Water Deficit"
        note = "Drying trend relative to crop demand; check topsoil moisture in the field before irrigating."
    elif net_bal >= 15.0:
        status = "Moisture Surplus"
        note = "Forecast rainfall exceeds crop demand; hold supplemental irrigation and verify field drainage."
    else:
        status = "Near-Balanced Crop Water"
        note = "Forecast rainfall closely offsets estimated crop water use; monitor soil condition on site."

    return CropWaterPlan(
        crop=crop or "Unspecified Crop",
        growth_stage=growth_stage or "Other or unknown",
        kc=kc,
        kc_source=kc_source,
        total_rain_mm=total_rain,
        total_et0_mm=total_et0,
        total_etc_mm=total_etc,
        crop_net_balance_mm=net_bal,
        estimated_deficit_mm=deficit_mm,
        field_area_ha=round(area_ha, 2),
        field_area_acres=round(area_acres, 2),
        deficit_m3=deficit_m3,
        deficit_liters_per_acre=deficit_l_per_acre,
        status_label=status,
        guidance_note=note,
        days=tuple(daily_rows),
    )


COMPARISON_STAGES: tuple[str, ...] = (
    "Seedling",
    "Vegetative",
    "Flowering",
    "Fruit or grain filling",
    "Maturity",
)


def crop_stage_water_comparison(
    weather: WeatherResult,
    crop: str,
) -> tuple[CropWaterPlan, ...]:
    """Compare estimated 7-day crop demand across standard growth stages."""
    return tuple(
        compute_crop_water_plan(weather, crop, stage)
        for stage in COMPARISON_STAGES
    )


