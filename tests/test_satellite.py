import io
import json
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

import numpy as np
from PIL import Image

from location import validate_rectangle
from satellite import (
    compare_quadrant_ndvi,
    excluded_scouting_quadrants,
    quadrant_spread_summary,
    rank_scouting_quadrants,
    BandWindow,
    NoSceneError,
    _fetch_thumbnail,
    _ndvi,
    _ndvi_png,
    _preview_png,
    _read_true_color,
    _savi,
    _true_color_png,
    active_vegetation_pct,
    canopy_cover_summary,
    compute_canopy_zones,
    dominant_canopy_zone,
    compute_spatial_scouting_metrics,
    fetch_satellite,
    ndvi_band_label,
    ndvi_skew_note,
    ndvi_variability_note,
    observation_coverage,
    pixel_grid_summary,
    scene_age_days,
    scene_is_aged,
    sun_elevation_note,
    valid_area_ha,
    search_scenes,
    summarize_scouting_hotspot,
)


class SatelliteTests(unittest.TestCase):
    def test_dominant_canopy_zone_picks_largest_valid_tier(self):
        self.assertEqual(dominant_canopy_zone({"Dense": 12.0, "Moderate": 48.5, "Sparse": 39.5}), ("Moderate", 48.5))
        self.assertEqual(canopy_cover_summary({"Dense": 12.0, "Moderate": 48.5, "Sparse": 39.5}), {
            "active_pct": 60.5, "dominant_tier": "Moderate", "dominant_pct": 48.5, "tier_count": 3,
        })
        self.assertIsNone(canopy_cover_summary(None))
        self.assertIsNone(dominant_canopy_zone(None))
        self.assertIsNone(dominant_canopy_zone({}))
        self.assertIsNone(dominant_canopy_zone({"Dense": True, "Moderate": float("nan")}))

    def test_ndvi_band_label_classifies_all_bands(self):
        self.assertEqual(ndvi_band_label(-0.1), "Water / negative")
        self.assertEqual(ndvi_band_label(0.10), "Bare soil / non-vegetated")
        self.assertEqual(ndvi_band_label(0.28), "Sparse / emerging")
        self.assertEqual(ndvi_band_label(0.50), "Moderate canopy")
        self.assertEqual(ndvi_band_label(0.75), "Dense canopy")
        self.assertIsNone(ndvi_band_label(None))
        self.assertIsNone(ndvi_band_label(1.2))
        self.assertIsNone(ndvi_band_label(True))

    def test_active_vegetation_pct_sums_dense_and_moderate(self):
        self.assertEqual(active_vegetation_pct({"Dense": 30.2, "Moderate": 40.3, "Sparse": 29.5}), 70.5)
        self.assertEqual(active_vegetation_pct({"Dense": 60.0, "Moderate": 50.0}), 100.0)
        self.assertIsNone(active_vegetation_pct(None))
        self.assertIsNone(active_vegetation_pct({"Dense": 20.0}))
        self.assertIsNone(active_vegetation_pct({"Dense": True, "Moderate": 20.0}))

    def test_sun_elevation_note_classifies_illumination_bands(self):
        self.assertIn("Low sun angle", sun_elevation_note(18.5))
        self.assertIn("Moderate sun angle", sun_elevation_note(30.0))
        self.assertIn("High sun angle", sun_elevation_note(52.0))
        self.assertIsNone(sun_elevation_note(None))
        self.assertIsNone(sun_elevation_note(float("nan")))
        self.assertIsNone(sun_elevation_note(True))

    def test_scene_age_days_handles_future_and_naive_timestamps(self):
        from models import SatelliteResult
        area = validate_rectangle(29.748, 77.048, 29.752, 77.052)
        sat = SatelliteResult(
            area, "scene-age", datetime(2026, 11, 1, 10, 0), 5.0,
            "https://example.test", datetime(2026, 11, 1, 12, 0),
            None, None, None, 0.5, 0.5, 90.0, None, 10, 10,
        )
        self.assertEqual(scene_age_days(sat, as_of=datetime(2026, 11, 8, 9, 0, tzinfo=timezone.utc)), 7)
        self.assertEqual(scene_age_days(sat, as_of=datetime(2026, 10, 30, 9, 0, tzinfo=timezone.utc)), 0)
        self.assertEqual(observation_coverage(sat, as_of=datetime(2026, 11, 8, 9, 0, tzinfo=timezone.utc)).scene_age_days, 7)
        self.assertFalse(scene_is_aged(sat, max_days=14, as_of=datetime(2026, 11, 15, 9, 0, tzinfo=timezone.utc)))
        self.assertTrue(scene_is_aged(sat, max_days=14, as_of=datetime(2026, 11, 16, 9, 0, tzinfo=timezone.utc)))
        self.assertAlmostEqual(valid_area_ha(sat), area.area_ha * 0.9, places=4)

    def test_ndvi_variability_note_classifies_spread_bands(self):
        self.assertIn("Low NDVI variability", ndvi_variability_note(0.05))
        self.assertIn("Moderate NDVI variability", ndvi_variability_note(0.11))
        self.assertIn("High NDVI variability", ndvi_variability_note(0.22))
        self.assertIsNone(ndvi_variability_note(None))
        self.assertIsNone(ndvi_variability_note(-0.01))
        self.assertIsNone(ndvi_variability_note(float("nan")))
        self.assertIsNone(ndvi_variability_note(True))

    def test_ndvi_skew_note_detects_negative_positive_and_balanced_gaps(self):
        neg = ndvi_skew_note(0.42, 0.50)
        self.assertIsNotNone(neg)
        self.assertEqual(neg[0], -0.08)
        self.assertIn("lower than median", neg[1])
        pos = ndvi_skew_note(0.58, 0.50)
        self.assertIsNotNone(pos)
        self.assertEqual(pos[0], 0.08)
        self.assertIn("higher than median", pos[1])
        bal = ndvi_skew_note(0.50, 0.48)
        self.assertIsNotNone(bal)
        self.assertEqual(bal[0], 0.02)
        self.assertIn("closely aligned", bal[1])
        self.assertIsNone(ndvi_skew_note(None, 0.5))
        self.assertIsNone(ndvi_skew_note(0.5, float("nan")))
        self.assertIsNone(ndvi_skew_note(True, 0.5))

    def test_scouting_rank_skips_low_coverage_quadrants(self):
        stats = {
            "North-West": {"mean_ndvi": 0.46, "low_vigor_pct": 20.0, "valid_pct": 90.0},
            "South-East": {"mean_ndvi": 0.20, "low_vigor_pct": 80.0, "valid_pct": 5.0},
            "North-East": {"mean_ndvi": 0.33, "low_vigor_pct": 45.0, "valid_pct": 50.0},
        }
        ranked = rank_scouting_quadrants(stats)
        self.assertEqual([row["quadrant"] for row in ranked], ["North-East", "North-West"])
        self.assertEqual([row["rank"] for row in ranked], [1, 2])
        self.assertEqual(excluded_scouting_quadrants(stats), [{"quadrant": "South-East", "valid_pct": 5.0}])
        self.assertEqual(quadrant_spread_summary(stats), ("North-East", "North-West", 0.13))
        self.assertIsNone(quadrant_spread_summary({"North-West": stats["North-West"]}))
        self.assertIn("North-East", summarize_scouting_hotspot(stats, 60.0))
        comparison = compare_quadrant_ndvi(stats, 0.52)
        self.assertEqual([row["delta_vs_field_ndvi"] for row in comparison], [-0.19, -0.06])
        self.assertEqual([row["quadrant"] for row in comparison], ["North-East", "North-West"])
        self.assertIsNone(compare_quadrant_ndvi(stats, None)[0]["delta_vs_field_ndvi"])

    def test_observation_coverage_uses_selected_area_and_acquisition_date(self):
        from models import SatelliteResult
        area = validate_rectangle(47.000, 2.000, 47.004, 2.004)
        result = SatelliteResult(area, "scene-1", datetime(2026, 10, 25, tzinfo=timezone.utc),
                                 80.0, "https://example.test", self.now, b"", b"", b"ndvi",
                                 0.4, 0.4, 75.0, None, 10, 10)
        coverage = observation_coverage(result, as_of=self.now)
        self.assertAlmostEqual(coverage.usable_area_ha, area.area_ha * 0.75)
        self.assertAlmostEqual(coverage.masked_area_ha, area.area_ha * 0.25)
        self.assertEqual(coverage.scene_age_days, 5)
        grid = pixel_grid_summary(result)
        self.assertIsNotNone(grid)
        self.assertEqual(grid.total_pixels, 100)
        self.assertEqual(grid.usable_pixels_approx, 75)
        self.assertEqual(grid.masked_pixels_approx, 25)
        self.assertGreater(grid.pixel_width_m, 0)
        self.assertGreater(grid.pixel_height_m, 0)
        self.assertIsNone(pixel_grid_summary(SatelliteResult(
            area, "empty", datetime(2026, 10, 25, tzinfo=timezone.utc),
            0.0, "https://example.test", self.now, b"", b"", None,
            None, None, 0.0, "No pixels", 0, 0,
        )))

    def setUp(self):
        self.area = validate_rectangle(47.000, 2.000, 47.004, 2.004)
        self.now = datetime(2026, 10, 30, 12, tzinfo=timezone.utc)

    def item(self, scene_id, date, cloud):
        return {
            "id": scene_id,
            "collection": "sentinel-2-c1-l2a",
            "properties": {"datetime": date, "eo:cloud_cover": cloud},
            "assets": {
                "red": {"href": f"https://example.test/{scene_id}/B04.tif", "raster:bands": [{"scale": 0.0001, "offset": -0.1}]},
                "nir": {"href": f"https://example.test/{scene_id}/B08.tif", "raster:bands": [{"scale": 0.0001, "offset": -0.1}]},
                "scl": {"href": f"https://example.test/{scene_id}/SCL.tif"},
            },
        }

    def test_search_uses_whole_rectangle_and_prefers_suitable_scene(self):
        cloudy = self.item("cloudy", "2026-10-29T10:00:00Z", 88)
        clear = self.item("clear", "2026-10-25T10:00:00Z", 1)
        response = io.BytesIO(json.dumps({"features": [cloudy, clear]}).encode())
        with patch("satellite.urlopen", return_value=response) as open_url:
            found = search_scenes(self.area, now=self.now)
        query = json.loads(open_url.call_args.args[0].data)
        self.assertEqual(query["bbox"], [2.0, 47.0, 2.004, 47.004])
        self.assertEqual(query["collections"], ["sentinel-2-c1-l2a"])
        self.assertEqual([item["id"] for item in found], ["clear"])

    def test_missing_scenes_and_outside_coverage_are_honest(self):
        with patch("satellite.search_scenes", return_value=[]):
            with self.assertRaisesRegex(NoSceneError, "No recent"):
                fetch_satellite(self.area)
        polar = validate_rectangle(84.4, 2.0, 84.404, 2.02)
        with self.assertRaisesRegex(NoSceneError, "outside Sentinel-2"):
            fetch_satellite(polar)

    def test_failed_first_scene_tries_next_without_changing_area(self):
        first = self.item("partial", "2026-10-29T10:00:00Z", 1)
        second = self.item("complete", "2026-10-25T10:00:00Z", 2)
        pixels = np.ma.array([[1500, 2000], [2500, 3000]])
        red = BandWindow(pixels, None, None)
        classes = np.ma.array([[4, 5], [4, 5]])
        with patch("satellite.search_scenes", return_value=[first, second]), patch(
            "satellite._read_band", side_effect=[NoSceneError("partial"), red]
        ) as read_band, patch("satellite._read_aligned_band", side_effect=[pixels, classes]):
            result = fetch_satellite(self.area)
        self.assertEqual(result.scene_id, "complete")
        self.assertEqual(result.area, self.area)
        self.assertEqual(read_band.call_args.args[1], self.area)
        self.assertEqual(result.width, 2)
        self.assertEqual(result.valid_pixel_percent, 100)
        self.assertIsNotNone(result.ndvi_png)

    def test_scale_offset_mask_and_zero_denominator(self):
        red = np.ma.array([[2000, 2000, 1000, 2000, 2000]], mask=[[False, False, False, True, False]])
        nir = np.ma.array([[4000, 4000, 1000, 4000, 500]])
        scl = np.ma.array([[4, 9, 4, 4, 5]])
        result = _ndvi(red, nir, scl, (0.0001, -0.1), (0.0001, -0.1))
        self.assertAlmostEqual(result[0, 0], 0.5)
        self.assertEqual(result.count(), 1)

    def test_all_cloudy_scene_returns_quality_message(self):
        item = self.item("cloudy-here", "2026-10-25T10:00:00Z", 2)
        pixels = np.ma.array([[1500, 2000], [2500, 3000]])
        red = BandWindow(pixels, None, None)
        classes = np.ma.array([[8, 9], [3, 10]])
        with patch("satellite.search_scenes", return_value=[item]), patch(
            "satellite._read_band", return_value=red
        ), patch("satellite._read_aligned_band", side_effect=[pixels, classes]):
            result = fetch_satellite(self.area)
        self.assertEqual(result.valid_pixel_percent, 0)
        self.assertIsNone(result.mean_ndvi)
        self.assertIsNone(result.ndvi_png)
        self.assertIn("Too few clear", result.quality_message)

    def test_cloudy_first_scene_tries_clearer_candidate(self):
        first = self.item("cloudy-here", "2026-10-29T10:00:00Z", 1)
        second = self.item("clear-here", "2026-10-25T10:00:00Z", 2)
        pixels = np.ma.array([[1500, 2000], [2500, 3000]])
        red = BandWindow(pixels, None, None)
        cloudy = np.ma.array([[8, 9], [3, 10]])
        clear = np.ma.array([[4, 5], [4, 5]])
        with patch("satellite.search_scenes", return_value=[first, second]), patch(
            "satellite._read_band", return_value=red
        ) as read_band, patch("satellite._read_aligned_band", side_effect=[pixels, cloudy, pixels, clear]):
            result = fetch_satellite(self.area)
        self.assertEqual(result.scene_id, "clear-here")
        self.assertEqual(result.valid_pixel_percent, 100)
        self.assertEqual(read_band.call_count, 2)

    def test_preview_preserves_nodata_transparency(self):
        pixels = np.ma.array([[10, 20], [30, 40]], mask=[[False, True], [False, False]])
        png = _preview_png(pixels)
        image = Image.open(io.BytesIO(png))
        self.assertEqual(image.mode, "LA")
        self.assertEqual(image.getpixel((1, 0))[1], 0)
        self.assertEqual(image.getpixel((0, 0))[1], 255)


    def test_savi_and_canopy_zones(self):
        red = np.ma.array([[1000, 2000], [1500, 1000]])
        nir = np.ma.array([[3000, 2500], [2500, 1100]])
        scl = np.ma.array([[4, 4], [5, 5]])
        scale = (0.0001, 0.0)

        savi = _savi(red, nir, scl, scale, scale, l_factor=0.5)
        self.assertEqual(savi.shape, (2, 2))
        self.assertTrue(np.all(np.isfinite(savi.compressed())))

        ndvi_mock = np.ma.array([0.75, 0.45, 0.25, 0.10, -0.20])
        zones = compute_canopy_zones(ndvi_mock)
        self.assertEqual(zones["Dense Canopy (>0.60)"], 20.0)
        self.assertEqual(zones["Moderate Canopy (0.35-0.60)"], 20.0)
        self.assertEqual(zones["Sparse / Emerging (0.20-0.35)"], 20.0)
        self.assertEqual(zones["Bare Soil / Non-Vegetated (0.00-0.20)"], 20.0)
        self.assertEqual(zones["Water / Negative Index (<0.00)"], 20.0)

    def test_ndvi_png_colormaps(self):
        ndvi_mock = np.ma.array([[0.5, -0.2], [0.8, 0.1]])
        for cmap in ("agronomic", "viridis", "rdylgn"):
            png = _ndvi_png(ndvi_mock, colormap=cmap)
            img = Image.open(io.BytesIO(png))
            self.assertEqual(img.mode, "RGBA")
            self.assertEqual(img.size, (2, 2))

    def test_true_color_png_valid_and_transparency(self):
        rgb_data = np.ma.array([
            [[100, 150], [200, 250]],  # Red
            [[50, 75], [100, 125]],    # Green
            [[25, 35], [45, 55]],      # Blue
        ], dtype=np.uint8)
        rgb_data.mask = np.zeros(rgb_data.shape, dtype=bool)
        rgb_data.mask[:, 0, 1] = True  # Mask upper-right pixel

        png = _true_color_png(rgb_data)
        img = Image.open(io.BytesIO(png))
        self.assertEqual(img.mode, "RGBA")
        self.assertEqual(img.size, (2, 2))
        # Top-left pixel should be fully opaque
        self.assertEqual(img.getpixel((0, 0))[3], 255)
        self.assertEqual(img.getpixel((0, 0))[:3], (100, 50, 25))
        # Top-right pixel was masked, so alpha should be 0
        self.assertEqual(img.getpixel((1, 0))[3], 0)

    def test_fetch_thumbnail_success_and_error(self):
        with patch("satellite.urlopen", return_value=io.BytesIO(b"fake_jpeg_data")):
            data = _fetch_thumbnail("https://example.test/thumb.jpg")
            self.assertEqual(data, b"fake_jpeg_data")

        with patch("satellite.urlopen", side_effect=OSError("network down")):
            data = _fetch_thumbnail("https://example.test/thumb.jpg")
            self.assertIsNone(data)

    def test_fetch_satellite_with_true_color_and_telemetry(self):
        scene_item = self.item("with-tci", "2026-10-25T10:00:00Z", 2)
        scene_item["properties"]["platform"] = "sentinel-2a"
        scene_item["properties"]["view:sun_elevation"] = 42.5
        scene_item["properties"]["view:sun_azimuth"] = 160.2
        scene_item["properties"]["grid:code"] = "MGRS-43RFN"
        scene_item["assets"]["visual"] = {"href": "https://example.test/TCI.tif"}
        scene_item["assets"]["thumbnail"] = {"href": "https://example.test/L2A_PVI.jpg"}

        red_pixels = np.ma.array([[1500, 2000], [2500, 3000]])
        red_bw = BandWindow(red_pixels, None, None)
        classes = np.ma.array([[4, 5], [4, 5]])
        tci_pixels = np.ma.zeros((3, 2, 2), dtype=np.uint8)

        with patch("satellite.search_scenes", return_value=[scene_item]), \
             patch("satellite._read_band", return_value=red_bw), \
             patch("satellite._read_aligned_band", side_effect=[red_pixels, classes]), \
             patch("satellite._read_true_color", return_value=tci_pixels), \
             patch("satellite._fetch_thumbnail", return_value=b"thumb_bytes"):
            result = fetch_satellite(self.area)

        self.assertEqual(result.scene_id, "with-tci")
        self.assertIsNotNone(result.true_color_png)
        self.assertEqual(result.platform, "Sentinel-2A")
        self.assertEqual(result.sun_elevation, 42.5)
        self.assertEqual(result.sun_azimuth, 160.2)
        self.assertEqual(result.mgrs_tile, "MGRS-43RFN")
        self.assertEqual(result.scene_thumbnail_png, b"thumb_bytes")
        self.assertEqual(result.scene_thumbnail_url, "https://example.test/L2A_PVI.jpg")

    def test_fetch_satellite_graceful_when_visual_fails(self):
        scene_item = self.item("tci-fails", "2026-10-25T10:00:00Z", 2)
        scene_item["assets"]["visual"] = {"href": "https://example.test/TCI.tif"}

        red_pixels = np.ma.array([[1500, 2000], [2500, 3000]])
        red_bw = BandWindow(red_pixels, None, None)
        classes = np.ma.array([[4, 5], [4, 5]])

        with patch("satellite.search_scenes", return_value=[scene_item]), \
             patch("satellite._read_band", return_value=red_bw), \
             patch("satellite._read_aligned_band", side_effect=[red_pixels, classes]), \
             patch("satellite._read_true_color", side_effect=OSError("failed to fetch TCI")):
            result = fetch_satellite(self.area)

        # NDVI should still succeed even if visual failed
        self.assertEqual(result.scene_id, "tci-fails")
        self.assertIsNone(result.true_color_png)
        self.assertIsNotNone(result.ndvi_png)
        self.assertIsNotNone(result.ndvi_viridis_png)
        self.assertIsNotNone(result.uniformity_score_pct)
        self.assertIsNotNone(result.quadrant_stats)

    def test_spatial_scouting_metrics_and_hotspot_summary(self):
        # 4x4 grid: NW, NE, SW high NDVI (~0.70); SE low NDVI (~0.15)
        ndvi_grid = np.ma.array([
            [0.72, 0.70, 0.68, 0.71],
            [0.69, 0.71, 0.70, 0.69],
            [0.68, 0.70, 0.15, 0.12],
            [0.71, 0.69, 0.18, 0.15],
        ], dtype=np.float32)
        std_val, uniformity, quadrants = compute_spatial_scouting_metrics(ndvi_grid)
        self.assertIsNotNone(std_val)
        self.assertIsNotNone(uniformity)
        self.assertLess(uniformity, 70.0)
        self.assertIsNotNone(quadrants)
        self.assertAlmostEqual(quadrants["South-East"]["mean_ndvi"], 0.15, places=2)
        self.assertEqual(quadrants["South-East"]["low_vigor_pct"], 100.0)
        hotspot = summarize_scouting_hotspot(quadrants, uniformity)
        self.assertIn("South-East", hotspot)


if __name__ == "__main__":
    unittest.main()
