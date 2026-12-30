import io
import json
import unittest
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlparse
from unittest.mock import patch

from location import validate_rectangle
from weather import WeatherError, daylight_label, daylight_outlook, fetch_weather, forecast_date_span, forecast_freshness, forecast_is_stale, highest_et0_day, mean_daylight_seconds, mean_temp_max_c, mean_temp_min_c, optional_data_coverage, parse_weather, rain_and_et0_totals, sunrise_sunset_range, temperature_extremes, wettest_day, wind_beaufort_label, wind_compass, wind_direction_summary, windiest_day


def forecast_payload():
    return {
        "latitude": 48.1,
        "longitude": 2.1,
        "timezone": "Europe/Paris",
        "daily_units": {
            "rain_sum": "mm",
            "temperature_2m_max": "°C",
            "et0_fao_evapotranspiration": "mm",
        },
        "daily": {
            "time": [
                "2026-10-29",
                "2026-10-30",
                "2026-10-31",
                "2026-11-01",
                "2026-11-02",
                "2026-11-03",
                "2026-11-04",
            ],
            "rain_sum": [0.0, 0.2, 1.1, 0.0, 0.0, 0.5, 0.0],
            "temperature_2m_max": [13.0, 14.0, 12.0, 11.0, 13.0, 15.0, 14.0],
            "et0_fao_evapotranspiration": [1.1, 1.2, 0.9, 0.8, 1.0, 1.3, 1.2],
        },
    }


class WeatherTests(unittest.TestCase):
    def test_wind_beaufort_label_bands(self):
        self.assertEqual(wind_beaufort_label(0.5), "Calm")
        self.assertEqual(wind_beaufort_label(8.0), "Light breeze")
        self.assertEqual(wind_beaufort_label(15.0), "Gentle breeze")
        self.assertEqual(wind_beaufort_label(25.0), "Moderate breeze")
        self.assertEqual(wind_beaufort_label(70.0), "Gale or stronger")

    def test_wind_direction_summary_counts_compass_points_and_missing(self):
        from models import ForecastDay, WeatherResult
        from datetime import date, timedelta
        start = date(2026, 11, 1)
        days = (
            ForecastDay(start, 0, 20, 2, wind_direction_deg=355.0),
            ForecastDay(start + timedelta(days=1), 0, 20, 2, wind_direction_deg=5.0),
            ForecastDay(start + timedelta(days=2), 0, 20, 2, wind_direction_deg=180.0),
            ForecastDay(start + timedelta(days=3), 0, 20, 2, wind_direction_deg=None),
        )
        weather = WeatherResult(self.area, days, "UTC", self.now, "https://example.test")
        self.assertEqual(wind_direction_summary(weather), ("N", 2, {"N": 2, "S": 1}, 1))
        self.assertIsNone(wind_direction_summary(WeatherResult(self.area, days[3:], "UTC", self.now, "https://example.test")))

    def test_rain_and_et0_totals_sums_forecast_rows(self):
        result = parse_weather(forecast_payload(), self.area, "https://example.test", self.now)
        self.assertEqual(rain_and_et0_totals(result), {
            "rain_total_mm": 1.8,
            "et0_total_mm": 7.5,
            "net_balance_mm": -5.7,
        })
        self.assertEqual(wettest_day(result), (result.days[2].day, 1.1))
        self.assertEqual(highest_et0_day(result), (result.days[5].day, 1.3))
        self.assertEqual(mean_temp_max_c(result), 13.1)
        self.assertIsNone(mean_temp_min_c(result))
        self.assertIsNone(windiest_day(result))

    def test_temperature_extremes_handles_missing_minima(self):
        from models import ForecastDay, WeatherResult
        from datetime import date, timedelta
        start = date(2026, 11, 1)
        days = (
            ForecastDay(start, 0, 29.0, 3, min_temp_c=14.0),
            ForecastDay(start + timedelta(days=1), 0, 35.5, 4, min_temp_c=11.0),
            ForecastDay(start + timedelta(days=2), 0, 30.0, 3, min_temp_c=None),
        )
        self.assertEqual(
            temperature_extremes(WeatherResult(self.area, days, "UTC", self.now, "https://example.test")),
            (start + timedelta(days=1), 35.5, start + timedelta(days=1), 11.0),
        )
        self.assertEqual(
            temperature_extremes(WeatherResult(self.area, days[2:], "UTC", self.now, "https://example.test")),
            (start + timedelta(days=2), 30.0, None, None),
        )
        self.assertIsNone(temperature_extremes(WeatherResult(self.area, (), "UTC", self.now, "https://example.test")))

    def test_forecast_date_span_returns_bounds_and_timezone(self):
        from models import WeatherResult
        result = parse_weather(forecast_payload(), self.area, "https://example.test", self.now)
        self.assertEqual(forecast_date_span(result), {
            "start": "2026-10-29", "end": "2026-11-04", "days": 7, "timezone": "Europe/Paris",
        })
        self.assertIsNone(forecast_date_span(WeatherResult(self.area, (), "UTC", self.now, "https://example.test")))

    def test_optional_data_coverage_counts_present_fields(self):
        from models import ForecastDay, WeatherResult
        from datetime import date, timedelta
        start = date(2026, 11, 1)
        days = (
            ForecastDay(start, 0, 20, 2, min_temp_c=10.0, wind_speed_max_kmh=8.0, humidity_mean_pct=65.0),
            ForecastDay(start + timedelta(days=1), 0, 21, 2, wind_direction_deg=180.0, rain_probability_pct=30.0, daylight_seconds=36000.0),
        )
        cov = optional_data_coverage(WeatherResult(self.area, days, "UTC", self.now, "https://example.test"))
        self.assertEqual(cov, {
            "total_days": 2,
            "min_temp_days": 1,
            "wind_speed_days": 1,
            "wind_direction_days": 1,
            "rain_probability_days": 1,
            "humidity_days": 1,
            "daylight_days": 1,
        })

    def test_sunrise_sunset_range_skips_polar_and_missing(self):
        from models import ForecastDay, WeatherResult
        from datetime import date, timedelta
        start = date(2026, 11, 1)
        days = (
            ForecastDay(start, 0, 10, 1, sunrise_local="2026-11-01T06:45", sunset_local="2026-11-01T17:15", daylight_seconds=37800.0),
            ForecastDay(start + timedelta(days=1), 0, 10, 1, sunrise_local="2026-11-02T00:00", sunset_local="2026-11-02T23:59", daylight_seconds=0.0),
            ForecastDay(start + timedelta(days=2), 0, 10, 1, sunrise_local="2026-11-03T00:00", sunset_local="2026-11-03T23:59", daylight_seconds=86400.0),
            ForecastDay(start + timedelta(days=3), 0, 10, 1, sunrise_local=None, sunset_local=None, daylight_seconds=None),
            ForecastDay(start + timedelta(days=4), 0, 10, 1, sunrise_local="2026-11-05T06:52", sunset_local="2026-11-05T17:08", daylight_seconds=36960.0),
        )
        weather = WeatherResult(self.area, days, "UTC", self.now, "https://example.test")
        self.assertEqual(sunrise_sunset_range(weather), ("06:45", "06:52", "17:08", "17:15"))
        only_polar = WeatherResult(self.area, days[1:4], "UTC", self.now, "https://example.test")
        self.assertIsNone(sunrise_sunset_range(only_polar))

    def test_mean_daylight_seconds_ignores_missing(self):
        from models import ForecastDay, WeatherResult
        from datetime import date, timedelta
        start = date(2026, 11, 1)
        days = (
            ForecastDay(start, 0, 10, 1, daylight_seconds=36000.0),
            ForecastDay(start + timedelta(days=1), 0, 10, 1, daylight_seconds=None),
            ForecastDay(start + timedelta(days=2), 0, 10, 1, daylight_seconds=36601.0),
            ForecastDay(start + timedelta(days=3), 0, 10, 1, daylight_seconds=float("nan")),
        )
        weather = WeatherResult(self.area, days, "UTC", self.now, "https://example.test")
        self.assertEqual(mean_daylight_seconds(weather), 36300.5)
        missing = WeatherResult(self.area, days[1:2], "UTC", self.now, "https://example.test")
        self.assertIsNone(mean_daylight_seconds(missing))

    def test_daylight_outlook_handles_change_and_polar_days(self):
        from models import ForecastDay, WeatherResult
        from datetime import date, timedelta
        start = date(2026, 11, 1)
        days = (
            ForecastDay(start, 0, 10, 1, daylight_seconds=36000.0),
            ForecastDay(start + timedelta(days=1), 0, 10, 1, daylight_seconds=None),
            ForecastDay(start + timedelta(days=2), 0, 10, 1, daylight_seconds=35400.0),
            ForecastDay(start + timedelta(days=3), 0, 10, 1, daylight_seconds=0.0),
        )
        weather = WeatherResult(self.area, days, "UTC", self.now, "https://example.test")
        outlook = daylight_outlook(weather)
        self.assertEqual(outlook, (start + timedelta(days=3), 0.0, start, 36000.0, -600.0, 1))
        missing = WeatherResult(self.area, days[1:2], "UTC", self.now, "https://example.test")
        self.assertIsNone(daylight_outlook(missing))

    def test_forecast_freshness_checks_date_window_and_fetch_age(self):
        result = parse_weather(forecast_payload(), validate_rectangle(48.100, 2.100, 48.104, 2.105), "https://example.test", datetime(2026, 10, 29, 8, tzinfo=timezone.utc))
        current = forecast_freshness(result, datetime(2026, 11, 1, 12, tzinfo=timezone.utc))
        self.assertEqual(current.days_after_end, 0)
        self.assertEqual(current.days_until_start, 0)
        self.assertEqual(current.hours_since_fetch, 76.0)
        expired = forecast_freshness(result, datetime(2026, 11, 6, 12, tzinfo=timezone.utc))
        self.assertEqual(expired.days_after_end, 2)
        upcoming = forecast_freshness(result, datetime(2026, 10, 27, 12, tzinfo=timezone.utc))
        self.assertEqual(upcoming.days_until_start, 2)
        self.assertEqual(upcoming.hours_since_fetch, 0.0)
        self.assertFalse(forecast_is_stale(result, max_age_hours=24.0, now_utc=datetime(2026, 10, 29, 20, tzinfo=timezone.utc)))
        self.assertTrue(forecast_is_stale(result, max_age_hours=24.0, now_utc=datetime(2026, 10, 30, 9, tzinfo=timezone.utc)))
        self.assertTrue(forecast_is_stale(result, max_age_hours=500.0, now_utc=datetime(2026, 11, 6, 12, tzinfo=timezone.utc)))

    def setUp(self):
        self.area = validate_rectangle(48.100, 2.100, 48.104, 2.105)
        self.now = datetime(2026, 10, 29, 8, 0, tzinfo=timezone.utc)

    def test_complete_response_produces_seven_dated_rows(self):
        result = parse_weather(forecast_payload(), self.area, "https://example.test", self.now)
        self.assertEqual(len(result.days), 7)
        self.assertEqual(result.days[3].day.isoformat(), "2026-11-01")
        self.assertEqual(result.days[2].rain_mm, 1.1)

    def test_incomplete_and_nonconsecutive_responses_are_rejected(self):
        incomplete = forecast_payload()
        incomplete["daily"]["rain_sum"] = incomplete["daily"]["rain_sum"][:-1]
        with self.assertRaises(WeatherError):
            parse_weather(incomplete, self.area, "https://example.test", self.now)

        nonconsecutive = forecast_payload()
        nonconsecutive["daily"]["time"][3] = "2026-11-02"
        with self.assertRaises(WeatherError):
            parse_weather(nonconsecutive, self.area, "https://example.test", self.now)

    def test_live_request_uses_submitted_area_centre_and_rain_field(self):
        response = io.BytesIO(json.dumps(forecast_payload()).encode("utf-8"))
        with patch("weather.urlopen", return_value=response) as open_url:
            result = fetch_weather(self.area)

        query = parse_qs(urlparse(open_url.call_args.args[0].full_url).query)
        self.assertAlmostEqual(float(query["latitude"][0]), self.area.center[0])
        self.assertAlmostEqual(float(query["longitude"][0]), self.area.center[1])
        self.assertIn("rain_sum", query["daily"][0])
        self.assertIn("temperature_2m_min", query["daily"][0])
        self.assertIn("wind_speed_10m_max", query["daily"][0])
        self.assertIn("precipitation_probability_max", query["daily"][0])
        self.assertIn("relative_humidity_2m_mean", query["daily"][0])
        self.assertIn("wind_direction_10m_dominant", query["daily"][0])
        self.assertIn("sunrise", query["daily"][0])
        self.assertIn("sunset", query["daily"][0])
        self.assertIn("daylight_duration", query["daily"][0])
        self.assertEqual(len(result.days), 7)

    def test_optional_microclimate_fields_parsed_and_validated(self):
        payload = forecast_payload()
        payload["daily_units"].update({
            "temperature_2m_min": "°C",
            "wind_speed_10m_max": "km/h",
            "precipitation_probability_max": "%",
            "relative_humidity_2m_mean": "%",
            "wind_direction_10m_dominant": "°",
        })
        payload["daily"].update({
            "temperature_2m_min": [4.0, 5.0, 3.0, 1.5, 4.5, 6.0, 5.5],
            "wind_speed_10m_max": [8.5, 16.0, 12.0, 26.5, 9.0, 11.0, 7.5],
            "precipitation_probability_max": [10, 20, 65, 15, None, 30, 5],
            "relative_humidity_2m_mean": [72, 78, 86, 82, 68, 74, 70],
            "wind_direction_10m_dominant": [0, 45, 90, 135, 180, 270, 360],
        })
        result = parse_weather(payload, self.area, "https://example.test", self.now)
        self.assertEqual(result.days[3].min_temp_c, 1.5)
        self.assertEqual(mean_temp_min_c(result), 4.2)
        self.assertEqual(result.days[3].wind_speed_max_kmh, 26.5)
        self.assertEqual(windiest_day(result), (result.days[3].day, 26.5))
        self.assertEqual(result.days[2].rain_probability_pct, 65.0)
        self.assertIsNone(result.days[4].rain_probability_pct)
        self.assertEqual(result.days[2].humidity_mean_pct, 86.0)
        self.assertEqual(result.days[5].wind_direction_deg, 270.0)
        self.assertEqual(wind_compass(result.days[5].wind_direction_deg), "W")
        self.assertEqual(wind_compass(360.0), "N")

        bad_wind = forecast_payload()
        bad_wind["daily_units"]["wind_speed_10m_max"] = "km/h"
        bad_wind["daily"]["wind_speed_10m_max"] = [-1.0, 5, 5, 5, 5, 5, 5]
        with self.assertRaises(WeatherError):
            parse_weather(bad_wind, self.area, "https://example.test", self.now)

        bad_prob = forecast_payload()
        bad_prob["daily_units"]["precipitation_probability_max"] = "%"
        bad_prob["daily"]["precipitation_probability_max"] = [10, 20, 120, 10, 10, 10, 10]
        with self.assertRaises(WeatherError):
            parse_weather(bad_prob, self.area, "https://example.test", self.now)

        bad_direction = forecast_payload()
        bad_direction["daily_units"]["wind_direction_10m_dominant"] = "°"
        bad_direction["daily"]["wind_direction_10m_dominant"] = [0, 45, 90, 361, 180, 270, 0]
        with self.assertRaises(WeatherError):
            parse_weather(bad_direction, self.area, "https://example.test", self.now)

    def test_unexpected_units_and_negative_rain_are_rejected(self):
        bad_units = forecast_payload()
        bad_units["daily_units"]["rain_sum"] = "in"
        with self.assertRaises(WeatherError):
            parse_weather(bad_units, self.area, "https://example.test", self.now)

        negative_rain = forecast_payload()
        negative_rain["daily"]["rain_sum"][0] = -0.5
        with self.assertRaises(WeatherError):
            parse_weather(negative_rain, self.area, "https://example.test", self.now)

    def test_local_daylight_and_polar_night(self):
        payload = forecast_payload()
        payload["daily_units"].update({"sunrise": "iso8601", "sunset": "iso8601", "daylight_duration": "s"})
        payload["daily"].update({
            "sunrise": [f"{day}T07:10" for day in payload["daily"]["time"]],
            "sunset": [f"{day}T17:30" for day in payload["daily"]["time"]],
            "daylight_duration": [37200.0] * 7,
        })
        payload["daily"]["sunrise"][1] = "2026-10-30T00:00"
        payload["daily"]["sunset"][1] = "2026-10-30T00:00"
        payload["daily"]["daylight_duration"][1] = 0.0
        result = parse_weather(payload, self.area, "https://example.test", self.now)
        self.assertEqual(result.days[0].sunrise_local, "2026-10-29T07:10")
        self.assertEqual(daylight_label(result.days[0].daylight_seconds), "10 h 20 min")
        self.assertIsNone(result.days[1].sunrise_local)
        self.assertIsNone(result.days[1].sunset_local)
        self.assertEqual(result.days[1].daylight_seconds, 0.0)

        payload["daily"]["sunrise"][2] = "2026-11-05T07:10"
        with self.assertRaises(WeatherError):
            parse_weather(payload, self.area, "https://example.test", self.now)


if __name__ == "__main__":
    unittest.main()
