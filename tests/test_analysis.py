import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock

from ai import AIError
from analysis import AnalysisOutcome, SourceState, analyze, source_alignment_warnings, source_status_rows, suggestion_evidence_summary
from cache import CacheStore
from location import SAMPLE_AREA, validate_rectangle
from models import AnalysisRequest, ForecastDay, SatelliteResult, WeatherResult
from satellite import SatelliteError
from weather import WeatherError


NOW = datetime(2026, 10, 30, 10, tzinfo=timezone.utc)


def weather(area=SAMPLE_AREA):
    days = tuple(ForecastDay(date(2026, 10, 30) + timedelta(days=i), 0.0, 30.0, 3.0)
                 for i in range(7))
    return WeatherResult(area, days, "Asia/Kolkata", NOW, "https://example.test/weather")


def satellite(area=SAMPLE_AREA):
    return SatelliteResult(area, "scene-1", NOW, 5.0, "https://example.test/scene",
                           NOW, b"red", b"nir", b"ndvi", 0.42, 0.4, 80.0, None, 4, 4)


class AnalysisTests(unittest.TestCase):
    def test_source_alignment_warnings_flags_mixed_provenance_and_date_gap(self):
        request = AnalysisRequest(SAMPLE_AREA, "Wheat", "Vegetative")
        older_sat = SatelliteResult(
            SAMPLE_AREA, "scene-old", NOW - timedelta(days=20), 5.0,
            "https://example.test/scene", NOW, b"red", b"nir", b"ndvi",
            0.42, 0.40, 80.0, None, 4, 4,
        )
        mixed = AnalysisOutcome(
            request,
            SourceState(weather(), False, None),
            SourceState(older_sat, True, "Offline"),
            (), None,
        )
        warnings = source_alignment_warnings(mixed)
        self.assertEqual(len(warnings), 2)
        self.assertIn("Mixed source provenance", warnings[0])
        self.assertIn("20 days before", warnings[1])
        aligned = AnalysisOutcome(
            request,
            SourceState(weather(), False, None),
            SourceState(satellite(), False, None),
            (), None,
        )
        self.assertEqual(source_alignment_warnings(aligned), ())
        partial = AnalysisOutcome(
            request,
            SourceState(weather(), False, None),
            SourceState(None, False, "No scene"),
            (), None,
        )
        self.assertEqual(source_alignment_warnings(partial), ())

    def test_source_overview_distinguishes_saved_and_unavailable_results(self):
        request = AnalysisRequest(SAMPLE_AREA, "Wheat", "Vegetative")
        outcome = AnalysisOutcome(
            request, SourceState(weather(), True, "Live weather timeout"),
            SourceState(None, False, "No scene found"), (), None,
        )
        rows = source_status_rows(outcome)
        self.assertEqual(rows[0]["Status"], "Saved")
        self.assertIn("2026-10-30 to 2026-11-05", rows[0]["Source date"])
        self.assertEqual(rows[0]["Issue"], "Live weather timeout")
        self.assertEqual(rows[1]["Status"], "Unavailable")
        self.assertEqual(rows[1]["Source date"], "—")
        self.assertEqual(rows[1]["Issue"], "No scene found")

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.cache = CacheStore(Path(self.directory.name))
        self.request = AnalysisRequest(SAMPLE_AREA, "wheat", "Vegetative")
        self.no_ai = Mock(side_effect=AIError("offline"))

    def test_weather_only_uses_no_satellite_evidence(self):
        outcome = analyze(self.request, self.cache, weather_fetcher=lambda area: weather(area),
                          satellite_fetcher=Mock(side_effect=SatelliteError("offline")),
                          ai_ranker=self.no_ai)
        self.assertIsNotNone(outcome.weather.result)
        self.assertIsNone(outcome.satellite.result)
        self.assertTrue(outcome.suggestions)
        self.assertTrue(all(not item.id.startswith("ndvi") for suggestion in outcome.suggestions
                            for item in suggestion.evidence))
        self.assertIn("Rule-based", outcome.suggestion_source)

    def test_satellite_only_uses_no_weather_evidence(self):
        outcome = analyze(self.request, self.cache, weather_fetcher=Mock(side_effect=WeatherError("offline")),
                          satellite_fetcher=lambda area: satellite(area), ai_ranker=self.no_ai)
        self.assertIsNone(outcome.weather.result)
        self.assertIsNotNone(outcome.satellite.result)
        self.assertTrue(outcome.suggestions)
        self.assertTrue(all(item.id in {"ndvi_mean", "valid_pixels"}
                            for suggestion in outcome.suggestions for item in suggestion.evidence))

    def test_neither_source_has_no_suggestions_or_ai_call(self):
        outcome = analyze(self.request, self.cache,
                          weather_fetcher=Mock(side_effect=WeatherError("offline")),
                          satellite_fetcher=Mock(side_effect=SatelliteError("offline")),
                          ai_ranker=self.no_ai)
        self.assertEqual(outcome.suggestions, ())
        self.assertIsNone(outcome.suggestion_source)
        self.no_ai.assert_not_called()

    def test_failed_live_request_reuses_only_exact_rectangle(self):
        self.cache.save_weather(weather())
        self.cache.save_satellite(satellite())
        fail_weather = Mock(side_effect=WeatherError("offline"))
        fail_satellite = Mock(side_effect=SatelliteError("offline"))
        same = analyze(self.request, self.cache, weather_fetcher=fail_weather,
                       satellite_fetcher=fail_satellite, ai_ranker=self.no_ai)
        self.assertTrue(same.weather.cached and same.satellite.cached)
        self.assertEqual(same.weather.result.fetched_at_utc, NOW)
        other_area = validate_rectangle(47.0, 2.0, 47.004, 2.004)
        other = analyze(AnalysisRequest(other_area, "wheat", "Vegetative"), self.cache,
                        weather_fetcher=fail_weather, satellite_fetcher=fail_satellite,
                        ai_ranker=self.no_ai)
        self.assertIsNone(other.weather.result)
        self.assertIsNone(other.satellite.result)
        self.assertEqual(other.suggestions, ())

    def test_explicit_cache_path_makes_no_live_request(self):
        self.cache.save_weather(weather())
        fetch = Mock(side_effect=AssertionError("must not fetch"))
        outcome = analyze(self.request, self.cache, cached_only=True,
                          weather_fetcher=fetch, satellite_fetcher=fetch, ai_ranker=self.no_ai)
        self.assertTrue(outcome.weather.cached)
        self.assertIsNone(outcome.satellite.result)
        fetch.assert_not_called()

    def test_suggestion_evidence_summary_reports_basis(self):
        weather_only = analyze(
            self.request, self.cache, weather_fetcher=lambda area: weather(area),
            satellite_fetcher=Mock(side_effect=SatelliteError("offline")), ai_ranker=self.no_ai,
        )
        self.assertEqual(suggestion_evidence_summary(weather_only)["basis"], "weather_only")
        self.cache.delete_area(SAMPLE_AREA)
        sat_only = analyze(
            self.request, self.cache, weather_fetcher=Mock(side_effect=WeatherError("offline")),
            satellite_fetcher=lambda area: satellite(area), ai_ranker=self.no_ai,
        )
        self.assertEqual(suggestion_evidence_summary(sat_only)["basis"], "satellite_only")
        self.cache.delete_area(SAMPLE_AREA)
        empty = AnalysisOutcome(
            self.request, SourceState(None, False, "err"), SourceState(None, False, "err"), (), None,
        )
        self.assertEqual(suggestion_evidence_summary(empty)["basis"], "none")
        both = analyze(
            self.request, self.cache, weather_fetcher=lambda area: weather(area),
            satellite_fetcher=lambda area: SatelliteResult(
                SAMPLE_AREA, "scene-low", NOW, 5.0, "https://example.test/scene",
                NOW, b"red", b"nir", b"ndvi", 0.25, 0.25, 80.0, None, 4, 4,
            ),
            ai_ranker=self.no_ai,
        )
        self.assertEqual(suggestion_evidence_summary(both)["basis"], "combined")

    def test_cache_describe_and_delete_preserve_sample_root(self):
        with tempfile.TemporaryDirectory() as sample_dir:
            sample_store = CacheStore(Path(sample_dir))
            sample_store.save_weather(weather())
            layered = CacheStore(Path(self.directory.name), sample_root=Path(sample_dir))
            layered.save_satellite(satellite())
            self.assertTrue(layered.has_area(SAMPLE_AREA))
            meta = layered.describe_area(SAMPLE_AREA)
            self.assertEqual(meta["weather"]["origin"], "sample")
            self.assertEqual(meta["weather"]["date_range"], "2026-10-30 to 2026-11-05")
            self.assertEqual(meta["satellite"]["origin"], "local")
            self.assertEqual(meta["satellite"]["scene_id"], "scene-1")
            # Deletes only local satellite file, leaves sample weather intact
            self.assertEqual(layered.summary()["satellite_files"], 1)
            self.assertEqual(layered.summary()["weather_files"], 0)
            self.assertGreater(layered.summary()["total_bytes"], 0)
            self.assertEqual(layered.delete_area(SAMPLE_AREA), 1)
            self.assertEqual(layered.summary()["total_files"], 0)
            layered.save_weather(weather())
            layered.save_satellite(satellite())
            entries = layered.list_local_entries()
            self.assertEqual(sorted(e["kind"] for e in entries), ["satellite", "weather"])
            self.assertTrue(all(int(e["size_bytes"]) > 0 for e in entries))
            keep = Path(self.directory.name) / "notes.json"
            keep.write_text("{}", encoding="utf-8")
            self.assertEqual(layered.clear_local(), 2)
            self.assertTrue(keep.is_file())
            self.assertEqual(layered.summary()["total_files"], 0)
            meta_after = layered.describe_area(SAMPLE_AREA)
            self.assertIsNotNone(meta_after["weather"])
            self.assertIsNone(meta_after["satellite"])

    def test_aged_satellite_scene_adds_scene_age_evidence(self):
        from recommendations import build_candidates
        older_sat = SatelliteResult(
            SAMPLE_AREA, "scene-aged", NOW - timedelta(days=20), 5.0,
            "https://example.test/scene", NOW, b"red", b"nir", b"ndvi",
            0.42, 0.40, 80.0, None, 4, 4,
        )
        evidence, candidates = build_candidates(self.request, weather(), older_sat)
        self.assertIn("scene_age", {item.id for item in evidence})
        verify = next(c for c in candidates if c.id == "verify_imagery")
        self.assertIn("scene_age", verify.evidence_ids)
        self.assertEqual(verify.priority, 50)

    def test_humid_warm_forecast_proposes_scouting_check(self):
        from recommendations import build_candidates
        days = tuple(
            ForecastDay(
                date(2026, 10, 30) + timedelta(days=i), 0.0, 24.0, 2.5,
                humidity_mean_pct=84.0 if i < 3 else 60.0,
            )
            for i in range(7)
        )
        rich_weather = WeatherResult(SAMPLE_AREA, days, "Asia/Kolkata", NOW, "https://example.test/weather")
        evidence, candidates = build_candidates(self.request, rich_weather, None)
        self.assertIn("humid_watch", {item.id for item in evidence})
        self.assertIn("scout_humid_canopy", {item.id for item in candidates})

    def test_priority_label_bands(self):
        from recommendations import priority_label
        self.assertEqual(priority_label(10), "Urgent")
        self.assertEqual(priority_label(15), "Urgent")
        self.assertEqual(priority_label(25), "High")
        self.assertEqual(priority_label(45), "Medium")
        self.assertEqual(priority_label(80), "Routine")

    def test_wide_diurnal_swing_proposes_scouting_check(self):
        from recommendations import build_candidates
        days = tuple(
            ForecastDay(
                date(2026, 10, 30) + timedelta(days=i), 0.0, 32.0, 3.0,
                min_temp_c=12.0 if i < 2 else 20.0,
            )
            for i in range(7)
        )
        rich_weather = WeatherResult(SAMPLE_AREA, days, "Asia/Kolkata", NOW, "https://example.test/weather")
        evidence, candidates = build_candidates(self.request, rich_weather, None)
        self.assertIn("temp_swing", {item.id for item in evidence})
        self.assertIn("check_temp_swing", {item.id for item in candidates})

    def test_outcome_headline_summarizes_source_statuses(self):
        from analysis import outcome_headline
        mixed = AnalysisOutcome(
            self.request,
            SourceState(weather(), False, None),
            SourceState(satellite(), True, "offline"),
            (),
            None,
        )
        self.assertEqual(outcome_headline(mixed), {
            "crop": "wheat",
            "growth_stage": "Vegetative",
            "area_ha": round(SAMPLE_AREA.area_ha, 3),
            "weather_status": "live",
            "satellite_status": "saved",
            "suggestion_count": 0,
            "alignment_warning_count": 1,
        })

    def test_weather_cache_roundtrip_preserves_microclimate_and_triggers_wind_frost_checks(self):
        days = tuple(
            ForecastDay(
                date(2026, 10, 30) + timedelta(days=i),
                0.0,
                22.0,
                3.0,
                min_temp_c=2.0,
                wind_speed_max_kmh=21.0,
                rain_probability_pct=15.0,
                humidity_mean_pct=65.0,
                wind_direction_deg=225.0,
                sunrise_local=f"{(date(2026, 10, 30) + timedelta(days=i)).isoformat()}T07:10",
                sunset_local=f"{(date(2026, 10, 30) + timedelta(days=i)).isoformat()}T17:30",
                daylight_seconds=37200.0,
            )
            for i in range(7)
        )
        rich_weather = WeatherResult(SAMPLE_AREA, days, "Asia/Kolkata", NOW, "https://example.test/weather")
        self.cache.save_weather(rich_weather)
        loaded = self.cache.load_weather(SAMPLE_AREA)
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.days[0].min_temp_c, 2.0)
        self.assertEqual(loaded.days[0].wind_speed_max_kmh, 21.0)
        self.assertEqual(loaded.days[0].rain_probability_pct, 15.0)
        self.assertEqual(loaded.days[0].humidity_mean_pct, 65.0)
        self.assertEqual(loaded.days[0].wind_direction_deg, 225.0)
        self.assertEqual(loaded.days[0].sunrise_local, "2026-10-30T07:10")
        self.assertEqual(loaded.days[0].daylight_seconds, 37200.0)

        outcome = analyze(
            self.request,
            self.cache,
            cached_only=True,
            ai_ranker=self.no_ai,
        )
        rec_ids = {s.candidate.id for s in outcome.suggestions}
        self.assertIn("protect_frost", rec_ids)
        self.assertIn("hold_windy_spray", rec_ids)

    def test_satellite_cache_roundtrip_preserves_spatial_scouting_metrics(self):
        sat = SatelliteResult(
            SAMPLE_AREA, "scene-spatial", NOW, 4.0, "https://example.test/scene",
            NOW, b"red", b"nir", b"ndvi", 0.50, 0.49, 92.0, None, 10, 10,
            ndvi_viridis_png=b"viridis",
            ndvi_std=0.21,
            uniformity_score_pct=58.0,
            quadrant_stats={"North-West": {"mean_ndvi": 0.65, "low_vigor_pct": 5.0, "valid_pct": 100.0},
                            "South-East": {"mean_ndvi": 0.25, "low_vigor_pct": 70.0, "valid_pct": 100.0}},
        )
        self.cache.save_satellite(sat)
        loaded = self.cache.load_satellite(SAMPLE_AREA)
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.ndvi_viridis_png, b"viridis")
        self.assertAlmostEqual(loaded.uniformity_score_pct, 58.0)
        self.assertEqual(loaded.quadrant_stats["South-East"]["mean_ndvi"], 0.25)

        outcome = analyze(self.request, self.cache, cached_only=True, ai_ranker=self.no_ai)
        rec_ids = {s.candidate.id for s in outcome.suggestions}
        self.assertIn("scout_patchy_zone", rec_ids)


if __name__ == "__main__":
    unittest.main()
