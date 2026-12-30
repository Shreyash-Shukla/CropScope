import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from streamlit.testing.v1 import AppTest

from location import SAMPLE_AREA
from models import AnalysisRequest
from sharing import SETUP_KEYS, build_setup_summary, build_setup_url, parse_setup_params, parse_setup_url, setup_params_dict


APP_PATH = str(Path(__file__).resolve().parent.parent / "app.py")


class SharingTests(unittest.TestCase):
    def test_setup_url_roundtrip_contains_inputs_only(self):
        request = AnalysisRequest(SAMPLE_AREA, "Rice / Paddy", "Flowering")
        url = build_setup_url("https://cropscope.example/app?old=1#view", request)
        parts = urlsplit(url)
        self.assertEqual(parts.path, "/app")
        self.assertEqual(parts.fragment, "")
        params = {key: values[-1] for key, values in parse_qs(parts.query).items()}
        self.assertEqual(parse_setup_params(params), request)
        self.assertEqual(parse_setup_url(url), request)
        self.assertEqual(set(setup_params_dict(request).keys()), set(SETUP_KEYS))
        with self.assertRaises(ValueError):
            parse_setup_url("ftp://cropscope.example/app")
        self.assertNotIn("old=1", url)
        self.assertNotIn("weather", url)
        self.assertNotIn("scene", url)
        summary = build_setup_summary(request)
        self.assertIn("Rice / Paddy (Flowering)", summary)

    def test_build_setup_url_rejects_invalid_inputs(self):
        for bad in (
            AnalysisRequest(SAMPLE_AREA, "<bad>", "Vegetative"),
            AnalysisRequest(SAMPLE_AREA, "   ", "Vegetative"),
            AnalysisRequest(SAMPLE_AREA, "Wheat", "InvalidStage"),
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                build_setup_url("https://cropscope.example/app", bad)

    def test_invalid_shared_setup_is_rejected(self):
        url = build_setup_url("http://localhost:8501", AnalysisRequest(SAMPLE_AREA, "Wheat", "Vegetative"))
        good = {key: values[-1] for key, values in parse_qs(urlsplit(url).query).items()}
        cases = [
            {**good, "cs_n": "nan"},
            {**good, "cs_n": good["cs_s"]},
            {**good, "cs_crop": "<script>"},
            {**good, "cs_stage": "Impossible"},
            {key: value for key, value in good.items() if key != "cs_e"},
        ]
        for params in cases:
            with self.subTest(params=params), self.assertRaises(ValueError):
                parse_setup_params(params)

    def test_link_restores_area_and_crop_without_running_analysis(self):
        url = build_setup_url("https://cropscope.example", AnalysisRequest(SAMPLE_AREA, "Wheat", "Vegetative"))
        params = {key: values[-1] for key, values in parse_qs(urlsplit(url).query).items()}
        at = AppTest.from_file(APP_PATH, default_timeout=20)
        at.query_params.update(params)
        at.run()
        self.assertFalse(at.exception)
        self.assertEqual(at.radio(key="location_mode_radio").value, "Enter coordinates")
        self.assertEqual(at.radio(key="coord_entry_type").value, "Four-Corner Boundary (N/S/W/E)")
        self.assertAlmostEqual(at.number_input(key="coord_north").value, SAMPLE_AREA.north)
        self.assertEqual(at.selectbox(key="crop_select").value, "Wheat")
        self.assertEqual(at.selectbox(key="growth_stage_select").value, "Vegetative")
        self.assertNotIn("analysis_outcome", at.session_state)


if __name__ == "__main__":
    unittest.main()
