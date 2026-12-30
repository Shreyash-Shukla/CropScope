import unittest
from datetime import date, timedelta

from agronomy import (
    COMMON_CROPS,
    GROWTH_STAGE_GUIDANCE,
    AgroClimaticSummary,
    CropWaterPlan,
    OperationalWindows,
    WeatherAlert,
    compute_agro_climatic_summary,
    compute_crop_water_plan,
    crop_etc_summary,
    crop_stage_water_comparison,
    daily_water_rates,
    deficit_severity_tier,
    evaporative_demand_tier,
    compare_forecast_days,
    cooling_degree_days_base18,
    cumulative_gdd_base10,
    all_clear_operation_days,
    best_spray_dates,
    operation_windows_summary,
    spray_window_summary,
    evaluate_fieldwork_suitability,
    evaluate_operational_windows,
    evaluate_operation_day,
    generate_weather_alerts,
    get_crop_coefficient,
    get_growth_stage_guidance,
    heavy_rain_days,
    longest_low_rain_run,
    longest_crop_deficit_run,
    largest_daily_crop_gap,
    rain_coverage_pct,
    rain_days_summary,
    rain_chance_outlook,
    humid_days,
    humidity_outlook,
    humidity_range_summary,
    diurnal_temp_range_outlook,
    dry_days,
    frost_days,
    frost_risk_outlook,
    gdd_summary,
    heat_days,
    heat_stress_outlook,
    thermal_risk_summary,
    wind_drift_outlook,
    windy_days,
    wind_direction_on_calm_days,
    wind_speed_summary,
    weekly_temp_summary,
    water_balance_extremes,
    summarize_canopy_health,
)
from location import SAMPLE_AREA
from models import ForecastDay, WeatherResult


class AgronomyTests(unittest.TestCase):
    def test_wind_direction_on_calm_days_filters_windy_and_missing(self):
        start = date(2026, 11, 1)
        days = (
            ForecastDay(start, 0, 24, 2, wind_speed_max_kmh=10.0, wind_direction_deg=90.0),
            ForecastDay(start + timedelta(days=1), 0, 24, 2, wind_speed_max_kmh=12.0, wind_direction_deg=85.0),
            ForecastDay(start + timedelta(days=2), 0, 24, 2, wind_speed_max_kmh=18.0, wind_direction_deg=270.0),
            ForecastDay(start + timedelta(days=3), 0, 24, 2, wind_speed_max_kmh=8.0, wind_direction_deg=None),
        )
        weather = WeatherResult(SAMPLE_AREA, days, "UTC", start, "http://test")
        self.assertEqual(wind_direction_on_calm_days(weather), {"E": 2})
        self.assertIsNone(wind_direction_on_calm_days(WeatherResult(SAMPLE_AREA, days[2:], "UTC", start, "http://test")))

    def test_wind_speed_summary_stats_and_missing(self):
        start = date(2026, 11, 1)
        days = (
            ForecastDay(start, 0, 24, 2, wind_speed_max_kmh=8.0),
            ForecastDay(start + timedelta(days=1), 0, 24, 2, wind_speed_max_kmh=14.0),
            ForecastDay(start + timedelta(days=2), 0, 24, 2, wind_speed_max_kmh=20.0),
            ForecastDay(start + timedelta(days=3), 0, 24, 2, wind_speed_max_kmh=None),
        )
        weather = WeatherResult(SAMPLE_AREA, days, "UTC", start, "http://test")
        self.assertEqual(wind_speed_summary(weather), (14.0, 8.0, 20.0, 2, 1))
        self.assertIsNone(wind_speed_summary(WeatherResult(SAMPLE_AREA, days[3:], "UTC", start, "http://test")))

    def test_wind_drift_outlook_counts_threshold_and_missing_dates(self):
        start = date(2026, 11, 1)
        days = (
            ForecastDay(start, 0, 25, 2, wind_speed_max_kmh=14.9),
            ForecastDay(start + timedelta(days=1), 0, 25, 2, wind_speed_max_kmh=15.0),
            ForecastDay(start + timedelta(days=2), 0, 25, 2, wind_speed_max_kmh=None),
            ForecastDay(start + timedelta(days=3), 0, 25, 2, wind_speed_max_kmh=18.0),
        )
        weather = WeatherResult(SAMPLE_AREA, days, "UTC", start, "http://test")
        self.assertEqual(wind_drift_outlook(weather), (start + timedelta(days=3), 18.0, 2, 1))
        self.assertEqual(windy_days(weather), (start + timedelta(days=1), start + timedelta(days=3)))
        self.assertIsNone(wind_drift_outlook(WeatherResult(SAMPLE_AREA, days[2:3], "UTC", start, "http://test")))

    def test_humidity_range_summary_stats_and_dry_days(self):
        start = date(2026, 11, 1)
        days = (
            ForecastDay(start, 0, 28, 3, humidity_mean_pct=30.0),
            ForecastDay(start + timedelta(days=1), 0, 28, 3, humidity_mean_pct=50.0),
            ForecastDay(start + timedelta(days=2), 0, 28, 3, humidity_mean_pct=70.0),
            ForecastDay(start + timedelta(days=3), 0, 28, 3, humidity_mean_pct=None),
        )
        weather = WeatherResult(SAMPLE_AREA, days, "UTC", start, "http://test")
        self.assertEqual(humidity_range_summary(weather), (30.0, 50.0, 70.0, 1, 1))
        self.assertIsNone(humidity_range_summary(WeatherResult(SAMPLE_AREA, days[3:], "UTC", start, "http://test")))

    def test_humidity_outlook_counts_threshold_and_missing_dates(self):
        start = date(2026, 11, 1)
        days = (
            ForecastDay(start, 0, 25, 2, humidity_mean_pct=79.9),
            ForecastDay(start + timedelta(days=1), 0, 25, 2, humidity_mean_pct=80.0),
            ForecastDay(start + timedelta(days=2), 0, 25, 2, humidity_mean_pct=None),
            ForecastDay(start + timedelta(days=3), 0, 25, 2, humidity_mean_pct=88.0),
        )
        weather = WeatherResult(SAMPLE_AREA, days, "UTC", start, "http://test")
        self.assertEqual(humidity_outlook(weather), (start + timedelta(days=3), 88.0, 2, 1))
        self.assertEqual(humid_days(weather), (start + timedelta(days=1), start + timedelta(days=3)))
        self.assertIsNone(humidity_outlook(WeatherResult(SAMPLE_AREA, days[2:3], "UTC", start, "http://test")))

    def test_thermal_risk_summary_counts_all_bands(self):
        start = date(2026, 11, 1)
        days = (
            ForecastDay(start, 0, 22.0, 2, min_temp_c=10.0),
            ForecastDay(start + timedelta(days=1), 0, 35.0, 5, min_temp_c=5.0),
            ForecastDay(start + timedelta(days=2), 0, 38.0, 6, min_temp_c=2.0),
            ForecastDay(start + timedelta(days=3), 0, 40.5, 6, min_temp_c=-1.0),
            ForecastDay(start + timedelta(days=4), 0, 31.0, 4, min_temp_c=None),
        )
        summary = thermal_risk_summary(WeatherResult(SAMPLE_AREA, days, "UTC", start, "http://test"))
        self.assertEqual(summary, {
            "heat_warning_days": 3,
            "extreme_heat_days": 2,
            "cold_advisory_days": 3,
            "frost_hazard_days": 2,
            "missing_min_temp_days": 1,
        })
        empty = thermal_risk_summary(WeatherResult(SAMPLE_AREA, (), "UTC", start, "http://test"))
        self.assertEqual(empty, {
            "heat_warning_days": 0,
            "extreme_heat_days": 0,
            "cold_advisory_days": 0,
            "frost_hazard_days": 0,
            "missing_min_temp_days": 0,
        })

    def test_frost_risk_outlook_counts_cold_and_frost_nights(self):
        start = date(2026, 11, 1)
        warm = tuple(ForecastDay(start + timedelta(days=i), 0, 20, 2, min_temp_c=8.0) for i in range(3))
        self.assertIsNone(frost_risk_outlook(WeatherResult(SAMPLE_AREA, warm, "UTC", start, "http://test")))
        cold = (
            ForecastDay(start, 0, 12, 1, min_temp_c=5.0),
            ForecastDay(start + timedelta(days=1), 0, 10, 1, min_temp_c=1.2),
            ForecastDay(start + timedelta(days=2), 0, 14, 1, min_temp_c=None),
        )
        self.assertEqual(frost_risk_outlook(WeatherResult(SAMPLE_AREA, cold, "UTC", start, "http://test")), (start + timedelta(days=1), 1.2, 2, 1, 1))
        self.assertEqual(frost_days(WeatherResult(SAMPLE_AREA, cold, "UTC", start, "http://test")), (start + timedelta(days=1),))
        self.assertEqual(frost_days(WeatherResult(SAMPLE_AREA, cold, "UTC", start, "http://test"), threshold_c=5.0), (start, start + timedelta(days=1)))

    def test_heat_stress_outlook_counts_elevated_and_extreme_highs(self):
        start = date(2026, 11, 1)
        mild = tuple(ForecastDay(start + timedelta(days=i), 0, 29.0, 3) for i in range(4))
        self.assertIsNone(heat_stress_outlook(WeatherResult(SAMPLE_AREA, mild, "UTC", start, "http://test")))
        hot = (
            ForecastDay(start, 0, 32.0, 4),
            ForecastDay(start + timedelta(days=1), 0, 35.0, 5),
            ForecastDay(start + timedelta(days=2), 0, 39.2, 6),
        )
        self.assertEqual(heat_stress_outlook(WeatherResult(SAMPLE_AREA, hot, "UTC", start, "http://test")), (start + timedelta(days=2), 39.2, 2, 1))
        self.assertEqual(heat_days(WeatherResult(SAMPLE_AREA, hot, "UTC", start, "http://test")), (start + timedelta(days=1), start + timedelta(days=2)))

    def test_diurnal_temp_range_outlook_handles_threshold_and_missing_dates(self):
        start = date(2026, 11, 1)
        days = (
            ForecastDay(start, 0, 25, 2, min_temp_c=12.0),
            ForecastDay(start + timedelta(days=1), 0, 30, 2, min_temp_c=15.0),
            ForecastDay(start + timedelta(days=2), 0, 25, 2, min_temp_c=None),
            ForecastDay(start + timedelta(days=3), 0, 34, 2, min_temp_c=17.0),
        )
        weather = WeatherResult(SAMPLE_AREA, days, "UTC", start, "http://test")
        self.assertEqual(diurnal_temp_range_outlook(weather), (start + timedelta(days=3), 17.0, 15.0, 2, 1))
        self.assertIsNone(diurnal_temp_range_outlook(WeatherResult(SAMPLE_AREA, days[2:3], "UTC", start, "http://test")))

    def test_compare_forecast_days_handles_differences_and_missing_fields(self):
        first = ForecastDay(date(2026, 11, 1), 1.0, 25.0, 3.0, min_temp_c=10.0, wind_speed_max_kmh=8.0)
        second = ForecastDay(date(2026, 11, 2), 4.5, 29.0, 4.0, min_temp_c=None, wind_speed_max_kmh=12.0)
        weather = WeatherResult(SAMPLE_AREA, (first, second), "UTC", date(2026, 11, 1), "http://test")
        comparison = compare_forecast_days(weather, first.day, second.day)
        self.assertEqual(comparison["rain_mm"], (1.0, 4.5, 3.5))
        self.assertEqual(comparison["max_temp_c"], (25.0, 29.0, 4.0))
        self.assertEqual(comparison["wind_speed_max_kmh"], (8.0, 12.0, 4.0))
        self.assertIsNone(comparison["min_temp_c"])
        self.assertIsNone(comparison["rain_probability_pct"])
        self.assertIsNone(compare_forecast_days(weather, first.day, first.day))

    def test_crop_stage_water_comparison_uses_stage_coefficients(self):
        start = date(2026, 11, 1)
        days = tuple(ForecastDay(start + timedelta(days=i), 1.0, 28.0, 4.0) for i in range(7))
        weather = WeatherResult(SAMPLE_AREA, days, "UTC", start, "http://test")
        plans = crop_stage_water_comparison(weather, "Wheat")
        self.assertEqual([plan.growth_stage for plan in plans], [
            "Seedling", "Vegetative", "Flowering", "Fruit or grain filling", "Maturity",
        ])
        by_stage = {plan.growth_stage: plan for plan in plans}
        self.assertGreater(by_stage["Flowering"].total_etc_mm, by_stage["Seedling"].total_etc_mm)
        self.assertGreater(by_stage["Flowering"].estimated_deficit_mm, by_stage["Vegetative"].estimated_deficit_mm)
        self.assertEqual(by_stage["Flowering"].kc, 1.15)
        self.assertEqual(by_stage["Maturity"].kc, 0.40)

    def test_crop_etc_summary_stats_and_empty(self):
        start = date(2026, 11, 1)
        plan = compute_crop_water_plan(
            WeatherResult(SAMPLE_AREA, (
                ForecastDay(start, 0, 25, 2.0),
                ForecastDay(start + timedelta(days=1), 0, 28, 4.0),
                ForecastDay(start + timedelta(days=2), 0, 30, 6.0),
            ), "UTC", start, "http://test"),
            "Wheat", "Flowering",
        )
        self.assertEqual(crop_etc_summary(plan), (2.3, 4.6, 6.9, start + timedelta(days=2)))
        empty_plan = compute_crop_water_plan(WeatherResult(SAMPLE_AREA, (), "UTC", start, "http://test"), "Wheat", "Flowering")
        self.assertIsNone(crop_etc_summary(empty_plan))

    def test_rain_coverage_pct_caps_and_handles_zero_etc(self):
        start = date(2026, 11, 1)
        partial = compute_crop_water_plan(
            WeatherResult(SAMPLE_AREA, (ForecastDay(start, 2.3, 25, 4.0),), "UTC", start, "http://test"),
            "Wheat", "Flowering",
        )
        self.assertEqual(rain_coverage_pct(partial), 50.0)
        surplus = compute_crop_water_plan(
            WeatherResult(SAMPLE_AREA, (ForecastDay(start, 12.0, 25, 4.0),), "UTC", start, "http://test"),
            "Wheat", "Flowering",
        )
        self.assertEqual(rain_coverage_pct(surplus), 100.0)
        zero = compute_crop_water_plan(
            WeatherResult(SAMPLE_AREA, (ForecastDay(start, 0.0, 25, 0.0),), "UTC", start, "http://test"),
            "Wheat", "Flowering",
        )
        self.assertIsNone(rain_coverage_pct(zero))

    def test_longest_crop_deficit_run_uses_daily_rain_minus_etc(self):
        start = date(2026, 11, 1)
        days = tuple(ForecastDay(start + timedelta(days=i), rain, 25, 4)
                     for i, rain in enumerate((0, 6, 0, 0, 0, 8, 0)))
        plan = compute_crop_water_plan(WeatherResult(SAMPLE_AREA, days, "UTC", start, "http://test"), "Wheat", "Flowering")
        self.assertEqual(longest_crop_deficit_run(plan), (start + timedelta(days=2), start + timedelta(days=4), 3, 13.8))
        self.assertEqual(largest_daily_crop_gap(plan), (start, -4.6, 5))
        wet = compute_crop_water_plan(WeatherResult(SAMPLE_AREA, days[5:6], "UTC", start, "http://test"), "Wheat", "Flowering")
        self.assertIsNone(longest_crop_deficit_run(wet))
        self.assertIsNone(largest_daily_crop_gap(wet))

    def test_weekly_temp_summary_handles_complete_and_partial_minima(self):
        start = date(2026, 11, 1)
        days = (
            ForecastDay(start, 0, 30.0, 3.0, min_temp_c=10.0),
            ForecastDay(start + timedelta(days=1), 0, 26.0, 3.0, min_temp_c=14.0),
            ForecastDay(start + timedelta(days=2), 0, 28.0, 3.0, min_temp_c=None),
        )
        summary = weekly_temp_summary(WeatherResult(SAMPLE_AREA, days, "UTC", start, "http://test"))
        self.assertEqual(summary["mean_max_c"], 28.0)
        self.assertEqual(summary["mean_min_c"], 12.0)
        self.assertEqual(summary["overall_spread_c"], 20.0)
        self.assertEqual(summary["peak_max_day"], start)
        self.assertEqual(summary["coldest_min_day"], start)
        no_min = weekly_temp_summary(WeatherResult(SAMPLE_AREA, days[2:], "UTC", start, "http://test"))
        self.assertIsNone(no_min["mean_min_c"])
        self.assertIsNone(no_min["overall_spread_c"])
        self.assertIsNone(weekly_temp_summary(WeatherResult(SAMPLE_AREA, (), "UTC", start, "http://test")))

    def test_water_balance_extremes_finds_driest_and_wettest_days(self):
        start = date(2026, 11, 1)
        days = (
            ForecastDay(start, 0.0, 30, 5.0),
            ForecastDay(start + timedelta(days=1), 12.0, 22, 2.0),
            ForecastDay(start + timedelta(days=2), 2.0, 25, 3.0),
        )
        weather = WeatherResult(SAMPLE_AREA, days, "UTC", start, "http://test")
        self.assertEqual(water_balance_extremes(weather), (start, -5.0, start + timedelta(days=1), 10.0))
        self.assertIsNone(water_balance_extremes(WeatherResult(SAMPLE_AREA, (), "UTC", start, "http://test")))

    def test_deficit_severity_tier_bands(self):
        self.assertEqual(deficit_severity_tier(12.0), "Surplus")
        self.assertEqual(deficit_severity_tier(0.0), "Near-balanced")
        self.assertEqual(deficit_severity_tier(-10.0), "Mild deficit")
        self.assertEqual(deficit_severity_tier(-25.0), "Moderate deficit")
        self.assertEqual(deficit_severity_tier(-35.0), "High deficit")

    def test_evaporative_demand_tier_bands(self):
        self.assertEqual(evaporative_demand_tier(1.2), "Low")
        self.assertEqual(evaporative_demand_tier(2.0), "Moderate")
        self.assertEqual(evaporative_demand_tier(4.5), "High")
        self.assertEqual(evaporative_demand_tier(6.8), "Very high")

    def test_rain_days_summary_counts_wet_and_dry_dates(self):
        start = date(2026, 11, 1)
        days = (
            ForecastDay(start, 0.0, 24, 2.0),
            ForecastDay(start + timedelta(days=1), 0.5, 24, 2.0),
            ForecastDay(start + timedelta(days=2), 1.0, 24, 2.0),
            ForecastDay(start + timedelta(days=3), 5.0, 24, 2.0),
        )
        weather = WeatherResult(SAMPLE_AREA, days, "UTC", start, "http://test")
        self.assertEqual(rain_days_summary(weather), {
            "wet_days": 2, "dry_days": 2, "wet_share_pct": 50.0, "threshold_mm": 1.0,
        })
        self.assertIsNone(rain_days_summary(WeatherResult(SAMPLE_AREA, (), "UTC", start, "http://test")))
        self.assertEqual(heavy_rain_days(weather, threshold_mm=5.0), (start + timedelta(days=3),))
        self.assertEqual(dry_days(weather), (start, start + timedelta(days=1)))
        self.assertEqual(heavy_rain_days(weather), ())

    def test_daily_water_rates_averages_and_counts_wet_days(self):
        start = date(2026, 11, 1)
        days = (
            ForecastDay(start, 0.0, 24, 2.0),
            ForecastDay(start + timedelta(days=1), 0.9, 24, 3.0),
            ForecastDay(start + timedelta(days=2), 1.0, 24, 4.0),
            ForecastDay(start + timedelta(days=3), 6.1, 24, 3.0),
        )
        weather = WeatherResult(SAMPLE_AREA, days, "UTC", start, "http://test")
        self.assertEqual(daily_water_rates(weather), (2.0, 3.0, 2, start + timedelta(days=3), 6.1))
        self.assertIsNone(daily_water_rates(WeatherResult(SAMPLE_AREA, (), "UTC", start, "http://test")))

    def test_longest_low_rain_run_uses_consecutive_local_dates(self):
        start = date(2026, 11, 1)
        days = tuple(ForecastDay(start + timedelta(days=i), rain, 25, 2)
                     for i, rain in enumerate((0, 0.9, 1.0, 0.2, 0, 0, 3)))
        weather = WeatherResult(SAMPLE_AREA, days, "UTC", start, "http://test")
        self.assertEqual(longest_low_rain_run(weather), (start + timedelta(days=3), start + timedelta(days=5), 3))
        self.assertIsNone(longest_low_rain_run(WeatherResult(SAMPLE_AREA, days[2:3], "UTC", start, "http://test")))
        gap = WeatherResult(SAMPLE_AREA, (days[0], days[3]), "UTC", start, "http://test")
        self.assertEqual(longest_low_rain_run(gap), (start, start, 1))

    def test_operation_windows_summary_percentages(self):
        start = date(2026, 11, 1)
        days = (
            ForecastDay(start, 0.0, 24.0, 2.5, wind_speed_max_kmh=10.0),
            ForecastDay(start + timedelta(days=1), 3.0, 24.0, 2.5, wind_speed_max_kmh=8.0),
            ForecastDay(start + timedelta(days=2), 12.0, 24.0, 2.5, wind_speed_max_kmh=8.0),
            ForecastDay(start + timedelta(days=3), 0.0, 33.0, 2.5, wind_speed_max_kmh=8.0),
        )
        summary = operation_windows_summary(WeatherResult(SAMPLE_AREA, days, "UTC", start, "http://test"))
        self.assertEqual(summary["machinery"], {"days": 3, "total": 4, "pct": 75.0})
        self.assertEqual(summary["spraying"], {"days": 1, "total": 4, "pct": 25.0})
        self.assertEqual(summary["scouting"], {"days": 3, "total": 4, "pct": 75.0})
        self.assertEqual(summary["all_clear"], {"days": 1, "total": 4, "pct": 25.0})
        self.assertIsNone(operation_windows_summary(WeatherResult(SAMPLE_AREA, (), "UTC", start, "http://test")))

    def test_spray_window_summary_counts_candidates_and_missing_wind(self):
        start = date(2026, 11, 1)
        days = (
            ForecastDay(start, 0.0, 24.0, 2.5, wind_speed_max_kmh=10.0),
            ForecastDay(start + timedelta(days=1), 0.0, 24.0, 2.5, wind_speed_max_kmh=None),
            ForecastDay(start + timedelta(days=2), 3.0, 24.0, 2.5, wind_speed_max_kmh=8.0),
            ForecastDay(start + timedelta(days=3), 0.0, 24.0, 2.5, wind_speed_max_kmh=18.0),
        )
        weather = WeatherResult(SAMPLE_AREA, days, "UTC", start, "http://test")
        self.assertEqual(spray_window_summary(weather), (2, 4, 50.0, 1))
        self.assertIsNone(spray_window_summary(WeatherResult(SAMPLE_AREA, (), "UTC", start, "http://test")))

    def test_all_clear_operation_days_requires_all_three_checks(self):
        start = date(2026, 11, 1)
        days = (
            ForecastDay(start, 0.5, 25.0, 2.5, wind_speed_max_kmh=10.0),
            ForecastDay(start + timedelta(days=1), 0.5, 25.0, 2.5, wind_speed_max_kmh=18.0),
            ForecastDay(start + timedelta(days=2), 3.0, 25.0, 2.5, wind_speed_max_kmh=8.0),
            ForecastDay(start + timedelta(days=3), 0.0, 33.0, 2.5, wind_speed_max_kmh=8.0),
            ForecastDay(start + timedelta(days=4), 0.0, 24.0, 2.5, wind_speed_max_kmh=None),
        )
        weather = WeatherResult(SAMPLE_AREA, days, "UTC", start, "http://test")
        self.assertEqual(all_clear_operation_days(weather), (start, start + timedelta(days=4)))
        self.assertEqual(best_spray_dates(weather), (start, start + timedelta(days=4)))
        self.assertEqual(best_spray_dates(weather, limit=1), (start,))
        self.assertEqual(best_spray_dates(weather, limit=0), ())

    def test_operation_day_details_match_thresholds_and_missing_wind(self):
        calm = ForecastDay(date(2026, 11, 1), 0.0, 27.0, 3.0)
        detail = evaluate_operation_day(calm)
        self.assertTrue(detail.spraying_candidate)
        self.assertIn("wind speed is unavailable", detail.spraying_reason)
        limited = ForecastDay(date(2026, 11, 2), 12.0, 37.0, 3.0, wind_speed_max_kmh=18.0)
        detail = evaluate_operation_day(limited)
        self.assertFalse(detail.machinery_candidate)
        self.assertFalse(detail.spraying_candidate)
        self.assertFalse(detail.scouting_candidate)
        self.assertIn("wind 18.0 km/h", detail.spraying_reason)
        self.assertIn("rain 12.0 mm", detail.scouting_reason)

    def test_rain_chance_outlook_uses_available_daily_maxima(self):
        days = (
            ForecastDay(date(2026, 11, 1), 0, 25, 2, rain_probability_pct=20),
            ForecastDay(date(2026, 11, 2), 1, 25, 2, rain_probability_pct=80),
            ForecastDay(date(2026, 11, 3), 0, 25, 2, rain_probability_pct=None),
        )
        weather = WeatherResult(SAMPLE_AREA, days, "UTC", date(2026, 11, 1), "http://test")
        self.assertEqual(rain_chance_outlook(weather), (date(2026, 11, 2), 80, 1))
        missing = WeatherResult(SAMPLE_AREA, days[2:], "UTC", date(2026, 11, 1), "http://test")
        self.assertIsNone(rain_chance_outlook(missing))

    def test_cumulative_gdd_requires_complete_temperature_series(self):
        days = (
            ForecastDay(date(2026, 11, 1), 0, 20, 2, min_temp_c=10),
            ForecastDay(date(2026, 11, 2), 0, 12, 2, min_temp_c=6),
            ForecastDay(date(2026, 11, 3), 0, 21, 2, min_temp_c=11),
        )
        weather = WeatherResult(SAMPLE_AREA, days, "UTC", date(2026, 11, 1), "http://test")
        self.assertEqual(cumulative_gdd_base10(weather), (5.0, 5.0, 11.0))
        incomplete = WeatherResult(SAMPLE_AREA, days[:2] + (ForecastDay(date(2026, 11, 3), 0, 21, 2),), "UTC", date(2026, 11, 1), "http://test")
        self.assertIsNone(cumulative_gdd_base10(incomplete))
        cdd = cooling_degree_days_base18(WeatherResult(SAMPLE_AREA, (
            ForecastDay(date(2026, 11, 1), 0, 30, 3, min_temp_c=16),
            ForecastDay(date(2026, 11, 2), 0, 20, 3, min_temp_c=10),
        ), "UTC", date(2026, 11, 1), "http://test"))
        self.assertEqual(cdd, (5.0, 0.0))
        self.assertIsNone(cooling_degree_days_base18(incomplete))
        self.assertEqual(gdd_summary(incomplete), {
            "total_gdd": 5.0, "mean_daily_gdd": 2.5, "peak_date": "2026-11-01", "peak_gdd": 5.0, "missing_days": 1,
        })

    def test_suitability_classification(self):
        # Heavy rain
        suit, reason = evaluate_fieldwork_suitability(ForecastDay(date(2026, 11, 1), 12.0, 25.0, 3.0))
        self.assertEqual(suit, "Restricted: Rain")
        self.assertIn("runoff", reason.lower())

        # Extreme heat
        suit, reason = evaluate_fieldwork_suitability(ForecastDay(date(2026, 11, 1), 0.0, 39.0, 6.0))
        self.assertEqual(suit, "Restricted: Heat")
        self.assertIn("thermal stress", reason.lower())

        # Moderate rain
        suit, reason = evaluate_fieldwork_suitability(ForecastDay(date(2026, 11, 1), 4.5, 26.0, 3.0))
        self.assertEqual(suit, "Caution: Wet")
        self.assertIn("wash off", reason.lower())

        # Elevated temp
        suit, reason = evaluate_fieldwork_suitability(ForecastDay(date(2026, 11, 1), 0.0, 34.0, 4.5))
        self.assertEqual(suit, "Caution: Heat")
        self.assertIn("volatilization", reason.lower())

        # Favorable
        suit, reason = evaluate_fieldwork_suitability(ForecastDay(date(2026, 11, 1), 0.5, 27.0, 3.5))
        self.assertEqual(suit, "Favorable")
        self.assertIn("favorable", reason.lower())

    def test_agro_climatic_summary_deficit(self):
        days = tuple(
            ForecastDay(date(2026, 11, 1) + timedelta(days=i), 0.0, 30.0, 4.0)
            for i in range(7)
        )
        weather = WeatherResult(SAMPLE_AREA, days, "UTC", date(2026, 11, 1), "http://test")
        summary = compute_agro_climatic_summary(weather)

        self.assertIsInstance(summary, AgroClimaticSummary)
        self.assertEqual(summary.total_rain_mm, 0.0)
        self.assertEqual(summary.total_et0_mm, 28.0)
        self.assertEqual(summary.net_balance_mm, -28.0)
        self.assertIn("Deficit", summary.status_label)
        self.assertEqual(summary.favorable_days_count, 7)
        self.assertEqual(len(summary.days), 7)

    def test_agro_climatic_summary_surplus(self):
        days = tuple(
            ForecastDay(date(2026, 11, 1) + timedelta(days=i), 15.0, 22.0, 2.0)
            for i in range(7)
        )
        weather = WeatherResult(SAMPLE_AREA, days, "UTC", date(2026, 11, 1), "http://test")
        summary = compute_agro_climatic_summary(weather)

        self.assertEqual(summary.total_rain_mm, 105.0)
        self.assertEqual(summary.total_et0_mm, 14.0)
        self.assertEqual(summary.net_balance_mm, 91.0)
        self.assertIn("Surplus", summary.status_label)
        self.assertEqual(summary.favorable_days_count, 0)  # Rain >= 10 on all days


    def test_evaluate_operational_windows(self):
        days = (
            ForecastDay(date(2026, 11, 1), 0.0, 26.0, 3.0),   # optimal spraying, machinery, scouting
            ForecastDay(date(2026, 11, 2), 3.0, 28.0, 3.2),   # caution wet: machinery & scouting ok, no spray
            ForecastDay(date(2026, 11, 3), 15.0, 24.0, 2.0),  # heavy rain: none
            ForecastDay(date(2026, 11, 4), 0.0, 34.0, 4.0),   # heat: machinery & scouting ok, no spray
        )
        weather = WeatherResult(SAMPLE_AREA, days, "UTC", date(2026, 11, 1), "http://test")
        windows = evaluate_operational_windows(weather)

        self.assertIsInstance(windows, OperationalWindows)
        self.assertEqual(len(windows.spraying_favorable_days), 1)
        self.assertEqual(len(windows.machinery_accessible_days), 3)
        self.assertEqual(len(windows.scouting_recommended_days), 3)

    def test_common_crops_and_growth_stage_guidance(self):
        self.assertIn("Wheat", COMMON_CROPS)
        self.assertIn("Rice / Paddy", COMMON_CROPS)
        self.assertIn("Corn / Maize", COMMON_CROPS)
        self.assertGreaterEqual(len(COMMON_CROPS), 8)

        self.assertIn("Seedling", GROWTH_STAGE_GUIDANCE)
        self.assertIn("Vegetative", GROWTH_STAGE_GUIDANCE)
        self.assertIn("Flowering", GROWTH_STAGE_GUIDANCE)
        self.assertIn("Maturity", GROWTH_STAGE_GUIDANCE)

        flowering_guide = get_growth_stage_guidance("Flowering")
        self.assertIn("pollination", flowering_guide.lower())
        self.assertEqual(get_growth_stage_guidance(None), "")
        self.assertIn("General", get_growth_stage_guidance("UnknownCustomStage"))

    def test_summarize_canopy_health(self):
        dense_zones = {
            "Dense Canopy (>0.60)": 60.0,
            "Moderate Canopy (0.35-0.60)": 25.0,
            "Sparse / Emerging (0.20-0.35)": 10.0,
            "Bare Soil / Non-Vegetated (0.00-0.20)": 5.0,
            "Water / Negative Index (<0.00)": 0.0,
        }
        res_dense = summarize_canopy_health(dense_zones)
        self.assertIn("High canopy density", res_dense)
        self.assertIn("85.0%", res_dense)

        bare_zones = {
            "Dense Canopy (>0.60)": 0.0,
            "Moderate Canopy (0.35-0.60)": 10.0,
            "Sparse / Emerging (0.20-0.35)": 20.0,
            "Bare Soil / Non-Vegetated (0.00-0.20)": 70.0,
            "Water / Negative Index (<0.00)": 0.0,
        }
        res_bare = summarize_canopy_health(bare_zones)
        self.assertIn("Low canopy cover", res_bare)

        self.assertEqual(summarize_canopy_health(None), "")
        self.assertEqual(summarize_canopy_health({}), "")

    def test_generate_weather_alerts(self):
        # 1. Extreme heat + heavy rain + surplus
        days_extreme = (
            ForecastDay(date(2026, 11, 1), 15.0, 39.0, 3.0),
            ForecastDay(date(2026, 11, 2), 12.0, 30.0, 3.0),
            ForecastDay(date(2026, 11, 3), 5.0, 28.0, 3.0),
            ForecastDay(date(2026, 11, 4), 0.0, 26.0, 3.0),
            ForecastDay(date(2026, 11, 5), 0.0, 25.0, 3.0),
            ForecastDay(date(2026, 11, 6), 0.0, 25.0, 3.0),
            ForecastDay(date(2026, 11, 7), 0.0, 25.0, 3.0),
        )
        weather_extreme = WeatherResult(SAMPLE_AREA, days_extreme, "UTC", date(2026, 11, 1), "http://test")
        alerts_extreme = generate_weather_alerts(weather_extreme)

        categories = [a.category for a in alerts_extreme]
        self.assertIn("Rain", categories)
        self.assertIn("Heat", categories)
        danger_alerts = [a for a in alerts_extreme if a.level == "danger"]
        self.assertGreaterEqual(len(danger_alerts), 1)

        # 2. Calm / stable weather with good spray window
        days_calm = tuple(
            ForecastDay(date(2026, 11, 1) + timedelta(days=i), 0.0, 24.0, 2.5)
            for i in range(7)
        )
        weather_calm = WeatherResult(SAMPLE_AREA, days_calm, "UTC", date(2026, 11, 1), "http://test")
        alerts_calm = generate_weather_alerts(weather_calm)
        self.assertTrue(any(a.category == "Spraying" and a.level == "success" for a in alerts_calm))

        # 3. Empty weather days
        weather_empty = WeatherResult(SAMPLE_AREA, (), "UTC", date(2026, 11, 1), "http://test")
        self.assertEqual(generate_weather_alerts(weather_empty), ())

    def test_wind_frost_humidity_and_gdd_enhancements(self):
        # Wind & frost suitability checks
        suit_wind_rest, _ = evaluate_fieldwork_suitability(
            ForecastDay(date(2026, 11, 1), 0.0, 24.0, 3.0, min_temp_c=8.0, wind_speed_max_kmh=27.0)
        )
        self.assertEqual(suit_wind_rest, "Restricted: Wind")

        suit_frost, _ = evaluate_fieldwork_suitability(
            ForecastDay(date(2026, 11, 1), 0.0, 18.0, 2.0, min_temp_c=1.5, wind_speed_max_kmh=8.0)
        )
        self.assertEqual(suit_frost, "Caution: Frost")

        suit_wind_caut, _ = evaluate_fieldwork_suitability(
            ForecastDay(date(2026, 11, 1), 0.0, 24.0, 3.0, min_temp_c=10.0, wind_speed_max_kmh=18.0)
        )
        self.assertEqual(suit_wind_caut, "Caution: Wind")

        # 7-day summary with GDD, wind, min temp, humidity & spray exclusion for wind
        days = (
            ForecastDay(date(2026, 11, 1), 0.0, 26.0, 3.0, min_temp_c=14.0, wind_speed_max_kmh=10.0, humidity_mean_pct=84.0),
            ForecastDay(date(2026, 11, 2), 0.0, 26.0, 3.0, min_temp_c=1.0, wind_speed_max_kmh=26.0, humidity_mean_pct=82.0),
            ForecastDay(date(2026, 11, 3), 0.0, 24.0, 3.0, min_temp_c=12.0, wind_speed_max_kmh=12.0, humidity_mean_pct=85.0),
            ForecastDay(date(2026, 11, 4), 0.0, 24.0, 3.0, min_temp_c=12.0, wind_speed_max_kmh=11.0, humidity_mean_pct=70.0),
        )
        weather = WeatherResult(SAMPLE_AREA, days, "UTC", date(2026, 11, 1), "http://test")
        summary = compute_agro_climatic_summary(weather)
        self.assertEqual(summary.min_temp_c, 1.0)
        self.assertEqual(summary.max_wind_kmh, 26.0)
        self.assertAlmostEqual(summary.avg_humidity_pct, 80.2, places=1)
        # Day1 GDD=(26+14)/2-10=10, Day2=(26+1)/2-10=3.5, Day3=8, Day4=8 => 29.5
        self.assertAlmostEqual(summary.total_gdd_base10, 29.5, places=1)

        windows = evaluate_operational_windows(weather)
        # Day 2 excluded due to wind 26 km/h
        self.assertEqual(len(windows.spraying_favorable_days), 3)

        alerts = generate_weather_alerts(weather)
        categories = {a.category for a in alerts}
        self.assertIn("Frost", categories)
        self.assertIn("Wind", categories)
        self.assertIn("Humidity", categories)

    def test_crop_coefficient_and_water_plan(self):
        kc_rice, src_rice = get_crop_coefficient("Rice / Paddy", "Flowering")
        self.assertEqual(kc_rice, 1.20)
        self.assertIn("Rice / Paddy", src_rice)

        kc_alias, src_alias = get_crop_coefficient("Winter wheat variety", "Seedling")
        self.assertEqual(kc_alias, 0.40)
        self.assertIn("Wheat", src_alias)

        kc_custom, src_custom = get_crop_coefficient("Dragonfruit", "Vegetative")
        self.assertEqual(kc_custom, 0.80)
        self.assertIn("Generic", src_custom)

        # 7 days with 0 rain, 4.0 mm ET0 -> total ET0 = 28 mm; Wheat Flowering Kc = 1.15 -> ETc = 32.2 mm
        days = tuple(
            ForecastDay(date(2026, 11, 1) + timedelta(days=i), 0.0, 30.0, 4.0)
            for i in range(7)
        )
        weather = WeatherResult(SAMPLE_AREA, days, "UTC", date(2026, 11, 1), "http://test")
        plan = compute_crop_water_plan(weather, "Wheat", "Flowering")
        self.assertIsInstance(plan, CropWaterPlan)
        self.assertEqual(plan.kc, 1.15)
        self.assertAlmostEqual(plan.total_etc_mm, 32.2, places=2)
        self.assertAlmostEqual(plan.crop_net_balance_mm, -32.2, places=2)
        self.assertAlmostEqual(plan.estimated_deficit_mm, 32.2, places=2)
        self.assertGreater(plan.deficit_m3, 0.0)
        self.assertGreater(plan.deficit_liters_per_acre, 120_000.0)
        self.assertIn("Deficit", plan.status_label)
        self.assertAlmostEqual(plan.days[-1].cumulative_balance_mm, plan.crop_net_balance_mm)
        self.assertAlmostEqual(plan.days[2].cumulative_etc_mm, 13.8)


if __name__ == "__main__":
    unittest.main()

