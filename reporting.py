"""Field advisory report export generator for CropScope."""

import base64
import csv
import hashlib
import html
import io
import json
import math
import zipfile
from xml.etree import ElementTree as ET
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

from agronomy import (
    all_clear_operation_days,
    best_spray_dates,
    compute_agro_climatic_summary,
    compute_crop_water_plan,
    crop_etc_summary,
    crop_stage_water_comparison,
    cumulative_gdd_base10,
    daily_water_rates,
    deficit_severity_tier,
    diurnal_temp_range_outlook,
    evaluate_operational_windows,
    evaluate_operation_day,
    evaporative_demand_tier,
    frost_days,
    gdd_summary,
    generate_weather_alerts,
    get_growth_stage_guidance,
    heat_days,
    heavy_rain_days,
    humid_days,
    humidity_outlook,
    humidity_range_summary,
    longest_low_rain_run,
    longest_crop_deficit_run,
    largest_daily_crop_gap,
    rain_chance_outlook,
    rain_coverage_pct,
    rain_days_summary,
    thermal_risk_summary,
    water_balance_extremes,
    weekly_temp_summary,
    wind_drift_outlook,
    wind_direction_on_calm_days,
    wind_speed_summary,
    windy_days,
    summarize_canopy_health,
)
from analysis import AnalysisOutcome, outcome_headline, source_alignment_warnings, suggestion_evidence_summary
from location import (
    area_shape_note,
    area_to_geojson,
    bearing_deg,
    compass_bearing,
    distance_from_center_km,
    format_area_bounds,
    format_dms,
    generate_area_geojson_str,
    sentinel2_coverage_note,
)
from models import SatelliteResult, WeatherResult
from recommendations import priority_label
from satellite import (
    active_vegetation_pct,
    canopy_cover_summary,
    compare_quadrant_ndvi,
    dominant_canopy_zone,
    excluded_scouting_quadrants,
    ndvi_band_label,
    ndvi_skew_note,
    ndvi_variability_note,
    pixel_grid_summary,
    quadrant_spread_summary,
    rank_scouting_quadrants,
    scene_age_days,
    scene_is_aged,
    summarize_scouting_hotspot,
    sun_elevation_note,
    valid_area_ha,
)
from weather import (
    daylight_label,
    forecast_is_stale,
    highest_et0_day,
    mean_daylight_seconds,
    optional_data_coverage,
    sunrise_sunset_range,
    wettest_day,
    wind_beaufort_label,
    wind_compass,
    wind_direction_summary,
    windiest_day,
)


def scouting_waypoints(result: SatelliteResult) -> list[dict]:
    """Return quadrant-center navigation cues for quadrants with usable NDVI."""
    stats = result.quadrant_stats
    if not isinstance(stats, dict):
        return []
    area = result.area
    mid_lat = (area.south + area.north) / 2
    mid_lon = (area.west + area.east) / 2
    centers = {
        "North-West": ((mid_lat + area.north) / 2, (area.west + mid_lon) / 2),
        "North-East": ((mid_lat + area.north) / 2, (mid_lon + area.east) / 2),
        "South-West": ((area.south + mid_lat) / 2, (area.west + mid_lon) / 2),
        "South-East": ((area.south + mid_lat) / 2, (mid_lon + area.east) / 2),
    }
    waypoints = []
    for name, (lat, lon) in centers.items():
        values = stats.get(name)
        if not isinstance(values, dict):
            continue
        try:
            mean_ndvi = float(values["mean_ndvi"])
            low_vigor_pct = float(values["low_vigor_pct"])
            valid_pct = float(values["valid_pct"])
        except (KeyError, TypeError, ValueError):
            continue
        if not (math.isfinite(mean_ndvi) and -1 <= mean_ndvi <= 1
                and math.isfinite(low_vigor_pct) and 0 <= low_vigor_pct <= 100
                and math.isfinite(valid_pct) and 0 < valid_pct <= 100):
            continue
        waypoints.append({
            "quadrant": name,
            "latitude": round(lat, 6),
            "longitude": round(lon, 6),
            "mean_ndvi": round(mean_ndvi, 3),
            "low_vigor_pct": round(low_vigor_pct, 1),
            "valid_pct": round(valid_pct, 1),
            "distance_from_center_m": round(distance_from_center_km(area, lat, lon) * 1000.0),
            "bearing_from_center_deg": bearing_deg(area.center[0], area.center[1], lat, lon),
            "compass_from_center": compass_bearing(area.center[0], area.center[1], lat, lon),
        })
    return waypoints


def generate_scouting_waypoints_geojson(result: SatelliteResult) -> str | None:
    """Export the field rectangle and quadrant centers with observation provenance."""
    waypoints = scouting_waypoints(result)
    if not waypoints:
        return None
    features = [area_to_geojson(result.area, "CropScope analysis rectangle")]
    for point in waypoints:
        features.append({
            "type": "Feature",
            "geometry": {
                "type": "Point",
                "coordinates": [point["longitude"], point["latitude"]],
            },
            "properties": {
                "name": f"{point['quadrant']} quadrant center",
                "quadrant": point["quadrant"],
                "mean_ndvi": point["mean_ndvi"],
                "low_vigor_pct": point["low_vigor_pct"],
                "valid_pixel_pct": point["valid_pct"],
                "distance_from_center_m": point["distance_from_center_m"],
                "bearing_from_center_deg": point["bearing_from_center_deg"],
                "compass_from_center": point["compass_from_center"],
                "scene_id": result.scene_id,
                "acquired_at_utc": result.acquired_at_utc.isoformat(),
                "description": "Navigation cue at quadrant center; not the location of a verified stressed plant.",
            },
        })
    return json.dumps({"type": "FeatureCollection", "features": features}, ensure_ascii=False, indent=2) + "\n"


def generate_scouting_waypoints_gpx(result: SatelliteResult) -> str | None:
    """Export sufficiently clear quadrant centers as GPX 1.1 waypoints."""
    points = {point["quadrant"]: point for point in scouting_waypoints(result)}
    ranked = [row for row in rank_scouting_quadrants(result.quadrant_stats)
              if row["quadrant"] in points]
    if not ranked:
        return None
    namespace = "http://www.topografix.com/GPX/1/1"
    ET.register_namespace("", namespace)
    tag = lambda name: f"{{{namespace}}}{name}"
    root = ET.Element(tag("gpx"), {"version": "1.1", "creator": "CropScope"})
    metadata = ET.SubElement(root, tag("metadata"))
    ET.SubElement(metadata, tag("name")).text = "CropScope quadrant scouting waypoints"
    ET.SubElement(metadata, tag("desc")).text = (
        "Quadrant-center navigation cues from a dated satellite scene; "
        "not verified stressed-plant locations or a route."
    )
    for rank, row in enumerate(ranked, 1):
        point = points[row["quadrant"]]
        marker = ET.SubElement(root, tag("wpt"), {
            "lat": f"{point['latitude']:.6f}", "lon": f"{point['longitude']:.6f}",
        })
        ET.SubElement(marker, tag("name")).text = f"{rank}. {row['quadrant']} center"
        ET.SubElement(marker, tag("desc")).text = (
            f"Approx. {point['distance_from_center_m']} m {point['compass_from_center']} "
            f"({point['bearing_from_center_deg']:.1f}°) from center; "
            f"Mean NDVI {row['mean_ndvi']:.3f}; {row['low_vigor_pct']:.1f}% sparse/bare; "
            f"{row['valid_pct']:.1f}% usable pixels. Scene {result.scene_id}; "
            f"acquired {result.acquired_at_utc.isoformat()}. "
            "Inspect the surrounding quadrant on site."
        )
        ET.SubElement(marker, tag("src")).text = "CropScope Sentinel-2 quadrant summary"
    return ET.tostring(root, encoding="unicode", xml_declaration=True) + "\n"


def generate_scouting_field_card(
    result: SatelliteResult,
    notes: dict[str, str] | None = None,
    visited: set[str] | None = None,
) -> str | None:
    """Make a printable inspection card for ranked quadrant centers."""
    points = {point["quadrant"]: point for point in scouting_waypoints(result)}
    ranked = [row for row in compare_quadrant_ndvi(result.quadrant_stats, result.mean_ndvi)
              if row["quadrant"] in points]
    if not ranked:
        return None
    area = result.area
    scene_id = html.escape(result.scene_id).replace("|", "\\|")
    lines = [
        "# CropScope scouting field card", "",
        f"- **Scene:** {scene_id} ({result.scene_cloud_percent:.1f}% scene cloud · {result.valid_pixel_percent:.1f}% usable pixels in rectangle)",
        f"- **Acquired (UTC):** {result.acquired_at_utc.isoformat()}",
        f"- **Fetched (UTC):** {result.fetched_at_utc.isoformat()}",
        f"- **Analysis rectangle bounds:** south {area.south:.6f}°, west {area.west:.6f}°, north {area.north:.6f}°, east {area.east:.6f}°",
        "- **Scouting rule:** lower mean NDVI first; only quadrants with at least 10% usable pixels",
    ]
    spread = quadrant_spread_summary(result.quadrant_stats)
    if spread is not None:
        lines.append(f"- **Eligible quadrant spread:** {spread[2]:.3f} NDVI (lowest {spread[0]} vs highest {spread[1]})")
    skew = ndvi_skew_note(result.mean_ndvi, result.median_ndvi)
    if skew is not None:
        lines.append(f"- **Mean − median NDVI skew:** {skew[0]:+.3f} — {skew[1]}")
    var_note = ndvi_variability_note(getattr(result, "ndvi_std", None))
    if var_note:
        lines.append(f"- **NDVI variability:** {var_note}")
    lines.extend([
        "",
        "| Order | Quadrant center | Latitude | Longitude | From center | Mean NDVI | Vs whole area | Usable pixels |",
        "| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ])
    for order, row in enumerate(ranked, 1):
        point = points[row["quadrant"]]
        delta = f"{row['delta_vs_field_ndvi']:+.3f}" if row["delta_vs_field_ndvi"] is not None else "—"
        lines.append(
            f"| {order} | {row['quadrant']} | {point['latitude']:.6f} | {point['longitude']:.6f} | "
            f"~{point['distance_from_center_m']} m {point['compass_from_center']} ({point['bearing_from_center_deg']:.0f}°) | "
            f"{row['mean_ndvi']:.3f} | {delta} | {row['valid_pct']:.1f}% |"
        )
    lines.extend((
        "", "## On-site observations", "",
        "Visit date and time: ____________________", "",
    ))
    excluded = excluded_scouting_quadrants(result.quadrant_stats)
    if excluded:
        labels = ", ".join(
            f"{item['quadrant']} ({item['valid_pct']:.1f}% usable)" if item["valid_pct"] is not None else f"{item['quadrant']} (coverage unavailable)"
            for item in excluded
        )
        lines.extend((f"- **Excluded from ranking (<10% usable pixels):** {labels}", ""))
    completed = set(visited or ()) & {row["quadrant"] for row in ranked}
    lines.extend((f"**Visit progress (user-marked):** {len(completed)} of {len(ranked)} quadrants", ""))
    for order, row in enumerate(ranked, 1):
        lines.extend((
            f"### {order}. {row['quadrant']}", "",
            f"- [{'x' if row['quadrant'] in completed else ' '}] Visited on site (user-marked; confirm this is crop land and inspect the surrounding quadrant).",
            "- Visible condition / photo reference: ________________________________________",
            "- Follow-up needed: _________________________________________________________",
            "",
        ))
        raw_note = notes.get(row["quadrant"]) if isinstance(notes, dict) else None
        if isinstance(raw_note, str) and raw_note.strip():
            lines.append("**User-entered visit note (unverified):**")
            lines.extend(f"> {html.escape(line)}" for line in raw_note.strip()[:500].splitlines())
            lines.append("")
    lines.extend((
        "---", "",
        "Quadrant centers are navigation cues, not verified stressed-plant locations. NDVI shows greenness and cannot diagnose a cause. Confirm conditions on site.",
        "",
    ))
    return "\n".join(lines)


def generate_remaining_stops_text(
    result: SatelliteResult,
    visited: set[str] | None = None,
) -> str | None:
    """Format a compact copyable list of eligible quadrants not yet marked visited."""
    points = {point["quadrant"]: point for point in scouting_waypoints(result)}
    ranked = [row for row in compare_quadrant_ndvi(result.quadrant_stats, result.mean_ndvi)
              if row["quadrant"] in points]
    if not ranked:
        return None
    completed = set(visited or ()) & {row["quadrant"] for row in ranked}
    remaining = [(order, row) for order, row in enumerate(ranked, 1) if row["quadrant"] not in completed]
    if not remaining:
        return (
            f"All {len(ranked)} eligible quadrants are marked visited (user-marked). "
            f"Scene {result.scene_id} ({result.acquired_at_utc.date().isoformat()})."
        )
    lines = [
        f"CropScope remaining scouting stops ({len(remaining)} of {len(ranked)})",
        f"Scene: {result.scene_id} · Acquired {result.acquired_at_utc.date().isoformat()}",
    ]
    for order, row in remaining:
        point = points[row["quadrant"]]
        lines.append(
            f"{order}. {row['quadrant']}: {point['latitude']:.6f}, {point['longitude']:.6f} "
            f"(≈{point['distance_from_center_m']} m {point['compass_from_center']} from center · "
            f"mean NDVI {row['mean_ndvi']:.3f}, {row['valid_pct']:.0f}% clear)"
        )
    lines.append("Navigation cues only; verify crop conditions on site.")
    return "\n".join(lines)


def generate_scouting_field_card_html(
    result: SatelliteResult,
    notes: dict[str, str] | None = None,
    visited: set[str] | None = None,
) -> str | None:
    """Make a self-contained print-ready card for the eligible scouting stops."""
    points = {point["quadrant"]: point for point in scouting_waypoints(result)}
    ranked = [row for row in compare_quadrant_ndvi(result.quadrant_stats, result.mean_ndvi)
              if row["quadrant"] in points]
    if not ranked:
        return None
    completed = set(visited or ()) & {row["quadrant"] for row in ranked}
    excluded = excluded_scouting_quadrants(result.quadrant_stats)
    excluded_html = ""
    if excluded:
        labels = ", ".join(
            f"{html.escape(str(item['quadrant']))} ({item['valid_pct']:.1f}% usable)" if item["valid_pct"] is not None else f"{html.escape(str(item['quadrant']))} (coverage unavailable)"
            for item in excluded
        )
        excluded_html = f"<p><strong>Excluded from ranking (&lt;10% usable pixels):</strong> {labels}</p>\n"
    table_rows = []
    observation_cards = []
    for priority, row in enumerate(ranked, 1):
        point = points[row["quadrant"]]
        quadrant = html.escape(row["quadrant"])
        delta = f"{row['delta_vs_field_ndvi']:+.3f}" if row["delta_vs_field_ndvi"] is not None else "—"
        table_rows.append(
            f"<tr><td>{priority}</td><td>{quadrant}</td><td>{point['latitude']:.6f}, {point['longitude']:.6f}</td>"
            f"<td>~{point['distance_from_center_m']} m {html.escape(point['compass_from_center'])} ({point['bearing_from_center_deg']:.0f}°)</td>"
            f"<td>{row['mean_ndvi']:.3f}</td><td>{delta}</td><td>{row['valid_pct']:.1f}%</td></tr>"
        )
        raw_note = notes.get(row["quadrant"]) if isinstance(notes, dict) else None
        note_html = (
            f"<p class='user-note'><strong>User-entered note (unverified):</strong><br>{html.escape(raw_note.strip()[:500]).replace(chr(10), '<br>')}</p>"
            if isinstance(raw_note, str) and raw_note.strip() else ""
        )
        status = "☑ Visited on site (user-marked)" if row["quadrant"] in completed else "☐ Not marked visited"
        observation_cards.append(
            f"<section class='stop'><h2>{priority}. {quadrant}</h2><p>{status}</p>"
            "<p>Visible condition / photo reference: ________________________________________</p>"
            "<p>Follow-up needed: _________________________________________________________</p>"
            f"{note_html}</section>"
        )
    area = result.area
    spread = quadrant_spread_summary(result.quadrant_stats)
    spread_html = (
        f"<p><strong>Eligible quadrant spread:</strong> {spread[2]:.3f} NDVI (lowest {html.escape(spread[0])} vs highest {html.escape(spread[1])}).</p>\n"
        if spread is not None else ""
    )
    skew = ndvi_skew_note(result.mean_ndvi, result.median_ndvi)
    if skew is not None:
        spread_html += f"<p><strong>Mean − median NDVI skew:</strong> {skew[0]:+.3f} — {html.escape(skew[1])}</p>\n"
    var_note = ndvi_variability_note(getattr(result, "ndvi_std", None))
    if var_note:
        spread_html += f"<p><strong>NDVI variability:</strong> {html.escape(var_note)}</p>\n"
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>CropScope scouting field card</title>
<style>
body {{ max-width: 900px; margin: 32px auto; padding: 0 24px; color: #1c2722; background: #fff; font: 15px/1.5 system-ui, sans-serif; }}
h1 {{ margin-bottom: 4px; }} h2 {{ font-size: 18px; margin: 0 0 8px; }}
.eyebrow {{ color: #b44b20; font-size: 12px; font-weight: 700; letter-spacing: .1em; text-transform: uppercase; }}
.meta {{ color: #46544b; }} table {{ width: 100%; border-collapse: collapse; margin: 22px 0; font-size: 13px; }}
th, td {{ border-bottom: 1px solid #cbd6cb; padding: 9px 7px; text-align: left; }} th {{ background: #ecf3ec; }}
.stop {{ border: 1px solid #cbd6cb; border-left: 4px solid #c65b25; padding: 14px 18px; margin: 14px 0; break-inside: avoid; }}
.user-note {{ background: #f6f4ed; padding: 9px; }} .caution {{ border-top: 1px solid #cbd6cb; padding-top: 12px; color: #46544b; }}
button {{ background: #c65b25; border: 0; color: white; padding: 9px 14px; cursor: pointer; }}
@media print {{ body {{ margin: 0; max-width: none; }} button {{ display: none; }} }}
</style></head><body>
<div class="eyebrow">CropScope · Field handoff</div><h1>Scouting field card</h1>
<p class="meta">Scene {html.escape(result.scene_id)} ({result.scene_cloud_percent:.1f}% scene cloud · {result.valid_pixel_percent:.1f}% usable pixels) · acquired {result.acquired_at_utc.isoformat()} UTC · fetched {result.fetched_at_utc.isoformat()} UTC<br>
Analysis rectangle: south {area.south:.6f}°, west {area.west:.6f}°, north {area.north:.6f}°, east {area.east:.6f}°</p>
<button onclick="window.print()">Print / Save PDF</button>
<p><strong>Suggested order:</strong> lower mean NDVI first among quadrants with at least 10% usable pixels.
<strong>Visit progress:</strong> {len(completed)} of {len(ranked)} user-marked visited.</p>
{spread_html}{excluded_html}<table><thead><tr><th>Order</th><th>Quadrant</th><th>Center (lat, lon)</th><th>From center</th><th>Mean NDVI</th><th>Vs whole area</th><th>Usable</th></tr></thead>
<tbody>{''.join(table_rows)}</tbody></table>
<p>Visit date and time: ____________________</p>{''.join(observation_cards)}
<p class="caution">Quadrant centers are navigation cues, not verified stressed-plant locations. NDVI shows greenness and cannot diagnose a cause. Confirm conditions on site.</p>
</body></html>\n"""


def generate_quadrant_csv(result: SatelliteResult) -> str | None:
    """Export adequately observed quadrant summaries with scene provenance."""
    points = {point["quadrant"]: point for point in scouting_waypoints(result)}
    ranked = [row for row in compare_quadrant_ndvi(result.quadrant_stats, result.mean_ndvi)
              if row["quadrant"] in points]
    if not ranked:
        return None
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow((
        "priority", "quadrant", "center_latitude", "center_longitude", "distance_from_center_m",
        "bearing_from_center_deg", "compass_from_center",
        "mean_ndvi", "delta_vs_field_mean_ndvi", "low_vigor_pct", "usable_pixel_pct",
        "scene_id", "scene_cloud_pct", "scene_usable_pixel_pct", "scene_valid_area_ha",
        "scene_age_days", "acquired_at_utc", "fetched_at_utc",
        "area_south", "area_west", "area_north", "area_east",
    ))
    area = result.area
    valid_ha = round(valid_area_ha(result), 3)
    age_days = scene_age_days(result)
    for priority, row in enumerate(ranked, 1):
        point = points[row["quadrant"]]
        writer.writerow(tuple(_csv_cell(value) for value in (
            priority, row["quadrant"], point["latitude"], point["longitude"], point["distance_from_center_m"],
            point["bearing_from_center_deg"], point["compass_from_center"],
            row["mean_ndvi"], row["delta_vs_field_ndvi"], row["low_vigor_pct"], row["valid_pct"],
            result.scene_id, result.scene_cloud_percent, result.valid_pixel_percent, valid_ha, age_days,
            result.acquired_at_utc.isoformat(), result.fetched_at_utc.isoformat(),
            area.south, area.west, area.north, area.east,
        )))
    return output.getvalue()


def generate_field_kml(outcome: AnalysisOutcome) -> str:
    """Export the analysis rectangle and any valid scouting centers as KML 2.2."""
    namespace = "http://www.opengis.net/kml/2.2"
    ET.register_namespace("", namespace)
    tag = lambda name: f"{{{namespace}}}{name}"
    root = ET.Element(tag("kml"))
    document = ET.SubElement(root, tag("Document"))
    ET.SubElement(document, tag("name")).text = "CropScope field plan"
    area = outcome.request.area
    boundary = ET.SubElement(document, tag("Placemark"))
    ET.SubElement(boundary, tag("name")).text = f"{outcome.request.crop} analysis rectangle"
    ET.SubElement(boundary, tag("description")).text = (
        f"Approximate user-selected analysis area ({area.formatted_area()}, "
        f"approx. span {area.width_km:.3f} km E-W x {area.height_km:.3f} km N-S, "
        f"perimeter {area.perimeter_km:.3f} km, center {format_dms(*area.center)}); "
        "not a surveyed field boundary."
    )
    polygon = ET.SubElement(boundary, tag("Polygon"))
    ring = ET.SubElement(ET.SubElement(polygon, tag("outerBoundaryIs")), tag("LinearRing"))
    corners = (
        (area.west, area.south), (area.east, area.south),
        (area.east, area.north), (area.west, area.north),
        (area.west, area.south),
    )
    ET.SubElement(ring, tag("coordinates")).text = " ".join(
        f"{longitude:.6f},{latitude:.6f},0" for longitude, latitude in corners
    )
    satellite = outcome.satellite.result
    if isinstance(satellite, SatelliteResult):
        ranks = {row["quadrant"]: row["rank"] for row in rank_scouting_quadrants(satellite.quadrant_stats)}
        for point in scouting_waypoints(satellite):
            marker = ET.SubElement(document, tag("Placemark"))
            q_name = point["quadrant"]
            rank_label = f"Priority {ranks[q_name]} · " if q_name in ranks else "Unranked · "
            ET.SubElement(marker, tag("name")).text = f"{rank_label}{q_name} center"
            ET.SubElement(marker, tag("description")).text = (
                f"Approx. {point['distance_from_center_m']} m {point['compass_from_center']} "
                f"({point['bearing_from_center_deg']:.1f}°) from center; "
                f"Mean NDVI {point['mean_ndvi']:.3f}; sparse/bare {point['low_vigor_pct']:.1f}%; "
                f"usable pixels {point['valid_pct']:.1f}%. Scene {satellite.scene_id}; "
                f"acquired {satellite.acquired_at_utc.isoformat()}. "
                "Navigation cue only; inspect the surrounding area on site."
            )
            marker_point = ET.SubElement(marker, tag("Point"))
            ET.SubElement(marker_point, tag("coordinates")).text = (
                f"{point['longitude']:.6f},{point['latitude']:.6f},0"
            )
    return ET.tostring(root, encoding="unicode", xml_declaration=True) + "\n"


def _csv_cell(value: object) -> object:
    """Keep text from being interpreted as a formula when a CSV is opened."""
    if isinstance(value, str) and value.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + value
    return value


def generate_forecast_csv(outcome: AnalysisOutcome) -> str | None:
    """Export the displayed seven-day forecast with its original source context."""
    weather = outcome.weather.result
    if not isinstance(weather, WeatherResult):
        return None
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow((
        "date_local", "rain_mm", "rain_probability_pct", "max_temp_c",
        "min_temp_c", "diurnal_temp_range_c",
        "heat_warning_ge_35c", "extreme_heat_ge_38c",
        "cold_advisory_le_5c", "frost_hazard_le_2c",
        "wind_speed_max_kmh", "wind_beaufort",
        "wind_direction_deg", "wind_direction_compass", "humidity_mean_pct",
        "sunrise_local", "sunset_local", "daylight_seconds", "daylight_hhmm", "et0_mm",
        "net_p_minus_et0_mm", "daily_gdd_base10_c_day", "cumulative_gdd_base10_c_day",
        "forecast_timezone", "fetched_at_utc",
        "source_url", "saved_result", "area_south", "area_west",
        "area_north", "area_east",
    ))
    area = outcome.request.area
    gdd_curve = cumulative_gdd_base10(weather)
    for index, day in enumerate(weather.days):
        diurnal_range = (
            round(day.max_temp_c - day.min_temp_c, 1)
            if day.min_temp_c is not None else None
        )
        heat_warning = day.max_temp_c >= 35.0
        extreme_heat = day.max_temp_c >= 38.0
        cold_advisory = day.min_temp_c <= 5.0 if day.min_temp_c is not None else None
        frost_hazard = day.min_temp_c <= 2.0 if day.min_temp_c is not None else None
        beaufort = wind_beaufort_label(day.wind_speed_max_kmh) if day.wind_speed_max_kmh is not None else None
        compass = wind_compass(day.wind_direction_deg) if day.wind_direction_deg is not None else None
        daily_gdd = (
            round(max(0.0, (day.max_temp_c + day.min_temp_c) / 2.0 - 10.0), 1)
            if day.min_temp_c is not None else None
        )
        writer.writerow(tuple(_csv_cell(value) for value in (
            day.day.isoformat(), day.rain_mm, day.rain_probability_pct,
            day.max_temp_c, day.min_temp_c, diurnal_range,
            heat_warning, extreme_heat, cold_advisory, frost_hazard,
            day.wind_speed_max_kmh, beaufort,
            day.wind_direction_deg, compass,
            day.humidity_mean_pct, day.sunrise_local, day.sunset_local,
            day.daylight_seconds, daylight_label(day.daylight_seconds) if day.daylight_seconds is not None else None,
            day.et0_mm, round(day.rain_mm - day.et0_mm, 2),
            daily_gdd, gdd_curve[index] if gdd_curve is not None else None,
            weather.timezone, weather.fetched_at_utc.isoformat(),
            weather.source_url, outcome.weather.cached, area.south, area.west,
            area.north, area.east,
        )))
    return output.getvalue()


def generate_crop_water_csv(outcome: AnalysisOutcome) -> str | None:
    """Export daily crop demand and balance with Kc and forecast provenance."""
    weather = outcome.weather.result
    if not isinstance(weather, WeatherResult):
        return None
    plan = compute_crop_water_plan(weather, outcome.request.crop, outcome.request.growth_stage)
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow((
        "date_local", "rain_mm", "et0_mm", "crop_etc_mm", "rain_minus_etc_mm",
        "day_deficit_m3", "field_area_ha",
        "cumulative_rain_mm", "cumulative_etc_mm", "cumulative_balance_mm",
        "crop", "growth_stage", "kc", "kc_source", "forecast_timezone",
        "fetched_at_utc", "source_url", "saved_result",
    ))
    for day in plan.days:
        day_deficit_m3 = round(max(0.0, day.etc_mm - day.rain_mm) * plan.field_area_ha * 10.0, 1)
        writer.writerow(tuple(_csv_cell(value) for value in (
            day.day.isoformat(), day.rain_mm, day.et0_mm, day.etc_mm,
            day.crop_balance_mm, day_deficit_m3, plan.field_area_ha,
            day.cumulative_rain_mm, day.cumulative_etc_mm,
            day.cumulative_balance_mm, plan.crop, plan.growth_stage, plan.kc,
            plan.kc_source, weather.timezone, weather.fetched_at_utc.isoformat(),
            weather.source_url, outcome.weather.cached,
        )))
    return output.getvalue()


def generate_crop_stage_csv(outcome: AnalysisOutcome) -> str | None:
    """Export 7-day FAO-56 crop water demand sensitivity across canonical growth stages."""
    weather = outcome.weather.result
    if not isinstance(weather, WeatherResult):
        return None
    plans = crop_stage_water_comparison(weather, outcome.request.crop)
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow((
        "crop", "growth_stage", "selected_stage", "kc", "kc_source",
        "total_rain_mm", "total_et0_mm", "total_etc_mm", "daily_etc_mm_day",
        "rain_coverage_pct", "rain_minus_etc_mm",
        "estimated_deficit_mm", "deficit_m3", "deficit_liters_per_acre",
        "forecast_timezone", "fetched_at_utc", "source_url", "saved_result",
    ))
    for plan in plans:
        daily_etc = round(plan.total_etc_mm / len(plan.days), 2) if plan.days else None
        writer.writerow(tuple(_csv_cell(value) for value in (
            plan.crop, plan.growth_stage, plan.growth_stage == outcome.request.growth_stage,
            plan.kc, plan.kc_source, plan.total_rain_mm, plan.total_et0_mm,
            plan.total_etc_mm, daily_etc, rain_coverage_pct(plan),
            plan.crop_net_balance_mm, plan.estimated_deficit_mm,
            plan.deficit_m3, plan.deficit_liters_per_acre,
            weather.timezone, weather.fetched_at_utc.isoformat(),
            weather.source_url, outcome.weather.cached,
        )))
    return output.getvalue()


def generate_operations_csv(outcome: AnalysisOutcome) -> str | None:
    """Export the same dated operation candidates shown in the planner."""
    weather = outcome.weather.result
    if not isinstance(weather, WeatherResult):
        return None
    windows = evaluate_operational_windows(weather)
    summary = compute_agro_climatic_summary(weather)
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow((
        "date_local", "machinery_candidate", "spraying_candidate", "scouting_candidate",
        "machinery_reason", "spraying_reason", "scouting_reason",
        "fieldwork_window", "forecast_reason", "rain_mm", "rain_probability_pct",
        "min_temp_c", "max_temp_c", "humidity_mean_pct",
        "wind_speed_max_kmh", "forecast_timezone", "fetched_at_utc", "source_url",
        "saved_result", "planning_only",
    ))
    for day, source_day in zip(summary.days, weather.days):
        detail = evaluate_operation_day(source_day)
        writer.writerow(tuple(_csv_cell(value) for value in (
            day.day.isoformat(), day.day in windows.machinery_accessible_days,
            day.day in windows.spraying_favorable_days,
            day.day in windows.scouting_recommended_days,
            detail.machinery_reason, detail.spraying_reason, detail.scouting_reason,
            day.suitability, day.reason,
            day.rain_mm, day.rain_probability_pct, day.min_temp_c, day.max_temp_c,
            day.humidity_mean_pct, day.wind_speed_max_kmh, weather.timezone,
            weather.fetched_at_utc.isoformat(), weather.source_url,
            outcome.weather.cached, True,
        )))
    return output.getvalue()


def _ical_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("\n", "\\n").replace(",", "\\,").replace(";", "\\;")


def _ical_fold(line: str) -> str:
    """Fold an iCalendar content line at 75 UTF-8 octets."""
    pieces: list[str] = []
    current = ""
    byte_count = 0
    for char in line:
        size = len(char.encode("utf-8"))
        if byte_count + size > 75:
            pieces.append(current)
            current = " "
            byte_count = 1
        current += char
        byte_count += size
    pieces.append(current)
    return "\r\n".join(pieces)


def generate_fieldwork_calendar(outcome: AnalysisOutcome) -> str | None:
    """Create dated, all-day planning cues from the current forecast."""
    weather = outcome.weather.result
    if not isinstance(weather, WeatherResult):
        return None
    windows = evaluate_operational_windows(weather)
    stamp = weather.fetched_at_utc.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//CropScope//Fieldwork Planner//EN",
        "CALSCALE:GREGORIAN", "METHOD:PUBLISH",
        f"X-CROPSCOPE-SAVED:{'true' if outcome.weather.cached else 'false'}",
        f"X-CROPSCOPE-SOURCE-TZ:{_ical_escape(weather.timezone)}",
        f"X-CROPSCOPE-FETCHED-UTC:{stamp}",
    ]
    top_spray = best_spray_dates(weather)
    if top_spray:
        lines.append(f"X-CROPSCOPE-BEST-SPRAY-DATES:{','.join(d.isoformat() for d in top_spray)}")
    area = outcome.request.area
    area_key = f"{area.south:.6f},{area.west:.6f},{area.north:.6f},{area.east:.6f}"
    for day in weather.days:
        activities = []
        if day.day in windows.machinery_accessible_days:
            activities.append("Machinery access")
        if day.day in windows.spraying_favorable_days:
            activities.append("Spraying")
        if day.day in windows.scouting_recommended_days:
            activities.append("Scouting")
        if not activities:
            continue
        uid = hashlib.sha256(f"{area_key}|{day.day.isoformat()}".encode()).hexdigest()[:24]
        description = (
            "Daily forecast planning cue only; no safe hour or field condition is verified. "
            f"Potential windows: {', '.join(activities)}. "
            f"Rain {day.rain_mm:.1f} mm; max temperature {day.max_temp_c:.1f} C; "
            f"wind max {day.wind_speed_max_kmh:.1f} km/h. " if day.wind_speed_max_kmh is not None else
            "Daily forecast planning cue only; no safe hour or field condition is verified. "
            f"Potential windows: {', '.join(activities)}. "
            f"Rain {day.rain_mm:.1f} mm; max temperature {day.max_temp_c:.1f} C. "
        )
        if day.daylight_seconds is not None:
            sunrise = day.sunrise_local[11:16] if day.sunrise_local else "—"
            sunset = day.sunset_local[11:16] if day.sunset_local else "—"
            description += (
                f"Local daylight: {daylight_label(day.daylight_seconds)} "
                f"(sunrise {sunrise}, sunset {sunset}; astronomical only). "
            )
        description += (
            f"Forecast time zone: {weather.timezone}. Fetched: {stamp}. "
            f"Source: {weather.source_url}. "
            + ("Saved historical forecast; verify current conditions before planning. " if outcome.weather.cached else "Verify current conditions before planning. ")
        )
        lines.extend((
            "BEGIN:VEVENT", f"UID:{uid}@cropscope", f"DTSTAMP:{stamp}",
            f"DTSTART;VALUE=DATE:{day.day.strftime('%Y%m%d')}",
            f"DTEND;VALUE=DATE:{(day.day + timedelta(days=1)).strftime('%Y%m%d')}",
            f"SUMMARY:{_ical_escape('CropScope: ' + ', '.join(activities))}",
            f"DESCRIPTION:{_ical_escape(description)}", "END:VEVENT",
        ))
    lines.append("END:VCALENDAR")
    return "\r\n".join(_ical_fold(line) for line in lines) + "\r\n"


def generate_scouting_checklist(
    outcome: AnalysisOutcome,
    marked_ids: set[str] | None = None,
    generated_at: datetime | None = None,
    notes: str | None = None,
) -> str | None:
    """Make a portable follow-up checklist from supported suggestions only."""
    if not outcome.suggestions:
        return None
    marked = marked_ids or set()
    completed_count = sum(1 for item in outcome.suggestions if item.candidate.id in marked)
    now = generated_at or datetime.now(timezone.utc)
    area = outcome.request.area
    lines = [
        "# CropScope field scouting checklist", "",
        f"Generated: {now.astimezone(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}",
        f"Crop: {outcome.request.crop} · Stage: {outcome.request.growth_stage}",
        f"Analysis rectangle: {area.south:.6f}, {area.west:.6f}, {area.north:.6f}, {area.east:.6f}",
        f"Suggestion source: {outcome.suggestion_source or 'Unavailable'}", "",
    ]
    weather = outcome.weather.result
    if isinstance(weather, WeatherResult):
        label = "saved historical forecast" if outcome.weather.cached else "live forecast"
        lines.append(f"Weather: {label}; {weather.days[0].day}–{weather.days[-1].day}; fetched {weather.fetched_at_utc.isoformat()}")
    satellite = outcome.satellite.result
    if isinstance(satellite, SatelliteResult):
        label = "saved observation" if outcome.satellite.cached else "live observation"
        lines.append(f"Satellite: {label}; scene {satellite.scene_id}; acquired {satellite.acquired_at_utc.isoformat()}")
    lines.extend((
        "",
        f"Follow-up progress (user-marked): {completed_count} of {len(outcome.suggestions)}",
        "Use these as prompts for field checks. A marked box records your selection, not a verified diagnosis.",
        "",
    ))
    for item in outcome.suggestions:
        state = "x" if item.candidate.id in marked else " "
        lines.extend((
            f"- [{state}] {item.candidate.title}",
            f"  - Priority: {priority_label(item.candidate.priority)}",
            f"  - Check: {item.candidate.action}",
            f"  - Evidence: {' '.join(piece.text for piece in item.evidence)}",
        ))
    if notes and notes.strip():
        clean_notes = notes.strip()[:1000]
        lines.extend(("", "## Field notes (user-entered, unverified)", ""))
        lines.extend(f"> {html.escape(line)}" for line in clean_notes.splitlines())
    lines.extend(("", "Recheck current weather and conditions on site before acting. NDVI alone cannot diagnose disease or prescribe inputs.", ""))
    return "\n".join(lines)


def generate_analysis_bundle(
    outcome: AnalysisOutcome,
    marked_ids: set[str] | None = None,
    generated_at: datetime | None = None,
    notes: str | None = None,
    quadrant_notes: dict[str, str] | None = None,
    quadrant_visited: set[str] | None = None,
) -> bytes:
    """Package the current area's reports and available source artifacts."""
    now = generated_at or datetime.now(timezone.utc)
    files: dict[str, bytes | str] = {
        "advisory.md": generate_advisory_markdown(outcome, generated_at=now),
        "advisory.json": generate_advisory_json(outcome, generated_at=now),
        "advisory.html": generate_advisory_html(outcome, generated_at=now),
        "advisory_summary.txt": generate_plain_text_summary(outcome, generated_at=now),
        "boundary.geojson": generate_area_geojson_str(
            outcome.request.area, f"{outcome.request.crop} Field Boundary"
        ),
        "field_plan.kml": generate_field_kml(outcome),
    }
    forecast_csv = generate_forecast_csv(outcome)
    if forecast_csv is not None:
        files["forecast.csv"] = forecast_csv
        files["crop_water_budget.csv"] = generate_crop_water_csv(outcome) or ""
        files["crop_stage_comparison.csv"] = generate_crop_stage_csv(outcome) or ""
        files["operations_planner.csv"] = generate_operations_csv(outcome) or ""
        files["fieldwork.ics"] = generate_fieldwork_calendar(outcome) or ""
    checklist = generate_scouting_checklist(outcome, marked_ids, generated_at=now, notes=notes)
    if checklist is not None:
        files["scouting_checklist.md"] = checklist
    satellite = outcome.satellite.result
    if isinstance(satellite, SatelliteResult):
        if satellite.true_color_png:
            files["satellite_true_color.png"] = satellite.true_color_png
        if satellite.ndvi_png:
            files["satellite_ndvi.png"] = satellite.ndvi_png
        waypoints_geojson = generate_scouting_waypoints_geojson(satellite)
        if waypoints_geojson is not None:
            files["scouting_waypoints.geojson"] = waypoints_geojson
        waypoints_gpx = generate_scouting_waypoints_gpx(satellite)
        if waypoints_gpx is not None:
            files["scouting_waypoints.gpx"] = waypoints_gpx
        field_card = generate_scouting_field_card(satellite, quadrant_notes, quadrant_visited)
        if field_card is not None:
            files["scouting_field_card.md"] = field_card
        field_card_html = generate_scouting_field_card_html(satellite, quadrant_notes, quadrant_visited)
        if field_card_html is not None:
            files["scouting_field_card.html"] = field_card_html
        quadrant_csv = generate_quadrant_csv(satellite)
        if quadrant_csv is not None:
            files["quadrant_scouting.csv"] = quadrant_csv
        remaining_stops = generate_remaining_stops_text(satellite, quadrant_visited)
        if remaining_stops is not None:
            files["remaining_scouting_stops.txt"] = remaining_stops + "\n"

    weather = outcome.weather.result
    area = outcome.request.area
    alignment_warnings = list(source_alignment_warnings(outcome))
    ev_summary = suggestion_evidence_summary(outcome)
    readme_lines = [
        "CropScope Offline Analysis Bundle",
        "=================================",
        f"Generated (UTC): {now.astimezone(timezone.utc).isoformat()}",
        f"Crop: {outcome.request.crop} | Growth stage: {outcome.request.growth_stage}",
        f"Bounds: south {area.south:.6f}, west {area.west:.6f}, north {area.north:.6f}, east {area.east:.6f}",
        "",
        "Source status:",
        (
            f"- Weather: {'saved historical' if outcome.weather.cached else 'live'}; "
            f"{weather.days[0].day.isoformat()} to {weather.days[-1].day.isoformat()} ({weather.timezone}); "
            f"fetched {weather.fetched_at_utc.isoformat()}"
            if isinstance(weather, WeatherResult) else "- Weather: unavailable"
        ),
        (
            f"- Satellite: {'saved' if outcome.satellite.cached else 'live'}; "
            f"scene {satellite.scene_id}; acquired {satellite.acquired_at_utc.isoformat()}; "
            f"fetched {satellite.fetched_at_utc.isoformat()}"
            if isinstance(satellite, SatelliteResult) else "- Satellite: unavailable"
        ),
        f"- Suggestions: {ev_summary['suggestion_count']} ({ev_summary['label']})",
    ]
    if alignment_warnings:
        readme_lines.extend(["", "Alignment warnings:"])
        readme_lines.extend(f"- {warning}" for warning in alignment_warnings)
    readme_lines.extend([
        "",
        "Included files (verified by SHA-256 in manifest.json):",
        *[f"- {name}" for name in sorted((*files.keys(), "README.txt"))],
        "- manifest.json",
        "",
        "Important boundaries:",
        "- Selected rectangles are analysis extents, not surveyed field boundaries.",
        "- ET0 and FAO-56 ETc are atmospheric estimates, not soil moisture measurements or irrigation prescriptions.",
        "- NDVI measures greenness only; one image cannot diagnose disease, prove crop type, or estimate yield.",
        "- Re-verify weather, wind, and field conditions on site before acting.",
        "",
    ])
    files["README.txt"] = "\n".join(readme_lines)
    manifest = {
        "schema_version": "1.0",
        "generated_at_utc": now.astimezone(timezone.utc).isoformat(),
        "crop": outcome.request.crop,
        "growth_stage": outcome.request.growth_stage,
        "area": {
            "south": area.south,
            "west": area.west,
            "north": area.north,
            "east": area.east,
            "area_ha": round(area.area_ha, 3),
            "approx_perimeter_km": round(area.perimeter_km, 3),
            "center_dms": format_dms(*area.center),
        },
        "alignment_warnings": alignment_warnings,
        "headline": outcome_headline(outcome),
        "suggestion_evidence": ev_summary,
        "thermal_risk_summary": thermal_risk_summary(weather) if isinstance(weather, WeatherResult) else None,
        "files": sorted(files),
        "sha256": {
            name: hashlib.sha256(data if isinstance(data, bytes) else data.encode("utf-8")).hexdigest()
            for name, data in sorted(files.items())
        },
        "weather": {
            "available": isinstance(weather, WeatherResult),
            "saved_result": outcome.weather.cached,
            "fetched_at_utc": weather.fetched_at_utc.isoformat() if isinstance(weather, WeatherResult) else None,
            "forecast_timezone": weather.timezone if isinstance(weather, WeatherResult) else None,
            "source_url": weather.source_url if isinstance(weather, WeatherResult) else None,
        },
        "satellite": {
            "available": isinstance(satellite, SatelliteResult),
            "saved_result": outcome.satellite.cached,
            "scene_id": satellite.scene_id if isinstance(satellite, SatelliteResult) else None,
            "acquired_at_utc": satellite.acquired_at_utc.isoformat() if isinstance(satellite, SatelliteResult) else None,
            "fetched_at_utc": satellite.fetched_at_utc.isoformat() if isinstance(satellite, SatelliteResult) else None,
            "catalog_url": satellite.catalog_url if isinstance(satellite, SatelliteResult) else None,
        },
    }
    files["manifest.json"] = json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def generate_advisory_markdown(outcome: AnalysisOutcome, generated_at: datetime | None = None) -> str:
    """Generate a structured Markdown field advisory report."""
    now_utc = generated_at or datetime.now(timezone.utc)
    timestamp_str = now_utc.strftime("%Y-%m-%d %H:%M:%S UTC")
    req = outcome.request
    area = req.area
    lat_center, lon_center = area.center

    lines = [
        "# CropScope — Field Advisory Report",
        "",
        f"**Report Generated:** {timestamp_str}",
        "",
        "## 1. Field & Crop Overview",
        "",
        f"- **Crop:** {req.crop}",
        f"- **Growth Stage:** {req.growth_stage} ({get_growth_stage_guidance(req.growth_stage)})",
        f"- **Analysis Area:** {area.formatted_area()}",
        f"- **Approximate Rectangle Span:** {area.width_km:.3f} km east–west × {area.height_km:.3f} km north–south · Perimeter: {area.perimeter_km:.3f} km (not surveyed)",
        f"- **Bounding Box:** South {area.south:.6f}°, West {area.west:.6f}°, North {area.north:.6f}°, East {area.east:.6f}°",
        f"- **Center Coordinates:** {lat_center:.5f}°, {lon_center:.5f}° ({format_dms(lat_center, lon_center)})",
        "",
    ]
    for geo_note in (area_shape_note(area), sentinel2_coverage_note(area)):
        if geo_note:
            lines.insert(-1, f"- **Geometry Note:** {geo_note}")
    alignment_warnings = source_alignment_warnings(outcome)
    if alignment_warnings:
        lines.extend(("### Source Alignment Warnings", ""))
        lines.extend(f"- {warning}" for warning in alignment_warnings)
        lines.append("")

    # Weather & Water Balance section
    lines.append("## 2. Seven-Day Agro-Climatic & Water Balance Forecast")
    lines.append("")
    weather_res = outcome.weather.result
    if isinstance(weather_res, WeatherResult):
        summary = compute_agro_climatic_summary(weather_res)
        windows = evaluate_operational_windows(weather_res)
        crop_plan = compute_crop_water_plan(weather_res, req.crop, req.growth_stage)
        source_label = "Saved cache" if outcome.weather.cached else "Live Open-Meteo API"
        lines.extend([
            f"- **Data Source:** {source_label} ({weather_res.source_url})",
            f"- **Forecast Timezone:** {weather_res.timezone}",
            f"- **Fetched:** {weather_res.fetched_at_utc.strftime('%Y-%m-%d %H:%M UTC')}" + (" — **Stale forecast** (refresh live before acting)" if forecast_is_stale(weather_res, now_utc=now_utc) else ""),
            f"- **Total Forecast Rain:** {summary.total_rain_mm:.1f} mm",
            f"- **Total Reference ET₀:** {summary.total_et0_mm:.1f} mm",
            f"- **Net Atmospheric Water Balance (P − ET₀):** {summary.net_balance_mm:+.1f} mm ({summary.status_label})",
            f"- **Crop Water Demand (ETc, {crop_plan.kc_source}, Kc={crop_plan.kc:.2f}):** {crop_plan.total_etc_mm:.1f} mm (Net P − ETc: {crop_plan.crop_net_balance_mm:+.1f} mm · {deficit_severity_tier(crop_plan.crop_net_balance_mm)} · {crop_plan.status_label})",
            f"- **Estimated Field Deficit Volume:** {crop_plan.deficit_m3:,.1f} m³ total ({crop_plan.deficit_liters_per_acre:,.0f} L/acre across {crop_plan.field_area_acres:.2f} ac — verify soil moisture before irrigating)",
            f"- **Favorable Fieldwork Days:** {summary.favorable_days_count} of {len(summary.days)} days",
        ])
        deficit_run = longest_crop_deficit_run(crop_plan)
        if deficit_run is not None:
            lines.append(f"- **Longest rain-below-ETc run:** {deficit_run[2]} day(s), {deficit_run[0].isoformat()} to {deficit_run[1].isoformat()} (combined rain − ETc: {-deficit_run[3]:.2f} mm; not measured soil water).")
        else:
            lines.append("- **Longest rain-below-ETc run:** No forecast dates with rain below estimated ETc.")
        daily_gap = largest_daily_crop_gap(crop_plan)
        if daily_gap is not None:
            lines.append(f"- **Largest single-day rain-below-ETc gap:** {-daily_gap[1]:.2f} mm on {daily_gap[0].isoformat()} ({daily_gap[2]} dates with rain below ETc; not measured soil water).")
        if summary.min_temp_c is not None:
            lines.append(f"- **7-Day Lowest Min Temp:** {summary.min_temp_c:.1f} °C")
        if summary.max_wind_kmh is not None:
            lines.append(f"- **7-Day Peak Wind Speed:** {summary.max_wind_kmh:.1f} km/h ({wind_beaufort_label(summary.max_wind_kmh)})")
        if summary.avg_humidity_pct is not None:
            lines.append(f"- **7-Day Mean Relative Humidity:** {summary.avg_humidity_pct:.1f}%")
        if summary.total_gdd_base10 is not None:
            lines.append(f"- **7-Day Growing Degree Days (GDD Base 10°C):** {summary.total_gdd_base10:.1f} °C·d")
        chance = rain_chance_outlook(weather_res)
        if chance is not None:
            lines.append(f"- **Highest daily maximum precipitation probability:** {chance[1]:.0f}% on {chance[0].isoformat()} ({chance[2]} dates at or above 60%; this is not an hourly rain chance).")
        wind_outlook = wind_drift_outlook(weather_res)
        if wind_outlook is not None:
            lines.append(f"- **Daily peak wind vs 15 km/h spray rule:** {wind_outlook[2]} dates at or above threshold; highest {wind_outlook[1]:.1f} km/h on {wind_outlook[0].isoformat()}; {wind_outlook[3]} missing wind dates. Verify on-site conditions and product labels.")
        wind_range = wind_speed_summary(weather_res)
        if wind_range is not None:
            lines.append(f"- **Daily peak wind range:** mean {wind_range[0]:.1f} km/h ({wind_range[1]:.1f}–{wind_range[2]:.1f} km/h; {wind_range[3]} calm <15 km/h; {wind_range[4]} missing).")
        hum_range = humidity_range_summary(weather_res)
        if hum_range is not None:
            lines.append(f"- **Daily mean humidity range:** {hum_range[0]:.0f}–{hum_range[2]:.0f}% (mean {hum_range[1]:.0f}%; {hum_range[3]} dry <40%; {hum_range[4]} missing).")
        rain_cov = rain_coverage_pct(crop_plan)
        if rain_cov is not None:
            lines.append(f"- **Forecast rain share of estimated ETc:** {rain_cov:.1f}% (capped at 100%; atmospheric estimate only).")
        etc_range = crop_etc_summary(crop_plan)
        if etc_range is not None:
            lines.append(f"- **Daily crop ETc range:** {etc_range[0]:.2f}–{etc_range[2]:.2f} mm/day (mean {etc_range[1]:.2f} mm/day; peak on {etc_range[3].isoformat()}).")
        water_rates = daily_water_rates(weather_res)
        if water_rates is not None:
            lines.append(f"- **Daily average rain / ET₀:** {water_rates[0]:.2f} mm/day rain · {water_rates[1]:.2f} mm/day ET₀ ({evaporative_demand_tier(water_rates[1])} demand) · {water_rates[2]} date(s) ≥1 mm rain.")
        extremes = water_balance_extremes(weather_res)
        if extremes is not None:
            lines.append(f"- **Net P − ET₀ extremes:** driest {extremes[0].isoformat()} ({extremes[1]:+.1f} mm) · wettest {extremes[2].isoformat()} ({extremes[3]:+.1f} mm).")
        temp_env = weekly_temp_summary(weather_res)
        if temp_env is not None:
            t_parts = [f"mean high {temp_env['mean_max_c']:.1f} °C"]
            if temp_env["mean_min_c"] is not None:
                t_parts.append(f"mean low {temp_env['mean_min_c']:.1f} °C")
            if temp_env["overall_spread_c"] is not None:
                t_parts.append(f"weekly span {temp_env['overall_spread_c']:.1f} °C")
            lines.append(f"- **Weekly temperature envelope:** {' · '.join(t_parts)}.")
        thermal_risks = thermal_risk_summary(weather_res)
        lines.append(
            f"- **Thermal risk day counts:** {thermal_risks['heat_warning_days']} heat (≥35 °C) · "
            f"{thermal_risks['extreme_heat_days']} extreme heat (≥38 °C) · "
            f"{thermal_risks['cold_advisory_days']} cold (≤5 °C) · "
            f"{thermal_risks['frost_hazard_days']} frost (≤2 °C) · "
            f"{thermal_risks['missing_min_temp_days']} missing min temp."
        )
        wind_dirs = wind_direction_summary(weather_res)
        if wind_dirs is not None:
            lines.append(f"- **Most frequent dominant wind direction:** {wind_dirs[0]} ({wind_dirs[1]} of {len(weather_res.days)} days; {wind_dirs[3]} missing).")
        calm_dirs = wind_direction_on_calm_days(weather_res)
        if calm_dirs is not None:
            lines.append(f"- **Wind direction on calm days (<15 km/h):** {', '.join(f'{k} ({v}d)' for k, v in calm_dirs.items())}.")
        all_clear = all_clear_operation_days(weather_res)
        lines.append(f"- **All-clear operation candidate days:** {len(all_clear)} of {len(weather_res.days)} days pass machinery, spraying, and scouting screening rules.")
        top_spray = best_spray_dates(weather_res)
        if top_spray:
            lines.append(f"- **Best spray candidate dates (ranked):** {', '.join(d.isoformat() for d in top_spray)} (verify calm wind on site).")
        low_rain = longest_low_rain_run(weather_res)
        if low_rain is not None:
            lines.append(f"- **Longest forecast low-rain stretch:** {low_rain[2]} day(s), {low_rain[0].isoformat()} to {low_rain[1].isoformat()} ({weather_res.timezone}; each day <1 mm forecast rain, not guaranteed dry hours).")
        else:
            lines.append("- **Longest forecast low-rain stretch:** No dates below 1 mm of forecast rain.")
        rain_days = rain_days_summary(weather_res)
        if rain_days is not None:
            lines.append(f"- **Wet vs dry forecast dates (≥1 mm):** {rain_days['wet_days']} wet · {rain_days['dry_days']} dry ({rain_days['wet_share_pct']:.1f}% wet).")
        alerts = generate_weather_alerts(weather_res)
        lines.append(
            f"- **Field Operations Windows:** {len(windows.spraying_favorable_days)} spraying days, "
            f"{len(windows.machinery_accessible_days)} machinery access days, "
            f"{len(windows.scouting_recommended_days)} scouting days"
        )
        if alerts:
            lines.append("- **Operational Weather Alerts:**")
            for alert in alerts:
                lines.append(f"  - {alert.message}")
        has_min = any(d.min_temp_c is not None for d in summary.days)
        has_wind = any(d.wind_speed_max_kmh is not None for d in summary.days)
        has_wind_direction = any(d.wind_direction_deg is not None for d in summary.days)
        has_prob = any(d.rain_probability_pct is not None for d in summary.days)
        has_hum = any(d.humidity_mean_pct is not None for d in summary.days)
        header_cols = ["Date", "Rain (mm)", "Max Temp (°C)"]
        align_cols = ["---", "---:", "---:"]
        if has_min:
            header_cols.append("Min Temp (°C)")
            align_cols.append("---:")
        if has_wind:
            header_cols.append("Wind (km/h)")
            align_cols.append("---:")
        if has_wind_direction:
            header_cols.append("Dominant Wind")
            align_cols.append("---")
        if has_prob:
            header_cols.append("Rain Prob (%)")
            align_cols.append("---:")
        if has_hum:
            header_cols.append("Humidity (%)")
            align_cols.append("---:")
        header_cols.extend(["Ref ET₀ (mm)", "Net (P − ET₀)", "Fieldwork Window", "Notes"])
        align_cols.extend(["---:", "---:", "---", "---"])
        lines.extend([
            "",
            "| " + " | ".join(header_cols) + " |",
            "| " + " | ".join(align_cols) + " |",
        ])
        for row in summary.days:
            cells = [row.day.isoformat(), f"{row.rain_mm:.1f}", f"{row.max_temp_c:.1f}"]
            if has_min:
                cells.append(f"{row.min_temp_c:.1f}" if row.min_temp_c is not None else "—")
            if has_wind:
                cells.append(f"{row.wind_speed_max_kmh:.1f}" if row.wind_speed_max_kmh is not None else "—")
            if has_wind_direction:
                cells.append(f"{wind_compass(row.wind_direction_deg)} ({row.wind_direction_deg:.0f}°)" if row.wind_direction_deg is not None else "—")
            if has_prob:
                cells.append(f"{row.rain_probability_pct:.0f}" if row.rain_probability_pct is not None else "—")
            if has_hum:
                cells.append(f"{row.humidity_mean_pct:.0f}" if row.humidity_mean_pct is not None else "—")
            cells.extend([f"{row.et0_mm:.1f}", f"{row.net_balance_mm:+.1f}", row.suitability, row.reason])
            lines.append("| " + " | ".join(cells) + " |")
        lines.append("")
        if any(day.daylight_seconds is not None for day in summary.days):
            lines.extend((
                f"### Local daylight ({weather_res.timezone})",
                "", "| Date | Sunrise | Sunset | Daylight |",
                "| --- | ---: | ---: | ---: |",
            ))
            for day in summary.days:
                sunrise = day.sunrise_local[11:16] if day.sunrise_local else "—"
                sunset = day.sunset_local[11:16] if day.sunset_local else "—"
                daylight = daylight_label(day.daylight_seconds) if day.daylight_seconds is not None else "—"
                lines.append(f"| {day.day} | {sunrise} | {sunset} | {daylight} |")
            mean_dl = mean_daylight_seconds(weather_res)
            sr_range = sunrise_sunset_range(weather_res)
            dl_notes = []
            if mean_dl is not None:
                dl_notes.append(f"Mean daylight: {daylight_label(mean_dl)}")
            if sr_range is not None:
                dl_notes.append(f"Sunrise: {sr_range[0]}–{sr_range[1]} · Sunset: {sr_range[2]}–{sr_range[3]} (local)")
            if dl_notes:
                lines.extend(("", " · ".join(dl_notes) + "."))
            lines.extend(("", "Daylight is astronomical availability, not a verified safe fieldwork window.", ""))
    elif outcome.weather.error:
        lines.extend([
            f"*Weather data unavailable: {outcome.weather.error}*",
            "",
        ])
    else:
        lines.extend([
            "*Weather data not available for this run.*",
            "",
        ])

    # Satellite section
    lines.append("## 3. Sentinel-2 Satellite Vegetation Observation")
    lines.append("")
    sat_res = outcome.satellite.result
    if isinstance(sat_res, SatelliteResult):
        sat_source = "Saved cache" if outcome.satellite.cached else "Live STAC Earth Search"
        platform = getattr(sat_res, "platform", None)
        sun_elevation = getattr(sat_res, "sun_elevation", None)
        sun_azimuth = getattr(sat_res, "sun_azimuth", None)
        mgrs_tile = getattr(sat_res, "mgrs_tile", None)
        true_color_png = getattr(sat_res, "true_color_png", None)
        mean_savi = getattr(sat_res, "mean_savi", None)
        canopy_zones = getattr(sat_res, "canopy_zones", None)

        platform_info = f" ({platform})" if platform else ""
        lines.extend([
            f"- **Data Source:** {sat_source}{platform_info} ([Scene {sat_res.scene_id}]({sat_res.catalog_url}))",
            f"- **Acquisition Date:** {sat_res.acquired_at_utc.strftime('%Y-%m-%d %H:%M UTC')}",
            f"- **Scene Cloud Cover:** {sat_res.scene_cloud_percent:.1f}%",
            f"- **Usable Pixels in Rectangle:** {sat_res.valid_pixel_percent:.1f}% (≈{valid_area_ha(sat_res):.2f} ha)",
            f"- **Scene Age:** {scene_age_days(sat_res, as_of=now_utc)} day(s)" + (" (aged >14 days)" if scene_is_aged(sat_res, as_of=now_utc) else ""),
            f"- **Image Dimensions:** {sat_res.width} × {sat_res.height} pixels (10 m native band)",
        ])
        if sun_elevation is not None and sun_azimuth is not None:
            lines.append(f"- **Solar Angles:** Elevation {sun_elevation:.1f}° · Azimuth {sun_azimuth:.1f}°")
        sun_note = sun_elevation_note(sun_elevation)
        if sun_note:
            lines.append(f"- **Solar Illumination Note:** {sun_note}")
        grid = pixel_grid_summary(sat_res)
        if grid is not None:
            lines.append(f"- **Pixel Grid Footprint:** {grid.total_pixels:,} pixels (≈{grid.usable_pixels_approx:,} usable, ≈{grid.masked_pixels_approx:,} masked · approx. {grid.pixel_width_m:.1f} m × {grid.pixel_height_m:.1f} m/px)")
        if mgrs_tile:
            lines.append(f"- **MGRS Tile:** {mgrs_tile}")
        if true_color_png is not None:
            lines.append("- **Optical Imagery:** Actual Sentinel-2 True Color Image (TCI 10 m sRGB) available")
        if sat_res.quality_message:
            lines.append(f"- **Quality Notice:** {sat_res.quality_message}")
        else:
            lines.extend([
                f"- **Mean NDVI:** {sat_res.mean_ndvi:.3f}",
                f"- **Median NDVI:** {sat_res.median_ndvi:.3f}",
            ])
            skew = ndvi_skew_note(sat_res.mean_ndvi, sat_res.median_ndvi)
            if skew is not None:
                lines.append(f"- **Mean − Median NDVI Skew:** {skew[0]:+.3f} — {skew[1]}")
            var_note = ndvi_variability_note(getattr(sat_res, "ndvi_std", None))
            if var_note:
                lines.append(f"- **NDVI Variability:** {var_note}")
            if mean_savi is not None:
                lines.append(f"- **Mean SAVI (Soil-Adjusted):** {mean_savi:.3f}")
            uniformity = getattr(sat_res, "uniformity_score_pct", None)
            quadrant_stats = getattr(sat_res, "quadrant_stats", None)
            if uniformity is not None:
                lines.append(f"- **Field Canopy Uniformity:** {uniformity:.1f}%")
            if canopy_zones:
                active_pct = active_vegetation_pct(canopy_zones)
                if active_pct is not None:
                    lines.append(f"- **Active Canopy Cover (Dense + Moderate):** {active_pct:.1f}%")
                dom_zone = dominant_canopy_zone(canopy_zones)
                if dom_zone is not None:
                    lines.append(f"- **Dominant Canopy Tier:** {dom_zone[0]} ({dom_zone[1]:.1f}%)")
                lines.append("- **Canopy Distribution Zones:**")
                for zone_name, pct in canopy_zones.items():
                    lines.append(f"  - {zone_name}: {pct:.1f}%")
                canopy_summary = summarize_canopy_health(canopy_zones)
                if canopy_summary:
                    lines.append(f"- **Canopy Summary:** {canopy_summary}")
            if quadrant_stats:
                hotspot = summarize_scouting_hotspot(quadrant_stats, uniformity)
                if hotspot:
                    lines.append(f"- **Spatial Scouting Cue:** {hotspot}")
                ranking = compare_quadrant_ndvi(quadrant_stats, sat_res.mean_ndvi)
                spread = quadrant_spread_summary(quadrant_stats)
                if spread is not None:
                    lines.append(f"- **Eligible Quadrant Spread:** {spread[2]:.3f} NDVI (lowest {spread[0]} vs highest {spread[1]})")
                excluded = excluded_scouting_quadrants(quadrant_stats)
                if excluded:
                    labels = ", ".join(
                        f"{item['quadrant']} ({item['valid_pct']:.1f}% usable)" if item["valid_pct"] is not None else f"{item['quadrant']} (coverage unavailable)"
                        for item in excluded
                    )
                    lines.append(f"- **Excluded from ranking (<10% usable pixels):** {labels}")
                if ranking:
                    lines.append("- **Suggested scouting order (at least 10% usable pixels per quadrant):**")
                    for row in ranking:
                        delta = f"; vs whole area {row['delta_vs_field_ndvi']:+.3f}" if row["delta_vs_field_ndvi"] is not None else ""
                        lines.append(f"  {row['rank']}. {row['quadrant']} — mean NDVI {row['mean_ndvi']:.3f}{delta}; {row['valid_pct']:.1f}% usable")
                lines.append("- **4-Quadrant Vigor Breakdown:**")
                for q_name, q_vals in quadrant_stats.items():
                    lines.append(
                        f"  - {q_name}: Mean NDVI {q_vals['mean_ndvi']:.3f} ({q_vals['low_vigor_pct']:.1f}% sparse/bare)"
                    )
        lines.append("")
    elif outcome.satellite.error:
        lines.extend([
            f"*Satellite data unavailable: {outcome.satellite.error}*",
            "",
        ])
    else:
        lines.extend([
            "*Satellite data not available for this run.*",
            "",
        ])

    # Recommendations section
    lines.append("## 4. Prioritized Field Checks & Management Considerations")
    lines.append("")
    if outcome.suggestions:
        ev_summary = suggestion_evidence_summary(outcome)
        lines.append(f"*{outcome.suggestion_source} — {ev_summary['label']} ({ev_summary['evidence_count']} evidence items)*")
        lines.append("")
        for idx, item in enumerate(outcome.suggestions, 1):
            lines.append(f"### {idx}. {item.candidate.title} ({priority_label(item.candidate.priority)})")
            lines.append(f"{item.candidate.action}")
            evidence_str = " ".join(piece.text for piece in item.evidence)
            lines.append(f"> **Evidence:** {evidence_str}")
            lines.append("")
    else:
        lines.append("*No supported management suggestions available from current data.*")
        lines.append("")

    # Limitations & Disclaimers
    lines.extend([
        "## 5. Decision-Support Boundaries & Disclaimers",
        "",
        "- **Decision Support Only:** CropScope provides advisory support, not automated agronomy or irrigation actuation.",
        "- **Atmospheric Estimates vs. Soil Measurements:** Precipitation is a gridded forecast from Open-Meteo, and ET₀ describes reference grass evapotranspiration. They do not constitute in-situ soil moisture sensor readings.",
        "- **Vegetation Greenness:** Sentinel-2 NDVI measures spectral greenness; it does not identify crop diseases, certify crop variety, or predict yields.",
        "- **Field Boundaries:** The analysis geometry is a user-defined rectangle and may encompass non-cropped borders or mixed land.",
        "- **Ground Verification:** Always verify field soil moisture, crop stage, and disease pressure on site before making financial or agronomic interventions.",
        "",
        "---",
        "*Report generated by CropScope — Open-source Precision Farming Decision Support*",
        "",
    ])

    return "\n".join(lines)


def generate_advisory_json(outcome: AnalysisOutcome, generated_at: datetime | None = None) -> str:
    """Generate a structured JSON export of the complete analysis."""
    now_utc = generated_at or datetime.now(timezone.utc)
    area = outcome.request.area
    weather_res = outcome.weather.result
    sat_res = outcome.satellite.result

    data = {
        "schema_version": "1.0",
        "report_generated_utc": now_utc.isoformat(),
        "data_sources_present": {
            "weather": isinstance(weather_res, WeatherResult),
            "satellite": isinstance(sat_res, SatelliteResult),
        },
        "crop": outcome.request.crop,
        "growth_stage": outcome.request.growth_stage,
        "growth_stage_guidance": get_growth_stage_guidance(outcome.request.growth_stage),
        "area": {
            "south": area.south,
            "west": area.west,
            "north": area.north,
            "east": area.east,
            "center": list(area.center),
            "center_dms": format_dms(*area.center),
            "area_km2": area.area_km2,
            "area_ha": round(area.area_ha, 3),
            "area_acres": round(area.area_acres, 3),
            "approx_width_km": round(area.width_km, 3),
            "approx_height_km": round(area.height_km, 3),
            "approx_perimeter_km": round(area.perimeter_km, 3),
            "aspect_ratio": round(area.aspect_ratio, 2),
            "shape_note": area_shape_note(area),
            "sentinel2_coverage_note": sentinel2_coverage_note(area),
        },
        "weather": None,
        "satellite": None,
        "alignment_warnings": list(source_alignment_warnings(outcome)),
        "suggestions": [
            {
                "id": s.candidate.id,
                "title": s.candidate.title,
                "priority": s.candidate.priority,
                "priority_label": priority_label(s.candidate.priority),
                "action": s.candidate.action,
                "evidence": [e.text for e in s.evidence],
            }
            for s in outcome.suggestions
        ],
        "suggestion_source": outcome.suggestion_source,
        "suggestion_evidence": suggestion_evidence_summary(outcome),
    }

    if isinstance(weather_res, WeatherResult):
        summary = compute_agro_climatic_summary(weather_res)
        windows = evaluate_operational_windows(weather_res)
        alerts = generate_weather_alerts(weather_res)
        crop_plan = compute_crop_water_plan(weather_res, outcome.request.crop, outcome.request.growth_stage)
        deficit_run = longest_crop_deficit_run(crop_plan)
        daily_gap = largest_daily_crop_gap(crop_plan)
        chance = rain_chance_outlook(weather_res)
        wind_outlook = wind_drift_outlook(weather_res)
        wind_range = wind_speed_summary(weather_res)
        hum_outlook = humidity_outlook(weather_res)
        hum_range = humidity_range_summary(weather_res)
        etc_range = crop_etc_summary(crop_plan)
        swing_outlook = diurnal_temp_range_outlook(weather_res)
        wind_dirs = wind_direction_summary(weather_res)
        all_clear = all_clear_operation_days(weather_res)
        water_rates = daily_water_rates(weather_res)
        temp_envelope = weekly_temp_summary(weather_res)
        thermal_risks = thermal_risk_summary(weather_res)
        mean_dl = mean_daylight_seconds(weather_res)
        sr_range = sunrise_sunset_range(weather_res)
        low_rain = longest_low_rain_run(weather_res)
        data["weather"] = {
            "cached": outcome.weather.cached,
            "is_stale": forecast_is_stale(weather_res, now_utc=now_utc),
            "timezone": weather_res.timezone,
            "fetched_at_utc": weather_res.fetched_at_utc.isoformat(),
            "source_url": weather_res.source_url,
            "total_rain_mm": summary.total_rain_mm,
            "total_et0_mm": summary.total_et0_mm,
            "net_balance_mm": summary.net_balance_mm,
            "water_status": summary.status_label,
            "crop_water_plan": {
                "kc": crop_plan.kc,
                "kc_source": crop_plan.kc_source,
                "total_etc_mm": crop_plan.total_etc_mm,
                "crop_net_balance_mm": crop_plan.crop_net_balance_mm,
                "estimated_deficit_mm": crop_plan.estimated_deficit_mm,
                "deficit_severity_tier": deficit_severity_tier(crop_plan.crop_net_balance_mm),
                "rain_coverage_pct": rain_coverage_pct(crop_plan),
                "daily_etc_summary": {
                    "min_mm_day": etc_range[0],
                    "mean_mm_day": etc_range[1],
                    "max_mm_day": etc_range[2],
                    "peak_date": etc_range[3].isoformat(),
                } if etc_range is not None else None,
                "deficit_m3": crop_plan.deficit_m3,
                "deficit_liters_per_acre": crop_plan.deficit_liters_per_acre,
                "status_label": crop_plan.status_label,
                "longest_deficit_run": {
                    "start_date": deficit_run[0].isoformat(),
                    "end_date": deficit_run[1].isoformat(),
                    "days": deficit_run[2],
                    "combined_rain_minus_etc_mm": -deficit_run[3],
                } if deficit_run is not None else None,
                "largest_daily_gap": {
                    "date": daily_gap[0].isoformat(),
                    "rain_minus_etc_mm": daily_gap[1],
                    "deficit_dates": daily_gap[2],
                } if daily_gap is not None else None,
                "cumulative_days": [
                    {
                        "date": day.day.isoformat(),
                        "rain_to_date_mm": day.cumulative_rain_mm,
                        "etc_to_date_mm": day.cumulative_etc_mm,
                        "p_minus_etc_to_date_mm": day.cumulative_balance_mm,
                    }
                    for day in crop_plan.days
                ],
            },
            "favorable_days_count": summary.favorable_days_count,
            "min_temp_c": summary.min_temp_c,
            "max_wind_kmh": summary.max_wind_kmh,
            "avg_humidity_pct": summary.avg_humidity_pct,
            "total_gdd_base10": summary.total_gdd_base10,
            "gdd_summary": gdd_summary(weather_res),
            "daily_rates": {
                "avg_rain_mm_day": water_rates[0],
                "avg_et0_mm_day": water_rates[1],
                "wet_days_at_least_1mm": water_rates[2],
                "peak_rain_date": water_rates[3].isoformat(),
                "peak_rain_mm": water_rates[4],
            } if water_rates is not None else None,
            "temperature_summary": {
                "mean_max_c": temp_envelope["mean_max_c"],
                "mean_min_c": temp_envelope["mean_min_c"],
                "overall_spread_c": temp_envelope["overall_spread_c"],
                "peak_max_date": temp_envelope["peak_max_day"].isoformat(),
                "coldest_min_date": temp_envelope["coldest_min_day"].isoformat() if temp_envelope["coldest_min_day"] else None,
            } if temp_envelope is not None else None,
            "rain_chance_outlook": {
                "highest_date": chance[0].isoformat(),
                "highest_daily_max_pct": chance[1],
                "days_at_least_60_pct": chance[2],
            } if chance is not None else None,
            "wind_drift_outlook": {
                "highest_date": wind_outlook[0].isoformat(),
                "highest_daily_peak_kmh": wind_outlook[1],
                "dates_at_or_above_15_kmh": wind_outlook[2],
                "dates_missing_wind": wind_outlook[3],
            } if wind_outlook is not None else None,
            "wind_speed_summary": {
                "mean_kmh": wind_range[0],
                "min_kmh": wind_range[1],
                "max_kmh": wind_range[2],
                "calm_days_below_15_kmh": wind_range[3],
                "dates_missing_wind": wind_range[4],
            } if wind_range is not None else None,
            "humidity_outlook": {
                "highest_date": hum_outlook[0].isoformat(),
                "highest_daily_mean_pct": hum_outlook[1],
                "dates_at_or_above_80_pct": hum_outlook[2],
                "dates_missing_humidity": hum_outlook[3],
            } if hum_outlook is not None else None,
            "humidity_range_summary": {
                "min_pct": hum_range[0],
                "mean_pct": hum_range[1],
                "max_pct": hum_range[2],
                "dry_days_below_40_pct": hum_range[3],
                "dates_missing_humidity": hum_range[4],
            } if hum_range is not None else None,
            "diurnal_temp_range_outlook": {
                "widest_date": swing_outlook[0].isoformat(),
                "widest_swing_c": swing_outlook[1],
                "mean_swing_c": swing_outlook[2],
                "dates_at_or_above_15_c": swing_outlook[3],
                "dates_missing_min_temp": swing_outlook[4],
            } if swing_outlook is not None else None,
            "thermal_risk_summary": thermal_risks,
            "threshold_dates": {
                "heat_ge_35c": [d.isoformat() for d in heat_days(weather_res)],
                "frost_le_2c": [d.isoformat() for d in frost_days(weather_res)],
                "heavy_rain_ge_10mm": [d.isoformat() for d in heavy_rain_days(weather_res)],
                "windy_ge_15kmh": [d.isoformat() for d in windy_days(weather_res)],
                "humid_ge_80pct": [d.isoformat() for d in humid_days(weather_res)],
            },
            "peak_days": {
                "wettest": {"date": wd[0].isoformat(), "rain_mm": wd[1]} if (wd := wettest_day(weather_res)) else None,
                "windiest": {"date": wid[0].isoformat(), "wind_speed_max_kmh": wid[1]} if (wid := windiest_day(weather_res)) else None,
                "highest_et0": {"date": ed[0].isoformat(), "et0_mm": ed[1]} if (ed := highest_et0_day(weather_res)) else None,
            },
            "optional_data_coverage": optional_data_coverage(weather_res),
            "daylight_summary": {
                "mean_seconds": mean_dl,
                "mean_label": daylight_label(mean_dl) if mean_dl is not None else None,
                "sunrise_earliest": sr_range[0] if sr_range is not None else None,
                "sunrise_latest": sr_range[1] if sr_range is not None else None,
                "sunset_earliest": sr_range[2] if sr_range is not None else None,
                "sunset_latest": sr_range[3] if sr_range is not None else None,
            } if (mean_dl is not None or sr_range is not None) else None,
            "wind_direction_summary": {
                "most_frequent": wind_dirs[0],
                "most_frequent_days": wind_dirs[1],
                "counts_by_compass": wind_dirs[2],
                "dates_missing_direction": wind_dirs[3],
            } if wind_dirs is not None else None,
            "calm_day_wind_directions": wind_direction_on_calm_days(weather_res),
            "low_rain_stretch": {
                "start_date": low_rain[0].isoformat(),
                "end_date": low_rain[1].isoformat(),
                "days": low_rain[2],
                "daily_rain_below_mm": 1.0,
            } if low_rain is not None else None,
            "rain_days_summary": rain_days_summary(weather_res),
            "operational_windows": {
                "spraying_days": [d.isoformat() for d in windows.spraying_favorable_days],
                "machinery_days": [d.isoformat() for d in windows.machinery_accessible_days],
                "scouting_days": [d.isoformat() for d in windows.scouting_recommended_days],
                "all_clear_days": [d.isoformat() for d in all_clear],
                "best_spray_dates": [d.isoformat() for d in best_spray_dates(weather_res)],
            },
            "alerts": [
                {
                    "level": a.level,
                    "category": a.category,
                    "message": a.message,
                }
                for a in alerts
            ],
            "days": [
                {
                    "date": d.day.isoformat(),
                    "rain_mm": d.rain_mm,
                    "max_temp_c": d.max_temp_c,
                    "min_temp_c": d.min_temp_c,
                    "wind_speed_max_kmh": d.wind_speed_max_kmh,
                    "wind_direction_deg": d.wind_direction_deg,
                    "sunrise_local": d.sunrise_local,
                    "sunset_local": d.sunset_local,
                    "daylight_seconds": d.daylight_seconds,
                    "rain_probability_pct": d.rain_probability_pct,
                    "humidity_mean_pct": d.humidity_mean_pct,
                    "gdd_base10": d.gdd_base10,
                    "et0_mm": d.et0_mm,
                    "net_balance_mm": d.net_balance_mm,
                    "suitability": d.suitability,
                    "reason": d.reason,
                }
                for d in summary.days
            ],
        }

    if isinstance(sat_res, SatelliteResult):
        skew = ndvi_skew_note(sat_res.mean_ndvi, sat_res.median_ndvi)
        dom_zone = dominant_canopy_zone(getattr(sat_res, "canopy_zones", None))
        spread = quadrant_spread_summary(getattr(sat_res, "quadrant_stats", None))
        grid = pixel_grid_summary(sat_res)
        data["satellite"] = {
            "cached": outcome.satellite.cached,
            "scene_id": sat_res.scene_id,
            "acquired_at_utc": sat_res.acquired_at_utc.isoformat(),
            "cloud_cover_percent": sat_res.scene_cloud_percent,
            "usable_pixel_percent": sat_res.valid_pixel_percent,
            "valid_area_ha": round(valid_area_ha(sat_res), 3),
            "scene_age_days": scene_age_days(sat_res, as_of=now_utc),
            "is_aged": scene_is_aged(sat_res, as_of=now_utc),
            "mean_ndvi": sat_res.mean_ndvi,
            "ndvi_band": ndvi_band_label(sat_res.mean_ndvi),
            "median_ndvi": sat_res.median_ndvi,
            "ndvi_skew": {"delta": skew[0], "summary": skew[1]} if skew is not None else None,
            "mean_savi": getattr(sat_res, "mean_savi", None),
            "ndvi_std": getattr(sat_res, "ndvi_std", None),
            "ndvi_variability_note": ndvi_variability_note(getattr(sat_res, "ndvi_std", None)),
            "uniformity_score_pct": getattr(sat_res, "uniformity_score_pct", None),
            "quadrant_stats": getattr(sat_res, "quadrant_stats", None),
            "scouting_order": rank_scouting_quadrants(getattr(sat_res, "quadrant_stats", None)),
            "quadrant_comparison": compare_quadrant_ndvi(getattr(sat_res, "quadrant_stats", None), sat_res.mean_ndvi),
            "quadrant_spread": {
                "lowest": spread[0], "highest": spread[1], "spread_ndvi": spread[2],
            } if spread is not None else None,
            "excluded_quadrants": excluded_scouting_quadrants(getattr(sat_res, "quadrant_stats", None)),
            "canopy_zones": getattr(sat_res, "canopy_zones", None),
            "canopy_cover_summary": canopy_cover_summary(getattr(sat_res, "canopy_zones", None)),
            "active_vegetation_pct": active_vegetation_pct(getattr(sat_res, "canopy_zones", None)),
            "dominant_canopy_zone": {"tier": dom_zone[0], "pct": dom_zone[1]} if dom_zone is not None else None,
            "pixel_grid": {
                "width": sat_res.width,
                "height": sat_res.height,
                "total_pixels": grid.total_pixels,
                "usable_pixels_approx": grid.usable_pixels_approx,
                "masked_pixels_approx": grid.masked_pixels_approx,
                "pixel_width_m": grid.pixel_width_m,
                "pixel_height_m": grid.pixel_height_m,
            } if grid is not None else None,
            "sun_elevation_note": sun_elevation_note(getattr(sat_res, "sun_elevation", None)),
            "quality_message": sat_res.quality_message,
            "has_true_color_image": getattr(sat_res, "true_color_png", None) is not None,
            "platform": getattr(sat_res, "platform", None),
            "sun_elevation": getattr(sat_res, "sun_elevation", None),
            "sun_azimuth": getattr(sat_res, "sun_azimuth", None),
            "mgrs_tile": getattr(sat_res, "mgrs_tile", None),
        }

    return json.dumps(data, indent=2)


def advisory_filename_base(outcome: AnalysisOutcome) -> str:
    """Generate a sanitized, cross-platform filename base for advisory exports."""
    import re
    raw_crop = outcome.request.crop.lower() if outcome.request.crop else "field"
    crop_slug = re.sub(r"[^\w\-]+", "_", raw_crop).strip("_") or "field"
    center = outcome.request.area.center
    return f"cropscope_advisory_{crop_slug}_{center[0]:.2f}_{center[1]:.2f}"


def generate_whatsapp_brief(
    outcome: AnalysisOutcome,
    lang: str = "en",
    generated_at: datetime | None = None,
) -> str:
    """Create a concise, mobile-ready WhatsApp/SMS brief in the selected language."""
    now_utc = generated_at or datetime.now(timezone.utc)
    req = outcome.request
    area = req.area
    lat, lon = area.center
    weather_res = outcome.weather.result if isinstance(outcome.weather.result, WeatherResult) else None
    sat_res = outcome.satellite.result if isinstance(outcome.satellite.result, SatelliteResult) else None

    if lang == "hi":
        saved_tags = []
        if weather_res and outcome.weather.cached:
            saved_tags.append("मौसम सहेजा गया")
        if sat_res and outcome.satellite.cached:
            saved_tags.append("सैटेलाइट सहेजा गया")
        lines = [
            f"🌾 *CropScope खेत सारांश* ({now_utc.strftime('%d %b %Y')})",
            f"🌱 *फसल:* {req.crop} ({req.growth_stage})",
            f"📍 *क्षेत्रफल:* {area.area_ha:.2f} हेक्टेयर ({area.area_acres:.2f} एकड़) · {lat:.4f}°, {lon:.4f}°",
        ]
        if saved_tags:
            lines.append(f"🕒 *डेटा स्थिति:* ऐतिहासिक ({', '.join(saved_tags)}) — ताज़ा पूर्वानुमान नहीं")
        if weather_res:
            summary = compute_agro_climatic_summary(weather_res)
            windows = evaluate_operational_windows(weather_res)
            plan = compute_crop_water_plan(weather_res, req.crop, req.growth_stage)
            spray_dates = ", ".join(d.strftime("%d %b") for d in windows.spraying_favorable_days[:3]) or "कोई अनुकूल दिन नहीं"
            lines.extend([
                f"🌦️ *7-दिन मौसम:* वर्षा {summary.total_rain_mm:.1f} मिमी | फसल मांग ETc {plan.total_etc_mm:.1f} मिमी (अंतर {plan.crop_net_balance_mm:+.1f} मिमी)",
                f"🚿 *स्प्रे खिड़की:* {len(windows.spraying_favorable_days)}/7 दिन ({spray_dates})",
            ])
        if sat_res and sat_res.mean_ndvi is not None:
            hotspot = summarize_scouting_hotspot(getattr(sat_res, "quadrant_stats", None), getattr(sat_res, "uniformity_score_pct", None))
            lines.append(f"🛰️ *सैटेलाइट ({sat_res.acquired_at_utc.strftime('%d %b')}):* औसत NDVI {sat_res.mean_ndvi:.3f}")
            if hotspot:
                lines.append(f"🧭 *खेत निरीक्षण:* {hotspot}")
        if outcome.suggestions:
            top = outcome.suggestions[0].candidate
            lines.append(f"✅ *प्रमुख सुझाव ({priority_label(top.priority)}):* {top.title}")
        lines.append("⚠️ _सिंचाई या छिड़काव से पहले खेत की मिट्टी व फसल की प्रत्यक्ष जांच अवश्य करें।_")
        return "\n".join(lines)

    if lang == "pa":
        saved_tags = []
        if weather_res and outcome.weather.cached:
            saved_tags.append("ਮੌਸਮ ਸੁਰੱਖਿਅਤ")
        if sat_res and outcome.satellite.cached:
            saved_tags.append("ਸੈਟੇਲਾਈਟ ਸੁਰੱਖਿਅਤ")
        lines = [
            f"🌾 *CropScope ਖੇਤ ਰਿਪੋਰਟ* ({now_utc.strftime('%d %b %Y')})",
            f"🌱 *ਫ਼ਸਲ:* {req.crop} ({req.growth_stage})",
            f"📍 *ਰਕਬਾ:* {area.area_ha:.2f} ha ({area.area_acres:.2f} ac) · {lat:.4f}°, {lon:.4f}°",
        ]
        if saved_tags:
            lines.append(f"🕒 *ਡੇਟਾ ਸਥਿਤੀ:* ਪੁਰਾਣਾ ({', '.join(saved_tags)}) — ਤਾਜ਼ਾ ਪੂਰਵ-ਅਨੁਮਾਨ ਨਹੀਂ")
        if weather_res:
            summary = compute_agro_climatic_summary(weather_res)
            windows = evaluate_operational_windows(weather_res)
            plan = compute_crop_water_plan(weather_res, req.crop, req.growth_stage)
            lines.append(f"🌦️ *7-ਦਿਨ ਮੌਸਮ:* ਮੀਂਹ {summary.total_rain_mm:.1f} mm | ਮੰਗ ETc {plan.total_etc_mm:.1f} mm (ਫ਼ਰਕ {plan.crop_net_balance_mm:+.1f} mm)")
            lines.append(f"🚿 *ਸਪਰੇਅ ਦਿਨ:* {len(windows.spraying_favorable_days)}/7 ਦਿਨ")
        if sat_res and sat_res.mean_ndvi is not None:
            lines.append(f"🛰️ *ਸੈਟੇਲਾਈਟ ({sat_res.acquired_at_utc.strftime('%d %b')}):* ਔਸਤ NDVI {sat_res.mean_ndvi:.3f}")
        if outcome.suggestions:
            top = outcome.suggestions[0].candidate
            lines.append(f"✅ *ਮੁੱਖ ਸਲਾਹ ({priority_label(top.priority)}):* {top.title}")
        lines.append("⚠️ _ਸਪਰੇਅ ਜਾਂ ਸਿੰਚਾਈ ਤੋਂ ਪਹਿਲਾਂ ਖੇਤ ਦੀ ਖ਼ੁਦ ਜਾਂਚ ਜ਼ਰੂਰ ਕਰੋ।_")
        return "\n".join(lines)

    saved_tags = []
    if weather_res and outcome.weather.cached:
        saved_tags.append("saved weather")
    if sat_res and outcome.satellite.cached:
        saved_tags.append("saved satellite")
    lines = [
        f"🌾 *CropScope Field Brief* ({now_utc.strftime('%d %b %Y')})",
        f"🌱 *Crop:* {req.crop} ({req.growth_stage})",
        f"📍 *Area:* {area.area_ha:.2f} ha ({area.area_acres:.2f} ac) · {lat:.4f}°, {lon:.4f}°",
    ]
    if saved_tags:
        lines.append(f"🕒 *Source status:* Historical ({', '.join(saved_tags)}) — not a current live observation")
    if weather_res:
        summary = compute_agro_climatic_summary(weather_res)
        windows = evaluate_operational_windows(weather_res)
        plan = compute_crop_water_plan(weather_res, req.crop, req.growth_stage)
        spray_dates = ", ".join(d.strftime("%a %d %b") for d in windows.spraying_favorable_days[:3]) or "None forecast"
        all_clear = all_clear_operation_days(weather_res)
        tr = thermal_risk_summary(weather_res)
        lines.extend([
            f"🌦️ *7-Day Weather:* Rain {summary.total_rain_mm:.1f} mm | Crop ETc {plan.total_etc_mm:.1f} mm (Kc={plan.kc:.2f}, Net {plan.crop_net_balance_mm:+.1f} mm · {deficit_severity_tier(plan.crop_net_balance_mm)})",
            f"🚿 *Safe Spray Days:* {len(windows.spraying_favorable_days)}/7 ({spray_dates}) · All-clear: {len(all_clear)}/7",
        ])
        if tr["heat_warning_days"] > 0 or tr["frost_hazard_days"] > 0:
            tr_parts = []
            if tr["heat_warning_days"]:
                tr_parts.append(f"{tr['heat_warning_days']} heat ≥35 °C")
            if tr["frost_hazard_days"]:
                tr_parts.append(f"{tr['frost_hazard_days']} frost ≤2 °C")
            lines.append(f"🌡️ *Thermal Alerts:* {', '.join(tr_parts)}")
        if summary.max_wind_kmh is not None and summary.max_wind_kmh >= 15.0:
            lines.append(f"💨 *Peak Wind:* {summary.max_wind_kmh:.1f} km/h (watch drift)")
        if summary.min_temp_c is not None and summary.min_temp_c <= 5.0:
            lines.append(f"❄️ *Min Temp:* {summary.min_temp_c:.1f} °C (cold/frost alert)")
    if sat_res and sat_res.mean_ndvi is not None:
        lines.append(f"🛰️ *Satellite ({sat_res.acquired_at_utc.strftime('%d %b')}):* Mean NDVI {sat_res.mean_ndvi:.3f} ({sat_res.valid_pixel_percent:.0f}% clear)")
        hotspot = summarize_scouting_hotspot(getattr(sat_res, "quadrant_stats", None), getattr(sat_res, "uniformity_score_pct", None))
        if hotspot:
            lines.append(f"🧭 *Scouting Cue:* {hotspot}")
    if outcome.suggestions:
        top = outcome.suggestions[0].candidate
        lines.append(f"✅ *Top Check ({priority_label(top.priority)}):* {top.title}")
    lines.append("⚠️ _Decision support only: confirm field soil moisture & crop conditions on site._")
    return "\n".join(lines)


def build_whatsapp_share_url(brief_text: str) -> str:
    """Build a zero-cost client-side WhatsApp pre-filled share URL."""
    return f"https://wa.me/?text={quote(brief_text)}"


def generate_plain_text_summary(
    outcome: AnalysisOutcome,
    generated_at: datetime | None = None,
) -> str:
    """Generate a compact, emoji-free plain-text summary for email or low-bandwidth sharing."""
    now_utc = generated_at or datetime.now(timezone.utc)
    req = outcome.request
    area = req.area
    weather_res = outcome.weather.result if isinstance(outcome.weather.result, WeatherResult) else None
    sat_res = outcome.satellite.result if isinstance(outcome.satellite.result, SatelliteResult) else None
    lines = [
        "CropScope Plain-Text Field Summary",
        "----------------------------------",
        f"Generated (UTC): {now_utc.strftime('%Y-%m-%d %H:%M UTC')}",
        f"Crop: {req.crop} | Growth stage: {req.growth_stage}",
        f"Area: {area.formatted_area()} | Perimeter: {area.perimeter_km:.3f} km",
        f"Bounds: {format_area_bounds(area)}",
        f"Center: {area.center[0]:.5f}, {area.center[1]:.5f} ({format_dms(*area.center)})",
    ]
    for warning in source_alignment_warnings(outcome):
        lines.append(f"Alignment warning: {warning}")
    if weather_res:
        summary = compute_agro_climatic_summary(weather_res)
        plan = compute_crop_water_plan(weather_res, req.crop, req.growth_stage)
        all_clear = all_clear_operation_days(weather_res)
        w_status = "saved historical" if outcome.weather.cached else "live"
        lines.extend([
            "",
            f"Weather ({w_status}, {weather_res.days[0].day} to {weather_res.days[-1].day}, {weather_res.timezone}):",
            f"  Rain total: {summary.total_rain_mm:.1f} mm | Ref ET0: {summary.total_et0_mm:.1f} mm | Net P-ET0: {summary.net_balance_mm:+.1f} mm",
            f"  Crop ETc (Kc={plan.kc:.2f}): {plan.total_etc_mm:.1f} mm | Crop net P-ETc: {plan.crop_net_balance_mm:+.1f} mm",
            f"  All-clear candidate days: {len(all_clear)} of {len(summary.days)}",
        ])
        rd = rain_days_summary(weather_res)
        if rd is not None:
            lines.append(f"  Wet vs dry days (>=1 mm): {rd['wet_days']} wet | {rd['dry_days']} dry ({rd['wet_share_pct']:.0f}% wet)")
        top_spray = best_spray_dates(weather_res)
        if top_spray:
            lines.append(f"  Best spray dates (ranked): {', '.join(d.isoformat() for d in top_spray)}")
        tr = thermal_risk_summary(weather_res)
        lines.append(
            f"  Thermal risk days: {tr['heat_warning_days']} heat (>=35 C) | "
            f"{tr['extreme_heat_days']} extreme (>=38 C) | {tr['cold_advisory_days']} cold (<=5 C) | "
            f"{tr['frost_hazard_days']} frost (<=2 C) | {tr['missing_min_temp_days']} missing min"
        )
        mean_dl = mean_daylight_seconds(weather_res)
        sr_range = sunrise_sunset_range(weather_res)
        if mean_dl is not None or sr_range is not None:
            dl_parts = []
            if mean_dl is not None:
                dl_parts.append(f"Mean {daylight_label(mean_dl)}")
            if sr_range is not None:
                dl_parts.append(f"Sunrise {sr_range[0]}-{sr_range[1]} | Sunset {sr_range[2]}-{sr_range[3]}")
            lines.append(f"  Daylight (local): {' | '.join(dl_parts)}")
    else:
        lines.extend(["", "Weather: unavailable"])
    if sat_res:
        s_status = "saved" if outcome.satellite.cached else "live"
        if sat_res.mean_ndvi is not None:
            lines.extend([
                "",
                f"Satellite ({s_status}, scene {sat_res.scene_id}, acquired {sat_res.acquired_at_utc.date()}):",
                f"  Mean NDVI: {sat_res.mean_ndvi:.3f} | Median NDVI: {sat_res.median_ndvi:.3f} | Usable pixels: {sat_res.valid_pixel_percent:.1f}%",
            ])
            skew = ndvi_skew_note(sat_res.mean_ndvi, sat_res.median_ndvi)
            if skew is not None:
                lines.append(f"  Mean-minus-median skew: {skew[0]:+.3f} - {skew[1]}")
            var_note = ndvi_variability_note(getattr(sat_res, "ndvi_std", None))
            if var_note:
                lines.append(f"  Variability: {var_note.replace('σ=', 'std=')}")
        else:
            lines.extend(["", f"Satellite ({s_status}, scene {sat_res.scene_id}): insufficient clear pixels ({sat_res.valid_pixel_percent:.1f}%)."])
    else:
        lines.extend(["", "Satellite: unavailable"])
    if outcome.suggestions:
        lines.extend(["", "Suggested checks:"])
        for idx, item in enumerate(outcome.suggestions, 1):
            lines.append(f"  {idx}. [{priority_label(item.candidate.priority)}] {item.candidate.title} - {item.candidate.action}")
    lines.extend([
        "",
        "Note: Decision support only. Forecast rain/ET0 are not soil moisture measurements,",
        "and NDVI describes greenness rather than disease or yield. Verify conditions on site.",
        "",
    ])
    return "\n".join(lines)


def generate_advisory_html(outcome: AnalysisOutcome, generated_at: datetime | None = None) -> str:
    """Generate a self-contained, printable HTML5 visual advisory report."""
    now_utc = generated_at or datetime.now(timezone.utc)
    timestamp_str = now_utc.strftime("%Y-%m-%d %H:%M:%S UTC")
    req = outcome.request
    area = req.area
    lat_c, lon_c = area.center
    esc = html.escape

    weather_res = outcome.weather.result if isinstance(outcome.weather.result, WeatherResult) else None
    sat_res = outcome.satellite.result if isinstance(outcome.satellite.result, SatelliteResult) else None

    alignment_warnings = source_alignment_warnings(outcome)
    alignment_html = (
        "<div class='disclaimer' style='margin-top:0;margin-bottom:14px;background:#fff7ed;border-color:#fdba74;'>"
        "<strong>Source Alignment Warnings:</strong><ul>"
        + "".join(f"<li>{esc(w)}</li>" for w in alignment_warnings)
        + "</ul></div>"
        if alignment_warnings else ""
    )
    weather_html = "<p class='muted'>Weather forecast unavailable for this run.</p>"
    if weather_res:
        summary = compute_agro_climatic_summary(weather_res)
        windows = evaluate_operational_windows(weather_res)
        plan = compute_crop_water_plan(weather_res, req.crop, req.growth_stage)
        deficit_run = longest_crop_deficit_run(plan)
        daily_gap = largest_daily_crop_gap(plan)
        alerts = generate_weather_alerts(weather_res)
        alerts_html = "".join(
            f"<li><strong>{esc(a.category)}:</strong> {esc(a.message)}</li>" for a in alerts
        )
        rows_html = []
        for d in summary.days:
            min_t = f"{d.min_temp_c:.1f}°C" if d.min_temp_c is not None else "—"
            wind = f"{d.wind_speed_max_kmh:.1f} km/h" if d.wind_speed_max_kmh is not None else "—"
            wind_direction = f"{wind_compass(d.wind_direction_deg)} ({d.wind_direction_deg:.0f}°)" if d.wind_direction_deg is not None else "—"
            rows_html.append(
                f"<tr><td>{esc(d.day.isoformat())}</td><td>{d.rain_mm:.1f}</td><td>{d.max_temp_c:.1f}</td>"
                f"<td>{esc(min_t)}</td><td>{esc(wind)}</td><td>{esc(wind_direction)}</td><td>{d.et0_mm:.1f}</td>"
                f"<td>{d.net_balance_mm:+.1f}</td><td>{esc(d.suitability)}</td></tr>"
            )
        rain_cov = rain_coverage_pct(plan)
        all_clear = all_clear_operation_days(weather_res)
        wind_dirs = wind_direction_summary(weather_res)
        extra_kpis = ""
        if rain_cov is not None:
            extra_kpis += f"<div class='kpi'><span>Rain Share of ETc</span><strong>{rain_cov:.0f}%</strong></div>"
        extra_kpis += f"<div class='kpi'><span>All-Clear Days</span><strong>{len(all_clear)} of {len(summary.days)}</strong></div>"
        if wind_dirs is not None:
            extra_kpis += f"<div class='kpi'><span>Dominant Wind</span><strong>{esc(wind_dirs[0])} ({wind_dirs[1]}/{len(summary.days)}d)</strong></div>"
        top_spray = best_spray_dates(weather_res)
        spray_note_html = (
            f"<p><strong>Best spray candidate dates (ranked):</strong> {esc(', '.join(d.isoformat() for d in top_spray))} (verify calm wind on site).</p>"
            if top_spray else ""
        )
        stale_html = (
            "<p style='color:#9a3412;'><strong>Forecast freshness:</strong> Stale forecast — refresh live before planning fieldwork.</p>"
            if forecast_is_stale(weather_res, now_utc=now_utc) else ""
        )
        weather_html = (
            f"{stale_html}<div class='kpi-grid'>"
            f"<div class='kpi'><span>7-Day Rain</span><strong>{summary.total_rain_mm:.1f} mm</strong></div>"
            f"<div class='kpi'><span>Crop ETc (Kc={plan.kc:.2f})</span><strong>{plan.total_etc_mm:.1f} mm</strong></div>"
            f"<div class='kpi'><span>Crop Net (P − ETc)</span><strong>{plan.crop_net_balance_mm:+.1f} mm ({esc(deficit_severity_tier(plan.crop_net_balance_mm))})</strong></div>"
            f"<div class='kpi'><span>Est. Deficit Vol.</span><strong>{plan.deficit_liters_per_acre:,.0f} L/ac</strong></div>"
            f"<div class='kpi'><span>Spray / Machinery Days</span><strong>{len(windows.spraying_favorable_days)} / {len(windows.machinery_accessible_days)} of 7</strong></div>"
            f"{extra_kpis}"
            f"</div>"
            f"{spray_note_html}"
            f"<ul class='alerts'>{alerts_html}</ul>"
            f"<table><thead><tr><th>Date</th><th>Rain (mm)</th><th>Max (°C)</th><th>Min</th><th>Wind</th><th>Dominant wind</th>"
            f"<th>ET₀ (mm)</th><th>Net (mm)</th><th>Suitability</th></tr></thead>"
            f"<tbody>{''.join(rows_html)}</tbody></table>"
        )
        if deficit_run is not None:
            weather_html += (
                f"<p><strong>Longest rain-below-ETc run:</strong> {deficit_run[2]} day(s), "
                f"{deficit_run[0].isoformat()} to {deficit_run[1].isoformat()} "
                f"(combined rain − ETc: {-deficit_run[3]:.2f} mm). "
                "This is not measured soil water or an irrigation instruction.</p>"
            )
        else:
            weather_html += "<p><strong>Longest rain-below-ETc run:</strong> No forecast dates with rain below estimated ETc.</p>"
        if daily_gap is not None:
            weather_html += (
                f"<p><strong>Largest single-day rain-below-ETc gap:</strong> {-daily_gap[1]:.2f} mm "
                f"on {daily_gap[0].isoformat()} ({daily_gap[2]} dates with rain below ETc). "
                "This is not measured soil water.</p>"
            )
        etc_range = crop_etc_summary(plan)
        if etc_range is not None:
            weather_html += (
                f"<p><strong>Daily crop ETc range:</strong> {etc_range[0]:.2f}–{etc_range[2]:.2f} mm/day "
                f"(mean {etc_range[1]:.2f} mm/day; peak on {etc_range[3].isoformat()}).</p>"
            )
        chance = rain_chance_outlook(weather_res)
        if chance is not None:
            weather_html += (
                f"<p><strong>Highest daily maximum precipitation probability:</strong> "
                f"{chance[1]:.0f}% on {chance[0].isoformat()} ({chance[2]} dates at or above 60%). "
                "This is not an hourly rain chance or a rain amount.</p>"
            )
        wind_outlook = wind_drift_outlook(weather_res)
        if wind_outlook is not None:
            weather_html += (
                f"<p><strong>Daily peak wind vs 15 km/h spray rule:</strong> {wind_outlook[2]} dates "
                f"at or above threshold; highest {wind_outlook[1]:.1f} km/h ({esc(wind_beaufort_label(wind_outlook[1]))}) "
                f"on {wind_outlook[0].isoformat()}; "
                f"{wind_outlook[3]} missing wind dates. Verify on-site conditions and product labels.</p>"
            )
        wind_range = wind_speed_summary(weather_res)
        if wind_range is not None:
            weather_html += (
                f"<p><strong>Daily peak wind range:</strong> mean {wind_range[0]:.1f} km/h "
                f"({wind_range[1]:.1f}–{wind_range[2]:.1f} km/h; {wind_range[3]} calm &lt;15 km/h; "
                f"{wind_range[4]} missing).</p>"
            )
        calm_dirs = wind_direction_on_calm_days(weather_res)
        if calm_dirs is not None:
            calm_str = ", ".join(f"{k} ({v}d)" for k, v in calm_dirs.items())
            weather_html += f"<p><strong>Wind direction on calm days (&lt;15 km/h):</strong> {esc(calm_str)}.</p>"
        hum_range = humidity_range_summary(weather_res)
        if hum_range is not None:
            weather_html += (
                f"<p><strong>Daily mean humidity range:</strong> {hum_range[0]:.0f}–{hum_range[2]:.0f}% "
                f"(mean {hum_range[1]:.0f}%; {hum_range[3]} dry &lt;40%; {hum_range[4]} missing).</p>"
            )
        water_rates = daily_water_rates(weather_res)
        if water_rates is not None:
            weather_html += (
                f"<p><strong>Daily average rain / ET₀:</strong> {water_rates[0]:.2f} mm/day rain · "
                f"{water_rates[1]:.2f} mm/day ET₀ ({esc(evaporative_demand_tier(water_rates[1]))} demand) · "
                f"{water_rates[2]} date(s) with ≥1 mm rain.</p>"
            )
        extremes = water_balance_extremes(weather_res)
        if extremes is not None:
            weather_html += (
                f"<p><strong>Net P − ET₀ extremes:</strong> driest {extremes[0].isoformat()} "
                f"({extremes[1]:+.1f} mm) · wettest {extremes[2].isoformat()} ({extremes[3]:+.1f} mm).</p>"
            )
        thermal_risks = thermal_risk_summary(weather_res)
        weather_html += (
            f"<p><strong>Thermal risk day counts:</strong> {thermal_risks['heat_warning_days']} heat (≥35 °C) · "
            f"{thermal_risks['extreme_heat_days']} extreme heat (≥38 °C) · "
            f"{thermal_risks['cold_advisory_days']} cold (≤5 °C) · "
            f"{thermal_risks['frost_hazard_days']} frost (≤2 °C) · "
            f"{thermal_risks['missing_min_temp_days']} missing min temp.</p>"
        )
        low_rain = longest_low_rain_run(weather_res)
        if low_rain is not None:
            weather_html += (
                f"<p><strong>Longest forecast low-rain stretch:</strong> {low_rain[2]} day(s), "
                f"{low_rain[0].isoformat()} to {low_rain[1].isoformat()} ({html.escape(weather_res.timezone)}). "
                "Each day has less than 1 mm of forecast rain; dry hours are not guaranteed.</p>"
            )
        else:
            weather_html += "<p><strong>Longest forecast low-rain stretch:</strong> No dates below 1 mm of forecast rain.</p>"
        rain_days = rain_days_summary(weather_res)
        if rain_days is not None:
            weather_html += (
                f"<p><strong>Wet vs dry forecast dates (≥1 mm):</strong> {rain_days['wet_days']} wet · "
                f"{rain_days['dry_days']} dry ({rain_days['wet_share_pct']:.1f}% wet).</p>"
            )
        if any(day.daylight_seconds is not None for day in summary.days):
            daylight_rows = []
            for day in summary.days:
                sunrise = day.sunrise_local[11:16] if day.sunrise_local else "—"
                sunset = day.sunset_local[11:16] if day.sunset_local else "—"
                duration = daylight_label(day.daylight_seconds) if day.daylight_seconds is not None else "—"
                daylight_rows.append(
                    f"<tr><td>{day.day.isoformat()}</td><td>{esc(sunrise)}</td>"
                    f"<td>{esc(sunset)}</td><td>{esc(duration)}</td></tr>"
                )
            mean_dl = mean_daylight_seconds(weather_res)
            sr_range = sunrise_sunset_range(weather_res)
            dl_notes = []
            if mean_dl is not None:
                dl_notes.append(f"Mean daylight: {daylight_label(mean_dl)}")
            if sr_range is not None:
                dl_notes.append(f"Sunrise: {sr_range[0]}–{sr_range[1]} · Sunset: {sr_range[2]}–{sr_range[3]} (local)")
            weather_html += (
                f"<h3>Local daylight ({esc(weather_res.timezone)})</h3>"
                "<p>Daylight is astronomical availability, not a verified safe fieldwork window.</p>"
                + (f"<p>{esc(' · '.join(dl_notes))}.</p>" if dl_notes else "")
                + "<table><thead><tr><th>Date</th><th>Sunrise</th><th>Sunset</th><th>Daylight</th></tr></thead>"
                f"<tbody>{''.join(daylight_rows)}</tbody></table>"
            )

    sat_html = "<p class='muted'>Satellite observation unavailable for this run.</p>"
    if sat_res:
        tci_bytes = getattr(sat_res, "true_color_png", None)
        ndvi_bytes = sat_res.ndvi_png
        imgs = []
        if tci_bytes:
            tci_b64 = base64.b64encode(tci_bytes).decode("ascii")
            imgs.append(
                f"<div class='img-card'><div class='img-title'>Sentinel-2 True Color (TCI)</div>"
                f"<img src='data:image/png;base64,{tci_b64}' alt='True Color Satellite View' /></div>"
            )
        if ndvi_bytes:
            ndvi_b64 = base64.b64encode(ndvi_bytes).decode("ascii")
            imgs.append(
                f"<div class='img-card'><div class='img-title'>Cloud-Masked NDVI Vigor</div>"
                f"<img src='data:image/png;base64,{ndvi_b64}' alt='NDVI Map' /></div>"
            )
        quads = getattr(sat_res, "quadrant_stats", None)
        uniformity = getattr(sat_res, "uniformity_score_pct", None)
        hotspot = summarize_scouting_hotspot(quads, uniformity)
        quad_html = ""
        if quads:
            ranking = compare_quadrant_ndvi(quads, sat_res.mean_ndvi)
            quad_items = "".join(
                f"<li><strong>{esc(qn)}:</strong> Mean NDVI {qv['mean_ndvi']:.3f} ({qv['low_vigor_pct']:.1f}% sparse/bare)</li>"
                for qn, qv in quads.items()
            )
            order_text = ", ".join(f"{row['rank']}. {row['quadrant']}" for row in ranking)
            comparison_items = "".join(
                f"<li>{esc(row['quadrant'])}: {row['delta_vs_field_ndvi']:+.3f} NDVI vs whole area</li>"
                for row in ranking if row["delta_vs_field_ndvi"] is not None
            )
            quad_html = (
                f"<p><strong>Spatial Scouting:</strong> {esc(hotspot)}</p>"
                + (f"<p><strong>Suggested scouting order:</strong> {esc(order_text)} "
                   "(quadrants with at least 10% usable pixels; inspect on site).</p>" if ranking else "")
                + f"<ul>{quad_items}</ul>"
                + (f"<p><strong>Quadrant comparison:</strong> eligible means vs whole-area mean.</p><ul>{comparison_items}</ul>" if comparison_items else "")
            )
            spread = quadrant_spread_summary(quads)
            if spread is not None:
                quad_html += f"<p><strong>Eligible quadrant spread:</strong> {spread[2]:.3f} NDVI (lowest {esc(spread[0])} vs highest {esc(spread[1])}).</p>"
            excluded = excluded_scouting_quadrants(quads)
            if excluded:
                ex_labels = ", ".join(
                    f"{esc(str(item['quadrant']))} ({item['valid_pct']:.1f}% usable)" if item["valid_pct"] is not None else f"{esc(str(item['quadrant']))} (coverage unavailable)"
                    for item in excluded
                )
                quad_html += f"<p><strong>Excluded from ranking (&lt;10% usable pixels):</strong> {ex_labels}</p>"
        diag_parts = [
            f"<p><strong>Scene age &amp; clear area:</strong> {scene_age_days(sat_res, as_of=now_utc)} day(s)"
            + (" (aged &gt;14 days)" if scene_is_aged(sat_res, as_of=now_utc) else "")
            + f" · ≈{valid_area_ha(sat_res):.2f} ha clear ({sat_res.valid_pixel_percent:.1f}% usable).</p>"
        ]
        skew = ndvi_skew_note(sat_res.mean_ndvi, sat_res.median_ndvi)
        if skew is not None:
            diag_parts.append(f"<p><strong>Mean − median NDVI skew:</strong> {skew[0]:+.3f} — {esc(skew[1])}</p>")
        var_note = ndvi_variability_note(getattr(sat_res, "ndvi_std", None))
        if var_note:
            diag_parts.append(f"<p><strong>NDVI variability:</strong> {esc(var_note)}</p>")
        grid = pixel_grid_summary(sat_res)
        if grid is not None:
            diag_parts.append(
                f"<p><strong>Pixel grid footprint:</strong> {grid.total_pixels:,} pixels "
                f"(≈{grid.usable_pixels_approx:,} usable, ≈{grid.masked_pixels_approx:,} masked · "
                f"approx. {grid.pixel_width_m:.1f} m × {grid.pixel_height_m:.1f} m/px).</p>"
            )
        sun_note = sun_elevation_note(getattr(sat_res, "sun_elevation", None))
        if sun_note:
            diag_parts.append(f"<p><strong>Solar illumination:</strong> {esc(sun_note)}</p>")
        dom_zone = dominant_canopy_zone(getattr(sat_res, "canopy_zones", None))
        if dom_zone is not None:
            diag_parts.append(f"<p><strong>Dominant canopy tier:</strong> {esc(dom_zone[0])} ({dom_zone[1]:.1f}% of clear pixels).</p>")
        cover_sum = canopy_cover_summary(getattr(sat_res, "canopy_zones", None))
        if cover_sum is not None:
            active_txt = f"{cover_sum['active_pct']:.1f}% active cover · " if cover_sum["active_pct"] is not None else ""
            diag_parts.append(
                f"<p><strong>Canopy cover summary:</strong> {active_txt}"
                f"dominant tier {esc(str(cover_sum['dominant_tier']))} ({cover_sum['dominant_pct']:.1f}% across {cover_sum['tier_count']} tiers).</p>"
            )
        diag_html = "".join(diag_parts)
        ndvi_val = f"{sat_res.mean_ndvi:.3f}" if sat_res.mean_ndvi is not None else "N/A"
        savi_val = f"{sat_res.mean_savi:.3f}" if getattr(sat_res, "mean_savi", None) is not None else "N/A"
        unif_val = f"{uniformity:.1f}%" if uniformity is not None else "N/A"
        sat_html = (
            f"<div class='kpi-grid'>"
            f"<div class='kpi'><span>Scene ID</span><strong>{esc(sat_res.scene_id)}</strong></div>"
            f"<div class='kpi'><span>Acquired</span><strong>{esc(sat_res.acquired_at_utc.strftime('%Y-%m-%d'))}</strong></div>"
            f"<div class='kpi'><span>Mean NDVI</span><strong>{esc(ndvi_val)}</strong></div>"
            f"<div class='kpi'><span>Mean SAVI</span><strong>{esc(savi_val)}</strong></div>"
            f"<div class='kpi'><span>Uniformity</span><strong>{esc(unif_val)}</strong></div>"
            f"</div>"
            f"<div class='img-row'>{''.join(imgs)}</div>"
            f"{diag_html}"
            f"{quad_html}"
        )

    sugg_html = "<p class='muted'>No supported management checks for this run.</p>"
    if outcome.suggestions:
        ev_summary = suggestion_evidence_summary(outcome)
        cards = [
            f"<p class='muted'><em>{esc(outcome.suggestion_source or '')} — "
            f"{esc(str(ev_summary['label']))} ({ev_summary['evidence_count']} evidence items)</em></p>"
        ]
        for idx, item in enumerate(outcome.suggestions, 1):
            ev = " ".join(e.text for e in item.evidence)
            p_label = priority_label(item.candidate.priority)
            cards.append(
                f"<div class='check'><h4>{idx}. {esc(item.candidate.title)} "
                f"<span class='muted'>[{esc(p_label)}]</span></h4>"
                f"<p>{esc(item.candidate.action)}</p>"
                f"<div class='muted'>Evidence: {esc(ev)}</div></div>"
            )
        sugg_html = "".join(cards)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>CropScope Field Advisory — {esc(req.crop)}</title>
  <style>
    body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; color: #0f172a; margin: 24px auto; max-width: 920px; padding: 0 16px; line-height: 1.5; }}
    .header {{ display: flex; justify-content: space-between; align-items: flex-start; border-bottom: 2px solid #0f172a; padding-bottom: 12px; margin-bottom: 18px; gap: 12px; }}
    .title {{ font-size: 22px; font-weight: 700; margin: 0; }}
    .muted {{ color: #475569; font-size: 13px; }}
    .print-btn {{ background: #d9480f; color: #fff; border: none; padding: 8px 14px; font-weight: 600; cursor: pointer; }}
    h2 {{ font-size: 16px; text-transform: uppercase; letter-spacing: 0.05em; border-bottom: 1px solid #cbd5e1; padding-bottom: 4px; margin-top: 22px; }}
    .kpi-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 10px; margin: 12px 0; }}
    .kpi {{ border: 1px solid #cbd5e1; padding: 10px 12px; background: #f8fafc; }}
    .kpi span {{ display: block; font-size: 11px; text-transform: uppercase; color: #475569; }}
    .kpi strong {{ font-size: 15px; }}
    table {{ width: 100%; border-collapse: collapse; margin-top: 10px; font-size: 13px; }}
    th, td {{ border: 1px solid #cbd5e1; padding: 6px 8px; text-align: left; }}
    th {{ background: #f1f5f9; }}
    .img-row {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 14px; margin: 12px 0; }}
    .img-card {{ border: 1px solid #cbd5e1; padding: 8px; background: #fff; }}
    .img-title {{ font-size: 12px; font-weight: 600; margin-bottom: 6px; text-transform: uppercase; }}
    .img-card img {{ width: 100%; height: auto; display: block; image-rendering: pixelated; }}
    .check {{ border-left: 3px solid #d9480f; padding: 6px 12px; margin-bottom: 10px; background: #fff7ed; }}
    .check h4 {{ margin: 0 0 4px 0; }}
    .disclaimer {{ margin-top: 24px; padding: 12px; background: #f1f5f9; border: 1px solid #cbd5e1; font-size: 12px; }}
    @media print {{ .print-btn {{ display: none; }} body {{ margin: 0; }} }}
  </style>
</head>
<body>
  <div class="header">
    <div>
      <h1 class="title">CropScope — Field Advisory Report</h1>
      <div class="muted">Generated: {esc(timestamp_str)} · Crop: <strong>{esc(req.crop)}</strong> ({esc(req.growth_stage)})</div>
      <div class="muted">Area: {esc(area.formatted_area())} · Approx. span: {area.width_km:.3f} km E–W × {area.height_km:.3f} km N–S · Perimeter: {area.perimeter_km:.3f} km · Center: {lat_c:.5f}°, {lon_c:.5f}° ({esc(format_dms(lat_c, lon_c))})</div>
    </div>
    <button class="print-btn" onclick="window.print()">Print / Save PDF</button>
  </div>
  <p class="muted"><strong>Stage Guidance:</strong> {esc(get_growth_stage_guidance(req.growth_stage))}</p>
  {alignment_html}
  <h2>1. 7-Day Agro-Climatic &amp; Crop Water Forecast</h2>
  {weather_html}
  <h2>2. Sentinel-2 Satellite Canopy Observation</h2>
  {sat_html}
  <h2>3. Prioritized Field Checks</h2>
  {sugg_html}
  <div class="disclaimer">
    <strong>Scientific Boundaries:</strong> CropScope is a decision-support prototype. Forecast weather and FAO-56 Kc estimates are not soil moisture sensor readings, and NDVI indicates spectral greenness rather than specific crop disease or yield. Always inspect conditions on site before irrigating or applying agrochemicals.
  </div>
</body>
</html>"""


