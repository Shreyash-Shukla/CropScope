import unittest
import unittest.mock
from pathlib import Path
from streamlit.testing.v1 import AppTest

APP_PATH = str(Path(__file__).resolve().parent.parent / "app.py")


class AppUITests(unittest.TestCase):
    def test_boundary_import_mode_is_available_without_auto_analysis(self):
        at = AppTest.from_file(APP_PATH, default_timeout=15)
        at.run()
        at.radio[0].set_value("Import boundary").run()
        self.assertIn("Import boundary", at.radio[0].options)
        self.assertTrue(any("Select one analysis rectangle" in info.value for info in at.info))

    def test_saved_result_shows_scouting_checklist_and_download(self):
        at = AppTest.from_file(APP_PATH, default_timeout=60)
        at.run()
        at.radio[0].set_value("Use sample preset").run()
        at.selectbox(key="crop_select").select("Wheat").run()
        at.selectbox(key="growth_stage_select").select("Vegetative").run()
        at.button[1].click().run()
        self.assertTrue(any("Analysis source status" in value.value for value in at.markdown))
        self.assertEqual(at.dataframe[0].value["Source"].tolist(), ["Weather forecast", "Satellite observation"])
        self.assertTrue(any("Approximate rectangle span" in caption.value for caption in at.caption))
        self.assertTrue(any("Perimeter:" in caption.value for caption in at.caption))
        self.assertTrue(any("Saved data for this rectangle" in exp.label for exp in at.expander))
        self.assertTrue(any("This forecast ended on" in warning.value for warning in at.warning))
        checks = [box for box in at.checkbox if box.label == "Mark for field follow-up"]
        self.assertGreater(len(checks), 0)
        checks[0].check().run()
        self.assertTrue(at.checkbox(key=checks[0].key).value)
        self.assertTrue(any("follow-ups marked in this session" in str(getattr(p, "text", "")) for p in at.progress))
        notes = [field for field in at.text_area if field.label == "Field scouting notes (optional)"]
        self.assertEqual(len(notes), 1)
        notes[0].input("Check north gate").run()
        self.assertEqual(at.text_area(key=notes[0].key).value, "Check north gate")

    def test_paste_coordinates_updates_number_inputs(self):
        at = AppTest.from_file(APP_PATH, default_timeout=15)
        at.run()
        at.radio[0].set_value("Enter coordinates").run()
        at.text_input(key="coord_paste_input").input("48.8566, 2.3522").run()
        self.assertAlmostEqual(at.number_input(key="coord_center_lat").value, 48.8566, places=4)
        self.assertAlmostEqual(at.number_input(key="coord_center_lon").value, 2.3522, places=4)

    def test_paste_four_coordinates_boundary_updates_inputs(self):
        at = AppTest.from_file(APP_PATH, default_timeout=15)
        at.run()
        at.radio[0].set_value("Enter coordinates").run()
        at.radio(key="coord_entry_type").set_value("Four-Corner Boundary (N/S/W/E)").run()
        at.text_input(key="coord_boundary_paste_input").input("48.252, 48.248, 1.698, 1.702").run()
        self.assertAlmostEqual(at.number_input(key="coord_north").value, 48.252, places=4)
        self.assertAlmostEqual(at.number_input(key="coord_south").value, 48.248, places=4)
        self.assertAlmostEqual(at.number_input(key="coord_west").value, 1.698, places=4)
        self.assertAlmostEqual(at.number_input(key="coord_east").value, 1.702, places=4)

    def test_search_location_suggestions_pill_selection(self):
        at = AppTest.from_file(APP_PATH, default_timeout=15)
        at.run()
        at.radio[0].set_value("Search location").run()
        self.assertGreater(len(at.pills), 0)
        at.pills[0].set_value("🌾 Karnal, India").run()
        self.assertEqual(at.text_input(key="location_search_input").value, "Karnal, Haryana, India")

    def test_header_renders(self):
        at = AppTest.from_file(APP_PATH, default_timeout=15)
        at.run()
        header_markdown = [m.value for m in at.markdown if 'data-testid="cropscope-header"' in m.value]
        self.assertEqual(len(header_markdown), 1)
        self.assertIn("CROPSCOPE", header_markdown[0].upper())
        self.assertIn("SENTINEL-2", header_markdown[0])
        self.assertIn("OPEN-METEO", header_markdown[0])

    def test_footer_renders(self):
        at = AppTest.from_file(APP_PATH, default_timeout=15)
        at.run()
        footer_markdown = [m.value for m in at.markdown if 'data-testid="cropscope-footer"' in m.value]
        self.assertEqual(len(footer_markdown), 1)
        self.assertIn("CROPSCOPE", footer_markdown[0].upper())
        self.assertIn("DATA PROVENANCE", footer_markdown[0].upper())
        self.assertIn("HONEST SCIENTIFIC BOUNDARY", footer_markdown[0].upper())

    def test_theme_selector_toggles_mode(self):
        at = AppTest.from_file(APP_PATH, default_timeout=15)
        at.run()
        theme_sel = at.selectbox(key="theme_selector")
        self.assertEqual(theme_sel.value, "Dark")
        self.assertEqual(at.session_state["theme"], "Dark")
        theme_sel.select("Light").run()
        self.assertEqual(at.session_state["theme"], "Light")

    def test_dropdown_options_available_in_both_themes(self):
        at = AppTest.from_file(APP_PATH, default_timeout=15)
        at.run()
        crop_sel = at.selectbox(key="crop_select")
        self.assertGreater(len(crop_sel.options), 1)
        at.selectbox(key="theme_selector").select("Light").run()
        self.assertEqual(at.session_state["theme"], "Light")
        crop_sel = at.selectbox(key="crop_select")
        self.assertGreater(len(crop_sel.options), 1)

    def test_language_selector_updates_session_state(self):
        at = AppTest.from_file(APP_PATH, default_timeout=15)
        at.run()
        lang_sel = at.selectbox(key="language_selector")
        self.assertEqual(lang_sel.value, "English")
        self.assertEqual(at.session_state["selected_language"], "en")
        lang_sel.select("हिन्दी (Hindi)").run()
        self.assertEqual(at.session_state["selected_language"], "hi")
        # Verify UI labels updated to Hindi
        from i18n import t
        self.assertEqual(at.radio[0].label, t("choose_area_mode", "hi"))
        self.assertEqual(at.selectbox(key="crop_select").label, t("crop_label", "hi"))
        self.assertEqual(at.button[0].label, t("btn_analyze_live", "hi"))
        self.assertEqual(at.button[1].label, t("btn_use_saved", "hi"))

    def test_kisan_mitra_chat_interaction(self):
        at = AppTest.from_file(APP_PATH, default_timeout=60)
        at.run()
        at.radio[0].set_value("Use sample preset").run()
        at.selectbox(key="crop_select").select("Wheat").run()
        at.selectbox(key="growth_stage_select").select("Vegetative").run()
        at.button[1].click().run()
        self.assertIn("kisan_chat_messages", at.session_state)
        pills = at.pills(key="kisan_quick_pills")
        self.assertIsNotNone(pills)
        self.assertGreater(len(pills.options), 0)
        at.chat_input(key="kisan_chat_input").set_value("Will it rain?").run()
        self.assertGreaterEqual(len(at.session_state["kisan_chat_messages"]), 2)
        self.assertEqual(at.session_state["kisan_chat_messages"][0]["role"], "user")
        self.assertEqual(at.session_state["kisan_chat_messages"][0]["content"], "Will it rain?")
        self.assertEqual(at.session_state["kisan_chat_messages"][1]["role"], "assistant")
        self.assertTrue(len(at.session_state["kisan_chat_messages"][1]["content"]) > 0)

    def test_chat_and_pills_in_light_mode(self):
        at = AppTest.from_file(APP_PATH, default_timeout=60)
        at.run()
        at.selectbox(key="theme_selector").select("Light").run()
        self.assertEqual(at.session_state["theme"], "Light")
        at.radio[0].set_value("Use sample preset").run()
        at.selectbox(key="crop_select").select("Wheat").run()
        at.selectbox(key="growth_stage_select").select("Vegetative").run()
        at.button[1].click().run()
        self.assertIn("kisan_chat_messages", at.session_state)
        pills = at.pills(key="kisan_quick_pills")
        self.assertIsNotNone(pills)
        self.assertGreater(len(pills.options), 0)
        at.chat_input(key="kisan_chat_input").set_value("How is canopy health?").run()
        self.assertGreaterEqual(len(at.session_state["kisan_chat_messages"]), 2)

    def test_orbit_to_field_hybrid_inspector(self):
        at = AppTest.from_file(APP_PATH, default_timeout=25)
        at.run()
        at.radio[0].set_value("Use sample preset").run()
        field_anchors = [m.value for m in at.markdown if "field-inspector-section" in m.value]
        self.assertEqual(len(field_anchors), 1)
        expanders = [e.label for e in at.expander if "SUB-METER OPTICAL FIELD INSPECTOR" in e.label]
        self.assertEqual(len(expanders), 1)

    def test_expander_styling_rules(self):
        at = AppTest.from_file(APP_PATH, default_timeout=15)
        at.run()
        style_markdowns = [m.value for m in at.markdown if "<style>" in m.value]
        combined_css = " ".join(style_markdowns)
        self.assertIn('div[data-testid="stExpander"] summary', combined_css)
        self.assertIn('background-color: var(--ink-2)', combined_css)
        self.assertIn('border-bottom: 1px solid var(--line)', combined_css)

    def test_code_block_and_copy_toolbar_styling_rules(self):
        at = AppTest.from_file(APP_PATH, default_timeout=15)
        at.run()
        style_markdowns = [m.value for m in at.markdown if "<style>" in m.value]
        combined_css = " ".join(style_markdowns)
        self.assertIn('div[data-testid="stCode"]', combined_css)
        self.assertIn('div[data-testid="stCode"] button', combined_css)
        self.assertIn('div[data-testid="stElementToolbarButtonContainer"]', combined_css)
        self.assertIn('button[kind="elementToolbar"]', combined_css)
        self.assertIn('fill: var(--bone)', combined_css)
        self.assertIn('div[data-testid="stCode"] [data-testid="stTooltipHoverTarget"]', combined_css)
        self.assertIn('div[data-testid="stCode"] [data-testid="stTooltipContent"]', combined_css)

    def test_auth_drawer_toggle_cycle(self):
        at = AppTest.from_file(APP_PATH, default_timeout=15)
        at.run()
        self.assertFalse(at.exception)
        # Flip toggle on to open drawer
        at.toggle(key="toggle_farmer_account").set_value(True).run()
        self.assertFalse(at.exception)
        self.assertIsNotNone(at.button(key="btn_submit_login"))
        # Flip toggle off to close drawer
        at.toggle(key="toggle_farmer_account").set_value(False).run()
        self.assertFalse(at.exception)

    def test_rich_microclimate_forecast_metrics_render(self):
        from datetime import date, datetime, timedelta, timezone
        from analysis import AnalysisOutcome, SourceState
        from location import SAMPLE_AREA
        from models import AnalysisRequest, ForecastDay, WeatherResult

        now = datetime(2026, 11, 1, 12, 0, tzinfo=timezone.utc)
        days = tuple(
            ForecastDay(
                date(2026, 11, 1) + timedelta(days=i),
                0.0,
                25.0 + i,
                3.0,
                min_temp_c=6.0 + i,
                wind_speed_max_kmh=18.0,
                wind_direction_deg=225.0,
                sunrise_local=f"{(date(2026, 11, 1) + timedelta(days=i)).isoformat()}T07:10",
                sunset_local=f"{(date(2026, 11, 1) + timedelta(days=i)).isoformat()}T17:30",
                daylight_seconds=37200.0,
                rain_probability_pct=15.0,
                humidity_mean_pct=78.0,
            )
            for i in range(7)
        )
        req = AnalysisRequest(SAMPLE_AREA, "Wheat", "Vegetative")
        outcome = AnalysisOutcome(
            req,
            SourceState(WeatherResult(SAMPLE_AREA, days, "Asia/Kolkata", now, "https://example.test"), False, None),
            SourceState(None, False, "No scene"),
            (),
            None,
        )
        at = AppTest.from_file(APP_PATH, default_timeout=20)
        at.run()
        at.radio[0].set_value("Use sample preset")
        at.session_state["analysis_request"] = req
        at.session_state["analysis_outcome"] = outcome
        at.run()
        self.assertFalse(at.exception)
        metric_labels = {m.label for m in at.metric}
        self.assertIn("Lowest min temp", metric_labels)
        self.assertIn("Peak wind speed", metric_labels)
        self.assertIn("Highest forecast wind", metric_labels)
        self.assertIn("Mean humidity", metric_labels)
        self.assertIn("7-Day GDD (Base 10°C)", metric_labels)
        self.assertIn("Longest stretch", metric_labels)
        self.assertIn("Crop Coefficient (Kc)", metric_labels)
        self.assertIn("7-Day Crop Demand (ETc)", metric_labels)
        self.assertIn("Crop Net Balance (P − ETc)", metric_labels)
        self.assertIn("Combined rain − ETc", metric_labels)
        self.assertIn("Largest single-day gap", metric_labels)
        self.assertEqual(at.selectbox(key="compare_first_date").value, days[0].day)
        self.assertEqual(at.selectbox(key="compare_second_date").value, days[1].day)
        self.assertTrue(any("Second − first" in frame.value.columns for frame in at.dataframe))
        self.assertIn("Est. Deficit Volume", metric_labels)
        self.assertTrue(any("Cumulative forecast rain vs crop demand" in m.value for m in at.markdown))
        self.assertTrue(any("Dominant wind" in frame.value.columns for frame in at.dataframe))
        self.assertTrue(any("Daylight planning" in m.value for m in at.markdown))

    def test_spatial_scouting_and_colorblind_toggle_render(self):
        import io
        from datetime import date, datetime, timedelta, timezone
        from PIL import Image
        from analysis import AnalysisOutcome, SourceState
        from location import SAMPLE_AREA
        from models import AnalysisRequest, SatelliteResult

        def tiny_png() -> bytes:
            buf = io.BytesIO()
            Image.new("RGBA", (4, 4), (40, 150, 60, 255)).save(buf, format="PNG")
            return buf.getvalue()

        now = datetime(2026, 11, 1, 12, 0, tzinfo=timezone.utc)
        png_bytes = tiny_png()
        sat = SatelliteResult(
            SAMPLE_AREA, "scene-spatial", now, 3.0, "https://example.test/scene",
            now, png_bytes, png_bytes, png_bytes, 0.52, 0.51, 95.0, None, 4, 4,
            mean_savi=0.46,
            true_color_png=png_bytes,
            ndvi_viridis_png=png_bytes,
            ndvi_std=0.18,
            uniformity_score_pct=64.0,
            quadrant_stats={
                "North-West": {"mean_ndvi": 0.65, "low_vigor_pct": 5.0, "valid_pct": 100.0},
                "North-East": {"mean_ndvi": 0.62, "low_vigor_pct": 8.0, "valid_pct": 100.0},
                "South-West": {"mean_ndvi": 0.55, "low_vigor_pct": 15.0, "valid_pct": 100.0},
                "South-East": {"mean_ndvi": 0.28, "low_vigor_pct": 62.0, "valid_pct": 100.0},
            },
        )
        req = AnalysisRequest(SAMPLE_AREA, "Wheat", "Vegetative")
        outcome = AnalysisOutcome(req, SourceState(None, False, "Offline"), SourceState(sat, False, None), (), None)

        at = AppTest.from_file(APP_PATH, default_timeout=25)
        at.run()
        at.radio[0].set_value("Use sample preset")
        at.session_state["analysis_request"] = req
        at.session_state["analysis_outcome"] = outcome
        at.run()
        self.assertFalse(at.exception)
        metric_labels = {m.label for m in at.metric}
        self.assertIn("Canopy Uniformity", metric_labels)
        self.assertIn("↘ South-East", metric_labels)
        self.assertTrue(any("Quadrant center waypoints" in m.value for m in at.markdown))
        self.assertTrue(any("Quadrant NDVI compared with whole area" in m.value for m in at.markdown))
        self.assertTrue(any("Mean − median NDVI:" in c.value for c in at.caption))
        visit_note = next(field for field in at.text_area if field.label == "South-East visit note")
        visit_note.input("Check southeast corner").run()
        self.assertEqual(at.text_area(key=visit_note.key).value, "Check southeast corner")
        visit_box = next(box for box in at.checkbox if box.label == "Visited on site")
        visit_box.check().run()
        self.assertTrue(at.checkbox(key=visit_box.key).value)
        toggle = at.toggle(key="ndvi_colorblind_toggle")
        self.assertIsNotNone(toggle)
        toggle.set_value(True).run()
        self.assertFalse(at.exception)
        self.assertEqual(at.text_area(key=visit_note.key).value, "Check southeast corner")
        self.assertTrue(at.checkbox(key=visit_box.key).value)

    def test_logged_in_farmer_farm_analytics_panel_renders(self):
        from auth.session import SESSION_FARMER_KEY
        farmer = {"id": "farmer-ui-analytics-test", "full_name": "Kisan Test", "preferred_language": "en"}
        sample_scans = [
            {
                "id": "s1",
                "field_id": "f1",
                "crop_name": "Wheat",
                "growth_stage": "Seedling",
                "bbox_south": 29.748,
                "bbox_west": 77.048,
                "bbox_north": 29.752,
                "bbox_east": 77.052,
                "rain_7d_mm": 2.0,
                "et0_7d_mm": 18.0,
                "net_water_mm": -16.0,
                "water_status": "Deficit",
                "safe_to_spray_48h": True,
                "mean_ndvi": 0.34,
                "mean_savi": 0.30,
                "scanned_at": "2026-11-01T10:00:00+00:00",
            },
            {
                "id": "s2",
                "field_id": "f1",
                "crop_name": "Wheat",
                "growth_stage": "Vegetative",
                "bbox_south": 29.748,
                "bbox_west": 77.048,
                "bbox_north": 29.752,
                "bbox_east": 77.052,
                "rain_7d_mm": 8.0,
                "et0_7d_mm": 20.0,
                "net_water_mm": -12.0,
                "water_status": "Deficit",
                "safe_to_spray_48h": True,
                "mean_ndvi": 0.48,
                "mean_savi": 0.42,
                "scanned_at": "2026-11-10T10:00:00+00:00",
            },
        ]
        sample_fields = [
            {
                "id": "f1",
                "name": "North Plot",
                "area_ha": 17.2,
                "area_acres": 42.4,
                "irrigation_source": "Canal",
                "bbox_south": 29.748,
                "bbox_west": 77.048,
                "bbox_north": 29.752,
                "bbox_east": 77.052,
            },
            {
                "id": "f2",
                "name": "South Plot",
                "area_ha": 10.0,
                "area_acres": 24.7,
                "irrigation_source": "Tube Well",
                "bbox_south": 29.70,
                "bbox_west": 77.00,
                "bbox_north": 29.71,
                "bbox_east": 77.01,
            },
        ]
        with (
            unittest.mock.patch("auth.fields_ui.list_fields", return_value=sample_fields),
            unittest.mock.patch("auth.history.list_fields", return_value=sample_fields),
            unittest.mock.patch("auth.history.list_scans_for_farmer", return_value=sample_scans),
        ):
            at = AppTest.from_file(APP_PATH, default_timeout=20)
            at.session_state[SESSION_FARMER_KEY] = farmer
            at.run()
            self.assertFalse(at.exception)
            expanders = [e.label for e in at.expander if "Farm Scan Trends" in e.label]
            self.assertEqual(len(expanders), 1)
            metric_labels = {m.label for m in at.metric}
            self.assertIn("Recorded Scans", metric_labels)
            self.assertIn("Latest NDVI", metric_labels)
            self.assertTrue(any("1 of 2 saved parcel(s) scanned" in c.value for c in at.caption))

    def test_whatsapp_brief_and_html_export_render_in_app(self):
        from datetime import date, datetime, timedelta, timezone
        from analysis import AnalysisOutcome, SourceState
        from location import SAMPLE_AREA
        from models import AnalysisRequest, ForecastDay, WeatherResult

        now = datetime(2026, 11, 1, 12, 0, tzinfo=timezone.utc)
        days = tuple(
            ForecastDay(date(2026, 11, 1) + timedelta(days=i), 0.0, 26.0, 3.0)
            for i in range(7)
        )
        req = AnalysisRequest(SAMPLE_AREA, "Wheat", "Vegetative")
        outcome = AnalysisOutcome(
            req,
            SourceState(WeatherResult(SAMPLE_AREA, days, "Asia/Kolkata", now, "https://example.test"), False, None),
            SourceState(None, False, "No scene"),
            (),
            None,
        )
        at = AppTest.from_file(APP_PATH, default_timeout=20)
        at.run()
        at.radio[0].set_value("Use sample preset")
        at.session_state["analysis_request"] = req
        at.session_state["analysis_outcome"] = outcome
        at.run()
        self.assertFalse(at.exception)
        expanders = [e.label for e in at.expander if "WhatsApp" in e.label]
        self.assertEqual(len(expanders), 1)
        code_blocks = [c.value for c in at.code if "CropScope Field Brief" in c.value]
        self.assertEqual(len(code_blocks), 1)
        # Verify Share Setup expander + summary render when a deployment URL is present
        at_share = AppTest.from_file(APP_PATH, default_timeout=20)
        at_share.run()
        at_share.radio[0].set_value("Use sample preset")
        at_share.session_state["analysis_request"] = req
        at_share.session_state["analysis_outcome"] = outcome
        fake_ctx = unittest.mock.Mock(url="https://cropscope.example/app")
        with unittest.mock.patch("streamlit.context", fake_ctx):
            at_share.run()
        self.assertFalse(at_share.exception)
        self.assertTrue(any("Setup included:" in c.value for c in at_share.caption))

    def test_relative_humidity_timeline_renders_when_available(self):
        from datetime import date, datetime, timedelta, timezone
        from analysis import AnalysisOutcome, SourceState
        from location import SAMPLE_AREA
        from models import AnalysisRequest, ForecastDay, WeatherResult

        now = datetime(2026, 11, 1, 12, 0, tzinfo=timezone.utc)
        days = tuple(
            ForecastDay(
                date(2026, 11, 1) + timedelta(days=i), 0.0, 26.0, 3.0,
                min_temp_c=10.0 + i, humidity_mean_pct=70.0 + i * 3,
            )
            for i in range(7)
        )
        req = AnalysisRequest(SAMPLE_AREA, "Wheat", "Vegetative")
        outcome = AnalysisOutcome(
            req,
            SourceState(WeatherResult(SAMPLE_AREA, days, "Asia/Kolkata", now, "https://example.test"), False, None),
            SourceState(None, False, "No scene"),
            (),
            None,
        )
        at = AppTest.from_file(APP_PATH, default_timeout=20)
        at.run()
        at.radio[0].set_value("Use sample preset")
        at.session_state["analysis_request"] = req
        at.session_state["analysis_outcome"] = outcome
        at.run()
        self.assertFalse(at.exception)
        self.assertTrue(any("Relative humidity across the week" in e.label for e in at.expander))
        self.assertTrue(any("Daily temperature swing (day − night)" in e.label for e in at.expander))
        metric_labels = {m.label for m in at.metric}
        self.assertIn("Highest mean humidity", metric_labels)
        self.assertIn("Dates at or above 80%", metric_labels)
        self.assertIn("Largest swing", metric_labels)
        self.assertIn("Mean daily swing", metric_labels)
        self.assertTrue(any("Compare demand across growth stages" in m.value for m in at.markdown))
        self.assertTrue(any("All-clear candidate days" in s.value for s in at.success))

    def test_outside_sentinel2_latitude_warns_before_analysis(self):
        at = AppTest.from_file(APP_PATH, default_timeout=15)
        at.run()
        at.radio[0].set_value("Enter coordinates").run()
        at.radio(key="coord_entry_type").set_value("Four-Corner Boundary (N/S/W/E)").run()
        at.text_input(key="coord_boundary_paste_input").input("84.02, 84.01, 10.0, 10.05").run()
        self.assertFalse(at.exception)
        self.assertTrue(any("56°S–84°N" in w.value for w in at.warning))


if __name__ == "__main__":
    unittest.main()
