"""Tests for CropScope authentication and session management.
"""

import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import streamlit as st

from analysis import AnalysisOutcome, SourceState
from auth import (
    SESSION_ACTIVE_CHAT_KEY,
    SESSION_ACTIVE_FIELD_KEY,
    SESSION_FARMER_KEY,
    build_parcel_comparison_rows,
    compute_scan_trend_metrics,
    export_parcel_comparison_csv,
    export_scans_csv,
    summarize_parcel_alerts,
    summarize_parcel_coverage,
    get_active_field,
    get_current_farmer,
    is_authenticated,
    login_farmer,
    logout_farmer,
    record_scan_outcome,
    render_auth_drawer,
    render_auth_header_widget,
    render_farmer_fields_selector,
    render_save_field_widget,
    render_scan_history_timeline,
    set_active_field,
)
from db.connection import init_db
from db.farmers import create_farmer
from db.fields import save_field
from models import AnalysisArea, AnalysisRequest


class TestAuthSession(unittest.TestCase):
    def setUp(self):
        # Clear Streamlit session state keys before each test
        for key in [
            SESSION_FARMER_KEY,
            SESSION_ACTIVE_FIELD_KEY,
            SESSION_ACTIVE_CHAT_KEY,
            "selected_language",
            "language_selector",
            "toggle_farmer_account",
            "_close_auth_drawer",
            "show_auth_panel",
            "farmer_field_selector",
        ]:
            st.session_state.pop(key, None)

    def test_unauthenticated_state(self):
        self.assertFalse(is_authenticated())
        self.assertIsNone(get_current_farmer())
        self.assertIsNone(get_active_field())

    def test_login_and_logout_flow(self):
        farmer_data = {
            "id": "mock-uuid-1234",
            "full_name": "Balwinder Singh",
            "phone_number": "9812345678",
            "preferred_language": "pa",
        }
        login_farmer(farmer_data)
        self.assertTrue(is_authenticated())
        self.assertEqual(get_current_farmer()["full_name"], "Balwinder Singh")
        self.assertEqual(st.session_state.get("selected_language"), "pa")

        # Set active field
        field_data = {"id": "field-1", "name": "Khet 1"}
        set_active_field(field_data)
        self.assertEqual(get_active_field()["id"], "field-1")

        # Logout
        logout_farmer()
        self.assertFalse(is_authenticated())
        self.assertIsNone(get_current_farmer())
        self.assertIsNone(get_active_field())

    def test_set_active_field_none(self):
        set_active_field({"id": "field-2"})
        self.assertIsNotNone(get_active_field())
        set_active_field(None)
        self.assertIsNone(get_active_field())

    def test_drawer_closed_by_default(self):
        render_auth_drawer("en", is_open=False)

    def test_farmer_fields_selector_empty_when_no_fields(self):
        result = render_farmer_fields_selector("non-existent-farmer-id", "en")
        self.assertIsNone(result)

    def test_farmer_fields_selector_with_saved_field(self):
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        try:
            init_db(tmp.name)
            farmer = create_farmer("Harpreet Singh", phone_number="9988776655", mpin="1234", db_path=tmp.name)
            saved_f = save_field(
                farmer_id=farmer["id"],
                name="Main Field",
                bbox=(29.1, 76.8, 29.2, 76.9),
                db_path=tmp.name,
            )
            with patch("auth.fields_ui.list_fields", return_value=[saved_f]):
                res_none = render_farmer_fields_selector(farmer["id"], "en")
                self.assertIsNone(res_none)
        finally:
            if os.path.exists(tmp.name):
                try:
                    os.remove(tmp.name)
                except OSError:
                    pass

    def test_record_scan_outcome_persistence(self):
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        try:
            init_db(tmp.name)
            farmer = create_farmer("Jasbir Kaur", phone_number="9876511111", mpin="1111", db_path=tmp.name)
            req = AnalysisRequest(
                area=AnalysisArea(28.4, 77.1, 28.5, 77.2),
                crop="Wheat",
                growth_stage="Flowering",
            )
            outcome = AnalysisOutcome(
                request=req,
                weather=SourceState(None, False, None),
                satellite=SourceState(None, False, None),
                suggestions=(),
                suggestion_source="Rule-based fallback",
            )
            saved_scan = record_scan_outcome(outcome, farmer_id=farmer["id"], db_path=tmp.name)
            self.assertIsNotNone(saved_scan)
            self.assertEqual(saved_scan["crop_name"], "Wheat")
            self.assertEqual(saved_scan["growth_stage"], "Flowering")
        finally:
            if os.path.exists(tmp.name):
                try:
                    os.remove(tmp.name)
                except OSError:
                    pass

    def test_render_scan_history_timeline_empty(self):
        # Should render empty note without error
        render_scan_history_timeline("non-existent-farmer", current_lang="en")

    def test_auth_header_widget_resets_drawer_when_flagged(self):
        st.session_state["toggle_farmer_account"] = True
        st.session_state["_close_auth_drawer"] = True
        result = render_auth_header_widget("en")
        self.assertNotIn("_close_auth_drawer", st.session_state)
        self.assertFalse(st.session_state.get("toggle_farmer_account"))

    def test_render_auth_drawer_open_logged_in_no_widget_conflict(self):
        farmer_data = {
            "id": "mock-uuid-test",
            "full_name": "Ramesh Kumar",
            "phone_number": "7698335369",
            "preferred_language": "en",
        }
        login_farmer(farmer_data)
        st.session_state["toggle_farmer_account"] = True
        # Calling render_auth_drawer with is_open=True should render cleanly
        render_auth_drawer("en", is_open=True)

    def test_state_and_district_suggestions(self):
        from auth.locations import get_all_states, get_districts_for_state
        states = get_all_states()
        self.assertIn("Punjab", states)
        self.assertIn("Haryana", states)
        self.assertIn("Uttar Pradesh", states)
        
        punjab_districts = get_districts_for_state("Punjab")
        self.assertIn("Ludhiana", punjab_districts)
        self.assertIn("Amritsar", punjab_districts)

        haryana_districts = get_districts_for_state("Haryana")
        self.assertIn("Karnal", haryana_districts)
        self.assertIn("Kurukshetra", haryana_districts)

        self.assertEqual(get_districts_for_state("NonExistentState"), [])

    def test_user_session_isolation_and_cross_user_protection(self):
        from db.chat import create_chat_session, get_chat_history, save_chat_message
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        try:
            init_db(tmp.name)
            # Create two farmers
            farmer_a = create_farmer("Farmer A", phone_number="9111111111", mpin="1111", db_path=tmp.name)
            farmer_b = create_farmer("Farmer B", phone_number="9222222222", mpin="2222", db_path=tmp.name)

            # Farmer A creates a chat session and message
            sess_a = create_chat_session(farmer_a["id"], "A's Private Chat", db_path=tmp.name)
            save_chat_message(sess_a["id"], role="user", content="Secret crop message A", db_path=tmp.name)

            # Farmer A logs in
            login_farmer(farmer_a)
            st.session_state["analysis_outcome"] = "mock_outcome_A"
            st.session_state["active_scan_id"] = "scan_A"
            st.session_state[SESSION_ACTIVE_CHAT_KEY] = sess_a["id"]
            st.session_state["kisan_chat_messages"] = [{"role": "user", "content": "Secret crop message A"}]

            # Farmer A logs out
            logout_farmer()
            self.assertIsNone(get_current_farmer())
            self.assertNotIn("analysis_outcome", st.session_state)
            self.assertNotIn("active_scan_id", st.session_state)
            self.assertNotIn(SESSION_ACTIVE_CHAT_KEY, st.session_state)
            self.assertNotIn("kisan_chat_messages", st.session_state)

            # Farmer B logs in
            login_farmer(farmer_b)
            self.assertEqual(get_current_farmer()["id"], farmer_b["id"])
            self.assertNotIn("analysis_outcome", st.session_state)
            self.assertNotIn("kisan_chat_messages", st.session_state)

            # Farmer B attempts to read Farmer A's chat history
            b_view = get_chat_history(sess_a["id"], farmer_id=farmer_b["id"], db_path=tmp.name)
            self.assertEqual(b_view, [])  # Access denied / isolated

            # Farmer A reading their own chat history succeeds
            a_view = get_chat_history(sess_a["id"], farmer_id=farmer_a["id"], db_path=tmp.name)
            self.assertEqual(len(a_view), 1)
            self.assertEqual(a_view[0]["content"], "Secret crop message A")
        finally:
            try:
                if os.path.exists(tmp.name):
                    os.remove(tmp.name)
            except Exception:
                pass

    def test_scan_trend_metrics_parcel_comparison_and_csv_export(self):
        fields = [
            {
                "id": "f-north",
                "name": "=MaliciousPlot",
                "area_ha": 12.5,
                "area_acres": 30.89,
                "irrigation_source": "Canal",
                "bbox_south": 29.70,
                "bbox_west": 77.00,
                "bbox_north": 29.71,
                "bbox_east": 77.01,
            },
            {
                "id": "f-south",
                "name": "South Plot",
                "area_ha": 8.0,
                "area_acres": 19.77,
                "irrigation_source": "Tube Well",
                "bbox_south": 29.60,
                "bbox_west": 77.00,
                "bbox_north": 29.61,
                "bbox_east": 77.01,
            },
        ]
        scans = [
            {
                "field_id": "f-north",
                "crop_name": "Wheat",
                "growth_stage": "Seedling",
                "bbox_south": 29.70,
                "bbox_west": 77.00,
                "bbox_north": 29.71,
                "bbox_east": 77.01,
                "rain_7d_mm": 0.0,
                "et0_7d_mm": 14.0,
                "net_water_mm": -14.0,
                "water_status": "Deficit",
                "safe_to_spray_48h": True,
                "mean_ndvi": 0.30,
                "mean_savi": 0.25,
                "scanned_at": "2026-11-01T10:00:00+00:00",
            },
            {
                "field_id": "f-north",
                "crop_name": "Wheat",
                "growth_stage": "Vegetative",
                "bbox_south": 29.70,
                "bbox_west": 77.00,
                "bbox_north": 29.71,
                "bbox_east": 77.01,
                "rain_7d_mm": 10.0,
                "et0_7d_mm": 18.0,
                "net_water_mm": -8.0,
                "water_status": "Deficit",
                "safe_to_spray_48h": False,
                "mean_ndvi": 0.52,
                "mean_savi": 0.45,
                "scanned_at": "2026-11-12T10:00:00+00:00",
            },
        ]
        trend = compute_scan_trend_metrics(scans, field_id="f-north")
        self.assertEqual(trend["scan_count"], 2)
        self.assertAlmostEqual(trend["ndvi_delta"], 0.22, places=3)
        self.assertEqual(trend["ndvi_direction"], "Improving")
        self.assertAlmostEqual(trend["savi_delta"], 0.20, places=3)
        self.assertAlmostEqual(trend["net_water_delta"], 6.0, places=2)

        comp = build_parcel_comparison_rows(fields, scans)
        self.assertEqual(len(comp), 2)
        self.assertEqual(comp[0]["Mean NDVI"], 0.52)
        self.assertEqual(comp[0]["48h Spray"], "Hold")
        self.assertEqual(comp[1]["Latest Crop"], "Not scanned")

        csv_out = export_scans_csv(scans, fields_by_id={f["id"]: f for f in fields})
        self.assertIn("scanned_at_utc,field_name,crop_name", csv_out)
        self.assertIn("'=MaliciousPlot", csv_out)
        self.assertIn("Wheat,Vegetative", csv_out)


    def test_export_parcel_comparison_csv_sanitizes_formula_cells(self):
        import csv
        import io
        fields = [
            {"id": "f1", "name": "=North Plot", "area_ha": 10.0, "area_acres": 24.7, "irrigation_source": "Canal",
             "bbox_south": 29.748, "bbox_west": 77.048, "bbox_north": 29.752, "bbox_east": 77.052},
        ]
        scans = [
            {"field_id": "f1", "crop_name": "Wheat", "growth_stage": "Vegetative",
             "mean_ndvi": 0.48, "net_water_mm": -10.5, "safe_to_spray_48h": True, "scanned_at": "2026-11-10T10:00:00+00:00"},
        ]
        rows = list(csv.DictReader(io.StringIO(export_parcel_comparison_csv(fields, scans))))
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0]["Parcel"].startswith("'="))
        self.assertEqual(rows[0]["Latest Crop"], "Wheat")
        self.assertEqual(rows[0]["48h Spray"], "Safe")

    def test_summarize_parcel_coverage_counts_scanned_and_trend_ready(self):
        fields = [
            {"id": "f1", "bbox_south": 29.748, "bbox_west": 77.048, "bbox_north": 29.752, "bbox_east": 77.052},
            {"id": "f2", "bbox_south": 29.700, "bbox_west": 77.000, "bbox_north": 29.710, "bbox_east": 77.010},
            {"id": "f3", "bbox_south": 29.600, "bbox_west": 77.000, "bbox_north": 29.610, "bbox_east": 77.010},
        ]
        scans = [
            {"field_id": "f1", "mean_ndvi": 0.42},
            {"field_id": "f1", "mean_ndvi": 0.55},
            {"field_id": "f2", "mean_ndvi": None},
        ]
        self.assertEqual(summarize_parcel_coverage(fields, scans), {
            "total_parcels": 3,
            "scanned_parcels": 2,
            "unscanned_parcels": 1,
            "trend_ready_parcels": 1,
        })

    def test_summarize_parcel_alerts_flags_decline_deficit_and_gaps(self):
        fields = [
            {"id": "f1", "name": "West", "bbox_south": 29.748, "bbox_west": 77.048, "bbox_north": 29.752, "bbox_east": 77.052},
            {"id": "f2", "name": "East", "bbox_south": 29.700, "bbox_west": 77.000, "bbox_north": 29.710, "bbox_east": 77.010},
            {"id": "f3", "name": "South", "bbox_south": 29.600, "bbox_west": 77.000, "bbox_north": 29.610, "bbox_east": 77.010},
            {"id": "f4", "name": "Healthy", "bbox_south": 29.500, "bbox_west": 77.000, "bbox_north": 29.510, "bbox_east": 77.010},
        ]
        scans = [
            {"field_id": "f1", "mean_ndvi": 0.60, "net_water_mm": -5.0, "scanned_at": "2026-11-01T10:00:00+00:00"},
            {"field_id": "f1", "mean_ndvi": 0.52, "net_water_mm": -18.5, "scanned_at": "2026-11-08T10:00:00+00:00"},
            {"field_id": "f2", "mean_ndvi": None, "net_water_mm": 2.0, "scanned_at": "2026-11-08T10:00:00+00:00"},
            {"field_id": "f4", "mean_ndvi": 0.55, "net_water_mm": 4.0, "scanned_at": "2026-11-08T10:00:00+00:00"},
        ]
        alerts = summarize_parcel_alerts(fields, scans)
        by_name = {a["parcel"]: a["reasons"] for a in alerts}
        self.assertEqual(set(by_name.keys()), {"West", "East", "South"})
        self.assertIn("NDVI declined (-0.080)", by_name["West"])
        self.assertIn("Net water deficit (-18.5 mm)", by_name["West"])
        self.assertEqual(by_name["East"], ["No usable NDVI scan"])
        self.assertEqual(by_name["South"], ["No scans recorded"])

if __name__ == "__main__":
    unittest.main()
