import json
import io
import hashlib
import zipfile
import unittest

from unittest.mock import MagicMock, patch

from location import (
    LocationError,
    SAMPLE_AREA,
    SAMPLE_PRESETS,
    area_from_coordinates,
    area_contains_point,
    area_overlap_ratio,
    areas_overlap,
    area_shape_note,
    area_summary_dict,
    area_to_geojson,
    bearing_deg,
    compass_bearing,
    distance_from_center_km,
    distance_km,
    edge_midpoints,
    format_area_bounds,
    format_dms,
    generate_area_geojson_str,
    get_ip_location,
    import_geojson_rectangle,
    import_kml_rectangle,
    import_bundle_rectangle,
    parse_boundary_string,
    parse_coordinate_string,
    rectangle_corners,
    rectangle_from_geojson,
    search_locations,
    sentinel2_coverage_note,
    validate_point,
    validate_rectangle,
)


class RectangleSelectionTests(unittest.TestCase):
    def test_validate_point_checks_bounds_and_types(self):
        self.assertEqual(validate_point(29.75, 77.05), (29.75, 77.05))
        for lat, lon in ((91.0, 0.0), (0.0, -181.0), (float("nan"), 0.0), (True, 0.0)):
            with self.subTest(lat=lat, lon=lon), self.assertRaises(LocationError):
                validate_point(lat, lon)

    def test_areas_overlap_detects_interior_overlap(self):
        shifted = validate_rectangle(29.750, 77.050, 29.754, 77.054)
        touching = validate_rectangle(29.752, 77.048, 29.756, 77.052)
        far = SAMPLE_PRESETS["Beauce Region, France"]
        self.assertTrue(areas_overlap(SAMPLE_AREA, shifted))
        self.assertEqual(area_overlap_ratio(SAMPLE_AREA, SAMPLE_AREA), 1.0)
        self.assertAlmostEqual(area_overlap_ratio(SAMPLE_AREA, shifted), 1.0 / 7.0, places=3)
        self.assertEqual(area_overlap_ratio(SAMPLE_AREA, far), 0.0)
        self.assertFalse(areas_overlap(SAMPLE_AREA, touching))
        self.assertFalse(areas_overlap(SAMPLE_AREA, far))

    def test_area_contains_point_checks_bounds_and_invalid_values(self):
        self.assertTrue(area_contains_point(SAMPLE_AREA, *SAMPLE_AREA.center))
        self.assertTrue(area_contains_point(SAMPLE_AREA, SAMPLE_AREA.south, SAMPLE_AREA.west))
        self.assertFalse(area_contains_point(SAMPLE_AREA, SAMPLE_AREA.north + 0.01, SAMPLE_AREA.center[1]))
        self.assertFalse(area_contains_point(SAMPLE_AREA, float("nan"), SAMPLE_AREA.center[1]))
        self.assertFalse(area_contains_point(SAMPLE_AREA, True, SAMPLE_AREA.center[1]))

    def test_area_summary_dict_exposes_canonical_metadata(self):
        summary = area_summary_dict(SAMPLE_AREA)
        self.assertEqual(summary["south"], SAMPLE_AREA.south)
        self.assertIn("N", summary["center_dms"])
        self.assertGreater(summary["approx_perimeter_km"], 0)
        self.assertIsNone(summary["shape_note"])
        self.assertIsNone(summary["sentinel2_coverage_note"])

    def test_rectangle_corners_match_bounds(self):
        corners = rectangle_corners(SAMPLE_AREA)
        self.assertEqual(corners["south_west"], (SAMPLE_AREA.south, SAMPLE_AREA.west))
        self.assertEqual(corners["north_east"], (SAMPLE_AREA.north, SAMPLE_AREA.east))
        self.assertEqual(corners["north_west"], (SAMPLE_AREA.north, SAMPLE_AREA.west))
        self.assertEqual(corners["south_east"], (SAMPLE_AREA.south, SAMPLE_AREA.east))

    def test_edge_midpoints_match_rectangle_bounds(self):
        pts = edge_midpoints(SAMPLE_AREA)
        self.assertAlmostEqual(pts["north"][0], SAMPLE_AREA.north, places=6)
        self.assertAlmostEqual(pts["north"][1], SAMPLE_AREA.center[1], places=6)
        self.assertAlmostEqual(pts["south"][0], SAMPLE_AREA.south, places=6)
        self.assertAlmostEqual(pts["south"][1], SAMPLE_AREA.center[1], places=6)
        self.assertAlmostEqual(pts["east"][0], SAMPLE_AREA.center[0], places=6)
        self.assertAlmostEqual(pts["east"][1], SAMPLE_AREA.east, places=6)
        self.assertAlmostEqual(pts["west"][0], SAMPLE_AREA.center[0], places=6)
        self.assertAlmostEqual(pts["west"][1], SAMPLE_AREA.west, places=6)

    def test_bearing_deg_and_compass_bearing(self):
        self.assertEqual(bearing_deg(29.75, 77.05, 29.75, 77.05), 0.0)
        self.assertAlmostEqual(bearing_deg(0.0, 0.0, 1.0, 0.0), 0.0, places=1)
        self.assertAlmostEqual(bearing_deg(0.0, 0.0, 0.0, 1.0), 90.0, places=1)
        self.assertAlmostEqual(bearing_deg(0.0, 0.0, -1.0, 0.0), 180.0, places=1)
        self.assertAlmostEqual(bearing_deg(0.0, 0.0, 0.0, -1.0), 270.0, places=1)
        self.assertEqual(compass_bearing(0.0, 0.0, 1.0, 1.0), "NE")
        self.assertEqual(compass_bearing(0.0, 0.0, -1.0, -1.0), "SW")
        with self.assertRaises(LocationError):
            bearing_deg(float("nan"), 0.0, 0.0, 0.0)
        with self.assertRaises(LocationError):
            bearing_deg(95.0, 0.0, 0.0, 0.0)

    def test_distance_km_and_validation(self):
        self.assertEqual(distance_km(29.75, 77.05, 29.75, 77.05), 0.0)
        self.assertAlmostEqual(distance_km(0.0, 0.0, 1.0, 0.0), 111.195, delta=0.05)
        self.assertGreater(distance_from_center_km(SAMPLE_AREA, SAMPLE_AREA.north, SAMPLE_AREA.east), 0.25)
        with self.assertRaises(LocationError):
            distance_km(float("nan"), 0.0, 0.0, 0.0)
        with self.assertRaises(LocationError):
            distance_km(95.0, 0.0, 0.0, 0.0)

    def test_area_shape_note_flags_elongated_rectangles(self):
        self.assertIsNone(area_shape_note(SAMPLE_AREA))
        strip = validate_rectangle(29.748, 77.048, 29.749, 77.058)
        self.assertGreaterEqual(strip.aspect_ratio, 4.0)
        note = area_shape_note(strip)
        self.assertIsNotNone(note)
        self.assertIn("elongated", note)

    def test_format_dms_handles_hemispheres_and_rollover(self):
        self.assertEqual(format_dms(29.75, 77.05), '29°45\'00.0"N, 77°03\'00.0"E')
        self.assertEqual(format_area_bounds(SAMPLE_AREA), "S 29.7480°, W 77.0480°, N 29.7520°, E 77.0520°")
        self.assertEqual(format_dms(-34.45, -1.5), '34°27\'00.0"S, 1°30\'00.0"W')
        # 1 + 59/60 + 59.9999/3600 rounds cleanly to 2°00'00.0"N
        self.assertEqual(format_dms(1 + 59 / 60 + 59.9999 / 3600, 0.0), '2°00\'00.0"N, 0°00\'00.0"E')

    def test_sentinel2_coverage_note_flags_high_latitudes(self):
        self.assertIsNone(sentinel2_coverage_note(SAMPLE_AREA))
        self.assertIsNone(sentinel2_coverage_note(validate_rectangle(-56.0, 10.0, -55.99, 10.02)))
        self.assertIsNotNone(sentinel2_coverage_note(validate_rectangle(-56.02, 10.0, -55.99, 10.02)))
        self.assertIsNotNone(sentinel2_coverage_note(validate_rectangle(83.99, 10.0, 84.01, 10.05)))

    def test_drawn_rectangle_keeps_its_own_geometry(self):
        drawing = {
            "type": "Feature",
            "geometry": {
                "type": "Polygon",
                "coordinates": [[[2.000, 47.000], [2.004, 47.000], [2.004, 47.004], [2.000, 47.004], [2.000, 47.000]]],
            },
        }
        area = rectangle_from_geojson(drawing)
        self.assertAlmostEqual(area.center[0], 47.002)
        self.assertAlmostEqual(area.center[1], 2.002)
        self.assertAlmostEqual(area.area_km2, 0.135, delta=0.01)
        self.assertAlmostEqual(area.area_ha, 13.5, delta=1.0)
        self.assertAlmostEqual(area.area_acres, 33.3, delta=2.5)
        self.assertAlmostEqual(area.width_km, 0.303, delta=0.01)
        self.assertAlmostEqual(area.height_km, 0.445, delta=0.01)
        self.assertAlmostEqual(area.perimeter_km, 1.496, delta=0.02)
        feature = area_to_geojson(area)
        self.assertAlmostEqual(feature["properties"]["approx_perimeter_km"], area.perimeter_km, places=2)
        self.assertAlmostEqual(feature["properties"]["aspect_ratio"], area.aspect_ratio, places=2)
        self.assertIn("N", feature["properties"]["center_dms"])
        self.assertIn("ha", area.formatted_area())
        self.assertIn("ac", area.formatted_area())
        self.assertIn("km²", area.formatted_area())

    def test_invalid_extents_and_sizes_are_rejected(self):
        invalid = [
            (47.004, 2.000, 47.000, 2.004),  # inverted latitudes
            (47.000, 2.004, 47.004, 2.000),  # inverted longitudes
            (47.000, 2.000, 47.00001, 2.00001),  # too small
            (47.000, 2.000, 48.000, 3.000),  # too large
            (0.000, 179.990, 0.004, -179.990),  # crosses the map boundary
        ]
        for coordinates in invalid:
            with self.subTest(coordinates=coordinates), self.assertRaises(LocationError):
                validate_rectangle(*coordinates)

    def test_non_rectangle_geojson_is_rejected(self):
        drawing = {
            "type": "Feature",
            "geometry": {
                "type": "Polygon",
                "coordinates": [[[2.000, 47.000], [2.004, 47.000], [2.003, 47.004], [2.000, 47.004], [2.000, 47.000]]],
            },
        }
        with self.assertRaises(LocationError):
            rectangle_from_geojson(drawing)


    def test_sample_presets_are_valid(self):
        self.assertGreaterEqual(len(SAMPLE_PRESETS), 3)
        for name, preset in SAMPLE_PRESETS.items():
            validated = validate_rectangle(preset.south, preset.west, preset.north, preset.east)
            self.assertEqual(validated, preset)

    def test_area_to_geojson_and_roundtrip(self):
        feat = area_to_geojson(SAMPLE_AREA, "Test Field")
        self.assertEqual(feat["type"], "Feature")
        self.assertEqual(feat["geometry"]["type"], "Polygon")
        self.assertEqual(feat["properties"]["name"], "Test Field")
        self.assertIn("area_ha", feat["properties"])
        self.assertIn("approx_width_km", feat["properties"])
        self.assertIn("approx_height_km", feat["properties"])
        self.assertIn("bounds", feat["properties"])

        # Validate roundtrip back into rectangle_from_geojson
        reconstructed = rectangle_from_geojson(feat)
        self.assertAlmostEqual(reconstructed.south, SAMPLE_AREA.south, places=5)
        self.assertAlmostEqual(reconstructed.west, SAMPLE_AREA.west, places=5)
        self.assertAlmostEqual(reconstructed.north, SAMPLE_AREA.north, places=5)
        self.assertAlmostEqual(reconstructed.east, SAMPLE_AREA.east, places=5)

        # Validate string serialization
        json_str = generate_area_geojson_str(SAMPLE_AREA)
        loaded = json.loads(json_str)
        self.assertEqual(loaded["type"], "Feature")

    def test_geojson_upload_accepts_one_rectangle_with_optional_points(self):
        boundary = area_to_geojson(SAMPLE_AREA)
        self.assertEqual(import_geojson_rectangle(json.dumps(boundary).encode()), SAMPLE_AREA)
        collection = {"type": "FeatureCollection", "features": [
            boundary,
            {"type": "Feature", "geometry": {"type": "Point", "coordinates": [77.05, 29.75]}},
        ]}
        self.assertEqual(import_geojson_rectangle(json.dumps(collection).encode()), SAMPLE_AREA)
        for invalid in (
            b"not json", b"\xff", b" " * 1_000_001,
            json.dumps({"type": "FeatureCollection", "features": [boundary, boundary]}).encode(),
            json.dumps({"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [
                boundary["geometry"]["coordinates"][0], boundary["geometry"]["coordinates"][0],
            ]}}).encode(),
        ):
            with self.subTest(invalid=invalid[:50]), self.assertRaises(LocationError):
                import_geojson_rectangle(invalid)

    def test_kml_upload_accepts_one_rectangle_with_optional_point(self):
        ring = "77.048,29.748,0 77.052,29.748,0 77.052,29.752,0 77.048,29.752,0 77.048,29.748,0"
        polygon = f"<Placemark><Polygon><outerBoundaryIs><LinearRing><coordinates>{ring}</coordinates></LinearRing></outerBoundaryIs></Polygon></Placemark>"
        document = f'<kml xmlns="http://www.opengis.net/kml/2.2"><Document>{polygon}<Placemark><Point><coordinates>77.05,29.75</coordinates></Point></Placemark></Document></kml>'
        self.assertEqual(import_kml_rectangle(document.encode()), SAMPLE_AREA)
        for invalid in (
            b"not xml", b" " * 1_000_001, b"<other/>",
            f"<kml>{polygon}{polygon}</kml>".encode(),
            f"<kml>{polygon.replace('</Polygon>', '<innerBoundaryIs/></Polygon>')}</kml>".encode(),
            f"<kml>{polygon.replace('77.052,29.752,0', '77.051,29.752,0')}</kml>".encode(),
            b'<!DOCTYPE kml [<!ENTITY x "bad">]><kml/>',
        ):
            with self.subTest(invalid=invalid[:50]), self.assertRaises(LocationError):
                import_kml_rectangle(invalid)

    def test_bundle_upload_restores_only_manifested_rectangle(self):
        boundary = generate_area_geojson_str(SAMPLE_AREA)
        def make_bundle(files):
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w") as archive:
                for name, content in files:
                    archive.writestr(name, content)
            return buffer.getvalue()
        valid = make_bundle([
            ("manifest.json", json.dumps({"files": ["boundary.geojson", "advisory.json"]})),
            ("boundary.geojson", boundary),
            ("advisory.json", '{"weather": "old observation"}'),
        ])
        self.assertEqual(import_bundle_rectangle(valid), SAMPLE_AREA)
        hashed_manifest = {"files": ["boundary.geojson"], "sha256": {
            "boundary.geojson": hashlib.sha256(boundary.encode()).hexdigest(),
        }}
        hashed = make_bundle([("manifest.json", json.dumps(hashed_manifest)), ("boundary.geojson", boundary)])
        self.assertEqual(import_bundle_rectangle(hashed), SAMPLE_AREA)
        tampered = make_bundle([("manifest.json", json.dumps(hashed_manifest)),
                               ("boundary.geojson", generate_area_geojson_str(SAMPLE_PRESETS["Beauce Region, France"]))])
        for invalid in (
            b"not a zip", b" " * 25_000_001,
            make_bundle([("boundary.geojson", boundary)]),
            make_bundle([("manifest.json", "{}"), ("boundary.geojson", boundary)]),
            make_bundle([("manifest.json", json.dumps({"files": ["boundary.geojson"]})),
                         ("boundary.geojson", boundary), ("boundary.geojson", boundary)]),
            tampered,
        ):
            with self.subTest(invalid=invalid[:30]), self.assertRaises(LocationError):
                import_bundle_rectangle(invalid)

    def test_area_from_coordinates_creates_valid_rectangle(self):
        area = area_from_coordinates(29.750, 77.050, side_km=0.5)
        self.assertAlmostEqual(area.center[0], 29.750, places=3)
        self.assertAlmostEqual(area.center[1], 77.050, places=3)
        self.assertGreaterEqual(area.area_km2, 0.20)
        self.assertLessEqual(area.area_km2, 0.30)

    def test_area_from_coordinates_invalid_inputs(self):
        with self.assertRaises(LocationError):
            area_from_coordinates(95.0, 77.0)  # Latitude out of bounds
        with self.assertRaises(LocationError):
            area_from_coordinates(29.0, 195.0)  # Longitude out of bounds
        with self.assertRaises(LocationError):
            area_from_coordinates(29.0, 77.0, side_km=10.0)  # Side too large

    def test_parse_coordinate_string_formats(self):
        # Standard decimal degrees
        lat, lon = parse_coordinate_string("29.7495, 77.0502")
        self.assertAlmostEqual(lat, 29.7495)
        self.assertAlmostEqual(lon, 77.0502)

        # Space separated
        lat, lon = parse_coordinate_string("48.25 1.70")
        self.assertAlmostEqual(lat, 48.25)
        self.assertAlmostEqual(lon, 1.70)

        # Cardinal directions with degree signs
        lat, lon = parse_coordinate_string("34.45 S, 146.05 E")
        self.assertAlmostEqual(lat, -34.45)
        self.assertAlmostEqual(lon, 146.05)

        lat, lon = parse_coordinate_string("48.25° N, 1.70° W")
        self.assertAlmostEqual(lat, 48.25)
        self.assertAlmostEqual(lon, -1.70)

        # Invalid formats
        with self.assertRaises(LocationError):
            parse_coordinate_string("invalid coordinates")
        with self.assertRaises(LocationError):
            parse_coordinate_string("100.0, 50.0")

    def test_parse_boundary_string_formats(self):
        # Labeled formats
        n, s, w, e = parse_boundary_string("North: 29.752, South: 29.748, West: 77.048, East: 77.052")
        self.assertAlmostEqual(n, 29.752)
        self.assertAlmostEqual(s, 29.748)
        self.assertAlmostEqual(w, 77.048)
        self.assertAlmostEqual(e, 77.052)

        n, s, w, e = parse_boundary_string("29.752 N, 29.748 S, 77.048 W, 77.052 E")
        self.assertAlmostEqual(n, 29.752)
        self.assertAlmostEqual(s, 29.748)
        self.assertAlmostEqual(w, 77.048)
        self.assertAlmostEqual(e, 77.052)

        # UI order: North, South, West, East
        n, s, w, e = parse_boundary_string("29.752, 29.748, 77.048, 77.052")
        self.assertAlmostEqual(n, 29.752)
        self.assertAlmostEqual(s, 29.748)
        self.assertAlmostEqual(w, 77.048)
        self.assertAlmostEqual(e, 77.052)

        # Leaflet bbox: South, West, North, East
        n, s, w, e = parse_boundary_string("29.748, 77.048, 29.752, 77.052")
        self.assertAlmostEqual(n, 29.752)
        self.assertAlmostEqual(s, 29.748)
        self.assertAlmostEqual(w, 77.048)
        self.assertAlmostEqual(e, 77.052)

        # Polygon coordinates
        poly_str = "[[77.048, 29.748], [77.052, 29.748], [77.052, 29.752], [77.048, 29.752]]"
        n, s, w, e = parse_boundary_string(poly_str)
        self.assertAlmostEqual(n, 29.752)
        self.assertAlmostEqual(s, 29.748)
        self.assertAlmostEqual(w, 77.048)
        self.assertAlmostEqual(e, 77.052)

        # Invalid formats and out of bounds
        with self.assertRaises(LocationError):
            parse_boundary_string("")
        with self.assertRaises(LocationError):
            parse_boundary_string("29.752, 77.048")
        with self.assertRaises(LocationError):
            parse_boundary_string("195.0, 29.748, 77.048, 77.052")

    @patch("urllib.request.urlopen")
    def test_get_ip_location_success(self, mock_urlopen):
        mock_response = MagicMock()
        mock_response.read.return_value = json.dumps({
            "status": "success",
            "lat": 28.6139,
            "lon": 77.2090,
            "city": "New Delhi",
            "regionName": "Delhi",
            "country": "India"
        }).encode("utf-8")
        mock_response.__enter__.return_value = mock_response
        mock_urlopen.return_value = mock_response

        lat, lon, label = get_ip_location()
        self.assertAlmostEqual(lat, 28.6139)
        self.assertAlmostEqual(lon, 77.2090)
        self.assertIn("New Delhi", label)

    @patch("urllib.request.urlopen")
    def test_get_ip_location_with_client_ip(self, mock_urlopen):
        mock_response = MagicMock()
        mock_response.read.return_value = json.dumps({
            "status": "success",
            "lat": 30.9010,
            "lon": 75.8573,
            "city": "Ludhiana",
            "regionName": "Punjab",
            "country": "India"
        }).encode("utf-8")
        mock_response.__enter__.return_value = mock_response
        mock_urlopen.return_value = mock_response

        lat, lon, label = get_ip_location(ip="103.21.244.2")
        self.assertAlmostEqual(lat, 30.9010)
        self.assertAlmostEqual(lon, 75.8573)
        self.assertIn("Ludhiana", label)
        # Check that the request was made to the IP-specific URL
        call_args = mock_urlopen.call_args[0][0]
        self.assertIn("103.21.244.2", call_args.full_url)

    @patch("urllib.request.urlopen")
    def test_get_ip_location_failure(self, mock_urlopen):
        from urllib.error import URLError
        mock_urlopen.side_effect = URLError("Network unreachable")
        with self.assertRaises(LocationError):
            get_ip_location()

    @patch("urllib.request.urlopen")
    def test_search_locations_success(self, mock_urlopen):
        mock_response = MagicMock()
        mock_response.read.return_value = json.dumps({
            "results": [
                {
                    "name": "Karnal",
                    "latitude": 29.69,
                    "longitude": 76.98,
                    "admin1": "Haryana",
                    "country": "India"
                }
            ]
        }).encode("utf-8")
        mock_response.__enter__.return_value = mock_response
        mock_urlopen.return_value = mock_response

        results = search_locations("Karnal")
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["name"], "Karnal")
        self.assertAlmostEqual(results[0]["latitude"], 29.69)
        self.assertIn("Haryana", results[0]["label"])

    def test_search_locations_empty_query(self):
        self.assertEqual(search_locations(""), [])
        self.assertEqual(search_locations("   "), [])

    def test_non_finite_coordinates_are_rejected(self):
        for bad in (float("nan"), float("inf"), float("-inf"), True):
            with self.subTest(bad=bad), self.assertRaises(LocationError):
                validate_rectangle(bad, 77.0, 29.8, 77.1)

    def test_unclosed_geojson_ring_is_rejected(self):
        drawing = {
            "type": "Feature",
            "geometry": {
                "type": "Polygon",
                "coordinates": [[[2.000, 47.000], [2.004, 47.000], [2.004, 47.004], [2.000, 47.004], [2.001, 47.000]]],
            },
        }
        with self.assertRaises(LocationError):
            rectangle_from_geojson(drawing)


if __name__ == "__main__":
    unittest.main()
