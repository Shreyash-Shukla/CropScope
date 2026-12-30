import json
import csv
import io
import hashlib
import zipfile
import unittest
from dataclasses import replace
from xml.etree import ElementTree as ET
from datetime import date, datetime, timedelta, timezone

from analysis import AnalysisOutcome, SourceState
from location import SAMPLE_AREA, import_bundle_rectangle, import_kml_rectangle
from models import AnalysisRequest, ForecastDay, SatelliteResult, WeatherResult
from recommendations import Candidate, Evidence, Suggestion
from reporting import (
    advisory_filename_base,
    build_whatsapp_share_url,
    generate_advisory_html,
    generate_advisory_json,
    generate_advisory_markdown,
    generate_analysis_bundle,
    generate_crop_stage_csv,
    generate_crop_water_csv,
    generate_field_kml,
    generate_forecast_csv,
    generate_operations_csv,
    generate_plain_text_summary,
    generate_quadrant_csv,
    generate_remaining_stops_text,
    generate_fieldwork_calendar,
    generate_scouting_checklist,
    generate_scouting_field_card,
    generate_scouting_field_card_html,
    generate_scouting_waypoints_geojson,
    generate_scouting_waypoints_gpx,
    generate_whatsapp_brief,
    scouting_waypoints,
)


NOW = datetime(2026, 11, 1, 12, 0, tzinfo=timezone.utc)


def sample_outcome(weather_ok=True, satellite_ok=True):
    days = tuple(
        ForecastDay(date(2026, 11, 1) + timedelta(days=i), 2.0 * i, 28.0 + i, 3.5)
        for i in range(7)
    )
    weather_res = WeatherResult(SAMPLE_AREA, days, "Asia/Kolkata", NOW, "https://example.test/weather") if weather_ok else None
    satellite_res = SatelliteResult(
        SAMPLE_AREA, "scene-karnal-123", NOW, 4.5, "https://example.test/scene",
        NOW, b"red", b"nir", b"ndvi", 0.45, 0.42, 92.5, None, 100, 100
    ) if satellite_ok else None

    req = AnalysisRequest(SAMPLE_AREA, "wheat", "Vegetative")
    weather_state = SourceState(weather_res, False, None if weather_ok else "Weather API timeout")
    sat_state = SourceState(satellite_res, False, None if satellite_ok else "No scene found")

    evidence = (Evidence("rain_total", "Seven-day forecast rain: 42.0 mm."),)
    candidate = Candidate("check_drainage", "Check drainage", "Inspect field drainage.", ("rain_total",), 10)
    suggestions = (Suggestion(candidate, evidence),) if (weather_ok or satellite_ok) else ()

    return AnalysisOutcome(
        req, weather_state, sat_state, suggestions,
        "Rule-based fallback" if suggestions else None
    )


class ReportingTests(unittest.TestCase):
    def test_remaining_stops_text_filters_visited_quadrants(self):
        stats = {
            "North-West": {"mean_ndvi": 0.45, "low_vigor_pct": 20.0, "valid_pct": 85.0},
            "North-East": {"mean_ndvi": 0.30, "low_vigor_pct": 50.0, "valid_pct": 70.0},
            "South-East": {"mean_ndvi": 0.20, "low_vigor_pct": 80.0, "valid_pct": 5.0},
        }
        result = replace(sample_outcome().satellite.result, quadrant_stats=stats)
        partial = generate_remaining_stops_text(result, {"North-East"})
        self.assertIn("1 of 2", partial)
        self.assertIn("North-West", partial)
        self.assertIn("NW from center", partial)
        self.assertNotIn("North-East", partial)
        self.assertNotIn("South-East", partial)
        pts = scouting_waypoints(result)
        self.assertTrue(all(point["distance_from_center_m"] > 0 for point in pts))
        by_q = {point["quadrant"]: point for point in pts}
        self.assertEqual(by_q["North-West"]["compass_from_center"], "NW")
        self.assertEqual(by_q["North-East"]["compass_from_center"], "NE")
        self.assertTrue(0 <= by_q["North-West"]["bearing_from_center_deg"] < 360)
        qrows = list(csv.DictReader(io.StringIO(generate_quadrant_csv(result))))
        self.assertTrue(all(int(r["distance_from_center_m"]) > 0 for r in qrows))
        self.assertTrue(all(r["compass_from_center"] in ("NE", "NW", "SE", "SW") for r in qrows))
        self.assertTrue(all(0.0 <= float(r["bearing_from_center_deg"]) < 360.0 for r in qrows))
        self.assertEqual(qrows[0]["scene_cloud_pct"], "4.5")
        self.assertEqual(qrows[0]["scene_usable_pixel_pct"], "92.5")
        self.assertGreater(float(qrows[0]["scene_valid_area_ha"]), 0.0)
        self.assertGreaterEqual(int(qrows[0]["scene_age_days"]), 0)
        gpx = generate_scouting_waypoints_gpx(result)
        self.assertIn("from center", gpx)
        self.assertIn("NW (", gpx)
        self.assertIn("NE (", gpx)
        self.assertIn("°)", gpx)
        wp_geojson = json.loads(generate_scouting_waypoints_geojson(result))
        self.assertTrue(all(f["properties"]["distance_from_center_m"] > 0
                            for f in wp_geojson["features"] if f["geometry"]["type"] == "Point"))
        self.assertTrue(all("compass_from_center" in f["properties"] and "bearing_from_center_deg" in f["properties"]
                            for f in wp_geojson["features"] if f["geometry"]["type"] == "Point"))
        done = generate_remaining_stops_text(result, {"North-East", "North-West"})
        self.assertIn("All 2 eligible quadrants are marked visited", done)
        empty = replace(sample_outcome().satellite.result, quadrant_stats={"South-East": stats["South-East"]})
        self.assertIsNone(generate_remaining_stops_text(empty))
        bundle_outcome = replace(
            sample_outcome(),
            satellite=SourceState(result, False, None),
        )
        with zipfile.ZipFile(io.BytesIO(generate_analysis_bundle(bundle_outcome, generated_at=NOW, quadrant_visited={"North-East"}))) as archive:
            self.assertIn("remaining_scouting_stops.txt", archive.namelist())
            text = archive.read("remaining_scouting_stops.txt").decode("utf-8")
            self.assertIn("1 of 2", text)
            self.assertIn("North-West", text)
        mixed_zip = generate_analysis_bundle(
            replace(sample_outcome(), satellite=SourceState(sample_outcome().satellite.result, True, "Offline")),
            generated_at=NOW,
        )
        with zipfile.ZipFile(io.BytesIO(mixed_zip)) as archive:
            self.assertIn("Alignment warnings:", archive.read("README.txt").decode("utf-8"))
            self.assertEqual(len(json.loads(archive.read("manifest.json"))["alignment_warnings"]), 1)

    def test_field_cards_list_excluded_low_coverage_quadrants(self):
        stats = {
            "North-West": {"mean_ndvi": 0.45, "low_vigor_pct": 20.0, "valid_pct": 85.0},
            "South-East": {"mean_ndvi": 0.22, "low_vigor_pct": 70.0, "valid_pct": 5.0},
        }
        result = replace(sample_outcome().satellite.result, quadrant_stats=stats, ndvi_std=0.12)
        md = generate_scouting_field_card(result)
        self.assertIn("4.5% scene cloud", md)
        self.assertIn("From center", md)
        self.assertIn("NW (", md)
        self.assertIn("Mean − median NDVI skew:", md)
        self.assertIn("Moderate NDVI variability", md)
        self.assertIn("Excluded from ranking (<10% usable pixels):", md)
        self.assertIn("South-East (5.0% usable)", md)
        card_html = generate_scouting_field_card_html(result)
        self.assertIn("4.5% scene cloud", card_html)
        self.assertIn("From center", card_html)
        self.assertIn("NW (", card_html)
        self.assertIn("Mean − median NDVI skew:", card_html)
        self.assertIn("Moderate NDVI variability", card_html)
        self.assertIn("Excluded from ranking (&lt;10% usable pixels):", card_html)
        self.assertIn("South-East (5.0% usable)", card_html)

    def test_reports_include_source_alignment_warnings(self):
        base = sample_outcome()
        older_sat = replace(base.satellite.result, acquired_at_utc=NOW - timedelta(days=20))
        mixed = AnalysisOutcome(
            base.request,
            SourceState(base.weather.result, False, None),
            SourceState(older_sat, True, "Offline"),
            base.suggestions,
            base.suggestion_source,
        )
        md = generate_advisory_markdown(mixed, generated_at=NOW)
        self.assertIn("Source Alignment Warnings", md)
        self.assertIn("Mixed source provenance", md)
        self.assertIn("20 days before", md)
        self.assertIn("29°45'00.0\"N", md)
        self.assertIn("Perimeter:", md)
        data = json.loads(generate_advisory_json(mixed, generated_at=NOW))
        self.assertEqual(len(data["alignment_warnings"]), 2)
        self.assertEqual(data["suggestion_evidence"]["basis"], "weather_only")
        self.assertEqual(data["suggestion_evidence"]["suggestion_count"], 1)
        self.assertEqual(data["suggestions"][0]["priority_label"], "Urgent")
        self.assertIn("aspect_ratio", data["area"])
        self.assertIsNone(data["area"]["shape_note"])
        self.assertIsNone(data["area"]["sentinel2_coverage_note"])
        from location import validate_rectangle
        narrow = validate_rectangle(29.748, 77.048, 29.749, 77.058)
        narrow_outcome = replace(mixed, request=replace(mixed.request, area=narrow))
        self.assertIn("elongated", json.loads(generate_advisory_json(narrow_outcome, generated_at=NOW))["area"]["shape_note"])
        self.assertIn("Geometry Note:", generate_advisory_markdown(narrow_outcome, generated_at=NOW))
        self.assertIn("Grounded in weather evidence only", md)
        self.assertIn("(Urgent)", md)
        report_html = generate_advisory_html(mixed, generated_at=NOW)
        self.assertIn("Grounded in weather evidence only", report_html)
        self.assertIn("[Urgent]", report_html)
        self.assertIn("Source Alignment Warnings", report_html)
        self.assertIn("Mixed source provenance", report_html)
        self.assertIn("Rain Share of ETc", report_html)
        self.assertIn("All-Clear Days", report_html)
        self.assertIn("Daily average rain / ET₀:", report_html)
        self.assertIn("Net P − ET₀ extremes:", report_html)
        self.assertIn("29°45&#x27;00.0&quot;N", report_html)
        self.assertIn("Perimeter:", report_html)
        kml = generate_field_kml(mixed)
        self.assertIn("perimeter ", kml)
        self.assertIn("29°45'00.0\"N", kml)
        q_sat = replace(
            mixed.satellite.result,
            quadrant_stats={
                "North-West": {"mean_ndvi": 0.50, "low_vigor_pct": 10.0, "valid_pct": 90.0},
                "South-East": {"mean_ndvi": 0.20, "low_vigor_pct": 80.0, "valid_pct": 5.0},
            },
        )
        ranked_kml = generate_field_kml(replace(mixed, satellite=SourceState(q_sat, False, None)))
        self.assertIn("Priority 1 · North-West center", ranked_kml)
        self.assertIn("Unranked · South-East center", ranked_kml)
        self.assertIn("NW (", ranked_kml)
        self.assertIn("from center", ranked_kml)
        var_sat = replace(mixed.satellite.result, ndvi_std=0.18)
        var_outcome = replace(mixed, satellite=SourceState(var_sat, False, None))
        self.assertIn("High NDVI variability", generate_advisory_markdown(var_outcome, generated_at=NOW))
        self.assertIn("Scene Age:", generate_advisory_markdown(var_outcome, generated_at=NOW))
        self.assertIn("ha)", generate_advisory_markdown(var_outcome, generated_at=NOW))
        self.assertIn("High NDVI variability", json.loads(generate_advisory_json(var_outcome, generated_at=NOW))["satellite"]["ndvi_variability_note"])
        self.assertIsNone(json.loads(generate_advisory_json(var_outcome, generated_at=NOW))["satellite"]["canopy_cover_summary"])
        zone_sat = replace(var_sat, canopy_zones={"Dense": 25.0, "Moderate": 40.0, "Sparse": 35.0})
        zone_json = json.loads(generate_advisory_json(replace(var_outcome, satellite=SourceState(zone_sat, False, None)), generated_at=NOW))
        self.assertEqual(zone_json["satellite"]["canopy_cover_summary"]["active_pct"], 65.0)
        self.assertEqual(zone_json["satellite"]["canopy_cover_summary"]["dominant_tier"], "Moderate")
        self.assertIn("Canopy cover summary:", generate_advisory_html(replace(var_outcome, satellite=SourceState(zone_sat, False, None)), generated_at=NOW))
        self.assertEqual(zone_json["satellite"]["scene_age_days"], 20)
        self.assertEqual(zone_json["satellite"]["ndvi_band"], "Moderate canopy")
        self.assertIsNone(json.loads(generate_advisory_json(mixed, generated_at=NOW))["weather"]["gdd_summary"])
        self.assertTrue(zone_json["satellite"]["is_aged"])
        self.assertGreater(zone_json["satellite"]["valid_area_ha"], 0)
        self.assertIsInstance(zone_json["weather"]["operational_windows"]["best_spray_dates"], list)
        self.assertIn("High NDVI variability", generate_advisory_html(var_outcome, generated_at=NOW))
        self.assertIn("Scene age &amp; clear area:", generate_advisory_html(var_outcome, generated_at=NOW))
        var_txt = generate_plain_text_summary(var_outcome, generated_at=NOW)
        self.assertIn("Mean-minus-median skew:", var_txt)
        self.assertIn("High NDVI variability (std=0.180)", var_txt)
        self.assertIn("1. [Urgent] Check drainage", var_txt)

    def test_reports_include_dated_low_rain_stretch(self):
        outcome = sample_outcome()
        md = generate_advisory_markdown(outcome, generated_at=NOW)
        self.assertIn("Longest forecast low-rain stretch", md)
        self.assertIn("Wet vs dry forecast dates (≥1 mm):", md)
        self.assertIn("2026-11-01 to 2026-11-01", md)
        self.assertIn("Forecast rain share of estimated ETc:", md)
        self.assertIn("Daily crop ETc range:", md)
        self.assertIn("Daily average rain / ET₀:", md)
        self.assertIn("Net P − ET₀ extremes:", md)
        self.assertIn("Weekly temperature envelope:", md)
        self.assertIn("All-clear operation candidate days:", md)
        self.assertIn("Best spray candidate dates (ranked):", md)
        data = json.loads(generate_advisory_json(outcome, generated_at=NOW))
        self.assertEqual(data["weather"]["low_rain_stretch"], {
            "start_date": "2026-11-01", "end_date": "2026-11-01",
            "days": 1, "daily_rain_below_mm": 1.0,
        })
        self.assertFalse(data["weather"]["is_stale"])
        self.assertTrue(json.loads(generate_advisory_json(outcome, generated_at=NOW + timedelta(days=2)))["weather"]["is_stale"])
        self.assertIn("Stale forecast", generate_advisory_markdown(outcome, generated_at=NOW + timedelta(days=2)))
        self.assertIn("Stale forecast", generate_advisory_html(outcome, generated_at=NOW + timedelta(days=2)))
        self.assertEqual(data["weather"]["rain_days_summary"]["wet_days"], 6)
        self.assertEqual(data["weather"]["rain_days_summary"]["dry_days"], 1)
        self.assertEqual(data["weather"]["peak_days"]["wettest"]["rain_mm"], 12.0)
        self.assertIsNone(data["weather"]["peak_days"]["windiest"])
        self.assertEqual(data["weather"]["peak_days"]["highest_et0"]["et0_mm"], 3.5)
        self.assertEqual(data["weather"]["threshold_dates"]["heavy_rain_ge_10mm"], ["2026-11-06", "2026-11-07"])
        self.assertEqual(data["weather"]["threshold_dates"]["heat_ge_35c"], [])
        self.assertEqual(data["weather"]["thermal_risk_summary"], {
            "heat_warning_days": 0,
            "extreme_heat_days": 0,
            "cold_advisory_days": 0,
            "frost_hazard_days": 0,
            "missing_min_temp_days": 7,
        })
        self.assertIsNone(data["weather"]["daylight_summary"])
        self.assertIsNone(data["weather"]["wind_speed_summary"])
        self.assertIsNone(data["weather"]["calm_day_wind_directions"])
        self.assertIsNone(data["weather"]["humidity_range_summary"])
        self.assertEqual(data["weather"]["crop_water_plan"]["daily_etc_summary"]["mean_mm_day"], 2.98)
        self.assertEqual(data["weather"]["crop_water_plan"]["deficit_severity_tier"], "Surplus")
        rich_days = tuple(
            replace(
                d,
                min_temp_c=4.0 if i == 0 else 12.0,
                max_temp_c=36.0 if i == 1 else d.max_temp_c,
                wind_speed_max_kmh=10.0 + i * 2.0,
                wind_direction_deg=90.0 if i < 3 else 270.0,
                humidity_mean_pct=35.0 if i == 0 else 60.0,
                sunrise_local=f"{d.day.isoformat()}T06:4{i}",
                sunset_local=f"{d.day.isoformat()}T17:2{i}",
                daylight_seconds=38400.0,
            )
            for i, d in enumerate(outcome.weather.result.days)
        )
        rich_outcome = replace(outcome, weather=SourceState(replace(outcome.weather.result, days=rich_days), False, None))
        rich_data = json.loads(generate_advisory_json(rich_outcome, generated_at=NOW))
        self.assertEqual(rich_data["weather"]["thermal_risk_summary"]["heat_warning_days"], 1)
        self.assertEqual(rich_data["weather"]["thermal_risk_summary"]["cold_advisory_days"], 1)
        self.assertEqual(rich_data["weather"]["optional_data_coverage"]["total_days"], 7)
        self.assertEqual(rich_data["weather"]["optional_data_coverage"]["min_temp_days"], 7)
        self.assertEqual(rich_data["weather"]["optional_data_coverage"]["daylight_days"], 7)
        self.assertEqual(rich_data["weather"]["wind_speed_summary"], {
            "mean_kmh": 16.0, "min_kmh": 10.0, "max_kmh": 22.0,
            "calm_days_below_15_kmh": 3, "dates_missing_wind": 0,
        })
        self.assertEqual(rich_data["weather"]["humidity_range_summary"]["dry_days_below_40_pct"], 1)
        self.assertEqual(rich_data["weather"]["humidity_range_summary"]["min_pct"], 35.0)
        self.assertEqual(rich_data["weather"]["daylight_summary"]["mean_label"], "10 h 40 min")
        self.assertEqual(rich_data["weather"]["daylight_summary"]["sunrise_earliest"], "06:40")
        self.assertEqual(rich_data["weather"]["daylight_summary"]["sunset_latest"], "17:26")
        rich_md = generate_advisory_markdown(rich_outcome, generated_at=NOW)
        self.assertIn("Thermal risk day counts:", rich_md)
        self.assertIn("1 heat (≥35 °C)", rich_md)
        self.assertIn("Daily peak wind range:", rich_md)
        self.assertIn("Wind direction on calm days (<15 km/h):** E (3d)", rich_md)
        self.assertIn("Daily mean humidity range:", rich_md)
        self.assertIn("Mean daylight: 10 h 40 min", rich_md)
        self.assertIn("Sunrise: 06:40–06:46 · Sunset: 17:20–17:26 (local)", rich_md)
        rich_html = generate_advisory_html(rich_outcome, generated_at=NOW)
        self.assertIn("Thermal risk day counts:", rich_html)
        self.assertIn("1 heat (≥35 °C)", rich_html)
        self.assertIn("Daily peak wind range:", rich_html)
        self.assertIn("Wind direction on calm days (&lt;15 km/h):</strong> E (3d)", rich_html)
        self.assertIn("Daily mean humidity range:", rich_html)
        self.assertIn("Mean daylight: 10 h 40 min", rich_html)
        self.assertIn("Sunrise: 06:40–06:46 · Sunset: 17:20–17:26 (local)", rich_html)
        rich_txt = generate_plain_text_summary(rich_outcome, generated_at=NOW)
        self.assertIn("Thermal risk days: 1 heat (>=35 C)", rich_txt)
        self.assertIn("Wet vs dry days (>=1 mm):", rich_txt)
        self.assertIn("Best spray dates (ranked):", rich_txt)
        self.assertIn("Bounds: S 29.7480°", rich_txt)
        self.assertIn("Daylight (local): Mean 10 h 40 min | Sunrise 06:40-06:46 | Sunset 17:20-17:26", rich_txt)
        rich_wa = generate_whatsapp_brief(rich_outcome, lang="en", generated_at=NOW)
        self.assertIn("All-clear:", rich_wa)
        self.assertIn("Thermal Alerts:", rich_wa)
        self.assertIn("Top Check (Urgent):", rich_wa)
        self.assertIn("· Surplus)", rich_wa)
        self.assertIn("(Urgent):", generate_whatsapp_brief(rich_outcome, lang="hi", generated_at=NOW))
        self.assertIn("(Urgent):", generate_whatsapp_brief(rich_outcome, lang="pa", generated_at=NOW))
        self.assertIn("1 heat ≥35 °C", rich_wa)
        self.assertIn("Longest forecast low-rain stretch", generate_advisory_html(outcome, generated_at=NOW))
        self.assertIn("Wet vs dry forecast dates (≥1 mm):", generate_advisory_html(outcome, generated_at=NOW))
        self.assertIn("Best spray candidate dates (ranked):", generate_advisory_html(outcome, generated_at=NOW))
        self.assertIn("(Surplus)", generate_advisory_html(outcome, generated_at=NOW))
        self.assertIn("Daily crop ETc range:", generate_advisory_html(outcome, generated_at=NOW))

    def test_reports_include_crop_deficit_streak(self):
        outcome = sample_outcome()
        md = generate_advisory_markdown(outcome, generated_at=NOW)
        self.assertIn("Longest rain-below-ETc run", md)
        self.assertIn("Largest single-day rain-below-ETc gap", md)
        data = json.loads(generate_advisory_json(outcome, generated_at=NOW))
        self.assertEqual(data["weather"]["crop_water_plan"]["longest_deficit_run"], {
            "start_date": "2026-11-01", "end_date": "2026-11-02",
            "days": 2, "combined_rain_minus_etc_mm": -3.96,
        })
        self.assertEqual(data["weather"]["crop_water_plan"]["largest_daily_gap"], {
            "date": "2026-11-01", "rain_minus_etc_mm": -2.98, "deficit_dates": 2,
        })
        self.assertIn("Longest rain-below-ETc run", generate_advisory_html(outcome, generated_at=NOW))
        self.assertIn("Largest single-day rain-below-ETc gap", generate_advisory_html(outcome, generated_at=NOW))

    def test_analysis_bundle_contains_only_available_source_artifacts(self):
        full = generate_analysis_bundle(sample_outcome(), {"check_drainage"}, generated_at=NOW)
        self.assertEqual(import_bundle_rectangle(full), SAMPLE_AREA)
        with zipfile.ZipFile(io.BytesIO(full)) as archive:
            names = set(archive.namelist())
            self.assertTrue({"manifest.json", "README.txt", "advisory.md", "advisory.json", "advisory.html",
                             "advisory_summary.txt", "boundary.geojson", "forecast.csv", "fieldwork.ics",
                             "scouting_checklist.md", "satellite_ndvi.png"} <= names)
            readme = archive.read("README.txt").decode("utf-8")
            self.assertIn("CropScope Offline Analysis Bundle", readme)
            self.assertIn("scene-karnal-123", readme)
            self.assertIn("manifest.json", readme)
            self.assertEqual(archive.read("satellite_ndvi.png"), b"ndvi")
            manifest = json.loads(archive.read("manifest.json"))
            self.assertEqual(manifest["schema_version"], "1.0")
            self.assertEqual(manifest["crop"], "wheat")
            self.assertEqual(manifest["growth_stage"], "Vegetative")
            self.assertEqual(manifest["headline"]["weather_status"], "live")
            self.assertEqual(manifest["headline"]["satellite_status"], "live")
            self.assertEqual(manifest["suggestion_evidence"]["basis"], "weather_only")
            self.assertEqual(manifest["thermal_risk_summary"]["missing_min_temp_days"], 7)
            self.assertIn("Suggestions: 1 (Grounded in weather evidence only)", readme)
            self.assertIn("center_dms", manifest["area"])
            self.assertEqual(set(manifest["files"]), names - {"manifest.json"})
            self.assertEqual(set(manifest["sha256"]), names - {"manifest.json"})
            self.assertTrue(all(manifest["sha256"][name] == hashlib.sha256(archive.read(name)).hexdigest()
                                for name in manifest["files"]))
            self.assertEqual(manifest["satellite"]["scene_id"], "scene-karnal-123")
            self.assertIn("- [x] Check drainage", archive.read("scouting_checklist.md").decode())

        partial = generate_analysis_bundle(sample_outcome(weather_ok=False), generated_at=NOW)
        with zipfile.ZipFile(io.BytesIO(partial)) as archive:
            self.assertNotIn("forecast.csv", archive.namelist())
            self.assertNotIn("fieldwork.ics", archive.namelist())
            self.assertFalse(json.loads(archive.read("manifest.json"))["weather"]["available"])

    def test_scouting_checklist_marks_only_supported_suggestions(self):
        outcome = sample_outcome()
        checklist = generate_scouting_checklist(outcome, {"check_drainage", "invented"}, generated_at=NOW)
        self.assertIn("Follow-up progress (user-marked): 1 of 1", checklist)
        self.assertIn("- [x] Check drainage", checklist)
        self.assertIn("Priority: Urgent", checklist)
        self.assertIn("Evidence: Seven-day forecast rain", checklist)
        self.assertIn("scene-karnal-123", checklist)
        self.assertNotIn("invented", checklist)
        self.assertIsNone(generate_scouting_checklist(sample_outcome(False, False)))

    def test_user_field_notes_are_labeled_in_checklist_and_bundle(self):
        outcome = sample_outcome()
        notes = "Check north gate.\n<soil moisture unknown>"
        checklist = generate_scouting_checklist(outcome, notes=notes, generated_at=NOW)
        self.assertIn("Field notes (user-entered, unverified)", checklist)
        self.assertIn("> Check north gate.", checklist)
        self.assertIn("&lt;soil moisture unknown&gt;", checklist)
        with zipfile.ZipFile(io.BytesIO(generate_analysis_bundle(outcome, notes=notes, generated_at=NOW))) as archive:
            self.assertIn("Check north gate.", archive.read("scouting_checklist.md").decode())

    def test_fieldwork_calendar_is_all_day_and_forecast_labeled(self):
        outcome = sample_outcome()
        ical = generate_fieldwork_calendar(outcome)
        self.assertTrue(ical.startswith("BEGIN:VCALENDAR\r\n"))
        self.assertIn("DTSTART;VALUE=DATE:20261101", ical)
        self.assertIn("DTEND;VALUE=DATE:20261102", ical)
        self.assertIn("DTSTAMP:20261101T120000Z", ical)
        self.assertIn("X-CROPSCOPE-SAVED:false", ical)
        self.assertIn("X-CROPSCOPE-SOURCE-TZ:Asia/Kolkata", ical)
        self.assertIn("X-CROPSCOPE-FETCHED-UTC:20261101T120000Z", ical)
        self.assertIn("X-CROPSCOPE-BEST-SPRAY-DATES:2026-11-01", ical)
        self.assertIn("Daily forecast planning cue only", ical.replace("\r\n ", ""))
        self.assertEqual(ical.count("BEGIN:VEVENT"), 5)
        dl_days = tuple(
            replace(d, sunrise_local=f"{d.day.isoformat()}T06:45", sunset_local=f"{d.day.isoformat()}T17:15", daylight_seconds=37800.0)
            for d in outcome.weather.result.days
        )
        dl_ical = generate_fieldwork_calendar(replace(outcome, weather=SourceState(replace(outcome.weather.result, days=dl_days), False, None)))
        self.assertIn("Local daylight: 10 h 30 min", dl_ical.replace("\r\n ", ""))
        self.assertIn("sunrise 06:45", dl_ical.replace("\r\n ", ""))
        self.assertIsNone(generate_fieldwork_calendar(sample_outcome(weather_ok=False)))
        self.assertTrue(all(len(line.encode("utf-8")) <= 75 for line in ical.split("\r\n") if line))

    def test_forecast_csv_provenance_and_partial_source(self):
        outcome = sample_outcome()
        rows = list(csv.DictReader(io.StringIO(generate_forecast_csv(outcome))))
        self.assertEqual(len(rows), 7)
        self.assertEqual(rows[2]["date_local"], "2026-11-03")
        self.assertEqual(rows[2]["rain_mm"], "4.0")
        self.assertEqual(rows[2]["diurnal_temp_range_c"], "")
        self.assertEqual(rows[2]["heat_warning_ge_35c"], "False")
        self.assertEqual(rows[2]["cold_advisory_le_5c"], "")
        self.assertEqual(rows[2]["frost_hazard_le_2c"], "")
        self.assertEqual(rows[2]["wind_beaufort"], "")
        self.assertEqual(rows[2]["wind_direction_compass"], "")
        self.assertEqual(rows[2]["daylight_hhmm"], "")
        self.assertEqual(rows[2]["net_p_minus_et0_mm"], "0.5")
        self.assertEqual(rows[2]["forecast_timezone"], "Asia/Kolkata")
        self.assertEqual(rows[2]["fetched_at_utc"], NOW.isoformat())
        self.assertEqual(rows[2]["saved_result"], "False")
        self.assertEqual(rows[2]["area_south"], str(SAMPLE_AREA.south))
        self.assertIsNone(generate_forecast_csv(sample_outcome(weather_ok=False)))

    def test_forecast_csv_cumulative_gdd_requires_complete_minima(self):
        outcome = sample_outcome()
        weather = outcome.weather.result
        days = tuple(replace(day, min_temp_c=12.0) for day in weather.days)
        complete = replace(outcome, weather=replace(outcome.weather, result=replace(weather, days=days)))
        rows = list(csv.DictReader(io.StringIO(generate_forecast_csv(complete))))
        self.assertEqual(rows[0]["daily_gdd_base10_c_day"], "10.0")
        self.assertEqual(rows[1]["cumulative_gdd_base10_c_day"], "20.5")
        missing = list(csv.DictReader(io.StringIO(generate_forecast_csv(outcome))))
        self.assertEqual(missing[0]["cumulative_gdd_base10_c_day"], "")

    def test_crop_stage_comparison_csv_export(self):
        outcome = sample_outcome()
        raw = generate_crop_stage_csv(outcome)
        rows = list(csv.DictReader(io.StringIO(raw)))
        self.assertEqual(len(rows), 5)
        by_stage = {row["growth_stage"]: row for row in rows}
        self.assertEqual(by_stage["Vegetative"]["selected_stage"], "True")
        self.assertEqual(by_stage["Vegetative"]["rain_coverage_pct"], "100.0")
        self.assertEqual(by_stage["Vegetative"]["daily_etc_mm_day"], "2.98")
        self.assertEqual(by_stage["Flowering"]["selected_stage"], "False")
        self.assertEqual(by_stage["Vegetative"]["saved_result"], "False")
        self.assertIsNone(generate_crop_stage_csv(sample_outcome(weather_ok=False)))
        with zipfile.ZipFile(io.BytesIO(generate_analysis_bundle(outcome, generated_at=NOW))) as archive:
            self.assertIn("crop_stage_comparison.csv", archive.namelist())
        with zipfile.ZipFile(io.BytesIO(generate_analysis_bundle(sample_outcome(weather_ok=False), generated_at=NOW))) as archive:
            self.assertNotIn("crop_stage_comparison.csv", archive.namelist())

    def test_daily_crop_water_budget_export(self):
        outcome = sample_outcome()
        rows = list(csv.DictReader(io.StringIO(generate_crop_water_csv(outcome))))
        self.assertEqual(len(rows), 7)
        self.assertGreater(float(rows[0]["field_area_ha"]), 0)
        self.assertGreater(float(rows[0]["day_deficit_m3"]), 0)
        self.assertEqual(rows[0]["crop_etc_mm"], "2.98")
        self.assertEqual(rows[2]["rain_minus_etc_mm"], "1.02")
        self.assertEqual(rows[2]["cumulative_balance_mm"], "-2.94")
        self.assertEqual(rows[0]["forecast_timezone"], "Asia/Kolkata")
        self.assertEqual(rows[0]["saved_result"], "False")
        self.assertIsNone(generate_crop_water_csv(sample_outcome(weather_ok=False)))
        with zipfile.ZipFile(io.BytesIO(generate_analysis_bundle(outcome, generated_at=NOW))) as archive:
            self.assertIn("crop_water_budget.csv", archive.namelist())

    def test_field_kml_has_closed_boundary_and_valid_scouting_points(self):
        outcome = sample_outcome()
        satellite = replace(outcome.satellite.result, quadrant_stats={
            "North-West": {"mean_ndvi": 0.33, "low_vigor_pct": 35.0, "valid_pct": 90.0},
            "South-East": {"mean_ndvi": 0.45, "low_vigor_pct": 22.0, "valid_pct": 0.0},
        })
        outcome = replace(
            outcome,
            request=replace(outcome.request, crop="Wheat & Rye"),
            satellite=replace(outcome.satellite, result=satellite),
        )
        namespace = {"k": "http://www.opengis.net/kml/2.2"}
        root = ET.fromstring(generate_field_kml(outcome))
        self.assertEqual(import_kml_rectangle(generate_field_kml(outcome).encode()), SAMPLE_AREA)
        ring = root.find(".//k:Polygon/k:outerBoundaryIs/k:LinearRing/k:coordinates", namespace)
        corners = ring.text.split()
        self.assertEqual(len(corners), 5)
        self.assertEqual(corners[0], corners[-1])
        self.assertEqual(corners[0], f"{SAMPLE_AREA.west:.6f},{SAMPLE_AREA.south:.6f},0")
        self.assertEqual(len(root.findall(".//k:Point", namespace)), 1)
        self.assertIn("Wheat & Rye", root.find(".//k:Placemark/k:name", namespace).text)
        with zipfile.ZipFile(io.BytesIO(generate_analysis_bundle(outcome, generated_at=NOW))) as archive:
            self.assertIn("field_plan.kml", archive.namelist())

    def test_operations_csv_matches_planning_windows_and_source_status(self):
        outcome = sample_outcome()
        rows = list(csv.DictReader(io.StringIO(generate_operations_csv(outcome))))
        self.assertEqual(len(rows), 7)
        self.assertEqual(rows[0]["spraying_candidate"], "True")
        self.assertEqual(rows[2]["scouting_candidate"], "True")
        self.assertEqual(rows[5]["machinery_candidate"], "False")
        self.assertEqual(rows[5]["fieldwork_window"], "Restricted: Rain")
        self.assertIn("10 mm access threshold", rows[5]["machinery_reason"])
        self.assertIn("wind speed is unavailable", rows[0]["spraying_reason"])
        self.assertEqual(rows[0]["forecast_timezone"], "Asia/Kolkata")
        self.assertEqual(rows[0]["planning_only"], "True")
        self.assertEqual(rows[0]["min_temp_c"], "")
        self.assertEqual(rows[0]["humidity_mean_pct"], "")
        self.assertEqual(rows[0]["rain_probability_pct"], "")
        rich_days = tuple(
            replace(d, min_temp_c=14.0, humidity_mean_pct=62.0, rain_probability_pct=25.0)
            for d in outcome.weather.result.days
        )
        rich_rows = list(csv.DictReader(io.StringIO(generate_operations_csv(
            replace(outcome, weather=SourceState(replace(outcome.weather.result, days=rich_days), False, None))
        ))))
        self.assertEqual(rich_rows[0]["min_temp_c"], "14.0")
        self.assertEqual(rich_rows[0]["humidity_mean_pct"], "62.0")
        self.assertEqual(rich_rows[0]["rain_probability_pct"], "25.0")
        cached = replace(outcome, weather=replace(outcome.weather, cached=True))
        self.assertEqual(list(csv.DictReader(io.StringIO(generate_operations_csv(cached))))[0]["saved_result"], "True")
        self.assertIsNone(generate_operations_csv(sample_outcome(weather_ok=False)))
        with zipfile.ZipFile(io.BytesIO(generate_analysis_bundle(outcome, generated_at=NOW))) as archive:
            self.assertIn("operations_planner.csv", archive.namelist())

    def test_markdown_full_report(self):
        outcome = sample_outcome(weather_ok=True, satellite_ok=True)
        md = generate_advisory_markdown(outcome, generated_at=NOW)

        self.assertIn("# CropScope — Field Advisory Report", md)
        self.assertIn("wheat", md)
        self.assertIn("Vegetative", md)
        self.assertIn("scene-karnal-123", md)
        self.assertIn("ha", md)
        self.assertIn("ac", md)
        self.assertIn("Approximate Rectangle Span", md)
        self.assertIn("Check drainage", md)
        self.assertIn("Decision-Support Boundaries", md)
        self.assertIn("Net Atmospheric Water Balance", md)
        self.assertIn("Field Operations Windows", md)
        self.assertIn("Operational Weather Alerts", md)
        self.assertIn("| Date | Rain (mm) | Max Temp (°C) |", md)

    def test_markdown_partial_sources(self):
        # Weather only
        outcome_w = sample_outcome(weather_ok=True, satellite_ok=False)
        md_w = generate_advisory_markdown(outcome_w, generated_at=NOW)
        self.assertIn("Satellite data unavailable: No scene found", md_w)
        self.assertIn("Seven-Day Agro-Climatic", md_w)

        # Satellite only
        outcome_s = sample_outcome(weather_ok=False, satellite_ok=True)
        md_s = generate_advisory_markdown(outcome_s, generated_at=NOW)
        self.assertIn("Weather data unavailable: Weather API timeout", md_s)
        self.assertIn("Mean NDVI", md_s)

    def test_json_report_includes_extended_satellite_diagnostics(self):
        base = sample_outcome()
        rich_sat = replace(
            base.satellite.result,
            mean_ndvi=0.40, median_ndvi=0.48,
            sun_elevation=22.0,
            canopy_zones={"Dense": 20.0, "Moderate": 45.0, "Sparse": 25.0, "Bare": 10.0, "Water": 0.0},
            quadrant_stats={
                "North-West": {"mean_ndvi": 0.50, "low_vigor_pct": 10.0, "valid_pct": 90.0},
                "North-East": {"mean_ndvi": 0.32, "low_vigor_pct": 40.0, "valid_pct": 80.0},
                "South-East": {"mean_ndvi": 0.20, "low_vigor_pct": 80.0, "valid_pct": 5.0},
            },
        )
        outcome = AnalysisOutcome(
            base.request, base.weather, SourceState(rich_sat, False, None),
            base.suggestions, base.suggestion_source,
        )
        sat = json.loads(generate_advisory_json(outcome, generated_at=NOW))["satellite"]
        self.assertEqual(sat["ndvi_skew"]["delta"], -0.08)
        self.assertEqual(sat["active_vegetation_pct"], 65.0)
        self.assertEqual(sat["dominant_canopy_zone"], {"tier": "Moderate", "pct": 45.0})
        self.assertEqual(sat["quadrant_spread"], {"lowest": "North-East", "highest": "North-West", "spread_ndvi": 0.18})
        self.assertEqual(sat["excluded_quadrants"], [{"quadrant": "South-East", "valid_pct": 5.0}])
        self.assertEqual(sat["pixel_grid"]["total_pixels"], 10000)
        self.assertIn("Low sun angle", sat["sun_elevation_note"])
        md = generate_advisory_markdown(outcome, generated_at=NOW)
        self.assertIn("Mean − Median NDVI Skew:** -0.080", md)
        self.assertIn("Active Canopy Cover (Dense + Moderate):** 65.0%", md)
        self.assertIn("Dominant Canopy Tier:** Moderate (45.0%)", md)
        self.assertIn("Pixel Grid Footprint:** 10,000 pixels", md)
        self.assertIn("Eligible Quadrant Spread:** 0.180 NDVI", md)
        self.assertIn("Excluded from ranking (<10% usable pixels):** South-East (5.0% usable)", md)
        report_html = generate_advisory_html(outcome, generated_at=NOW)
        self.assertIn("Mean − median NDVI skew:", report_html)
        self.assertIn("Pixel grid footprint:", report_html)
        self.assertIn("Dominant canopy tier:", report_html)
        self.assertIn("Eligible quadrant spread:", report_html)
        self.assertIn("South-East (5.0% usable)", report_html)

    def test_json_report_includes_extended_weather_outlooks(self):
        base = sample_outcome()
        days = tuple(
            ForecastDay(
                date(2026, 11, 1) + timedelta(days=i), 0.0, 30.0, 3.0,
                min_temp_c=14.0, wind_speed_max_kmh=10.0,
                humidity_mean_pct=82.0 if i == 0 else 65.0,
                wind_direction_deg=90.0 if i < 4 else 180.0,
            )
            for i in range(7)
        )
        rich_weather = replace(base.weather.result, days=days)
        outcome = AnalysisOutcome(
            base.request, SourceState(rich_weather, False, None),
            base.satellite, base.suggestions, base.suggestion_source,
        )
        data = json.loads(generate_advisory_json(outcome, generated_at=NOW))
        self.assertEqual(data["schema_version"], "1.0")
        self.assertEqual(data["data_sources_present"], {"weather": True, "satellite": True})
        self.assertEqual(data["area"]["center_dms"], '29°45\'00.0"N, 77°03\'00.0"E')
        self.assertIn("approx_perimeter_km", data["area"])
        self.assertEqual(data["weather"]["humidity_outlook"]["dates_at_or_above_80_pct"], 1)
        self.assertEqual(data["weather"]["diurnal_temp_range_outlook"]["widest_swing_c"], 16.0)
        self.assertEqual(data["weather"]["wind_direction_summary"]["most_frequent"], "E")
        self.assertEqual(len(data["weather"]["operational_windows"]["all_clear_days"]), 7)
        self.assertEqual(data["weather"]["crop_water_plan"]["rain_coverage_pct"], 0.0)
        self.assertEqual(data["weather"]["daily_rates"]["avg_et0_mm_day"], 3.0)
        self.assertEqual(data["weather"]["temperature_summary"]["overall_spread_c"], 16.0)

    def test_json_report(self):
        outcome = sample_outcome(weather_ok=True, satellite_ok=True)
        raw_json = generate_advisory_json(outcome, generated_at=NOW)
        data = json.loads(raw_json)

        self.assertEqual(data["crop"], "wheat")
        self.assertEqual(data["growth_stage"], "Vegetative")
        self.assertIn("growth_stage_guidance", data)
        self.assertIn("area_ha", data["area"])
        self.assertIn("area_acres", data["area"])
        self.assertGreater(data["area"]["approx_width_km"], 0)
        self.assertGreater(data["area"]["approx_height_km"], 0)
        self.assertIn("weather", data)
        self.assertIn("satellite", data)
        self.assertEqual(data["weather"]["favorable_days_count"], 1)
        self.assertIn("crop_water_plan", data["weather"])
        self.assertAlmostEqual(data["weather"]["crop_water_plan"]["kc"], 0.85)
        self.assertEqual(len(data["weather"]["crop_water_plan"]["cumulative_days"]), 7)
        self.assertAlmostEqual(
            data["weather"]["crop_water_plan"]["cumulative_days"][-1]["p_minus_etc_to_date_mm"],
            data["weather"]["crop_water_plan"]["crop_net_balance_mm"],
        )
        self.assertIn("operational_windows", data["weather"])
        self.assertIn("alerts", data["weather"])
        self.assertEqual(data["satellite"]["scene_id"], "scene-karnal-123")
        self.assertEqual(len(data["suggestions"]), 1)

    def test_advisory_filename_sanitization(self):
        # Standard crop name
        outcome = sample_outcome()
        base = advisory_filename_base(outcome)
        self.assertTrue(base.startswith("cropscope_advisory_wheat_"))
        self.assertNotIn("/", base)
        self.assertNotIn("\\", base)

        # Crop name with slashes and special characters
        req_special = AnalysisRequest(SAMPLE_AREA, "Wheat / Barley (Winter #1)", "Vegetative")
        outcome_special = AnalysisOutcome(
            req_special, outcome.weather, outcome.satellite, outcome.suggestions, outcome.suggestion_source
        )
        base_special = advisory_filename_base(outcome_special)
        self.assertTrue(base_special.startswith("cropscope_advisory_wheat_barley_winter_1_"))
        self.assertNotIn("/", base_special)
        self.assertNotIn("\\", base_special)
        self.assertNotIn("(", base_special)
        self.assertNotIn(")", base_special)
        self.assertNotIn("#", base_special)

    def test_reports_include_microclimate_when_present(self):
        days = tuple(
            ForecastDay(
                date(2026, 11, 1) + timedelta(days=i),
                0.0,
                26.0,
                3.0,
                min_temp_c=8.0 + i,
                wind_speed_max_kmh=18.5,
                wind_direction_deg=225.0,
                sunrise_local=f"{(date(2026, 11, 1) + timedelta(days=i)).isoformat()}T07:10",
                sunset_local=f"{(date(2026, 11, 1) + timedelta(days=i)).isoformat()}T17:30",
                daylight_seconds=37200.0,
                rain_probability_pct=20.0,
                humidity_mean_pct=75.0,
            )
            for i in range(7)
        )
        weather_res = WeatherResult(SAMPLE_AREA, days, "Asia/Kolkata", NOW, "https://example.test/weather")
        base = sample_outcome(weather_ok=True, satellite_ok=False)
        outcome = AnalysisOutcome(
            base.request,
            SourceState(weather_res, False, None),
            base.satellite,
            base.suggestions,
            base.suggestion_source,
        )
        md = generate_advisory_markdown(outcome, generated_at=NOW)
        self.assertIn("Min Temp (°C)", md)
        self.assertIn("Wind (km/h)", md)
        self.assertIn("SW (225°)", md)
        self.assertIn("Local daylight (Asia/Kolkata)", md)
        self.assertIn("10 h 20 min", md)
        self.assertIn("GDD Base 10°C", md)
        self.assertIn("Highest daily maximum precipitation probability", md)
        self.assertIn("Daily peak wind vs 15 km/h spray rule", md)

        data = json.loads(generate_advisory_json(outcome, generated_at=NOW))
        self.assertEqual(data["weather"]["max_wind_kmh"], 18.5)
        self.assertEqual(data["weather"]["wind_drift_outlook"]["dates_at_or_above_15_kmh"], 7)
        self.assertIn("Daily peak wind vs 15 km/h spray rule", generate_advisory_html(outcome, generated_at=NOW))
        self.assertEqual(data["weather"]["min_temp_c"], 8.0)
        self.assertIsNotNone(data["weather"]["total_gdd_base10"])
        self.assertEqual(data["weather"]["rain_chance_outlook"]["highest_daily_max_pct"], 20.0)
        self.assertEqual(data["weather"]["days"][0]["wind_speed_max_kmh"], 18.5)
        self.assertEqual(data["weather"]["days"][0]["wind_direction_deg"], 225.0)
        self.assertEqual(data["weather"]["days"][0]["daylight_seconds"], 37200.0)
        self.assertIn("wind_direction_deg", generate_forecast_csv(outcome))
        self.assertIn("sunrise_local", generate_forecast_csv(outcome))
        self.assertIn("10 h 20 min", generate_forecast_csv(outcome))
        self.assertIn("Local daylight", generate_advisory_html(outcome, generated_at=NOW))
        self.assertIn("Highest daily maximum precipitation probability", generate_advisory_html(outcome, generated_at=NOW))

    def test_reports_include_spatial_uniformity_and_quadrants(self):
        base = sample_outcome(weather_ok=False, satellite_ok=True)
        sat = SatelliteResult(
            SAMPLE_AREA, "scene-quad", NOW, 2.0, "https://example.test/scene",
            NOW, b"red", b"nir", b"ndvi", 0.55, 0.54, 96.0, None, 20, 20,
            uniformity_score_pct=62.5,
            ndvi_std=0.1875,
            quadrant_stats={
                "North-West": {"mean_ndvi": 0.68, "low_vigor_pct": 5.0, "valid_pct": 100.0},
                "South-East": {"mean_ndvi": 0.30, "low_vigor_pct": 55.0, "valid_pct": 100.0},
            },
        )
        outcome = AnalysisOutcome(base.request, base.weather, SourceState(sat, False, None), (), None)
        md = generate_advisory_markdown(outcome, generated_at=NOW)
        self.assertIn("Field Canopy Uniformity", md)
        self.assertIn("62.5%", md)
        self.assertIn("South-East", md)
        self.assertIn("Suggested scouting order", md)

        data = json.loads(generate_advisory_json(outcome, generated_at=NOW))
        self.assertEqual(data["satellite"]["uniformity_score_pct"], 62.5)
        self.assertIn("South-East", data["satellite"]["quadrant_stats"])
        self.assertEqual(data["satellite"]["scouting_order"][0]["quadrant"], "South-East")
        self.assertEqual(data["satellite"]["quadrant_comparison"][0]["delta_vs_field_ndvi"], -0.25)
        self.assertIn("Suggested scouting order", generate_advisory_html(outcome, generated_at=NOW))
        self.assertIn("Quadrant comparison", generate_advisory_html(outcome, generated_at=NOW))
        self.assertIn("vs whole area -0.250", md)

        waypoints = scouting_waypoints(sat)
        self.assertEqual([p["quadrant"] for p in waypoints], ["North-West", "South-East"])
        self.assertAlmostEqual(waypoints[0]["latitude"], (SAMPLE_AREA.north * 3 + SAMPLE_AREA.south) / 4)
        self.assertAlmostEqual(waypoints[0]["longitude"], (SAMPLE_AREA.west * 3 + SAMPLE_AREA.east) / 4)
        geojson = json.loads(generate_scouting_waypoints_geojson(sat))
        self.assertEqual(geojson["type"], "FeatureCollection")
        self.assertEqual(geojson["features"][0]["geometry"]["type"], "Polygon")
        self.assertEqual(geojson["features"][1]["geometry"]["coordinates"],
                         [waypoints[0]["longitude"], waypoints[0]["latitude"]])
        self.assertEqual(geojson["features"][2]["properties"]["scene_id"], "scene-quad")
        self.assertIn("not the location of a verified stressed plant", geojson["features"][1]["properties"]["description"])
        gpx = ET.fromstring(generate_scouting_waypoints_gpx(sat))
        ns = {"g": "http://www.topografix.com/GPX/1/1"}
        self.assertEqual(gpx.attrib["version"], "1.1")
        markers = gpx.findall("g:wpt", ns)
        self.assertEqual(len(markers), 2)
        self.assertEqual(markers[0].findtext("g:name", namespaces=ns), "1. South-East center")
        self.assertEqual(float(markers[0].attrib["lat"]), waypoints[1]["latitude"])
        self.assertEqual(float(markers[0].attrib["lon"]), waypoints[1]["longitude"])
        self.assertIn("scene-quad", markers[0].findtext("g:desc", namespaces=ns))
        self.assertIn(NOW.isoformat(), markers[0].findtext("g:desc", namespaces=ns))
        card = generate_scouting_field_card(sat)
        self.assertIn("# CropScope scouting field card", card)
        self.assertIn("scene-quad", card)
        self.assertIn(NOW.isoformat(), card)
        self.assertLess(card.index("### 1. South-East"), card.index("### 2. North-West"))
        self.assertIn("Visit date and time: ____________________", card)
        self.assertIn("29.749000", card)
        quadrant_rows = list(csv.DictReader(io.StringIO(generate_quadrant_csv(sat))))
        self.assertEqual([row["quadrant"] for row in quadrant_rows], ["South-East", "North-West"])
        self.assertEqual(quadrant_rows[0]["priority"], "1")
        self.assertEqual(quadrant_rows[0]["delta_vs_field_mean_ndvi"], "-0.25")
        self.assertEqual(quadrant_rows[0]["scene_id"], "scene-quad")
        self.assertEqual(float(quadrant_rows[0]["center_latitude"]), waypoints[1]["latitude"])
        self.assertEqual(quadrant_rows[0]["acquired_at_utc"], NOW.isoformat())
        noted = generate_scouting_field_card(sat, {"South-East": "Leaf curl <unverified>", "Other": "Ignored"})
        self.assertIn("User-entered visit note (unverified)", noted)
        self.assertIn("Leaf curl &lt;unverified&gt;", noted)
        self.assertNotIn("Ignored", noted)
        visited = generate_scouting_field_card(sat, visited={"South-East", "Unknown"})
        self.assertIn("Visit progress (user-marked):** 1 of 2", visited)
        self.assertIn("- [x] Visited on site", visited)
        self.assertIn("- [ ] Visited on site", visited)
        printable = generate_scouting_field_card_html(sat, {"South-East": "Check <leaves>"}, {"South-East"})
        self.assertIn("<!doctype html>", printable)
        self.assertIn("Print / Save PDF", printable)
        self.assertIn("Check &lt;leaves&gt;", printable)
        self.assertNotIn("Check <leaves>", printable)
        self.assertLess(printable.index("1. South-East"), printable.index("2. North-West"))
        self.assertIn("1 of 2 user-marked visited", printable)
        with zipfile.ZipFile(io.BytesIO(generate_analysis_bundle(outcome, generated_at=NOW))) as archive:
            self.assertIn("scouting_waypoints.geojson", archive.namelist())
            self.assertIn("scouting_waypoints.gpx", archive.namelist())
            self.assertIn("scouting_field_card.md", archive.namelist())
            self.assertIn("scouting_field_card.html", archive.namelist())
            self.assertIn("quadrant_scouting.csv", archive.namelist())
            self.assertEqual(archive.read("scouting_waypoints.gpx").decode(), generate_scouting_waypoints_gpx(sat))
            self.assertEqual(archive.read("scouting_field_card.md").decode(), card)
            self.assertEqual(archive.read("quadrant_scouting.csv").decode(), generate_quadrant_csv(sat))
        with zipfile.ZipFile(io.BytesIO(generate_analysis_bundle(outcome, quadrant_notes={"South-East": "Leaf curl <unverified>"}, generated_at=NOW))) as archive:
            self.assertIn("Leaf curl &lt;unverified&gt;", archive.read("scouting_field_card.md").decode())
        with zipfile.ZipFile(io.BytesIO(generate_analysis_bundle(outcome, quadrant_visited={"South-East"}, generated_at=NOW))) as archive:
            self.assertIn("Visit progress (user-marked):** 1 of 2", archive.read("scouting_field_card.md").decode())
        self.assertIsNone(generate_scouting_waypoints_geojson(sample_outcome().satellite.result))
        self.assertIsNone(generate_scouting_waypoints_gpx(sample_outcome().satellite.result))
        self.assertIsNone(generate_scouting_field_card(sample_outcome().satellite.result))
        self.assertIsNone(generate_scouting_field_card_html(sample_outcome().satellite.result))
        self.assertIsNone(generate_quadrant_csv(sample_outcome().satellite.result))

        low_coverage = replace(sat, quadrant_stats={
            "South-East": {"mean_ndvi": 0.20, "low_vigor_pct": 60.0, "valid_pct": 5.0},
        })
        self.assertIsNotNone(generate_scouting_waypoints_geojson(low_coverage))
        self.assertIsNone(generate_scouting_waypoints_gpx(low_coverage))
        self.assertIsNone(generate_scouting_field_card(low_coverage))
        self.assertIsNone(generate_scouting_field_card_html(low_coverage))
        self.assertIsNone(generate_quadrant_csv(low_coverage))
        unsafe_scene = replace(sat, scene_id="=HYPERLINK('bad')")
        self.assertTrue(list(csv.DictReader(io.StringIO(generate_quadrant_csv(unsafe_scene))))[0]["scene_id"].startswith("'="))

    def test_plain_text_summary_covers_full_partial_and_alignment_warnings(self):
        base = sample_outcome()
        text = generate_plain_text_summary(base, generated_at=NOW)
        self.assertIn("CropScope Plain-Text Field Summary", text)
        self.assertIn("Crop: wheat | Growth stage: Vegetative", text)
        self.assertIn("Mean NDVI: 0.450", text)
        self.assertIn("1. [Urgent] Check drainage", text)
        partial = generate_plain_text_summary(sample_outcome(weather_ok=False, satellite_ok=False), generated_at=NOW)
        self.assertIn("Weather: unavailable", partial)
        self.assertIn("Satellite: unavailable", partial)
        mixed = AnalysisOutcome(
            base.request,
            SourceState(base.weather.result, True, "Offline"),
            SourceState(base.satellite.result, False, None),
            base.suggestions, base.suggestion_source,
        )
        self.assertIn("Alignment warning: Mixed source provenance", generate_plain_text_summary(mixed, generated_at=NOW))

    def test_whatsapp_brief_labels_saved_historical_sources(self):
        base = sample_outcome()
        saved = AnalysisOutcome(
            base.request,
            SourceState(base.weather.result, True, "Offline"),
            SourceState(base.satellite.result, True, "Offline"),
            base.suggestions,
            base.suggestion_source,
        )
        en = generate_whatsapp_brief(saved, lang="en", generated_at=NOW)
        self.assertIn("Historical (saved weather, saved satellite)", en)
        hi = generate_whatsapp_brief(saved, lang="hi", generated_at=NOW)
        self.assertIn("ऐतिहासिक", hi)
        pa = generate_whatsapp_brief(saved, lang="pa", generated_at=NOW)
        self.assertIn("ਪੁਰਾਣਾ", pa)
        live = generate_whatsapp_brief(base, lang="en", generated_at=NOW)
        self.assertNotIn("Historical (", live)

    def test_whatsapp_brief_and_share_url(self):
        outcome = sample_outcome(weather_ok=True, satellite_ok=True)
        brief_en = generate_whatsapp_brief(outcome, lang="en", generated_at=NOW)
        self.assertIn("*CropScope Field Brief*", brief_en)
        self.assertIn("wheat", brief_en)
        self.assertIn("Mean NDVI 0.450", brief_en)
        share_url = build_whatsapp_share_url(brief_en)
        self.assertTrue(share_url.startswith("https://wa.me/?text="))

        brief_hi = generate_whatsapp_brief(outcome, lang="hi", generated_at=NOW)
        self.assertIn("CropScope खेत सारांश", brief_hi)

        brief_pa = generate_whatsapp_brief(outcome, lang="pa", generated_at=NOW)
        self.assertIn("CropScope ਖੇਤ ਰਿਪੋਰਟ", brief_pa)

    def test_printable_html_report_escapes_inputs_and_embeds_images(self):
        base = sample_outcome(weather_ok=True, satellite_ok=True)
        xss_req = AnalysisRequest(SAMPLE_AREA, "<script>alert(1)</script>", "Vegetative")
        sat_with_tci = SatelliteResult(
            SAMPLE_AREA, "scene-html", NOW, 1.5, "https://example.test/scene",
            NOW, b"red", b"nir", b"ndvi_png_bytes", 0.52, 0.50, 95.0, None, 10, 10,
            true_color_png=b"tci_png_bytes",
        )
        outcome = AnalysisOutcome(xss_req, base.weather, SourceState(sat_with_tci, False, None), base.suggestions, base.suggestion_source)
        html_doc = generate_advisory_html(outcome, generated_at=NOW)
        self.assertIn("<!DOCTYPE html>", html_doc)
        self.assertIn("@media print", html_doc)
        self.assertIn("data:image/png;base64,", html_doc)
        self.assertNotIn("<script>alert(1)</script>", html_doc)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html_doc)


if __name__ == "__main__":
    unittest.main()
