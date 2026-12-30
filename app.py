"""CropScope: selected-area weather and Sentinel-2 vegetation processing."""

import base64
import hashlib
import os
import re
from pathlib import Path
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent / ".env", override=False)

import folium
import pandas as pd
import streamlit as st

# Automatically sync Streamlit Cloud Secrets (st.secrets) to os.environ for cloud deployments
try:
    for _k, _v in getattr(st, "secrets", {}).items():
        if isinstance(_v, str) and _k not in os.environ:
            os.environ[_k] = _v
except Exception:
    pass
from folium.plugins import Draw, Geocoder, LocateControl
from streamlit_folium import st_folium

from agronomy import (
    COMMON_CROPS,
    GROWTH_STAGE_GUIDANCE,
    compute_agro_climatic_summary,
    compute_crop_water_plan,
    crop_etc_summary,
    crop_stage_water_comparison,
    daily_water_rates,
    deficit_severity_tier,
    evaporative_demand_tier,
    compare_forecast_days,
    cumulative_gdd_base10,
    all_clear_operation_days,
    best_spray_dates,
    operation_windows_summary,
    spray_window_summary,
    evaluate_operational_windows,
    evaluate_operation_day,
    generate_weather_alerts,
    get_growth_stage_guidance,
    longest_low_rain_run,
    longest_crop_deficit_run,
    largest_daily_crop_gap,
    rain_coverage_pct,
    rain_days_summary,
    rain_chance_outlook,
    humidity_outlook,
    humidity_range_summary,
    diurnal_temp_range_outlook,
    frost_risk_outlook,
    heat_stress_outlook,
    wind_drift_outlook,
    wind_direction_on_calm_days,
    wind_speed_summary,
    weekly_temp_summary,
    water_balance_extremes,
    summarize_canopy_health,
)
from analysis import AnalysisOutcome, SourceState, analyze as run_analysis, source_alignment_warnings, source_status_rows, suggestion_evidence_summary
from cache import CacheStore
from recommendations import priority_label
import chatbot
if not hasattr(chatbot, "chat_with_kisan_mitra"):
    import importlib
    importlib.reload(chatbot)
from chatbot import (
    build_farmer_dossier,
    chat_with_kisan_mitra,
    get_dossier_summary_stats,
    is_easter_egg_query,
)
from easter_egg import render_orbital_recon_easter_egg
from globe import build_globe_html, is_location_sunlit
import i18n
if not hasattr(i18n, "format_crop_label"):
    import importlib
    importlib.reload(i18n)
from i18n import (
    SUPPORTED_LANGUAGES,
    format_crop_label,
    format_mode_label,
    format_stage_label,
    get_code_from_label,
    get_language_names,
    get_quick_prompts,
    t,
)
import location
if not hasattr(location, "parse_boundary_string"):
    import importlib
    importlib.reload(location)

from location import (
    LocationError,
    SAMPLE_AREA,
    SAMPLE_PRESETS,
    area_from_coordinates,
    area_shape_note,
    format_dms,
    generate_area_geojson_str,
    get_ip_location,
    import_geojson_rectangle,
    import_kml_rectangle,
    import_bundle_rectangle,
    parse_boundary_string,
    parse_coordinate_string,
    rectangle_from_geojson,
    search_locations,
    sentinel2_coverage_note,
    validate_rectangle,
)
from models import AnalysisArea, AnalysisRequest, SatelliteResult, WeatherResult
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
from satellite import active_vegetation_pct, compare_quadrant_ndvi, dominant_canopy_zone, excluded_scouting_quadrants, ndvi_skew_note, ndvi_variability_note, observation_coverage, pixel_grid_summary, quadrant_spread_summary, rank_scouting_quadrants, scene_age_days, scene_is_aged, summarize_scouting_hotspot, sun_elevation_note, valid_area_ha
from sharing import SETUP_KEYS, build_setup_summary, build_setup_url, parse_setup_params
from weather import daylight_label, daylight_outlook, forecast_freshness, forecast_is_stale, highest_et0_day, mean_daylight_seconds, optional_data_coverage, sunrise_sunset_range, wettest_day, wind_beaufort_label, wind_compass, wind_direction_summary, windiest_day
from auth import (
    SESSION_ACTIVE_CHAT_KEY,
    compute_scan_trend_metrics,
    get_active_field,
    get_current_farmer,
    is_authenticated,
    record_scan_outcome,
    render_auth_drawer,
    render_auth_header_widget,
    render_farm_analytics_panel,
    render_farmer_fields_selector,
    render_save_field_widget,
    set_active_field,
)
from db.chat import create_chat_session, get_chat_history, list_chat_sessions, save_chat_message
from db.scans import list_scans_for_farmer


def add_map_layers(map_obj: folium.Map) -> None:
    """Add labeled basemaps and toggleable reference overlays so farmers can easily orient themselves."""
    # 1. Primary Base Layer: Satellite + Labels (Hybrid)
    # Provides sub-meter satellite imagery with crystal-clear village names, town labels, roads, and boundaries.
    folium.TileLayer(
        tiles="https://mt1.google.com/vt/lyrs=y&x={x}&y={y}&z={z}",
        attr="&copy; Google Maps",
        name="🛰️ Satellite + Labels (Hybrid)",
        max_zoom=20,
    ).add_to(map_obj)

    # 2. Detailed OpenStreetMap: High-contrast street, village, and topography labels
    folium.TileLayer(
        tiles="https://tile.openstreetmap.org/{z}/{x}/{y}.png",
        attr='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
        name="🗺️ OpenStreetMap (Villages & Roads)",
        max_zoom=19,
    ).add_to(map_obj)

    # 3. Google Maps Standard Roadmap: Comprehensive road network and place markers
    folium.TileLayer(
        tiles="https://mt1.google.com/vt/lyrs=m&x={x}&y={y}&z={z}",
        attr="&copy; Google Maps",
        name="📍 Google Maps (Roads & Labels)",
        max_zoom=20,
    ).add_to(map_obj)

    # 4. Pure Optical Satellite Imagery (Esri World Imagery) - clean view of crop fields without labels
    folium.TileLayer(
        tiles="https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
        attr="&copy; Esri World Imagery",
        name="🛰️ Satellite View (Pure Optical, Sub-Meter)",
        max_zoom=19,
    ).add_to(map_obj)

    # Reference Overlays (can be checked on top of ANY active base layer)
    folium.TileLayer(
        tiles="https://server.arcgisonline.com/ArcGIS/rest/services/Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}",
        attr="&copy; Esri World Boundaries and Places",
        name="🏷️ Village & Place Names Overlay",
        overlay=True,
        control=True,
        show=False,
        max_zoom=19,
    ).add_to(map_obj)

    folium.TileLayer(
        tiles="https://server.arcgisonline.com/ArcGIS/rest/services/Reference/World_Transportation/MapServer/tile/{z}/{y}/{x}",
        attr="&copy; Esri World Transportation",
        name="🛣️ Roads & Highways Overlay",
        overlay=True,
        control=True,
        show=False,
        max_zoom=19,
    ).add_to(map_obj)

    folium.LayerControl(position="topright", collapsed=True).add_to(map_obj)


def get_draw_map_initial_location() -> tuple[list[float], int]:
    """Determine best initial map center and zoom level so farmer is directly near farmland."""
    # 1. Explicit user jump via session state focus
    if "draw_map_focus_target" in st.session_state:
        focus = st.session_state["draw_map_focus_target"]
        if isinstance(focus, (list, tuple)) and len(focus) == 2:
            return [float(focus[0]), float(focus[1])], st.session_state.get("draw_map_focus_zoom", 14)

    # 2. Existing drawn rectangle in session state
    drawings = st.session_state.get("map_drawings", [])
    if drawings:
        try:
            drawn_area = rectangle_from_geojson(drawings[0])
            return list(drawn_area.center), 15
        except Exception:
            pass

    # 3. GPS Coordinates detected or entered
    gps_coords = st.session_state.get("my_location_coords")
    if gps_coords and len(gps_coords) >= 2:
        try:
            return [float(gps_coords[0]), float(gps_coords[1])], 14
        except Exception:
            pass

    # 4. Saved active field for logged-in farmer
    try:
        active_f = get_active_field()
        if active_f and "latitude" in active_f and "longitude" in active_f:
            return [float(active_f["latitude"]), float(active_f["longitude"])], 15
    except Exception:
        pass

    # 5. Query parameters fallback
    try:
        qp_lat = st.query_params.get("user_lat")
        qp_lon = st.query_params.get("user_lon")
        if qp_lat and qp_lon:
            return [float(qp_lat), float(qp_lon)], 14
    except Exception:
        pass

    # 6. Default to agricultural heartland (Karnal, Haryana agricultural hub - [29.6857, 76.9905], zoom 10)
    return [29.6857, 76.9905], 10


def draw_area() -> tuple[AnalysisArea | None, str | None]:
    lang = st.session_state.get("selected_language", "en")
    st.markdown(
        f"""
        <div style="background: var(--ink-2, #181d24); border: 1px solid var(--line, #28303d); border-radius: 6px; padding: 12px 16px; margin-bottom: 12px;">
            <div style="font-weight: 600; font-size: 14px; color: var(--paper, #f0f3f6); margin-bottom: 4px;">
                {t('draw_map_heading', lang)}
            </div>
            <div style="font-size: 12.5px; color: var(--sand, #a8b3cf); line-height: 1.5;">
                • <strong>Labelled Satellite View</strong>: Village names, town labels, roads, and boundaries are overlaid directly on satellite imagery so you know exactly where your farm is.<br>
                • <strong>Switch Map Styles</strong>: Click the layer icon (top right <span style="font-size:14px;">⛶</span>) to switch between <strong>Satellite + Labels (Hybrid)</strong>, <strong>OpenStreetMap</strong>, <strong>Google Maps</strong>, or <strong>Pure Satellite</strong>. Toggle place names or roads overlays anytime.<br>
                • <strong>Draw Field</strong>: Click the rectangle icon (<strong>⬚</strong>) on the top-left toolbar and drag over your field. Use the trash can (<strong>🗑️</strong>) to clear before drawing another.<br>
                • <strong>Search & GPS</strong>: Use the search glass (<strong>🔍</strong>) on the map to search any village, town, or PIN code, or click the crosshairs (<strong>🎯</strong>) to fly to your GPS position.
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    preset_jumps = {
        "🌾 Karnal (Haryana)": ([29.6857, 76.9905], 14),
        "🚜 Ludhiana (Punjab)": ([30.9010, 75.8573], 14),
        "🌱 Nashik (Maharashtra)": ([19.9975, 73.7898], 14),
        "🌾 Guntur (Andhra)": ([16.3067, 80.4365], 14),
        "🥖 Beauce (France)": ([48.2500, 1.7000], 14),
        "🍇 Salinas (USA)": ([36.6777, -121.6555], 14),
        "🌾 Riverina (Australia)": ([-34.4500, 146.0500], 14),
    }

    def _on_focus_pill_change():
        pill = st.session_state.get("draw_quick_focus_pill")
        if pill and pill in preset_jumps:
            coords, zoom = preset_jumps[pill]
            st.session_state["draw_map_focus_target"] = coords
            st.session_state["draw_map_focus_zoom"] = zoom
            st.session_state.map_drawings = []

    col_pill_label, col_pills = st.columns([1.3, 5.7], vertical_alignment="center")
    with col_pill_label:
        st.caption(f"**{t('draw_quick_focus_label', lang)}**")
    with col_pills:
        st.pills(
            t("draw_quick_focus_label", lang),
            list(preset_jumps.keys()),
            key="draw_quick_focus_pill",
            on_change=_on_focus_pill_change,
            label_visibility="collapsed",
        )

    initial_loc, initial_zoom = get_draw_map_initial_location()

    focus_key = st.session_state.get("draw_quick_focus_pill", "default")
    map_key = f"area_map_{focus_key}"

    map_view = folium.Map(
        location=initial_loc,
        zoom_start=initial_zoom,
        max_zoom=20,
        control_scale=True,
        tiles=None,
    )
    add_map_layers(map_view)
    Geocoder(collapsed=True).add_to(map_view)
    LocateControl(auto_start=False, flyTo=True, keepCurrentZoomLevel=False).add_to(map_view)
    Draw(
        export=False,
        draw_options={"rectangle": True, "polyline": False, "polygon": False, "circle": False, "circlemarker": False, "marker": False},
        edit_options={"edit": True, "remove": True},
    ).add_to(map_view)
    map_state = st_folium(
        map_view,
        key=map_key,
        height=480,
        use_container_width=True,
        returned_objects=["all_drawings"],
    )

    # None is the component's initial return. An empty list means the user
    # removed the drawing, so it must clear the selected geometry too.
    drawings = map_state.get("all_drawings") if map_state else None
    if drawings is not None:
        st.session_state.map_drawings = drawings
    drawings = st.session_state.get("map_drawings", [])
    if not drawings:
        return None, None
    if len(drawings) != 1:
        return None, "Keep one rectangle on the map. Use the trash tool to remove extra drawings."
    try:
        return rectangle_from_geojson(drawings[0]), None
    except LocationError as exc:
        return None, str(exc)


def render_search_autocomplete_script() -> None:
    st.components.v1.html(
        """
        <script>
        (function() {
          const parentDoc = window.parent.document;
          if (!parentDoc) return;

          function getSearchInput() {
            return parentDoc.querySelector('input[placeholder*="Karnal"]') ||
                   parentDoc.querySelector('input[aria-label="Search location"]') ||
                   parentDoc.querySelector('div[data-testid="stTextInput"] input');
          }

          let dropdown = parentDoc.getElementById("cs-search-autocomplete");
          if (!dropdown) {
            dropdown = parentDoc.createElement("div");
            dropdown.id = "cs-search-autocomplete";
            dropdown.style.cssText = [
              "position: fixed",
              "z-index: 999999",
              "background: var(--ink-1, #0c0e11)",
              "border: 1px solid var(--signal, #ff6a1a)",
              "border-radius: 0px",
              "box-shadow: 0 10px 28px rgba(0,0,0,0.35)",
              "max-height: 280px",
              "overflow-y: auto",
              "display: none",
              "font-family: var(--font-mono, monospace)",
              "font-size: 12.5px",
              "box-sizing: border-box"
            ].join(";");
            parentDoc.body.appendChild(dropdown);
          } else {
            dropdown.style.position = "fixed";
          }

          let debounceTimer = null;
          let abortController = null;
          let activeIndex = -1;
          let currentResults = [];
          let isSelecting = false;

          function positionDropdown(input) {
            const targetInput = input || getSearchInput();
            if (!targetInput) return;
            const rect = targetInput.getBoundingClientRect();
            if (rect.width === 0 || rect.height === 0) return;
            dropdown.style.position = "fixed";
            dropdown.style.top = (rect.bottom + 4) + "px";
            dropdown.style.left = rect.left + "px";
            dropdown.style.width = rect.width + "px";
          }

          function highlightIndex(idx) {
            activeIndex = idx;
            const rows = dropdown.children;
            for (let i = 0; i < rows.length; i++) {
              rows[i].style.background = i === activeIndex ? "var(--ink-2, rgba(255, 106, 26, 0.22))" : "var(--ink-1, transparent)";
            }
          }

          function selectItem(input, item) {
            isSelecting = true;
            clearTimeout(debounceTimer);
            if (abortController) {
              abortController.abort();
              abortController = null;
            }
            dropdown.style.display = "none";
            dropdown.innerHTML = "";
            activeIndex = -1;
            currentResults = [];

            const queryName = [item.name, item.admin1, item.country].filter(Boolean).join(", ");
            const nativeSetter = Object.getOwnPropertyDescriptor(window.parent.HTMLInputElement.prototype, "value").set;
            if (nativeSetter) {
              nativeSetter.call(input, queryName);
            } else {
              input.value = queryName;
            }
            input.dispatchEvent(new Event("input", { bubbles: true }));
            input.dispatchEvent(new Event("change", { bubbles: true }));
            input.dispatchEvent(new window.parent.KeyboardEvent("keydown", { key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true }));

            setTimeout(() => {
              isSelecting = false;
              dropdown.style.display = "none";
              dropdown.innerHTML = "";
            }, 600);
          }

          function renderResults(input, results) {
            if (isSelecting) {
              dropdown.style.display = "none";
              dropdown.innerHTML = "";
              return;
            }
            currentResults = results || [];
            activeIndex = -1;
            dropdown.innerHTML = "";
            if (!currentResults || currentResults.length === 0) {
              dropdown.style.display = "none";
              return;
            }
            positionDropdown(input);
            currentResults.forEach((item, idx) => {
              const row = parentDoc.createElement("div");
              row.style.cssText = [
                "padding: 8px 12px",
                "cursor: pointer",
                "border-bottom: 1px solid var(--line, rgba(255,255,255,0.06))",
                "display: flex",
                "justify-content: space-between",
                "align-items: center",
                "color: var(--bone, #e6edf3)",
                "background: var(--ink-1, transparent)",
                "transition: background 0.12s ease"
              ].join(";");
              const left = parentDoc.createElement("div");
              left.innerHTML = `<span style="font-weight: 600; color: var(--signal, #ff6a1a);">📍 ${item.name}</span> <span style="color: var(--bone-3, #8b949e); font-size: 11.5px;">${[item.admin1, item.country].filter(Boolean).join(", ")}</span>`;
              const right = parentDoc.createElement("div");
              right.style.cssText = "color: var(--bone-3, #7d8590); font-size: 11px; font-family: monospace; white-space: nowrap; margin-left: 8px;";
              right.textContent = `${item.latitude ? item.latitude.toFixed(2) : ""}°, ${item.longitude ? item.longitude.toFixed(2) : ""}°`;
              row.appendChild(left);
              row.appendChild(right);

              row.addEventListener("mouseenter", () => highlightIndex(idx));
              row.addEventListener("mousedown", (e) => {
                e.preventDefault();
                e.stopPropagation();
                selectItem(input, item);
              });
              dropdown.appendChild(row);
            });
            dropdown.style.display = "block";
            positionDropdown(input);
          }

          function attachAutocomplete() {
            const input = getSearchInput();
            if (!input || input.dataset.hasAutocomplete === "true") return;
            input.dataset.hasAutocomplete = "true";

            input.addEventListener("input", function() {
              if (isSelecting) {
                clearTimeout(debounceTimer);
                dropdown.style.display = "none";
                dropdown.innerHTML = "";
                return;
              }
              const q = input.value.trim();
              clearTimeout(debounceTimer);
              if (abortController) {
                abortController.abort();
                abortController = null;
              }
              if (q.length < 2) {
                dropdown.style.display = "none";
                dropdown.innerHTML = "";
                currentResults = [];
                activeIndex = -1;
                return;
              }
              debounceTimer = setTimeout(() => {
                if (isSelecting) return;
                abortController = new AbortController();
                fetch(`https://geocoding-api.open-meteo.com/v1/search?name=${encodeURIComponent(q)}&count=6&language=en&format=json`, { signal: abortController.signal })
                  .then(res => res.json())
                  .then(data => {
                    if (isSelecting) return;
                    renderResults(input, data.results || []);
                  })
                  .catch(err => {
                    if (err.name !== 'AbortError') {
                      dropdown.style.display = "none";
                    }
                  });
              }, 180);
            });

            input.addEventListener("keydown", function(e) {
              if (e.key === "Enter") {
                clearTimeout(debounceTimer);
                if (abortController) {
                  abortController.abort();
                  abortController = null;
                }
                if (dropdown.style.display !== "none" && activeIndex >= 0 && currentResults[activeIndex]) {
                  e.preventDefault();
                  selectItem(input, currentResults[activeIndex]);
                } else {
                  dropdown.style.display = "none";
                  dropdown.innerHTML = "";
                  activeIndex = -1;
                  currentResults = [];
                }
                return;
              }
              if (dropdown.style.display === "none") return;
              if (e.key === "ArrowDown") {
                e.preventDefault();
                highlightIndex(Math.min(activeIndex + 1, currentResults.length - 1));
              } else if (e.key === "ArrowUp") {
                e.preventDefault();
                highlightIndex(Math.max(activeIndex - 1, 0));
              } else if (e.key === "Escape") {
                dropdown.style.display = "none";
                dropdown.innerHTML = "";
                activeIndex = -1;
              }
            });

            input.addEventListener("blur", function() {
              setTimeout(() => {
                if (!isSelecting) {
                  dropdown.style.display = "none";
                }
              }, 150);
            });

            parentDoc.addEventListener("mousedown", function(e) {
              if (!dropdown.contains(e.target) && e.target !== input) {
                clearTimeout(debounceTimer);
                if (abortController) {
                  abortController.abort();
                  abortController = null;
                }
                dropdown.style.display = "none";
                dropdown.innerHTML = "";
              }
            });

            const onReposition = () => positionDropdown(input);
            window.parent.addEventListener("resize", onReposition);
            window.parent.addEventListener("scroll", onReposition, true);
          }

          attachAutocomplete();
          try {
            if (window.parent.__cropscope_autocomplete_observer) {
              window.parent.__cropscope_autocomplete_observer.disconnect();
            }
            const observer = new (window.parent.MutationObserver || MutationObserver)(() => {
              attachAutocomplete();
            });
            window.parent.__cropscope_autocomplete_observer = observer;
            observer.observe(parentDoc.body, { childList: true, subtree: true });
          } catch(e) {}
          if (!window.parent.__cropscope_autocomplete_poll) {
            window.parent.__cropscope_autocomplete_poll = true;
            const pollTimer = setInterval(attachAutocomplete, 400);
            setTimeout(() => clearInterval(pollTimer), 10000);
          }
        })();
        </script>
        """,
        height=0,
    )


def render_copy_tooltip_suppression_script() -> None:
    """Suppress floating 'Copy to clipboard' tooltips when hovering over copy icons."""
    st.components.v1.html(
        """
        <script>
        (function() {
          try {
            const doc = window.parent.document;
            if (!doc) return;
            if (window.parent.__cropscope_copy_tooltip_initialized) return;
            window.parent.__cropscope_copy_tooltip_initialized = true;

            let scheduled = false;
            function suppressCopyTooltips() {
              scheduled = false;
              const codeBtns = doc.querySelectorAll('div[data-testid="stCode"] button, div[data-testid="stCode"] [data-testid="stBaseButton-elementToolbar"], .stCopyButton');
              codeBtns.forEach(btn => {
                btn.removeAttribute('title');
                const target = btn.closest('[data-testid="stTooltipHoverTarget"]') || btn.parentElement;
                if (target && target !== btn) {
                  target.style.pointerEvents = 'none';
                  btn.style.pointerEvents = 'auto';
                }
              });

              const tooltips = doc.querySelectorAll('[data-testid="stTooltipContent"], [role="tooltip"], .stTooltipContent');
              tooltips.forEach(t => {
                const text = (t.textContent || '').trim().toLowerCase();
                if (text.includes('copy to clipboard') || text === 'copied') {
                  const container = t.closest('[class*="e1wa7l460"]') || t.parentElement || t;
                  container.style.display = 'none';
                  container.style.opacity = '0';
                  container.style.visibility = 'hidden';
                  container.style.pointerEvents = 'none';
                }
              });
            }

            suppressCopyTooltips();
            const observer = new MutationObserver(() => {
              if (!scheduled) {
                scheduled = true;
                window.parent.requestAnimationFrame(suppressCopyTooltips);
              }
            });
            observer.observe(doc.body, { childList: true, subtree: true });
          } catch(e) {}
        })();
        </script>
        """,
        height=0,
    )


def search_location_area() -> tuple[AnalysisArea | None, str | None]:
    lang = st.session_state.get("selected_language", "en")
    st.write("Search any town, agricultural region, landmark, or farm address worldwide.")
    render_search_autocomplete_script()

    preset_labels = {
        "🌾 Karnal, India": "Karnal, Haryana, India",
        "🥖 Beauce, France": "Beauce, France",
        "🍇 Salinas, California": "Salinas, California",
        "🌾 Riverina, Australia": "Riverina, New South Wales, Australia",
        "🌽 Des Moines, Iowa": "Des Moines, Iowa",
        "🍅 Foggia, Italy": "Foggia, Puglia, Italy",
    }

    def _on_pill_change():
        pill = st.session_state.get("search_preset_pill")
        if pill and pill in preset_labels:
            st.session_state["location_search_input"] = preset_labels[pill]

    st.pills(
        t("search_pills_label", lang),
        list(preset_labels.keys()),
        key="search_preset_pill",
        on_change=_on_pill_change,
    )

    if "location_search_input" not in st.session_state:
        st.session_state["location_search_input"] = ""

    col_search, col_extent = st.columns([3, 1])
    with col_search:
        search_query = st.text_input(
            "Search location",
            placeholder="e.g. Karnal, Beauce, Salinas Valley, Wagga Wagga, Foggia...",
            help="Type a place name, region, or city. Autocomplete suggestions appear as you type.",
            key="location_search_input",
        )
    with col_extent:
        extent_choice = st.selectbox(
            "Field extent (side)",
            ["250 m (~6 ha)", "500 m (~25 ha)", "1.0 km (~100 ha)", "2.0 km (~400 ha)"],
            index=1,
            help="Select the analysis square size centered on the search target.",
            key="search_loc_extent_select",
        )
        side_km = {
            "250 m (~6 ha)": 0.25,
            "500 m (~25 ha)": 0.50,
            "1.0 km (~100 ha)": 1.00,
            "2.0 km (~400 ha)": 2.00,
        }.get(extent_choice, 0.50)

    if not search_query.strip():
        st.caption("Type any town, farm district, or landmark to retarget. Displaying default orbital preview:")
        preview_area(SAMPLE_AREA, location_title="Karnal Farmland, Haryana (Preset)")
        return SAMPLE_AREA, None

    try:
        results = search_locations(search_query)
    except LocationError as exc:
        return None, str(exc)

    if not results:
        return None, f"No locations found for '{search_query}'. Try a nearby town or broader region."

    labels = [f"{r['label']} ({r['latitude']:.4f}°, {r['longitude']:.4f}°)" for r in results]
    selected_idx = 0
    if len(labels) > 1:
        chosen_label = st.selectbox(
            "Multiple matching places found — select your target:",
            labels,
            index=0,
            key="search_match_select",
        )
        selected_idx = labels.index(chosen_label)

    match = results[selected_idx]
    lat, lon = match["latitude"], match["longitude"]
    st.success(f"📍 Selected: **{match['label']}** (`{lat:.5f}°, {lon:.5f}°`)")

    try:
        area = area_from_coordinates(lat, lon, side_km=side_km)
    except LocationError as exc:
        return None, str(exc)

    st.caption(f"Area extent: **{area.formatted_area()}**")
    preview_area(area, location_title=match["label"])
    return area, None


def coordinate_area() -> tuple[AnalysisArea | None, str | None]:
    lang = st.session_state.get("selected_language", "en")
    st.write("Enter the latitude and longitude of your field or specify boundary edges.")
    coord_entry_type = st.radio(
        t("coord_mode_label", lang),
        ["Center Point (Latitude & Longitude)", "Four-Corner Boundary (N/S/W/E)"],
        index=None if "coord_entry_type" in st.session_state else 0,
        format_func=lambda x: t(f"entry_{x}", lang),
        horizontal=True,
        key="coord_entry_type",
    )
    if coord_entry_type == "Center Point (Latitude & Longitude)":
        if "coord_center_lat" not in st.session_state:
            st.session_state["coord_center_lat"] = float(SAMPLE_AREA.center[0])
        if "coord_center_lon" not in st.session_state:
            st.session_state["coord_center_lon"] = float(SAMPLE_AREA.center[1])

        def _sync_pasted_center() -> None:
            raw = st.session_state.get("coord_paste_input", "").strip()
            if raw:
                try:
                    parsed_lat, parsed_lon = parse_coordinate_string(raw)
                    st.session_state["coord_center_lat"] = float(parsed_lat)
                    st.session_state["coord_center_lon"] = float(parsed_lon)
                    st.session_state["coord_paste_error"] = None
                except LocationError as exc:
                    st.session_state["coord_paste_error"] = str(exc)
            else:
                st.session_state["coord_paste_error"] = None

        pasted = st.text_input(
            "Paste coordinates (optional quick-fill)",
            placeholder="e.g. 29.7495, 77.0502 or 48.25° N, 1.70° E",
            help="Type or paste latitude and longitude in any standard format and press Enter to auto-fill.",
            key="coord_paste_input",
            on_change=_sync_pasted_center,
        )
        if st.session_state.get("coord_paste_error"):
            st.caption(f":warning: {st.session_state['coord_paste_error']}")

        c1, c2, c3 = st.columns([2, 2, 2])
        with c1:
            lat = st.number_input(
                "Latitude",
                min_value=-90.0,
                max_value=90.0,
                format="%.6f",
                step=0.0001,
                key="coord_center_lat",
            )
        with c2:
            lon = st.number_input(
                "Longitude",
                min_value=-180.0,
                max_value=180.0,
                format="%.6f",
                step=0.0001,
                key="coord_center_lon",
            )
        with c3:
            extent_choice = st.selectbox(
                "Field extent (side)",
                ["250 m (~6 ha)", "500 m (~25 ha)", "1.0 km (~100 ha)", "2.0 km (~400 ha)"],
                index=1,
                help="CropScope analyzes a square field window centered on your coordinates (0.01 - 9.0 km²).",
                key="coord_extent_select",
            )
            side_km = {
                "250 m (~6 ha)": 0.25,
                "500 m (~25 ha)": 0.50,
                "1.0 km (~100 ha)": 1.00,
                "2.0 km (~400 ha)": 2.00,
            }.get(extent_choice, 0.50)

        try:
            area = area_from_coordinates(lat, lon, side_km=side_km)
        except LocationError as exc:
            return None, str(exc)

        st.caption(f"Area extent: **{area.formatted_area()}** (Center: {lat:.5f}°, {lon:.5f}°)")
        preview_area(area, location_title=f"Field ({lat:.4f}°, {lon:.4f}°)")
        return area, None
    else:
        st.write("Enter the rectangle edges in decimal degrees. West and east must stay on the same side of the 180° meridian.")

        if "coord_north" not in st.session_state:
            st.session_state["coord_north"] = float(SAMPLE_AREA.north)
        if "coord_south" not in st.session_state:
            st.session_state["coord_south"] = float(SAMPLE_AREA.south)
        if "coord_west" not in st.session_state:
            st.session_state["coord_west"] = float(SAMPLE_AREA.west)
        if "coord_east" not in st.session_state:
            st.session_state["coord_east"] = float(SAMPLE_AREA.east)

        def _sync_pasted_boundary() -> None:
            raw = st.session_state.get("coord_boundary_paste_input", "").strip()
            if raw:
                try:
                    p_north, p_south, p_west, p_east = parse_boundary_string(raw)
                    st.session_state["coord_north"] = float(p_north)
                    st.session_state["coord_south"] = float(p_south)
                    st.session_state["coord_west"] = float(p_west)
                    st.session_state["coord_east"] = float(p_east)
                    st.session_state["coord_boundary_paste_error"] = None
                except LocationError as exc:
                    st.session_state["coord_boundary_paste_error"] = str(exc)
            else:
                st.session_state["coord_boundary_paste_error"] = None

        pasted_boundary = st.text_input(
            "Paste boundary coordinates (optional quick-fill)",
            placeholder="e.g. 29.752, 29.748, 77.048, 77.052 or N: 29.752, S: 29.748, W: 77.048, E: 77.052",
            help="Type or paste 4 boundary coordinates (North, South, West, East, or labeled N/S/W/E, or bbox) and press Enter to auto-fill.",
            key="coord_boundary_paste_input",
            on_change=_sync_pasted_boundary,
        )
        if st.session_state.get("coord_boundary_paste_error"):
            st.caption(f":warning: {st.session_state['coord_boundary_paste_error']}")

        first, second = st.columns(2)
        with first:
            north = st.number_input(
                "North latitude",
                min_value=-90.0,
                max_value=90.0,
                format="%.6f",
                step=0.0001,
                key="coord_north",
            )
            south = st.number_input(
                "South latitude",
                min_value=-90.0,
                max_value=90.0,
                format="%.6f",
                step=0.0001,
                key="coord_south",
            )
        with second:
            west = st.number_input(
                "West longitude",
                min_value=-180.0,
                max_value=180.0,
                format="%.6f",
                step=0.0001,
                key="coord_west",
            )
            east = st.number_input(
                "East longitude",
                min_value=-180.0,
                max_value=180.0,
                format="%.6f",
                step=0.0001,
                key="coord_east",
            )
        try:
            area = validate_rectangle(south, west, north, east)
        except LocationError as exc:
            return None, str(exc)
        st.caption(f"Area extent: **{area.formatted_area()}**")
        preview_area(area, location_title="Custom Coordinate Boundary")
        return area, None


_GPS_LOCATOR_PATH = Path(__file__).resolve().parent / "components" / "gps_locator"
_gps_locator_component = st.components.v1.declare_component("gps_locator", path=str(_GPS_LOCATOR_PATH))


def imported_boundary_area() -> tuple[AnalysisArea | None, str | None]:
    st.caption("Upload one rectangular field boundary as GeoJSON or KML, or reuse the boundary from a CropScope ZIP bundle. Point waypoints and bundled observations are ignored.")
    uploaded = st.file_uploader(
        "Field boundary (GeoJSON, KML, or CropScope ZIP)",
        type=["geojson", "json", "kml", "zip"],
        key="boundary_upload",
        help="GeoJSON/KML up to 1 MB, or a CropScope ZIP bundle up to 25 MB. Importing only fills the area; click Analyze to fetch observations.",
    )
    if uploaded is None:
        return None, None
    try:
        name = uploaded.name.lower()
        if name.endswith(".zip"):
            area = import_bundle_rectangle(uploaded.getvalue())
        elif name.endswith(".kml"):
            area = import_kml_rectangle(uploaded.getvalue())
        else:
            area = import_geojson_rectangle(uploaded.getvalue())
    except LocationError as exc:
        return None, str(exc)
    st.caption(f"Imported area: **{area.formatted_area()}**")
    preview_area(area, location_title="Imported field boundary")
    return area, None


def my_location_area() -> tuple[AnalysisArea | None, str | None]:
    st.write("Automatically detect your current field location using device GPS.")

    # Check for incoming GPS component value
    gps_result = _gps_locator_component(key="device_gps_locator")
    if gps_result and isinstance(gps_result, dict) and "lat" in gps_result and "lon" in gps_result:
        try:
            st.session_state.my_location_coords = (
                float(gps_result["lat"]),
                float(gps_result["lon"]),
                gps_result.get("label", "Device GPS Position"),
            )
        except (ValueError, TypeError):
            pass

    # Check query params fallback as well
    gps_lat_param = st.query_params.get("user_lat")
    gps_lon_param = st.query_params.get("user_lon")
    gps_loc_param = st.query_params.get("user_loc")
    if gps_lat_param and gps_lon_param:
        try:
            st.session_state.my_location_coords = (
                float(gps_lat_param),
                float(gps_lon_param),
                gps_loc_param or "Device GPS Position",
            )
        except ValueError:
            pass

    coords_data = st.session_state.get("my_location_coords")
    if not coords_data:
        st.info("Click **'📍 Use Device GPS Position'** above to detect your field coordinates, or enter them below.")
        c_lat, c_lon, c_btn = st.columns([1.5, 1.5, 1])
        with c_lat:
            manual_lat = st.number_input("Latitude (°N/S)", min_value=-90.0, max_value=90.0, value=0.0, format="%.5f", key="manual_gps_lat")
        with c_lon:
            manual_lon = st.number_input("Longitude (°E/W)", min_value=-180.0, max_value=180.0, value=0.0, format="%.5f", key="manual_gps_lon")
        with c_btn:
            st.write("&nbsp;")
            if st.button("Set Coords", use_container_width=True, key="btn_set_manual_gps"):
                if manual_lat != 0.0 or manual_lon != 0.0:
                    st.session_state.my_location_coords = (manual_lat, manual_lon, "Manual GPS Position")
                    st.rerun()

        preview_area(SAMPLE_AREA, location_title="Global Orbital Console (Locate Field Above)")
        return None, None

    lat, lon, label = coords_data
    st.success(f"📍 Selected Location: **{label}** (`{lat:.5f}°, {lon:.5f}°`)")

    col_tune1, col_tune2 = st.columns([2, 1])
    with col_tune1:
        extent_choice = st.selectbox(
            "Field extent around your location",
            ["250 m (~6 ha)", "500 m (~25 ha)", "1.0 km (~100 ha)", "2.0 km (~400 ha)"],
            index=1,
            help="Select the analysis window size surrounding your detected location.",
            key="my_loc_extent_select",
        )
    with col_tune2:
        st.write("&nbsp;")
        if st.button("🔄 Reset / Re-detect", use_container_width=True, key="btn_reset_gps"):
            st.session_state.pop("my_location_coords", None)
            st.rerun()

    side_km = {
        "250 m (~6 ha)": 0.25,
        "500 m (~25 ha)": 0.50,
        "1.0 km (~100 ha)": 1.00,
        "2.0 km (~400 ha)": 2.00,
    }.get(extent_choice, 0.50)

    try:
        area = area_from_coordinates(lat, lon, side_km=side_km)
    except LocationError as exc:
        return None, str(exc)

    st.caption(f"Area extent: **{area.formatted_area()}**")
    preview_area(area, location_title=label)
    return area, None


@st.fragment
def preview_area(area: AnalysisArea, location_title: str = "Selected Field") -> None:
    lat, lon = area.center
    is_day, elev = is_location_sunlit(lat, lon)
    sun_badge = "DAYLIGHT" if is_day else "NIGHT SHADOW"

    globe_html = build_globe_html(lat, lon, location_title, height=680)
    st.components.v1.html(globe_html, height=700)

    st.markdown('<div id="field-inspector-section"></div>', unsafe_allow_html=True)
    with st.expander("🗺️ SUB-METER OPTICAL FIELD INSPECTOR (Zoom to crop rows & streets)", expanded=True):
        st.caption(
            "🛰️ **Orbit-to-Field Hybrid View**: High-resolution optical satellite imagery (Esri World Imagery + Sentinel-2, up to Zoom 19 / ~0.5m/pixel). "
            "Use the map controls below to inspect individual crop rows, trees, and access roads."
        )
        preview = folium.Map(location=list(area.center), zoom_start=15, max_zoom=20, control_scale=True, tiles=None)
        folium.Rectangle(
            bounds=[[area.south, area.west], [area.north, area.east]],
            color="#ff6a1a",
            fill=True,
            fill_opacity=0.18,
            popup=f"Field Boundary: {area.formatted_area()}",
        ).add_to(preview)
        add_map_layers(preview)
        preview.fit_bounds([[area.south, area.west], [area.north, area.east]])
        preview_key = f"area_preview_{area.south:.4f}_{area.west:.4f}_{area.north:.4f}_{area.east:.4f}"
        st_folium(
            preview,
            key=preview_key,
            height=380,
            use_container_width=True,
            center=list(area.center),
            zoom=15,
            returned_objects=[],
        )


def show_forecast(result: WeatherResult, request: AnalysisRequest) -> None:
    lang = st.session_state.get("selected_language", "en")
    summary = compute_agro_climatic_summary(result)
    suitability_icons = {
        "Favorable": "[FAVORABLE]",
        "Caution: Wet": "[CAUTION: WET]",
        "Caution: Heat": "[CAUTION: HEAT]",
        "Caution: Wind": "[CAUTION: WIND]",
        "Caution: Frost": "[CAUTION: FROST]",
        "Restricted: Rain": "[RESTRICTED: RAIN]",
        "Restricted: Heat": "[RESTRICTED: HEAT]",
        "Restricted: Wind": "[RESTRICTED: WIND]",
    }

    hdr_col, unit_col = st.columns([3, 1], vertical_alignment="center")
    with hdr_col:
        st.markdown(
            f"""
            <div style="font-family: var(--font-mono); font-size: 10px; color: var(--bone-3); text-transform: uppercase; letter-spacing: 0.08em; margin-bottom: 4px;">
              {t("sec_weather_kicker", lang)}
            </div>
            <div style="font-family: var(--font-sans); font-size: 24px; font-weight: 500; color: var(--bone); line-height: 1.25; margin-bottom: 8px;">
              {t("sec_weather_title", lang)}
            </div>
            """,
            unsafe_allow_html=True,
        )
    with unit_col:
        is_imperial = st.toggle("Imperial units (°F, in)", value=False, key="is_imperial_units")

    alerts = generate_weather_alerts(result)
    for alert in alerts:
        if alert.level == "danger":
            st.error(alert.message)
        elif alert.level == "warning":
            st.warning(alert.message)
        elif alert.level == "success":
            st.success(alert.message)
        else:
            st.info(alert.message)

    temp_unit = "°F" if is_imperial else "°C"
    len_unit = "in" if is_imperial else "mm"
    wind_unit = "mph" if is_imperial else "km/h"
    to_temp = lambda c: round(c * 9 / 5 + 32, 1) if is_imperial else round(c, 1)
    to_len = lambda mm: round(mm / 25.4, 2) if is_imperial else round(mm, 1)
    to_wind = lambda kmh: round(kmh * 0.621371, 1) if is_imperial else round(kmh, 1)

    has_min_temp = any(row.min_temp_c is not None for row in summary.days)
    has_wind = any(row.wind_speed_max_kmh is not None for row in summary.days)
    has_wind_direction = any(row.wind_direction_deg is not None for row in summary.days)
    has_rain_prob = any(row.rain_probability_pct is not None for row in summary.days)
    has_humidity = any(row.humidity_mean_pct is not None for row in summary.days)

    rows = []
    for row in summary.days:
        rec = {
            "Date": row.day.isoformat(),
            f"Rain ({len_unit})": to_len(row.rain_mm),
            f"Max temp ({temp_unit})": to_temp(row.max_temp_c),
        }
        if has_min_temp:
            rec[f"Min temp ({temp_unit})"] = to_temp(row.min_temp_c) if row.min_temp_c is not None else None
        if has_wind:
            rec[f"Wind ({wind_unit})"] = to_wind(row.wind_speed_max_kmh) if row.wind_speed_max_kmh is not None else None
        if has_wind_direction:
            rec["Dominant wind"] = (
                f"{wind_compass(row.wind_direction_deg)} ({row.wind_direction_deg:.0f}°)"
                if row.wind_direction_deg is not None else None
            )
        if has_rain_prob:
            rec["Rain prob (%)"] = round(row.rain_probability_pct) if row.rain_probability_pct is not None else None
        if has_humidity:
            rec["Humidity (%)"] = round(row.humidity_mean_pct) if row.humidity_mean_pct is not None else None
        rec[f"Ref ET₀ ({len_unit})"] = to_len(row.et0_mm)
        rec[f"Net P − ET₀ ({len_unit})"] = to_len(row.net_balance_mm)
        rec["Fieldwork window"] = suitability_icons.get(row.suitability, row.suitability)
        rec["Advisory note"] = row.reason
        rows.append(rec)

    frame = pd.DataFrame(rows)
    latitude, longitude = result.area.center

    st.caption(
        f"Selected rectangle: {result.area.formatted_area()} · "
        f"Weather grid queried near its centre ({latitude:.5f}°, {longitude:.5f}°) · "
        f"Dates in {result.timezone}"
    )
    st.write(f"**Crop:** {request.crop}  |  **Growth stage:** {request.growth_stage}")
    st.caption("Crop and stage inform the checks below; they do not change this weather forecast.")
    a, b, c, d = st.columns(4)
    highest_heat = max(result.days, key=lambda day: day.max_temp_c)
    a.metric(t("metric_rain_total", lang), f"{to_len(summary.total_rain_mm)} {len_unit}", help="Sum of forecast daily rain; not measured rainfall.")
    b.metric("Highest daily max", f"{to_temp(highest_heat.max_temp_c)} {temp_unit}", delta=f"{highest_heat.day.strftime('%a, %d %b')}", delta_color="off", help="Peak forecast maximum temperature this week.")
    c.metric(t("metric_et0_total", lang), f"{to_len(summary.total_et0_mm)} {len_unit}", help="Reference evapotranspiration for a well-watered grass surface; not a crop irrigation prescription.")
    status_short = (
        "Surplus" if summary.net_balance_mm >= 15.0
        else "Deficit" if summary.net_balance_mm <= -15.0
        else "Near-neutral"
    )
    formatted_balance = (
        f"{to_len(summary.net_balance_mm):+0.2f}"
        if is_imperial
        else f"{summary.net_balance_mm:+0.1f}"
    )
    d.metric(
        f"{t('metric_net_balance', lang)} ({len_unit})",
        f"{formatted_balance} {len_unit}",
        delta=status_short,
        delta_color="normal" if summary.net_balance_mm >= 0 else "inverse",
        help=f"Cumulative precipitation minus reference ET₀: {summary.status_label}. Atmospheric indicator of drying vs wetting trend.",
    )

    if any(v is not None for v in (summary.min_temp_c, summary.max_wind_kmh, summary.avg_humidity_pct, summary.total_gdd_base10)):
        m1, m2, m3, m4 = st.columns(4)
        m1.metric(
            "Lowest min temp",
            f"{to_temp(summary.min_temp_c)} {temp_unit}" if summary.min_temp_c is not None else "—",
            help="Lowest forecast overnight temperature; watch ≤ 2 °C (35.6 °F) for frost risk.",
        )
        m2.metric(
            "Peak wind speed",
            f"{to_wind(summary.max_wind_kmh)} {wind_unit}" if summary.max_wind_kmh is not None else "—",
            help="Peak 10m wind speed; spray drift risk rises above 15 km/h (9.3 mph).",
        )
        m3.metric(
            "Mean humidity",
            f"{summary.avg_humidity_pct:.0f}%" if summary.avg_humidity_pct is not None else "—",
            help="7-day average relative humidity; prolonged ≥80% humidity elevates foliar disease pressure.",
        )
        m4.metric(
            "7-Day GDD (Base 10°C)",
            f"{summary.total_gdd_base10:.1f} °C·d" if summary.total_gdd_base10 is not None else "—",
            help="Accumulated Growing Degree Days (base 10°C) measuring thermal heat units for crop growth.",
        )

    st.dataframe(frame, hide_index=True, width="stretch")
    if has_wind_direction:
        st.caption("Dominant wind is a daily model summary. Check the local wind at the time of spraying; direction and speed can change within a day.")
    left, right = st.columns(2)
    with left:
        st.markdown(f"**Daily rain vs reference ET₀ ({len_unit}/day)**")
        water_df = pd.DataFrame({
            "Date": [row.day.isoformat() for row in summary.days],
            f"Rain ({len_unit})": [to_len(row.rain_mm) for row in summary.days],
            f"Reference ET₀ ({len_unit})": [to_len(row.et0_mm) for row in summary.days],
        })
        st.bar_chart(water_df, x="Date", y=[f"Rain ({len_unit})", f"Reference ET₀ ({len_unit})"], height=260)
        rates = daily_water_rates(result)
        if rates is not None:
            st.caption(
                f"Daily average: {to_len(rates[0])} {len_unit}/day rain · "
                f"{to_len(rates[1])} {len_unit}/day ET₀ ({evaporative_demand_tier(rates[1])} demand) · "
                f"{rates[2]} / {len(result.days)} date(s) with ≥1 mm rain."
            )
        extremes = water_balance_extremes(result)
        if extremes is not None:
            st.caption(
                f"Net P − ET₀ extremes: driest {extremes[0].strftime('%a %d %b')} ({to_len(extremes[1]):+} {len_unit}) · "
                f"wettest {extremes[2].strftime('%a %d %b')} ({to_len(extremes[3]):+} {len_unit})."
            )
        peak_bits = []
        w_day = wettest_day(result)
        if w_day is not None:
            peak_bits.append(f"wettest {w_day[0].strftime('%a %d %b')} ({to_len(w_day[1])} {len_unit})")
        wi_day = windiest_day(result)
        if wi_day is not None:
            peak_bits.append(f"windiest {wi_day[0].strftime('%a %d %b')} ({to_wind(wi_day[1])} {wind_unit})")
        e_day = highest_et0_day(result)
        if e_day is not None:
            peak_bits.append(f"peak ET₀ {e_day[0].strftime('%a %d %b')} ({to_len(e_day[1])} {len_unit})")
        if peak_bits:
            st.caption("Weekly peaks: " + " · ".join(peak_bits) + ".")
    with right:
        temp_cols = [f"Max temp ({temp_unit})"]
        if has_min_temp:
            temp_cols.append(f"Min temp ({temp_unit})")
        st.markdown(f"**Daily temperature range ({temp_unit})**")
        st.line_chart(frame, x="Date", y=temp_cols, y_label=temp_unit, height=260)
        temp_sum = weekly_temp_summary(result)
        if temp_sum is not None:
            parts = [f"Mean high: {to_temp(temp_sum['mean_max_c'])} {temp_unit}"]
            if temp_sum["mean_min_c"] is not None:
                parts.append(f"Mean low: {to_temp(temp_sum['mean_min_c'])} {temp_unit}")
            if temp_sum["overall_spread_c"] is not None:
                spread_val = round(temp_sum["overall_spread_c"] * 9 / 5, 1) if is_imperial else temp_sum["overall_spread_c"]
                parts.append(f"Weekly span: {spread_val} {temp_unit}")
            st.caption(" · ".join(parts) + ".")

    rain_chance = rain_chance_outlook(result)
    if rain_chance is not None:
        with st.expander("🌧️ Rain chance across the week", expanded=False):
            st.metric("Highest daily rain chance", f"{rain_chance[1]:.0f}%", delta=rain_chance[0].strftime("%a %d %b"), delta_color="off")
            st.bar_chart(pd.DataFrame({
                "Date": [day.day.isoformat() for day in result.days],
                "Daily maximum chance (%)": [day.rain_probability_pct for day in result.days],
            }), x="Date", y="Daily maximum chance (%)", y_label="%", height=210)
            st.caption(f"{rain_chance[2]} of {len(result.days)} dates reach at least 60% at some point. This is the daily maximum probability of precipitation, not the chance of rain during every hour or the amount of rain. Check the separate rain totals before planning work.")

    wind_outlook = wind_drift_outlook(result)
    if wind_outlook is not None:
        with st.expander("💨 Daily peak wind and spray rule", expanded=False):
            wind_peak, wind_days = st.columns(2)
            wind_peak.metric("Highest forecast wind", f"{to_wind(wind_outlook[1])} {wind_unit}", delta=wind_outlook[0].strftime("%a %d %b"), delta_color="off")
            wind_days.metric("Dates at or above 15 km/h", f"{wind_outlook[2]} / {len(result.days)}")
            st.caption(f"Peak wind descriptor: **{wind_beaufort_label(wind_outlook[1])}** (Beaufort scale, daily peak).")
            ws_sum = wind_speed_summary(result)
            if ws_sum is not None:
                st.caption(
                    f"Daily peak wind range: {to_wind(ws_sum[1])}–{to_wind(ws_sum[2])} {wind_unit} "
                    f"(mean {to_wind(ws_sum[0])} {wind_unit}) · {ws_sum[3]} date(s) below 15 km/h."
                )
            calm_dirs = wind_direction_on_calm_days(result)
            if calm_dirs is not None:
                calm_str = ", ".join(f"{k} ({v}d)" for k, v in calm_dirs.items())
                st.caption(f"Wind direction on calm days (<15 km/h): {calm_str}.")
            st.line_chart(pd.DataFrame({
                "Date": [day.day.isoformat() for day in result.days],
                f"Daily peak ({wind_unit})": [to_wind(day.wind_speed_max_kmh) if day.wind_speed_max_kmh is not None else None for day in result.days],
                f"Spray-rule threshold ({wind_unit})": [to_wind(15.0)] * len(result.days),
            }), x="Date", y=[f"Daily peak ({wind_unit})", f"Spray-rule threshold ({wind_unit})"], y_label=wind_unit, height=220)
            st.caption(f"The 15 km/h line is CropScope's screening threshold, not a verified safe spray hour. Daily peak wind may occur at any time; {wind_outlook[3]} date(s) lack wind data. Check local conditions and product labels.")

    wind_dirs = wind_direction_summary(result)
    if wind_dirs is not None:
        with st.expander("🧭 Dominant wind directions", expanded=False):
            st.metric("Most frequent direction", f"{wind_dirs[0]}", delta=f"{wind_dirs[1]} / {len(result.days)} days", delta_color="off")
            st.bar_chart(pd.DataFrame({
                "Direction": list(wind_dirs[2].keys()),
                "Days": list(wind_dirs[2].values()),
            }), x="Direction", y="Days", y_label="Days", height=200)
            st.caption(f"Counts daily dominant wind directions across available forecast dates ({wind_dirs[3]} date(s) missing). Wind direction can shift within a day; confirm drift direction on site before spraying.")

    hum_outlook = humidity_outlook(result)
    if hum_outlook is not None:
        with st.expander("💧 Relative humidity across the week", expanded=False):
            hum_peak, hum_days = st.columns(2)
            hum_peak.metric("Highest mean humidity", f"{hum_outlook[1]:.0f}%", delta=hum_outlook[0].strftime("%a %d %b"), delta_color="off")
            hum_days.metric("Dates at or above 80%", f"{hum_outlook[2]} / {len(result.days)}")
            hum_range = humidity_range_summary(result)
            if hum_range is not None:
                st.caption(
                    f"Daily mean humidity range: {hum_range[0]:.0f}–{hum_range[2]:.0f}% "
                    f"(mean {hum_range[1]:.0f}%) · {hum_range[3]} dry date(s) below 40%."
                )
            st.line_chart(pd.DataFrame({
                "Date": [day.day.isoformat() for day in result.days],
                "Daily mean (%)": [day.humidity_mean_pct for day in result.days],
                "Humid-watch threshold (%)": [80.0] * len(result.days),
            }), x="Date", y=["Daily mean (%)", "Humid-watch threshold (%)"], y_label="%", height=220)
            st.caption(f"The 80% line matches CropScope's humid microclimate screening cue, not a leaf-wetness measurement or disease diagnosis. {hum_outlook[3]} date(s) lack humidity data. Inspect the canopy on site.")

    swing_outlook = diurnal_temp_range_outlook(result)
    if swing_outlook is not None:
        to_swing = lambda value: round(value * 9 / 5, 1) if is_imperial else round(value, 1)
        swing_threshold = "27 °F" if is_imperial else "15 °C"
        with st.expander("🌡️ Daily temperature swing (day − night)", expanded=False):
            s1, s2, s3 = st.columns(3)
            s1.metric("Largest swing", f"{to_swing(swing_outlook[1])} {temp_unit}", delta=swing_outlook[0].strftime("%a %d %b"), delta_color="off")
            s2.metric("Mean daily swing", f"{to_swing(swing_outlook[2])} {temp_unit}")
            s3.metric(f"Dates ≥ {swing_threshold}", f"{swing_outlook[3]} / {len(result.days)}")
            st.bar_chart(pd.DataFrame({
                "Date": [day.day.isoformat() for day in result.days],
                f"Day − night ({temp_unit})": [
                    to_swing(day.max_temp_c - day.min_temp_c) if day.min_temp_c is not None else None
                    for day in result.days
                ],
            }), x="Date", y=f"Day − night ({temp_unit})", y_label=temp_unit, height=220)
            st.caption(f"Large day-to-night swings (≥15 °C / 27 °F) can coincide with cooler nights, dew, or added crop stress. {swing_outlook[4]} date(s) lack minimum temperature data. This is a forecast thermal cue, not a frost or disease guarantee.")

    heat_outlook = heat_stress_outlook(result)
    if heat_outlook is not None:
        with st.expander("☀️ Heat stress outlook", expanded=False):
            h1, h2, h3 = st.columns(3)
            h1.metric("Peak forecast high", f"{to_temp(heat_outlook[1])} {temp_unit}", delta=heat_outlook[0].strftime("%a %d %b"), delta_color="off")
            h2.metric("Dates ≥ 35 °C (95 °F)", f"{heat_outlook[2]} / {len(result.days)}")
            h3.metric("Dates ≥ 38 °C (100 °F)", f"{heat_outlook[3]} / {len(result.days)}")
            st.caption("Forecast highs are gridded 2 m air temperatures, not leaf-surface temperatures. Check canopy conditions on site during hot afternoons.")

    frost_outlook = frost_risk_outlook(result)
    if frost_outlook is not None:
        with st.expander("❄️ Cold & frost risk outlook", expanded=False):
            f1, f2, f3 = st.columns(3)
            f1.metric("Coldest forecast low", f"{to_temp(frost_outlook[1])} {temp_unit}", delta=frost_outlook[0].strftime("%a %d %b"), delta_color="off")
            f2.metric("Dates ≤ 5 °C (41 °F)", f"{frost_outlook[2]} / {len(result.days)}")
            f3.metric("Dates ≤ 2 °C (35.6 °F)", f"{frost_outlook[3]} / {len(result.days)}")
            st.caption(f"Gridded 2 m lows can differ from ground-level canopy temperature ({frost_outlook[4]} date(s) lack minimum temperature data). Confirm local frost risk on site.")

    opt_cov = optional_data_coverage(result)
    if opt_cov["total_days"] > 0:
        missing_labels = [
            f"{label} ({opt_cov[key]}/{opt_cov['total_days']})"
            for key, label in (
                ("min_temp_days", "min temp"),
                ("wind_speed_days", "wind speed"),
                ("wind_direction_days", "wind dir"),
                ("rain_probability_days", "rain prob"),
                ("humidity_days", "humidity"),
                ("daylight_days", "daylight"),
            )
            if opt_cov[key] < opt_cov["total_days"]
        ]
        if missing_labels:
            st.caption(f"Optional forecast field coverage: {', '.join(missing_labels)} day(s) available.")

    with st.expander("☀️ Forecast low-rain stretch", expanded=False):
        low_rain = longest_low_rain_run(result)
        if low_rain is None:
            st.info("No dates with less than 1 mm of forecast rain in this period.")
        else:
            st.metric("Longest stretch", f"{low_rain[2]} day{'s' if low_rain[2] != 1 else ''}")
            st.write(f"**{low_rain[0].isoformat()} to {low_rain[1].isoformat()}** ({result.timezone})")
        rain_days = rain_days_summary(result)
        if rain_days is not None:
            st.caption(f"Wet vs dry dates (≥1 mm): {rain_days['wet_days']} wet · {rain_days['dry_days']} dry ({rain_days['wet_share_pct']:.0f}% wet).")
        st.caption("A low-rain day has less than 1 mm of forecast rain. This is a daily total, not a guarantee of dry hours or suitable field conditions.")

    if len(result.days) >= 2:
        with st.expander("📅 Compare two forecast days", expanded=False):
            date_options = [day.day for day in result.days]
            first_col, second_col = st.columns(2)
            with first_col:
                first_date = st.selectbox("First date", date_options, key="compare_first_date")
            with second_col:
                second_date = st.selectbox("Second date", date_options, index=1, key="compare_second_date")
            comparison = compare_forecast_days(result, first_date, second_date)
            if comparison is None:
                st.info("Choose two different forecast dates.")
            else:
                metrics = (
                    ("rain_mm", "Forecast rain", to_len, lambda value: to_len(value), len_unit),
                    ("max_temp_c", "Daily high", to_temp, lambda value: round(value * 9 / 5, 1) if is_imperial else round(value, 1), temp_unit),
                    ("min_temp_c", "Daily low", to_temp, lambda value: round(value * 9 / 5, 1) if is_imperial else round(value, 1), temp_unit),
                    ("et0_mm", "Reference ET₀", to_len, lambda value: to_len(value), len_unit),
                    ("wind_speed_max_kmh", "Peak wind", to_wind, lambda value: to_wind(value), wind_unit),
                    ("rain_probability_pct", "Max rain chance", lambda value: round(value, 0), lambda value: round(value, 0), "%"),
                )
                compare_rows = []
                for key, label, format_value, format_change, unit in metrics:
                    values = comparison[key]
                    if values is None:
                        continue
                    compare_rows.append({
                        "Measure": label,
                        first_date.isoformat(): f"{format_value(values[0])} {unit}",
                        second_date.isoformat(): f"{format_value(values[1])} {unit}",
                        "Second − first": f"{format_change(values[2]):+} {unit}",
                    })
                st.dataframe(pd.DataFrame(compare_rows), hide_index=True, width="stretch")
                st.caption(f"Dates are local to {result.timezone}. Changes compare daily forecast summaries; missing optional values are omitted. Check field conditions before acting.")

    gdd_curve = cumulative_gdd_base10(result)
    if gdd_curve is not None:
        st.markdown("**Accumulated growing degree days (base 10°C)**")
        st.line_chart(pd.DataFrame({
            "Date": [day.day.isoformat() for day in result.days],
            "Cumulative GDD (°C·d)": gdd_curve,
        }), x="Date", y="Cumulative GDD (°C·d)", y_label="°C·d", height=220)
        st.caption("GDD sums forecast daily heat units from the first displayed date, using the average of forecast minimum and maximum temperatures above 10°C. It is not a crop-specific growth stage prediction.")

    windows = evaluate_operational_windows(result)
    crop_plan = compute_crop_water_plan(result, request.crop, request.growth_stage)
    with st.expander(f"💧 Crop-Specific Water Planner ({request.crop} · Kc = {crop_plan.kc:.2f})", expanded=True):
        c1, c2, c3, c4 = st.columns(4)
        c1.metric(
            "Crop Coefficient (Kc)",
            f"{crop_plan.kc:.2f}",
            delta=request.growth_stage,
            delta_color="off",
            help=f"Source: {crop_plan.kc_source}. Scales reference ET₀ to estimated crop water demand.",
        )
        c2.metric(
            f"7-Day Crop Demand (ETc)",
            f"{to_len(crop_plan.total_etc_mm)} {len_unit}",
            help="Estimated 7-day crop evapotranspiration (Kc × ET₀).",
        )
        c_net_str = (
            f"{to_len(crop_plan.crop_net_balance_mm):+0.2f}"
            if is_imperial
            else f"{crop_plan.crop_net_balance_mm:+0.1f}"
        )
        c3.metric(
            f"Crop Net Balance (P − ETc)",
            f"{c_net_str} {len_unit}",
            delta=f"{deficit_severity_tier(crop_plan.crop_net_balance_mm)} · {crop_plan.status_label}",
            delta_color="normal" if crop_plan.crop_net_balance_mm >= 0 else "inverse",
            help="7-day forecast rainfall minus estimated crop ETc.",
        )
        vol_label = (
            f"{crop_plan.deficit_liters_per_acre / 3.78541:,.0f} gal/ac"
            if is_imperial
            else f"{crop_plan.deficit_liters_per_acre:,.0f} L/ac"
        )
        c4.metric(
            "Est. Deficit Volume",
            vol_label,
            delta=f"{crop_plan.deficit_m3:,.1f} m³ total ({crop_plan.field_area_acres:.1f} ac)",
            delta_color="off",
            help="Volume equivalent of (ETc − Rain) scaled to your exact field boundary. 1 mm = 10,000 L/ha (4,047 L/acre).",
        )
        active_field = get_active_field()
        irrig_note = (
            f" · Saved parcel irrigation source: **{active_field['irrigation_source']}**"
            if active_field and active_field.get("irrigation_source")
            else ""
        )
        st.caption(
            f"📊 {crop_plan.guidance_note}{irrig_note} "
            "*(FAO-56 atmospheric estimate only; verify soil moisture on site before irrigating.)*"
        )
        rain_cov = rain_coverage_pct(crop_plan)
        if rain_cov is not None:
            st.progress(rain_cov / 100.0, text=f"Forecast rain covers {rain_cov:.0f}% of estimated 7-day crop demand (ETc)")
        st.markdown(f"**Cumulative forecast rain vs crop demand ({len_unit})**")
        cumulative_frame = pd.DataFrame({
            "Date": [day.day.isoformat() for day in crop_plan.days],
            f"Rain to date ({len_unit})": [to_len(day.cumulative_rain_mm) for day in crop_plan.days],
            f"ETc to date ({len_unit})": [to_len(day.cumulative_etc_mm) for day in crop_plan.days],
            f"P − ETc to date ({len_unit})": [to_len(day.cumulative_balance_mm) for day in crop_plan.days],
        })
        st.line_chart(cumulative_frame, x="Date", y=cumulative_frame.columns[1:].tolist(), y_label=len_unit, height=260)
        st.caption("Each point sums forecast rain and estimated crop demand from the first displayed date. It does not represent measured soil moisture or an irrigation amount.")
        deficit_run = longest_crop_deficit_run(crop_plan)
        if deficit_run is not None:
            st.markdown("**Longest run with rain below estimated crop demand**")
            run_days, run_gap = st.columns(2)
            run_days.metric("Consecutive days", str(deficit_run[2]))
            run_gap.metric("Combined rain − ETc", f"{-to_len(deficit_run[3]):.2f} {len_unit}" if is_imperial else f"{-deficit_run[3]:.1f} mm")
            st.caption(f"{deficit_run[0].isoformat()} to {deficit_run[1].isoformat()} ({result.timezone}). This compares daily forecast rain with estimated ETc; it is not a soil moisture reading or an irrigation instruction.")
        else:
            st.caption("No forecast dates have rain below estimated crop demand in this period.")
        st.markdown(f"**Daily crop water budget ({len_unit})**")
        st.dataframe(pd.DataFrame([
            {
                "Date": day.day.isoformat(),
                f"Rain ({len_unit})": to_len(day.rain_mm),
                f"Reference ET₀ ({len_unit})": to_len(day.et0_mm),
                f"Crop ETc ({len_unit})": to_len(day.etc_mm),
                f"Rain − ETc ({len_unit})": to_len(day.crop_balance_mm),
            }
            for day in crop_plan.days
        ]), hide_index=True, width="stretch")
        etc_sum = crop_etc_summary(crop_plan)
        if etc_sum is not None:
            st.caption(
                f"Daily crop ETc range: {to_len(etc_sum[0])}–{to_len(etc_sum[2])} {len_unit}/day "
                f"(mean {to_len(etc_sum[1])} {len_unit}/day; peak {etc_sum[3].strftime('%a %d %b')})."
            )
        st.markdown(f"**Daily rain − ETc balance ({len_unit})**")
        st.bar_chart(pd.DataFrame({
            "Date": [day.day.isoformat() for day in crop_plan.days],
            f"Rain − ETc ({len_unit})": [to_len(day.crop_balance_mm) for day in crop_plan.days],
        }), x="Date", y=f"Rain − ETc ({len_unit})", y_label=len_unit, height=220)
        daily_gap = largest_daily_crop_gap(crop_plan)
        if daily_gap is not None:
            gap_col, count_col = st.columns(2)
            gap_col.metric("Largest single-day gap", f"{to_len(-daily_gap[1])} {len_unit}", delta=daily_gap[0].strftime("%a %d %b"), delta_color="off")
            count_col.metric("Dates with rain below ETc", f"{daily_gap[2]} / {len(crop_plan.days)}")
        st.caption("ETc applies the selected crop and stage coefficient to reference ET₀ for every date. The balance is a forecast estimate, not measured soil water.")
        stage_plans = crop_stage_water_comparison(result, request.crop)
        st.markdown("**Compare demand across growth stages**")
        vol_unit_label = "gal/ac" if is_imperial else "L/ac"
        st.dataframe(pd.DataFrame([
            {
                "Growth stage": f"{plan.growth_stage} (selected)" if plan.growth_stage == request.growth_stage else plan.growth_stage,
                "Kc": f"{plan.kc:.2f}",
                f"7-day ETc ({len_unit})": to_len(plan.total_etc_mm),
                f"P − ETc ({len_unit})": f"{to_len(plan.crop_net_balance_mm):+.2f}" if is_imperial else f"{plan.crop_net_balance_mm:+.1f}",
                f"Est. deficit ({vol_unit_label})": f"{plan.deficit_liters_per_acre / 3.78541:,.0f}" if is_imperial else f"{plan.deficit_liters_per_acre:,.0f}",
            }
            for plan in stage_plans
        ]), hide_index=True, width="stretch")
        st.caption(f"Shows how FAO-56 stage coefficients shift estimated demand under this same forecast ({stage_plans[0].kc_source.split('(')[0].strip()}). Not a growth-stage prediction or irrigation prescription.")

    with st.expander("🚜 Field Operations Planner (7-day operational windows)", expanded=False):
        op1, op2, op3 = st.columns(3)
        op1.metric("🚜 Machinery Access", f"{len(windows.machinery_accessible_days)} / 7 days", help="Low soil saturation risk; minimal chance of field rutting.")
        op2.metric("🚿 Spraying Window", f"{len(windows.spraying_favorable_days)} / 7 days", help="Low droplet volatilization (<32°C), low wind drift (<15 km/h), and minimal rain wash-off (<2mm).")
        op3.metric("🔍 Ground Scouting", f"{len(windows.scouting_recommended_days)} / 7 days", help="Favorable conditions for crop walks and visual inspection.")
        spray_sum = spray_window_summary(result)
        if spray_sum is not None:
            wind_note = f" · {spray_sum[3]} missing wind" if spray_sum[3] else ""
            st.progress(spray_sum[2] / 100.0, text=f"Spray-candidate share: {spray_sum[2]:.0f}% ({spray_sum[0]} / {spray_sum[1]} days){wind_note}")
        win_sum = operation_windows_summary(result)
        if win_sum is not None:
            st.caption(
                f"Window shares: Machinery {win_sum['machinery']['pct']:.0f}% · "
                f"Spraying {win_sum['spraying']['pct']:.0f}% · "
                f"Scouting {win_sum['scouting']['pct']:.0f}% · "
                f"All-clear {win_sum['all_clear']['pct']:.0f}%."
            )
        st.divider()
        format_days = lambda days: ", ".join(d.strftime("%a %d %b") for d in days) if days else "No favorable window forecast this week"
        all_clear = all_clear_operation_days(result)
        all_clear_missing_wind = sum(
            1 for day in result.days if day.day in all_clear and day.wind_speed_max_kmh is None
        )
        if all_clear:
            note = f" · {all_clear_missing_wind} missing wind data (verify on site)" if all_clear_missing_wind else ""
            st.success(f"**All-clear candidate days ({len(all_clear)} / {len(result.days)}):** {format_days(all_clear)}{note}")
        else:
            st.info("**All-clear candidate days (0):** No single forecast date passes all three screening rules.")
        st.markdown(f"**🚜 Machinery accessible days:** {format_days(windows.machinery_accessible_days)}")
        st.markdown(f"**🚿 Spraying favorable days:** {format_days(windows.spraying_favorable_days)}")
        top_spray = best_spray_dates(result)
        if top_spray:
            st.caption(f"Calmest spray candidates (ranked): {', '.join(d.strftime('%a %d %b') for d in top_spray)}. Verify local wind before mixing.")
        st.markdown(f"**🔍 Recommended scouting days:** {format_days(windows.scouting_recommended_days)}")
        st.markdown("**Daily operation candidates**")
        st.dataframe(pd.DataFrame([
            {
                "Date": day.day.isoformat(),
                "Machinery": "Candidate" if day.day in windows.machinery_accessible_days else "—",
                "Spraying": "Candidate" if day.day in windows.spraying_favorable_days else "—",
                "Scouting": "Candidate" if day.day in windows.scouting_recommended_days else "—",
                "Forecast reason": day.reason,
            }
            for day in summary.days
        ]), hide_index=True, width="stretch")
        st.caption("These are all-day forecast candidates, not verified safe work hours. Check local conditions, product labels, and field access before acting.")
        st.markdown("**Inspect one forecast day**")
        selected_date = st.selectbox(
            "Forecast date",
            [day.day for day in result.days],
            format_func=lambda day: day.strftime("%a %d %b"),
            key="operation_date_select",
        )
        selected_weather = next(day for day in result.days if day.day == selected_date)
        detail = evaluate_operation_day(selected_weather)
        dc1, dc2, dc3, dc4 = st.columns(4)
        dc1.metric("Forecast rain", f"{to_len(selected_weather.rain_mm)} {len_unit}")
        dc2.metric("Daily high", f"{to_temp(selected_weather.max_temp_c)} {temp_unit}")
        dc3.metric("Peak wind", f"{to_wind(selected_weather.wind_speed_max_kmh)} {wind_unit}" if selected_weather.wind_speed_max_kmh is not None else "—")
        dc4.metric("Max rain chance", f"{selected_weather.rain_probability_pct:.0f}%" if selected_weather.rain_probability_pct is not None else "—")
        st.dataframe(pd.DataFrame([
            {"Activity": "Machinery", "Forecast candidate": detail.machinery_candidate, "Reason": detail.machinery_reason},
            {"Activity": "Spraying", "Forecast candidate": detail.spraying_candidate, "Reason": detail.spraying_reason},
            {"Activity": "Scouting", "Forecast candidate": detail.scouting_candidate, "Reason": detail.scouting_reason},
        ]), hide_index=True, width="stretch")
        st.caption("The selector uses the forecast's local dates. Thresholds are planning rules; they do not confirm soil condition, safe spray hours, or product-label requirements.")
        if any(day.daylight_seconds is not None for day in result.days):
            st.divider()
            st.markdown("**Daylight planning**")
            dl_outlook = daylight_outlook(result)
            if dl_outlook is not None:
                dl1, dl2, dl3 = st.columns(3)
                dl1.metric("Shortest day", daylight_label(dl_outlook[1]), delta=dl_outlook[0].strftime("%a %d %b"), delta_color="off")
                dl2.metric("Longest day", daylight_label(dl_outlook[3]), delta=dl_outlook[2].strftime("%a %d %b"), delta_color="off")
                dl3.metric("First → last change", f"{dl_outlook[4]:+.1f} min")
                if dl_outlook[5]:
                    st.caption(f"{dl_outlook[5]} date(s) show polar night or continuous daylight.")
            mean_dl = mean_daylight_seconds(result)
            if mean_dl is not None:
                st.caption(f"Mean daylight: {daylight_label(mean_dl)}")
            sr_range = sunrise_sunset_range(result)
            if sr_range is not None:
                st.caption(f"Sunrise: {sr_range[0]}–{sr_range[1]} · Sunset: {sr_range[2]}–{sr_range[3]} (local)")
            solar_rows = []
            for day in result.days:
                polar = day.daylight_seconds is not None and (day.daylight_seconds <= 0 or day.daylight_seconds >= 86400)
                solar_rows.append({
                    "Date": day.day.isoformat(),
                    "Sunrise (local)": day.sunrise_local[11:16] if day.sunrise_local and not polar else "—",
                    "Sunset (local)": day.sunset_local[11:16] if day.sunset_local and not polar else "—",
                    "Daylight": daylight_label(day.daylight_seconds) if day.daylight_seconds is not None else "—",
                })
            st.dataframe(pd.DataFrame(solar_rows), hide_index=True, width="stretch")
            st.caption(f"Times are local to {result.timezone}. At polar night or continuous daylight, sunrise and sunset are not meaningful. This is daylight availability, not a safe work-hour forecast.")

    st.caption(
        f"Fetched {result.fetched_at_utc.strftime('%d %b %Y, %H:%M UTC')} from "
        "[Open-Meteo](https://open-meteo.com/en/docs). "
        "ET₀ is reference evapotranspiration, not a measured soil or crop water requirement."
    )


def build_ndvi_overlay_map(
    area: AnalysisArea,
    overlay_png: bytes,
    opacity: float = 0.75,
    quadrant_stats: dict[str, dict[str, float]] | None = None,
) -> folium.Map:
    """Create a Folium map with the cloud-masked NDVI raster georeferenced onto the field."""
    overlay_map = folium.Map(
        location=list(area.center),
        zoom_start=15,
        max_zoom=20,
        control_scale=True,
        tiles=None,
    )
    encoded_png = base64.b64encode(overlay_png).decode("ascii")
    folium.raster_layers.ImageOverlay(
        name="🌿 Cloud-Masked NDVI Overlay",
        image=f"data:image/png;base64,{encoded_png}",
        bounds=[[area.south, area.west], [area.north, area.east]],
        opacity=opacity,
        interactive=True,
        cross_origin=False,
        zindex=2,
    ).add_to(overlay_map)
    folium.Rectangle(
        bounds=[[area.south, area.west], [area.north, area.east]],
        color="#ff6a1a",
        weight=2,
        fill=False,
        popup=f"Analysis Boundary: {area.formatted_area()}",
    ).add_to(overlay_map)

    if quadrant_stats:
        lat_mid, lon_mid = area.center
        ranks = {row["quadrant"]: row["rank"] for row in rank_scouting_quadrants(quadrant_stats)}
        q_centers = {
            "North-West": ((lat_mid + area.north) / 2, (area.west + lon_mid) / 2),
            "North-East": ((lat_mid + area.north) / 2, (lon_mid + area.east) / 2),
            "South-West": ((area.south + lat_mid) / 2, (area.west + lon_mid) / 2),
            "South-East": ((area.south + lat_mid) / 2, (lon_mid + area.east) / 2),
        }
        for q_name, q_vals in quadrant_stats.items():
            if q_name in q_centers:
                q_lat, q_lon = q_centers[q_name]
                if q_name in ranks:
                    folium.Marker(
                        location=[q_lat, q_lon],
                        icon=folium.DivIcon(
                            html=(
                                f'<div style="width:24px;height:24px;border-radius:50%;background:#ff6a1a;'
                                f'border:2px solid #0c0e11;color:white;text-align:center;line-height:24px;'
                                f'font-weight:700;font-size:13px;">{ranks[q_name]}</div>'
                            ),
                            icon_size=(28, 28), icon_anchor=(14, 14),
                        ),
                        tooltip=f"Priority {ranks[q_name]} · {q_name}: mean NDVI {q_vals['mean_ndvi']:.3f}",
                    ).add_to(overlay_map)
                else:
                    folium.CircleMarker(
                        location=[q_lat, q_lon], radius=5, color="#8a9690",
                        fill=True, fill_color="#0c0e11", fill_opacity=0.85,
                        tooltip=f"{q_name}: insufficient usable pixels for scouting rank",
                    ).add_to(overlay_map)

    add_map_layers(overlay_map)
    overlay_map.fit_bounds([[area.south, area.west], [area.north, area.east]])
    return overlay_map


def _render_ndvi_panel(result: SatelliteResult, use_viridis: bool) -> bytes | None:
    """Render the active NDVI image, legend, and PNG download button."""
    viridis_png = getattr(result, "ndvi_viridis_png", None)
    active_png = viridis_png if (use_viridis and viridis_png is not None) else result.ndvi_png
    if active_png is None:
        return None
    if use_viridis and viridis_png is not None:
        caption = "Cloud-masked NDVI (Colorblind-Safe Viridis) · Purple = Low · Yellow = Dense Canopy"
        gradient = "linear-gradient(to right, rgb(68,1,84), rgb(59,82,139) 40%, rgb(33,145,140) 60%, rgb(94,201,98) 80%, rgb(253,231,37) 100%)"
        suffix = "viridis"
    else:
        caption = "Cloud-masked NDVI · Brown = Soil/Water · Green = Active Canopy"
        gradient = "linear-gradient(to right, rgb(117,72,43), rgb(221,209,164) 50%, rgb(187,215,126) 65%, rgb(64,148,78) 80%, rgb(15,78,44) 100%)"
        suffix = "agronomic"
    st.image(active_png, caption=caption, width="stretch")
    st.markdown(
        f"""
        <div style="margin-top: 4px; margin-bottom: 8px;">
          <div style="display: flex; justify-content: space-between; font-size: 10.5px; opacity: 0.85; font-weight: 500;">
            <span>−1.0 (Water)</span>
            <span>0.0 (Soil)</span>
            <span>+0.3 (Sparse)</span>
            <span>+0.6 (Moderate)</span>
            <span>+1.0 (Dense)</span>
          </div>
          <div style="height: 10px; width: 100%; border-radius: 4px; background: {gradient};"></div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    st.download_button(
        "DOWNLOAD NDVI MAP (PNG)",
        data=active_png,
        file_name=f"sentinel2_{result.scene_id}_ndvi_{suffix}.png",
        mime="image/png",
        use_container_width=True,
    )
    return active_png


def _quadrant_note_key(result: SatelliteResult, quadrant: str) -> str:
    area = result.area
    identity = (area.south, area.west, area.north, area.east,
                result.scene_id, result.acquired_at_utc.isoformat(), quadrant)
    return "quadrant_visit_" + hashlib.sha256(repr(identity).encode()).hexdigest()[:24]


def _quadrant_visit_notes(result: SatelliteResult) -> dict[str, str]:
    ranked = compare_quadrant_ndvi(result.quadrant_stats, result.mean_ndvi)
    return {
        row["quadrant"]: st.session_state.get(_quadrant_note_key(result, row["quadrant"]), "")
        for row in ranked
    }


def _quadrant_visit_done_key(result: SatelliteResult, quadrant: str) -> str:
    return _quadrant_note_key(result, quadrant) + "_done"


def _visited_quadrants(result: SatelliteResult) -> set[str]:
    ranked = compare_quadrant_ndvi(result.quadrant_stats, result.mean_ndvi)
    return {row["quadrant"] for row in ranked
            if st.session_state.get(_quadrant_visit_done_key(result, row["quadrant"]), False)}


def show_satellite(result: SatelliteResult) -> None:
    coverage = observation_coverage(result)
    if scene_is_aged(result):
        st.info(
            f"This satellite pass is {scene_age_days(result)} days old "
            f"(acquired {result.acquired_at_utc.date().isoformat()}). "
            "Field greenness may have changed since acquisition."
        )
    st.caption(
        f"Clear observed area inside rectangle: ≈{valid_area_ha(result):.2f} ha "
        f"({result.valid_pixel_percent:.1f}% of {result.area.area_ha:.2f} ha)."
    )
    platform_label = getattr(result, "platform", None) or "Sentinel-2"
    mgrs_tile = getattr(result, "mgrs_tile", None)
    sun_elevation = getattr(result, "sun_elevation", None)
    sun_azimuth = getattr(result, "sun_azimuth", None)
    true_color_png = getattr(result, "true_color_png", None)
    scene_thumbnail_png = getattr(result, "scene_thumbnail_png", None)
    scene_thumbnail_url = getattr(result, "scene_thumbnail_url", None)
    mean_savi = getattr(result, "mean_savi", None)
    canopy_zones = getattr(result, "canopy_zones", None)
    ndvi_viridis_png = getattr(result, "ndvi_viridis_png", None)
    uniformity_score_pct = getattr(result, "uniformity_score_pct", None)
    quadrant_stats = getattr(result, "quadrant_stats", None)

    st.markdown(
        f"""
        <div style="margin-top: 20px; margin-bottom: 18px; border-top: 1px solid var(--line); padding-top: 20px;">
          <div style="font-family: var(--font-mono); font-size: 10px; color: var(--bone-3); text-transform: uppercase; letter-spacing: 0.08em; margin-bottom: 6px;">
            02 / SATELLITE PASS ACQUISITION
          </div>
          <div style="font-family: var(--font-sans); font-size: 28px; font-weight: 500; color: var(--bone); line-height: 1.05; letter-spacing: -0.02em;">
            <span style="font-family: var(--font-serif); font-style: italic; color: var(--signal);">{platform_label} observed</span> this area.
          </div>
          <div style="font-family: var(--font-mono); font-size: 11px; color: var(--bone-2); margin-top: 6px; letter-spacing: 0.04em;">
            <span style="color: var(--signal); font-weight: 600;">◆ OPEN-OPTICAL</span> · Scene <code>{result.scene_id}</code> · Acquired {result.acquired_at_utc.strftime('%Y-%m-%d %H:%M:%S UTC')} · Cloud cover: {result.scene_cloud_percent:.1f}% · 10m Ground Resolution{f' · Tile {mgrs_tile}' if mgrs_tile else ''}{f' · Sun Elev: {sun_elevation:.1f}°' if sun_elevation is not None else ''}
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    st.markdown("**Observation coverage**")
    cover_c1, cover_c2, cover_c3 = st.columns(3)
    cover_c1.metric("Usable area (approx.)", f"{coverage.usable_area_ha:.2f} ha", help="Selected rectangle area multiplied by the fraction of usable 10 m pixels.")
    cover_c2.metric("Masked area (approx.)", f"{coverage.masked_area_ha:.2f} ha", help="Pixels excluded from NDVI because of cloud, shadow, snow, invalid data, or no data.")
    cover_c3.metric("Scene age", f"{coverage.scene_age_days} days", help="Calendar days since this satellite acquisition; the forecast may have a different date.")
    st.caption("Coverage is an approximate pixel-based footprint within the selected rectangle, not a surveyed crop area. Scene-wide cloud cover does not describe this rectangle's visibility.")
    grid = pixel_grid_summary(result)
    if grid is not None:
        st.caption(
            f"Cropped raster grid: {grid.total_pixels:,} pixels ({result.width}×{result.height}; "
            f"≈{grid.usable_pixels_approx:,} usable, ≈{grid.masked_pixels_approx:,} masked) · "
            f"Approx. {grid.pixel_width_m:.1f} m × {grid.pixel_height_m:.1f} m per pixel."
        )
    if result.quality_message:
        st.warning(result.quality_message)
        st.metric("Usable pixels in selected rectangle", f"{result.valid_pixel_percent:.1f}%")
        if true_color_png:
            st.markdown(
                """
                <div style="font-family: var(--font-mono); font-size: 11px; color: var(--bone-2); margin-bottom: 8px;">
                  <span style="color: var(--signal); font-weight: 600;">◆</span> ACTUAL OPTICAL PHOTO CAPTURED BY SENTINEL-2 (SHOWING CLOUD / HAZE OCCLUSION)
                </div>
                """,
                unsafe_allow_html=True,
            )
            st.image(true_color_png, caption="Actual Sentinel-2 Optical Photo (True Color TCI) · 10m Ground Resolution", width="stretch")
            st.download_button(
                "DOWNLOAD ACTUAL SATELLITE IMAGE (PNG)",
                data=true_color_png,
                file_name=f"sentinel2_{result.scene_id}_true_color.png",
                mime="image/png",
                use_container_width=True,
            )
    else:
        # Side-by-side: Actual Satellite Photo alongside NDVI Spectral Health
        if true_color_png is not None:
            col_photo, col_ndvi = st.columns(2)
            with col_photo:
                st.markdown(
                    f"""
                    <div style="border: 1px solid var(--line-strong); background: var(--ink-1); padding: 10px 14px; margin-bottom: 10px;">
                      <div style="display: flex; justify-content: space-between; align-items: center; font-family: var(--font-mono); font-size: 10.5px; color: var(--bone-3); letter-spacing: 0.08em; text-transform: uppercase;">
                        <div><span style="color: var(--signal); font-weight: 600;">◆</span> <strong>ACTUAL SATELLITE PHOTO</strong></div>
                        <div style="color: var(--signal); font-weight: 600;">TRUE COLOR (TCI)</div>
                      </div>
                      <div style="font-family: var(--font-sans); font-size: 13px; color: var(--bone-2); margin-top: 4px;">
                        The real natural-color photo captured by {platform_label}'s optical camera from orbit.
                      </div>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )
                st.image(
                    true_color_png,
                    caption=f"Sentinel-2 True Color (TCI sRGB) · 10m Ground Resolution · {result.width}×{result.height} px",
                    width="stretch",
                )
                st.download_button(
                    "DOWNLOAD ACTUAL SATELLITE PHOTO (PNG)",
                    data=true_color_png,
                    file_name=f"sentinel2_{result.scene_id}_true_color.png",
                    mime="image/png",
                    use_container_width=True,
                )
                st.markdown(
                    f"""
                    <div style="font-family: var(--font-mono); font-size: 10px; line-height: 1.7; color: var(--bone-2); background: var(--ink-1); border: 1px solid var(--line); padding: 10px; margin-top: 8px;">
                      <div><strong>Spacecraft:</strong> {platform_label} (ESA Copernicus)</div>
                      <div><strong>Instrument:</strong> MSI (Multi-Spectral Instrument) · ~786 km Orbit</div>
                      <div><strong>Resolution:</strong> 10.0 m / pixel ({result.width * 10}m × {result.height * 10}m field)</div>
                      <div><strong>Bands:</strong> B04 Red (665nm) + B03 Green (560nm) + B02 Blue (490nm)</div>
                      <div><strong>Sun Geometry:</strong> Elev {f"{sun_elevation:.1f}°" if sun_elevation is not None else "—"} · Azimuth {f"{sun_azimuth:.1f}°" if sun_azimuth is not None else "—"}</div>
                      <div><strong>MGRS Grid:</strong> {mgrs_tile or "—"}</div>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )
                sun_note = sun_elevation_note(sun_elevation)
                if sun_note:
                    st.caption(sun_note)

            with col_ndvi:
                st.markdown(
                    """
                    <div style="border: 1px solid var(--line-strong); background: var(--ink-1); padding: 10px 14px; margin-bottom: 10px;">
                      <div style="display: flex; justify-content: space-between; align-items: center; font-family: var(--font-mono); font-size: 10.5px; color: var(--bone-3); letter-spacing: 0.08em; text-transform: uppercase;">
                        <div><span style="color: #22c55e; font-weight: 600;">●</span> <strong>NDVI VEGETATION VIGOR</strong></div>
                        <div style="color: #22c55e; font-weight: 600;">SPECTRAL HEALTH</div>
                      </div>
                      <div style="font-family: var(--font-sans); font-size: 13px; color: var(--bone-2); margin-top: 4px;">
                        Cloud-masked canopy vitality computed from calibrated surface reflectance.
                      </div>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )
                use_viridis = False
                if ndvi_viridis_png is not None:
                    use_viridis = st.toggle(
                        "Colorblind-safe palette (Viridis)",
                        value=False,
                        key="ndvi_colorblind_toggle",
                        help="Switch from brown-green to blue-green-yellow Viridis palette for color-vision accessibility.",
                    )
                active_ndvi_png = _render_ndvi_panel(result, use_viridis)
                met_c1, met_c2 = st.columns(2)
                with met_c1:
                    st.metric("Usable pixels in area", f"{result.valid_pixel_percent:.1f}%", help="Percentage of pixels in the analysis rectangle free from cloud, shadow, snow, or defective data.")
                    st.metric("Mean NDVI", f"{result.mean_ndvi:.3f}")
                with met_c2:
                    st.metric("Median NDVI", f"{result.median_ndvi:.3f}")
                    if mean_savi is not None:
                        st.metric("Mean SAVI (Soil-Adj)", f"{mean_savi:.3f}", help="Soil-Adjusted Vegetation Index reduces bare-soil background distortion in sparse or emerging canopies.")
                skew = ndvi_skew_note(result.mean_ndvi, result.median_ndvi)
                if skew is not None:
                    st.caption(f"Mean − median NDVI: {skew[0]:+.3f}. {skew[1]}")
                var_note = ndvi_variability_note(getattr(result, "ndvi_std", None))
                if var_note:
                    st.caption(var_note)
                st.caption("Cross-reference: Low NDVI spots can be checked against the optical photo to see if they are physical roads/ditches or genuine crop stress.")

        else:
            # Fallback if true_color_png is None (e.g. legacy cache)
            use_viridis = False
            if ndvi_viridis_png is not None:
                use_viridis = st.toggle(
                    "Colorblind-safe palette (Viridis)",
                    value=False,
                    key="ndvi_colorblind_toggle",
                    help="Switch from brown-green to blue-green-yellow Viridis palette for color-vision accessibility.",
                )
            left_ndvi, right_ndvi = st.columns([2, 1])
            with left_ndvi:
                active_ndvi_png = _render_ndvi_panel(result, use_viridis)
            with right_ndvi:
                st.metric("Usable pixels in area", f"{result.valid_pixel_percent:.1f}%", help="Percentage of pixels in the analysis rectangle free from cloud, shadow, snow, or defective data.")
                st.metric("Mean NDVI", f"{result.mean_ndvi:.3f}")
                st.metric("Median NDVI", f"{result.median_ndvi:.3f}")
                if mean_savi is not None:
                    st.metric("Mean SAVI (Soil-Adj)", f"{mean_savi:.3f}", help="Soil-Adjusted Vegetation Index reduces bare-soil background distortion in sparse or emerging canopies.")
                skew = ndvi_skew_note(result.mean_ndvi, result.median_ndvi)
                if skew is not None:
                    st.caption(f"Mean − median NDVI: {skew[0]:+.3f}. {skew[1]}")
                var_note = ndvi_variability_note(getattr(result, "ndvi_std", None))
                if var_note:
                    st.caption(var_note)
                st.caption("NDVI & SAVI describe greenness in this analysis rectangle. They cannot identify a disease, prove crop type, or measure yield.")

        if uniformity_score_pct is not None or quadrant_stats:
            hotspot_msg = summarize_scouting_hotspot(quadrant_stats, uniformity_score_pct)
            with st.expander("🧭 Spatial Scouting Compass & Field Uniformity", expanded=True):
                u_col1, u_col2 = st.columns([1, 2.5], vertical_alignment="center")
                with u_col1:
                    if uniformity_score_pct is not None:
                        st.metric(
                            "Canopy Uniformity",
                            f"{uniformity_score_pct:.1f}%",
                            delta=f"σ = {result.ndvi_std:.3f}" if getattr(result, "ndvi_std", None) is not None else None,
                            delta_color="off",
                            help="Measures how evenly vegetation is distributed across clear pixels (higher = more uniform stand).",
                        )
                with u_col2:
                    if hotspot_msg:
                        st.info(f"🧭 {hotspot_msg}")
                if quadrant_stats:
                    row1_l, row1_r = st.columns(2)
                    row2_l, row2_r = st.columns(2)
                    q_slots = [
                        (row1_l, "North-West", "↖ North-West"),
                        (row1_r, "North-East", "↗ North-East"),
                        (row2_l, "South-West", "↙ South-West"),
                        (row2_r, "South-East", "↘ South-East"),
                    ]
                    for col, q_key, q_label in q_slots:
                        q_data = quadrant_stats.get(q_key)
                        with col:
                            if q_data:
                                st.metric(
                                    q_label,
                                    f"NDVI {q_data['mean_ndvi']:.3f}",
                                    delta=f"{q_data['low_vigor_pct']:.1f}% sparse/bare",
                                    delta_color="off",
                                )
                    ranked_quadrants = compare_quadrant_ndvi(quadrant_stats, result.mean_ndvi)
                    if ranked_quadrants:
                        st.markdown("**Suggested scouting order**")
                        spread = quadrant_spread_summary(quadrant_stats)
                        if spread is not None:
                            st.caption(f"Eligible quadrant spread: {spread[2]:.3f} NDVI (lowest {spread[0]} vs highest {spread[1]}).")
                        st.markdown("**Quadrant NDVI compared with whole area**")
                        comparison = pd.DataFrame({
                            "Quadrant": [row["quadrant"] for row in ranked_quadrants],
                            "Quadrant mean": [row["mean_ndvi"] for row in ranked_quadrants],
                        })
                        chart_columns = ["Quadrant mean"]
                        if result.mean_ndvi is not None:
                            comparison["Whole-area mean"] = result.mean_ndvi
                            chart_columns.append("Whole-area mean")
                        st.bar_chart(comparison, x="Quadrant", y=chart_columns, y_label="Mean NDVI", height=230)
                        st.dataframe(pd.DataFrame([
                            {
                                "Priority": row["rank"],
                                "Quadrant": row["quadrant"],
                                "Mean NDVI": row["mean_ndvi"],
                                "Vs whole area": f"{row['delta_vs_field_ndvi']:+.3f}" if row["delta_vs_field_ndvi"] is not None else "—",
                                "Sparse / bare (%)": row["low_vigor_pct"],
                                "Usable pixels (%)": row["valid_pct"],
                            }
                            for row in ranked_quadrants
                        ]), hide_index=True, width="stretch")
                        st.caption("Lower mean NDVI appears first among quadrants with at least 10% usable pixels. The whole-area mean uses all clear pixels, so coverage may differ. This ranks where to look, not where a stressed plant has been confirmed.")
                    excluded_quads = excluded_scouting_quadrants(quadrant_stats)
                    if excluded_quads:
                        excluded_text = ", ".join(
                            f"{item['quadrant']} ({item['valid_pct']:.1f}% usable)" if item["valid_pct"] is not None else f"{item['quadrant']} (coverage unavailable)"
                            for item in excluded_quads
                        )
                        st.info(f"Excluded from scouting ranking (<10% usable pixels): {excluded_text}.")
                    waypoints = scouting_waypoints(result)
                    if waypoints:
                        st.markdown("**Quadrant center waypoints**")
                        st.dataframe(pd.DataFrame([
                            {
                                "Quadrant": point["quadrant"],
                                "Latitude": point["latitude"],
                                "Longitude": point["longitude"],
                                "From center (m)": point["distance_from_center_m"],
                                "Mean NDVI": point["mean_ndvi"],
                                "Sparse / bare (%)": point["low_vigor_pct"],
                                "Usable pixels (%)": point["valid_pct"],
                            }
                            for point in waypoints
                        ]), hide_index=True, width="stretch")
                        export_geojson, export_gpx = st.columns(2)
                        with export_geojson:
                            st.download_button(
                                "Download waypoints (GeoJSON)",
                                data=generate_scouting_waypoints_geojson(result),
                                file_name="cropscope_scouting_waypoints.geojson",
                                mime="application/geo+json",
                                use_container_width=True,
                                help="Imports the field boundary and quadrant centers into GIS or a map app.",
                            )
                        gpx = generate_scouting_waypoints_gpx(result)
                        if gpx is not None:
                            with export_gpx:
                                st.download_button(
                                    "Download waypoints (GPX)",
                                    data=gpx,
                                    file_name="cropscope_scouting_waypoints.gpx",
                                    mime="application/gpx+xml",
                                    use_container_width=True,
                                    help="Imports quadrant centers with at least 10% usable pixels into a GPS app, in suggested inspection order.",
                                )
                        quadrant_csv = generate_quadrant_csv(result)
                        if quadrant_csv is not None:
                            st.download_button(
                                "Download quadrant comparison (CSV)",
                                data=quadrant_csv,
                                file_name="cropscope_quadrant_scouting.csv",
                                mime="text/csv",
                                use_container_width=True,
                                help="Eligible quadrants with rank, center coordinates, NDVI comparison, coverage, and scene dates.",
                            )
                        if ranked_quadrants:
                            st.markdown("**Quadrant visit notes**")
                            visited = _visited_quadrants(result)
                            st.progress(len(visited) / len(ranked_quadrants), text=f"{len(visited)} of {len(ranked_quadrants)} quadrants marked visited in this session")
                            note_cols = st.columns(2)
                            for index, row in enumerate(ranked_quadrants):
                                with note_cols[index % 2]:
                                    st.checkbox("Visited on site", key=_quadrant_visit_done_key(result, row["quadrant"]), help=f"Mark {row['quadrant']} only after inspecting it on site.")
                                    st.text_area(
                                        f"{row['quadrant']} visit note",
                                        key=_quadrant_note_key(result, row["quadrant"]),
                                        height=80,
                                        max_chars=500,
                                        placeholder="Record what you find on site.",
                                    )
                            st.caption("Notes stay in this app session and are labeled as your observations in the field card. They are not satellite evidence.")
                        notes = _quadrant_visit_notes(result)
                        visited = _visited_quadrants(result)
                        remaining_stops = generate_remaining_stops_text(result, visited)
                        if remaining_stops is not None:
                            with st.expander("📋 Remaining unvisited stops (copyable)", expanded=False):
                                st.code(remaining_stops, language="text")
                        field_card = generate_scouting_field_card(result, notes, visited)
                        field_card_html = generate_scouting_field_card_html(result, notes, visited)
                        if field_card is not None:
                            markdown_col, html_col = st.columns(2)
                            with markdown_col:
                                st.download_button(
                                    "Download field card (Markdown)",
                                    data=field_card,
                                    file_name="cropscope_scouting_field_card.md",
                                    mime="text/markdown",
                                    use_container_width=True,
                                    help="Scouting order, scene provenance, visit status, notes, and blank observation prompts.",
                                )
                            if field_card_html is not None:
                                with html_col:
                                    st.download_button(
                                        "Download field card (printable HTML)",
                                        data=field_card_html,
                                        file_name="cropscope_scouting_field_card.html",
                                        mime="text/html",
                                        use_container_width=True,
                                        help="Open offline in a browser to print or save as PDF.",
                                    )
                        st.caption("Waypoint coordinates mark quadrant centers for navigation. They do not locate an exact stressed plant; inspect the area on site.")

        if active_ndvi_png is not None:
            with st.expander("🗺️ Georeferenced NDVI Field Overlay (Locate Stress on Map)", expanded=False):
                overlay_opacity = st.slider(
                    "NDVI Overlay Opacity",
                    min_value=0.2,
                    max_value=1.0,
                    value=0.75,
                    step=0.05,
                    key="ndvi_overlay_opacity",
                )
                overlay_map = build_ndvi_overlay_map(
                    result.area,
                    active_ndvi_png,
                    opacity=overlay_opacity,
                    quadrant_stats=quadrant_stats,
                )
                overlay_key = f"ndvi_geo_{result.scene_id}_{int(overlay_opacity * 100)}_{int(use_viridis)}"
                st_folium(
                    overlay_map,
                    key=overlay_key,
                    height=380,
                    use_container_width=True,
                    center=list(result.area.center),
                    zoom=15,
                    returned_objects=[],
                )
                st.caption("Toggle the '🌿 Cloud-Masked NDVI Overlay' layer to compare the image with roads, canals, and field boundaries. Numbered center markers follow the suggested scouting order; gray markers have too little usable data to rank. Inspect each surrounding quadrant on site.")

        # Always show vegetation canopy distribution and core metrics for complete agronomic analysis
        if canopy_zones:
            st.markdown("**Vegetation Canopy Distribution**")
            zone_meta = [
                ("Dense", "■", "#15803d", "Dense Canopy (NDVI > 0.60)"),
                ("Moderate", "■", "#84cc16", "Moderate Canopy (NDVI 0.35 - 0.60)"),
                ("Sparse", "■", "#eab308", "Sparse / Emerging (NDVI 0.20 - 0.35)"),
                ("Bare Soil", "■", "#a16207", "Bare Soil / Non-Vegetated (NDVI 0.00 - 0.20)"),
                ("Water / Neg", "■", "#0284c7", "Water / Negative Index (NDVI < 0.00)"),
            ]
            segments_html = []
            for (zone_name, pct), (short_name, icon, color, tooltip) in zip(canopy_zones.items(), zone_meta):
                if pct > 0:
                    segments_html.append(
                        f'<div style="width: {pct:.1f}%; background-color: {color}; height: 14px; '
                        f'display: inline-block;" title="{short_name}: {pct:.1f}%"></div>'
                    )
            if segments_html:
                st.markdown(
                    f'<div style="width: 100%; display: flex; border-radius: 4px; overflow: hidden; margin-bottom: 8px; border: 1px solid rgba(128,128,128,0.2);">'
                    f'{"".join(segments_html)}</div>',
                    unsafe_allow_html=True,
                )

            zone_cols = st.columns(len(canopy_zones))
            for col, (zone_name, pct), (short_name, icon, color, tooltip) in zip(zone_cols, canopy_zones.items(), zone_meta):
                col.metric(f"{icon} {short_name}", f"{pct:.1f}%", help=tooltip)

            summary_text = summarize_canopy_health(canopy_zones)
            active_pct = active_vegetation_pct(canopy_zones)
            if active_pct is not None:
                st.progress(active_pct / 100.0, text=f"Active canopy cover (Dense + Moderate, NDVI > 0.35): {active_pct:.1f}%")
            dom_zone = dominant_canopy_zone(canopy_zones)
            if dom_zone is not None:
                st.caption(f"Largest single canopy tier: **{dom_zone[0]}** ({dom_zone[1]:.1f}% of clear pixels).")
            if summary_text:
                st.caption(f"💡 {summary_text}")

        # Regional Overflight Swath (~100km Context)
        if scene_thumbnail_png or scene_thumbnail_url:
            with st.expander("🛰️ REGIONAL OVERFLIGHT PASS SWATH (~100 KM × 100 KM CONTEXT)", expanded=False):
                st.image(
                    scene_thumbnail_png or scene_thumbnail_url,
                    caption=f"Regional Sentinel-2 Overflight Swath · Scene {result.scene_id}",
                    width="stretch",
                )
                st.caption(
                    "This full-swath optical photograph captures the entire ~100 km × 100 km region as Sentinel-2 flew overhead at 7.4 km/s. "
                    "Your selected field is located within this overflight scene, showing regional weather, terrain, and surrounding agricultural tracts."
                )

        # Always show the Red and NIR previews below for full spectral context
        st.markdown("**Sensor Bands (Red B04 & Near-Infrared B08)**")
        left, right = st.columns(2)
        with left:
            st.image(result.red_preview_png, caption="Red band (B04), contrast-enhanced preview", width="stretch")
        with right:
            st.image(result.nir_preview_png, caption="Near-infrared band (B08), contrast-enhanced preview", width="stretch")

    st.caption(
        "Source: [Element 84 Earth Search / Copernicus Sentinel-2 L2A](https://earth-search.aws.element84.com/v1). "
        "True color image is the calibrated sRGB composite (B04-B03-B02, 10m GSD). "
        "Red and NIR previews use a contrast stretch for viewing only. NDVI uses STAC reflectance scale and offset, "
        "with scene-classification masking of clouds, shadows, snow, uncertain pixels, and no-data. "
        "Clear water pixels are included if present; draw tightly around one field."
    )


def show_weather_state(state: SourceState, request: AnalysisRequest) -> None:
    if state.cached:
        st.info("Saved same-area forecast. Check its original dates and fetch time below; this is not a current forecast.")
    if state.error:
        st.warning(f"Live weather: {state.error}" if state.result else state.error)
    if isinstance(state.result, WeatherResult):
        freshness = forecast_freshness(state.result)
        if freshness is not None:
            if freshness.days_after_end:
                st.warning(
                    f"This forecast ended on {freshness.last_date.isoformat()} "
                    f"({freshness.days_after_end} day(s) before today in {freshness.timezone_label}). "
                    "Use a live analysis for upcoming conditions."
                )
            elif freshness.days_until_start:
                st.info(f"This forecast begins on {freshness.first_date.isoformat()} in {freshness.timezone_label}.")
            if freshness.hours_since_fetch >= 24:
                st.caption(f"Forecast fetched {freshness.hours_since_fetch:.0f} hours ago. Check a live forecast before planning fieldwork.")
        if forecast_is_stale(state.result):
            st.caption("Forecast status: Stale — re-run a live analysis before scheduling weather-sensitive work.")
        show_forecast(state.result, request)


def show_source_overview(outcome: AnalysisOutcome) -> None:
    st.markdown("**📡 Analysis source status**")
    st.dataframe(pd.DataFrame(source_status_rows(outcome)), hide_index=True, width="stretch")
    for warning in source_alignment_warnings(outcome):
        st.warning(warning)
    st.caption("Weather dates are forecast dates in the source time zone; the satellite date is its acquisition time. Saved rows retain their original dates. An unavailable source contributes no observations to the checks below.")


def show_satellite_state(state: SourceState) -> None:
    if state.cached:
        st.info("Saved same-area satellite result. The scene acquisition and fetch dates below are unchanged.")
    if state.error:
        st.warning(f"Live satellite: {state.error}" if state.result else state.error)
    if isinstance(state.result, SatelliteResult):
        show_satellite(state.result)


def show_suggestions(outcome: AnalysisOutcome) -> None:
    lang = st.session_state.get("selected_language", "en")
    st.markdown(
        f"""
        <div style="margin-top: 24px; margin-bottom: 14px; border-top: 1px solid var(--line); padding-top: 18px;">
          <div style="font-family: var(--font-mono); font-size: 10px; color: var(--bone-3); text-transform: uppercase; letter-spacing: 0.08em; margin-bottom: 4px;">
            {t("sec_action_kicker", lang)}
          </div>
          <div style="font-family: var(--font-sans); font-size: 24px; font-weight: 500; color: var(--bone); line-height: 1.1;">
            {t("sec_action_title", lang)}
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    if not outcome.suggestions:
        st.info("No supported suggestion is available from the current results. Retry the live sources or choose another area.")
        return
    st.caption(outcome.suggestion_source + " · Decision support only; verify conditions on site.")
    ev_summary = suggestion_evidence_summary(outcome)
    st.caption(f"{ev_summary['label']} ({ev_summary['suggestion_count']} check(s), {ev_summary['evidence_count']} evidence item(s)).")
    marked_count = sum(
        1 for item in outcome.suggestions
        if st.session_state.get(_checklist_widget_key(outcome, item.candidate.id), False)
    )
    st.progress(
        marked_count / len(outcome.suggestions),
        text=f"{marked_count} of {len(outcome.suggestions)} follow-ups marked in this session",
    )
    for index, item in enumerate(outcome.suggestions, 1):
        st.markdown(f"**{index}. {item.candidate.title}** · `{priority_label(item.candidate.priority)}`")
        st.write(item.candidate.action)
        st.caption("Evidence: " + " ".join(piece.text for piece in item.evidence))
        st.checkbox("Mark for field follow-up", key=_checklist_widget_key(outcome, item.candidate.id))
    st.text_area(
        "Field scouting notes (optional)",
        key=_checklist_widget_key(outcome, "field_notes"),
        height=100,
        max_chars=1000,
        placeholder="Record what you observed on site or what to check next.",
        help="Your notes remain in this browser session until you download the checklist or bundle. They are not satellite or forecast evidence.",
    )
    st.caption("Checklist selections and notes stay in this app session. Download the checklist below to keep a copy.")


def _checklist_widget_key(outcome: AnalysisOutcome, action_id: str) -> str:
    area = outcome.request.area
    weather = outcome.weather.result
    satellite = outcome.satellite.result
    identity = (
        area.south, area.west, area.north, area.east,
        outcome.request.crop, outcome.request.growth_stage,
        weather.fetched_at_utc.isoformat() if isinstance(weather, WeatherResult) else None,
        satellite.scene_id if isinstance(satellite, SatelliteResult) else None,
        action_id,
    )
    return "scouting_check_" + hashlib.sha256(repr(identity).encode()).hexdigest()[:24]


def _restore_shared_setup() -> str | None:
    """Apply a shared input link once per URL, before area and crop widgets render."""
    if not any(key in st.query_params for key in SETUP_KEYS):
        st.session_state.pop("_shared_setup_token", None)
        st.session_state.pop("_shared_setup_error", None)
        return None
    raw = {key: st.query_params.get(key) for key in SETUP_KEYS}
    token = tuple(raw.items())
    if st.session_state.get("_shared_setup_token") == token:
        return st.session_state.get("_shared_setup_error")
    try:
        request = parse_setup_params(raw)
    except ValueError as exc:
        error = str(exc)
    else:
        area = request.area
        st.session_state["location_mode"] = "Enter coordinates"
        st.session_state["location_mode_radio"] = "Enter coordinates"
        st.session_state["coord_entry_type"] = "Four-Corner Boundary (N/S/W/E)"
        st.session_state["coord_north"] = area.north
        st.session_state["coord_south"] = area.south
        st.session_state["coord_west"] = area.west
        st.session_state["coord_east"] = area.east
        if request.crop in COMMON_CROPS:
            st.session_state["crop_select"] = request.crop
        else:
            st.session_state["crop_select"] = "Custom / Other..."
            st.session_state["custom_crop_input"] = request.crop
        st.session_state["growth_stage_select"] = request.growth_stage
        st.session_state.pop("analysis_outcome", None)
        st.session_state.pop("analysis_request", None)
        st.session_state.pop("farmer_field_selector", None)
        set_active_field(None)
        error = None
    st.session_state["_shared_setup_token"] = token
    st.session_state["_shared_setup_error"] = error
    return error


def show_export_section(outcome: AnalysisOutcome) -> None:
    lang = st.session_state.get("selected_language", "en")
    st.markdown(
        f"""
        <div style="margin-top: 24px; margin-bottom: 14px; border-top: 1px solid var(--line); padding-top: 18px;">
          <div style="font-family: var(--font-mono); font-size: 10px; color: var(--bone-3); text-transform: uppercase; letter-spacing: 0.08em; margin-bottom: 4px;">
            {t("sec_export_kicker", lang)}
          </div>
          <div style="font-family: var(--font-sans); font-size: 24px; font-weight: 500; color: var(--bone); line-height: 1.1;">
            {t("sec_export_title", lang)}
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    st.caption(t("export_caption", lang))
    dl_c1, dl_c2, dl_c3, dl_c4 = st.columns(4)
    filename_base = advisory_filename_base(outcome)
    with dl_c1:
        st.download_button(
            label=t("dl_markdown", lang),
            data=generate_advisory_markdown(outcome),
            file_name=f"{filename_base}.md",
            mime="text/markdown",
            use_container_width=True,
        )
    with dl_c2:
        st.download_button(
            label=t("dl_json", lang),
            data=generate_advisory_json(outcome),
            file_name=f"{filename_base}.json",
            mime="application/json",
            use_container_width=True,
        )
    with dl_c3:
        st.download_button(
            label=t("dl_geojson", lang),
            data=generate_area_geojson_str(outcome.request.area, f"{outcome.request.crop} Field Boundary"),
            file_name=f"{filename_base}_boundary.geojson",
            mime="application/geo+json",
            use_container_width=True,
        )
    with dl_c4:
        st.download_button(
            label="Printable Report (HTML)",
            data=generate_advisory_html(outcome),
            file_name=f"{filename_base}.html",
            mime="text/html",
            use_container_width=True,
            help="Self-contained offline report with embedded satellite images — open in any browser to print or save as PDF.",
        )

    kml_col, txt_col = st.columns(2)
    with kml_col:
        st.download_button(
            label="Download field map (KML)",
            data=generate_field_kml(outcome),
            file_name=f"{filename_base}_field_plan.kml",
            mime="application/vnd.google-earth.kml+xml",
            use_container_width=True,
            help="Opens the analysis rectangle and any available quadrant scouting centers in KML-compatible map apps.",
        )
    with txt_col:
        st.download_button(
            label="Download plain-text summary (.txt)",
            data=generate_plain_text_summary(outcome),
            file_name=f"{filename_base}_summary.txt",
            mime="text/plain",
            use_container_width=True,
            help="Compact, emoji-free summary for email or low-bandwidth sharing, retaining provenance and caveats.",
        )

    forecast_csv = generate_forecast_csv(outcome)
    if forecast_csv is not None:
        csv_col, calendar_col = st.columns(2)
        with csv_col:
            st.download_button(
                label="Download forecast data (CSV)",
                data=forecast_csv,
                file_name=f"{filename_base}_forecast.csv",
                mime="text/csv",
                use_container_width=True,
                help="Seven dated forecast rows in metric units, with source, time zone, fetch time, and saved-result status.",
            )
        with calendar_col:
            st.download_button(
                label="Download fieldwork calendar (.ics)",
                data=generate_fieldwork_calendar(outcome),
                file_name=f"{filename_base}_fieldwork.ics",
                mime="text/calendar",
                use_container_width=True,
                help="All-day planning cues for forecast machinery, spraying, and scouting windows; verify conditions on site.",
            )
        st.download_button(
            label="Download daily crop water budget (CSV)",
            data=generate_crop_water_csv(outcome),
            file_name=f"{filename_base}_crop_water_budget.csv",
            mime="text/csv",
            use_container_width=True,
            help="Daily rain, ET₀, crop ETc, and cumulative balance with coefficient and source dates.",
        )
        st.download_button(
            label="Download crop stage water comparison (CSV)",
            data=generate_crop_stage_csv(outcome),
            file_name=f"{filename_base}_crop_stage_comparison.csv",
            mime="text/csv",
            use_container_width=True,
            help="Compares 7-day FAO-56 ETc, balance, and deficit volume across all five canonical growth stages.",
        )
        st.download_button(
            label="Download operations planner (CSV)",
            data=generate_operations_csv(outcome),
            file_name=f"{filename_base}_operations.csv",
            mime="text/csv",
            use_container_width=True,
            help="Seven dated all-day operation candidates with forecast reasons, source time, and saved-result status.",
        )

    marked_ids: set[str] = set()
    field_notes: str | None = None
    if outcome.suggestions:
        marked_ids = {
            item.candidate.id for item in outcome.suggestions
            if st.session_state.get(_checklist_widget_key(outcome, item.candidate.id), False)
        }
        field_notes = st.session_state.get(_checklist_widget_key(outcome, "field_notes"), "")
        st.download_button(
            label="Download field scouting checklist (Markdown)",
            data=generate_scouting_checklist(outcome, marked_ids, notes=field_notes),
            file_name=f"{filename_base}_scouting_checklist.md",
            mime="text/markdown",
            use_container_width=True,
            help="Includes suggestion evidence, marked follow-ups, and optional user-entered field notes.",
        )

    satellite_result = outcome.satellite.result
    quadrant_notes = _quadrant_visit_notes(satellite_result) if isinstance(satellite_result, SatelliteResult) else None
    quadrant_visited = _visited_quadrants(satellite_result) if isinstance(satellite_result, SatelliteResult) else None
    st.download_button(
        label="Download complete analysis bundle (ZIP)",
        data=generate_analysis_bundle(outcome, marked_ids, notes=field_notes, quadrant_notes=quadrant_notes, quadrant_visited=quadrant_visited),
        file_name=f"{filename_base}_bundle.zip",
        mime="application/zip",
        use_container_width=True,
        help="Offline reports, boundary, available forecast and satellite artifacts, and a source manifest for this analysis area.",
    )

    base_url = getattr(st.context, "url", None)
    if base_url:
        with st.expander("🔗 Share this field setup", expanded=False):
            st.caption(f"Setup included: {build_setup_summary(outcome.request)}")
            st.code(build_setup_url(base_url, outcome.request), language="text")
            st.caption("Copy this link to reopen the same rectangle, crop, and growth stage on this CropScope deployment. It contains no weather, imagery, or account data. Run a new analysis after opening it. Localhost links work only on this computer.")

    brief_text = generate_whatsapp_brief(outcome, lang=lang)
    with st.expander("📲 Share Field Brief via WhatsApp / SMS (Localized Copyable Summary)", expanded=False):
        st.code(brief_text, language="text")
        render_copy_tooltip_suppression_script()
        st.link_button(
            "📲 Share Directly via WhatsApp",
            url=build_whatsapp_share_url(brief_text),
            use_container_width=True,
        )


@st.fragment
def show_kisan_mitra_chat(outcome: AnalysisOutcome) -> None:
    lang = st.session_state.get("selected_language", "en")

    st.markdown(
        f"""
        <div style="margin-top: 28px; margin-bottom: 14px; border-top: 1px solid var(--line); padding-top: 20px;">
          <div style="font-family: var(--font-mono); font-size: 10px; color: var(--bone-3); text-transform: uppercase; letter-spacing: 0.08em; margin-bottom: 4px;">
            06 / GROUNDED AI FIELD ADVISOR · KISAN MITRA (किसान मित्र)
          </div>
          <div style="font-family: var(--font-sans); font-size: 24px; font-weight: 500; color: var(--bone); line-height: 1.1;">
            {t("kisan_mitra_title", lang)}
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    st.caption(t("kisan_mitra_caption", lang))

    # Initialize chat history
    if "kisan_chat_messages" not in st.session_state:
        st.session_state.kisan_chat_messages = []

    farmer = get_current_farmer()
    active_field = get_active_field()
    field_id = active_field["id"] if active_field else None
    active_scan_id = st.session_state.get("active_scan_id")

    # If farmer is logged in, manage active thread or load past conversations
    if farmer:
        try:
            past_sessions = list_chat_sessions(farmer["id"], limit=15, only_with_messages=True)
        except Exception:
            past_sessions = []
        session_options = ["+ Start New Advisory Thread"] + [
            f"💬 {s.get('title', 'Advisory')} ({s.get('updated_at', '')[:16].replace('T', ' ')})"
            for s in past_sessions
        ]

        active_id = st.session_state.get(SESSION_ACTIVE_CHAT_KEY)
        cur_idx = 0
        if active_id:
            for idx, s in enumerate(past_sessions):
                if s["id"] == active_id:
                    cur_idx = idx + 1
                    break
            else:
                # active_id does not belong to this farmer! Purge it immediately.
                active_id = None
                st.session_state[SESSION_ACTIVE_CHAT_KEY] = None
                st.session_state["_loaded_chat_session_id"] = None
                st.session_state.kisan_chat_messages = []

        # Hydrate messages from DB if an active thread is selected but not currently loaded
        if active_id and st.session_state.get("_loaded_chat_session_id") != active_id:
            try:
                history = get_chat_history(active_id, farmer_id=farmer["id"])
                st.session_state.kisan_chat_messages = [{"role": m["role"], "content": m["content"]} for m in history]
                st.session_state["_loaded_chat_session_id"] = active_id
            except Exception:
                pass

        c_thread, c_reset = st.columns([4, 1.2], vertical_alignment="center")
        with c_thread:
            selected_thread = st.selectbox(
                "💬 Conversation Threads / पिछली बातचीत",
                options=session_options,
                index=cur_idx,
                key="kisan_thread_selector",
                help="Switch between previous Kisan Mitra advisory discussions or start a fresh thread.",
            )
        with c_reset:
            st.write("&nbsp;")
            if st.button(t("btn_clear_chat", lang), key="kisan_reset_chat", help="Start a new chat conversation with Kisan Mitra"):
                st.session_state.kisan_chat_messages = []
                st.session_state[SESSION_ACTIVE_CHAT_KEY] = None
                st.session_state["_loaded_chat_session_id"] = None
                try:
                    st.rerun(scope="fragment")
                except Exception:
                    st.rerun()

        # Handle thread switching
        if selected_thread == session_options[0]:
            if active_id is not None:
                st.session_state[SESSION_ACTIVE_CHAT_KEY] = None
                st.session_state["_loaded_chat_session_id"] = None
                st.session_state.kisan_chat_messages = []
                try:
                    st.rerun(scope="fragment")
                except Exception:
                    st.rerun()
        else:
            chosen_s = past_sessions[session_options.index(selected_thread) - 1]
            if chosen_s["id"] != active_id:
                st.session_state[SESSION_ACTIVE_CHAT_KEY] = chosen_s["id"]
                try:
                    history = get_chat_history(chosen_s["id"], farmer_id=farmer["id"])
                    st.session_state.kisan_chat_messages = [{"role": m["role"], "content": m["content"]} for m in history]
                    st.session_state["_loaded_chat_session_id"] = chosen_s["id"]
                except Exception:
                    st.session_state.kisan_chat_messages = []
                try:
                    st.rerun(scope="fragment")
                except Exception:
                    st.rerun()
    else:
        # Ensure any leftover farmer chat references are purged in guest mode
        st.session_state.pop(SESSION_ACTIVE_CHAT_KEY, None)
        st.session_state.pop("_loaded_chat_session_id", None)
        # Guest mode reset button in right-aligned column
        c_chat_info, c_chat_reset = st.columns([5, 1])
        with c_chat_info:
            st.caption(f"Language: **{SUPPORTED_LANGUAGES.get(lang, {}).get('label', 'English')}** · Grounded on the available Sentinel-2 and Open-Meteo data; check source dates above")
        with c_chat_reset:
            if st.button(t("btn_clear_chat", lang), key="kisan_reset_chat", help="Start a new chat conversation with Kisan Mitra"):
                st.session_state.kisan_chat_messages = []
                try:
                    st.rerun(scope="fragment")
                except Exception:
                    st.rerun()

    # Pre-build ground-truth dossier and stats with safety fallback
    historical_trend = None
    if farmer:
        try:
            farmer_scans = list_scans_for_farmer(farmer["id"], limit=20)
            req_area = outcome.request.area
            historical_trend = compute_scan_trend_metrics(
                farmer_scans,
                field_id=field_id,
                bbox=(req_area.south, req_area.west, req_area.north, req_area.east),
            )
        except Exception:
            historical_trend = None
    try:
        dossier = build_farmer_dossier(outcome, lang=lang, historical_trend=historical_trend)
        stats = get_dossier_summary_stats(outcome, historical_trend=historical_trend)
    except Exception:
        dossier = f"Field Dossier for {outcome.request.crop} ({outcome.request.growth_stage})"
        stats = {"mean_ndvi": None, "water_balance_status": "Available"}

    # Render quick prompt suggestion pills
    quick_prompts = get_quick_prompts(lang)
    st.markdown(f"<span style='font-family: var(--font-mono); font-size: 11px; color: var(--bone-3);'>{t('quick_prompts_label', lang)}</span>", unsafe_allow_html=True)
    selected_quick_pill = st.pills(
        "Suggested Questions",
        quick_prompts,
        key="kisan_quick_pills",
        label_visibility="collapsed",
    )

    # Determine user query before rendering the viewport
    chat_input_val = st.chat_input(t("chat_placeholder", lang), key="kisan_chat_input")
    user_query = None
    if chat_input_val:
        user_query = chat_input_val.strip()
    elif selected_quick_pill and st.session_state.get("last_handled_pill") != selected_quick_pill:
        user_query = selected_quick_pill.strip()
        st.session_state["last_handled_pill"] = selected_quick_pill

    # Dedicated smooth-scrolling chat viewport with fixed height
    chat_viewport = st.container(height=440)
    with chat_viewport:
        if not st.session_state.kisan_chat_messages and not user_query:
            st.markdown(
                f"""
                <div class="cs-chat-placeholder" style="text-align: center; padding: 40px 16px; color: var(--bone-3); font-family: var(--font-mono); font-size: 11.5px; border: 1px dashed var(--line); margin: 12px 0;">
                  🌾 <strong style="color: var(--bone);">{t('kisan_mitra_title', lang)}</strong><br><br>
                  {t('kisan_mitra_caption', lang)}
                </div>
                """,
                unsafe_allow_html=True,
            )

        for msg in st.session_state.kisan_chat_messages:
            with st.chat_message(msg["role"]):
                st.markdown(msg["content"])

        if user_query:
            if is_easter_egg_query(user_query):
                try:
                    st.balloons()
                except Exception:
                    pass
            st.session_state.kisan_chat_messages.append({"role": "user", "content": user_query})
            if farmer:
                if not st.session_state.get(SESSION_ACTIVE_CHAT_KEY):
                    try:
                        title = f"{outcome.request.crop} Advisory"
                        sess = create_chat_session(farmer["id"], title, field_id=field_id, scan_id=active_scan_id, language=lang)
                        st.session_state[SESSION_ACTIVE_CHAT_KEY] = sess["id"]
                        st.session_state["_loaded_chat_session_id"] = sess["id"]
                    except Exception:
                        pass
                active_chat_id = st.session_state.get(SESSION_ACTIVE_CHAT_KEY)
                if active_chat_id:
                    try:
                        save_chat_message(active_chat_id, role="user", content=user_query)
                    except Exception:
                        pass
            with st.chat_message("user"):
                st.markdown(user_query)

            with st.chat_message("assistant"):
                with st.spinner("Kisan Mitra is checking the field satellite & weather dossier..."):
                    reply = chat_with_kisan_mitra(
                        st.session_state.kisan_chat_messages,
                        dossier=dossier,
                        stats=stats,
                        lang=lang,
                    )
                st.markdown(reply)
                st.session_state.kisan_chat_messages.append({"role": "assistant", "content": reply})
                active_chat_id = st.session_state.get(SESSION_ACTIVE_CHAT_KEY)
                if farmer and active_chat_id:
                    try:
                        save_chat_message(
                            active_chat_id,
                            role="assistant",
                            content=reply,
                            dossier_snapshot={"crop": outcome.request.crop, "stage": outcome.request.growth_stage, "mean_ndvi": stats.get("mean_ndvi")},
                        )
                    except Exception:
                        pass

    # Ensure internal viewport auto-scrolls down to reveal latest message smoothly
    st.components.v1.html(
        """
        <script>
        (function() {
          try {
            const doc = window.parent.document;
            if (!doc) return;
            const boxes = doc.querySelectorAll('div[data-testid="stVerticalBlockBorderWrapper"]');
            boxes.forEach(b => {
              if (b.querySelector('div[data-testid="stChatMessage"]')) {
                b.scrollTop = b.scrollHeight;
              }
            });
          } catch(e) {}
        })();
        </script>
        """,
        height=0,
    )


st.set_page_config(
    page_title="CropScope · Watched",
    page_icon="🛰️",
    layout="wide",
)

if "theme" not in st.session_state:
    st.session_state["theme"] = "Dark"
current_theme = st.session_state.get("theme_selector") or st.session_state["theme"]
st.session_state["theme"] = current_theme

if current_theme == "Light":
    theme_vars = """
        --ink-0: #f6f8fa;
        --ink-1: #ffffff;
        --ink-2: #eef2f6;
        --bone: #0f172a;
        --bone-2: rgba(15, 23, 42, 0.78);
        --bone-3: rgba(15, 23, 42, 0.58);
        --bone-4: rgba(15, 23, 42, 0.16);
        --line: rgba(15, 23, 42, 0.14);
        --line-strong: rgba(15, 23, 42, 0.28);
        --signal: #d9480f;
        --signal-hover: #b83808;
    """
else:
    theme_vars = """
        --ink-0: #07080a;
        --ink-1: #0c0e11;
        --ink-2: #14171c;
        --bone: #ece8e0;
        --bone-2: rgba(236, 232, 224, 0.64);
        --bone-3: rgba(236, 232, 224, 0.52);
        --bone-4: rgba(236, 232, 224, 0.18);
        --line: rgba(236, 232, 224, 0.10);
        --line-strong: rgba(236, 232, 224, 0.22);
        --signal: #ff6a1a;
        --signal-hover: #ff8340;
    """

st.markdown(
    f"""
    <style>
      :root {{
{theme_vars}
      }}
    </style>
    """,
    unsafe_allow_html=True,
)

st.markdown(
    """
    <style>
      @import url('https://fonts.googleapis.com/css2?family=Instrument+Sans:ital,wght@0,400..700;1,400..700&family=Instrument+Serif:ital@0;1&family=Martian+Mono:wght@300;400;500;600&display=swap');

      :root {
        --font-sans: 'Instrument Sans', -apple-system, BlinkMacSystemFont, sans-serif;
        --font-mono: 'Martian Mono', ui-monospace, monospace;
        --font-serif: 'Instrument Serif', Georgia, serif;
      }

      /* ── Watched.earth Hard Rules (DESIGN §1) ── */
      html, body, .stApp {
        background-color: var(--ink-0) !important;
        color: var(--bone) !important;
        font-family: var(--font-sans) !important;
        -webkit-overflow-scrolling: touch !important;
      }

      /* Prevent split-second UI fading/dimming on reruns */
      [data-stale="true"],
      .stApp [data-stale="true"] {
        opacity: 1 !important;
        transition: none !important;
      }

      /* Global Watched.earth Custom Scrollbars */
      ::-webkit-scrollbar {
        width: 7px;
        height: 7px;
      }
      ::-webkit-scrollbar-track {
        background: var(--ink-0);
      }
      ::-webkit-scrollbar-thumb {
        background: var(--line-strong);
      }
      ::-webkit-scrollbar-thumb:hover {
        background: var(--signal);
      }

      /* Anti-slop: zero border radius everywhere */
      *, *::before, *::after {
        border-radius: 0px !important;
      }

      /* Streamlit Header & Navigation Chrome */
      header[data-testid="stHeader"] {
        background: transparent !important;
        height: 2.0rem !important;
        min-height: 2.0rem !important;
        border-bottom: none !important;
      }
      .main .block-container,
      [data-testid="stMainBlockContainer"],
      .stMainBlockContainer {
        padding-top: 0.25rem !important;
        padding-bottom: 3.5rem !important;
        padding-left: 2rem !important;
        padding-right: 2rem !important;
        max-width: 100% !important;
        width: 100% !important;
      }

      /* Typography */
      h1, h2, h3, h4, h5, h6 {
        font-family: var(--font-sans) !important;
        color: var(--bone) !important;
        font-weight: 500 !important;
        letter-spacing: -0.02em !important;
      }
      p, span, label, div {
        color: var(--bone) !important;
      }
      small, .stCaption {
        font-family: var(--font-mono) !important;
        font-size: 11px !important;
        color: var(--bone-3) !important;
        letter-spacing: 0.04em !important;
      }

      /* Buttons: Sharp, flat ink or signal orange */
      button[kind="primary"], .stButton > button[kind="primary"] {
        background-color: var(--signal) !important;
        color: var(--ink-0) !important;
        font-family: var(--font-mono) !important;
        font-size: 11px !important;
        font-weight: 600 !important;
        letter-spacing: 0.08em !important;
        text-transform: uppercase !important;
        border: 1px solid var(--signal) !important;
        padding: 10px 18px !important;
        box-shadow: none !important;
        transition: background 120ms ease !important;
      }
      button[kind="primary"]:hover {
        background-color: var(--signal-hover) !important;
      }
      button[kind="secondary"], .stButton > button {
        background-color: var(--ink-1) !important;
        color: var(--bone) !important;
        font-family: var(--font-mono) !important;
        font-size: 11px !important;
        letter-spacing: 0.08em !important;
        text-transform: uppercase !important;
        border: 1px solid var(--line-strong) !important;
        padding: 10px 18px !important;
        box-shadow: none !important;
        transition: background-color 100ms ease, border-color 100ms ease, color 100ms ease !important;
      }
      button[kind="secondary"]:hover, .stButton > button:hover {
        background-color: var(--ink-2) !important;
        border-color: var(--bone-2) !important;
        color: var(--bone) !important;
      }

      /* Inputs: Flat ink-1 with hairline borders */
      input, textarea, select, div[data-baseweb="input"], div[data-baseweb="select"] > div {
        background-color: var(--ink-1) !important;
        color: var(--bone) !important;
        border: 1px solid var(--line-strong) !important;
        font-family: var(--font-mono) !important;
        font-size: 12px !important;
        box-shadow: none !important;
      }
      input:focus, div[data-baseweb="input"]:focus-within {
        border-color: var(--signal) !important;
      }

      /* BaseWeb Dropdown Menus & Popovers */
      div[data-baseweb="popover"],
      div[data-baseweb="popover"] > div,
      div[data-baseweb="menu"],
      ul[data-testid="stSelectboxVirtualDropdown"],
      ul[role="listbox"],
      div[role="listbox"] {
        background-color: var(--ink-1) !important;
        border: 1px solid var(--line-strong) !important;
        box-shadow: 0 10px 24px rgba(0, 0, 0, 0.25) !important;
        color: var(--bone) !important;
        border-radius: 0px !important;
      }
      li[data-baseweb="menu-item"],
      li[role="option"],
      div[role="option"] {
        background-color: var(--ink-1) !important;
        color: var(--bone) !important;
        font-family: var(--font-mono) !important;
        font-size: 12px !important;
        padding: 8px 12px !important;
        transition: background 100ms ease, color 100ms ease !important;
      }
      li[data-baseweb="menu-item"]:hover,
      li[role="option"]:hover,
      div[role="option"]:hover,
      li[data-baseweb="menu-item"][aria-selected="true"],
      li[role="option"][aria-selected="true"],
      div[role="option"][aria-selected="true"] {
        background-color: var(--ink-2) !important;
        color: var(--signal) !important;
      }
      div[data-baseweb="select"] svg {
        fill: var(--bone-2) !important;
      }
      div[data-baseweb="select"] span {
        color: var(--bone) !important;
      }

      /* Metrics / Readouts */
      div[data-testid="stMetric"] {
        background-color: var(--ink-1) !important;
        border: 1px solid var(--line) !important;
        padding: 14px 16px !important;
        box-shadow: none !important;
      }
      div[data-testid="stMetricLabel"] p {
        font-family: var(--font-mono) !important;
        font-size: 10px !important;
        text-transform: uppercase !important;
        letter-spacing: 0.08em !important;
        color: var(--bone-3) !important;
      }
      div[data-testid="stMetricValue"] div {
        font-family: var(--font-mono) !important;
        font-size: 20px !important;
        font-variant-numeric: tabular-nums !important;
        color: var(--bone) !important;
      }

      /* Radio Navigation */
      div[data-testid="stRadio"] label {
        font-family: var(--font-mono) !important;
        font-size: 11px !important;
        letter-spacing: 0.06em !important;
        text-transform: uppercase !important;
      }

      /* Expanders */
      div[data-testid="stExpander"],
      div.stExpander {
        background-color: var(--ink-1) !important;
        border: 1px solid var(--line-strong) !important;
        border-radius: 0px !important;
        margin-bottom: 12px !important;
      }
      div[data-testid="stExpander"] details,
      div.stExpander details {
        border-radius: 0px !important;
        background-color: var(--ink-1) !important;
        border: none !important;
      }
      div[data-testid="stExpander"] summary,
      div.stExpander summary {
        background-color: var(--ink-2) !important;
        color: var(--bone) !important;
        font-family: var(--font-mono) !important;
        font-size: 11.5px !important;
        font-weight: 500 !important;
        letter-spacing: 0.05em !important;
        text-transform: uppercase !important;
        border-bottom: 1px solid var(--line) !important;
        border-radius: 0px !important;
        padding: 10px 14px !important;
        cursor: pointer !important;
        transition: background-color 120ms ease, color 120ms ease !important;
      }
      div[data-testid="stExpander"] summary:hover,
      div[data-testid="stExpander"] summary:focus,
      div[data-testid="stExpander"] summary:focus-visible,
      div[data-testid="stExpander"] summary:active,
      div.stExpander summary:hover,
      div.stExpander summary:focus {
        background-color: var(--ink-0) !important;
        color: var(--signal) !important;
      }
      div[data-testid="stExpander"] summary *,
      div.stExpander summary * {
        color: var(--bone) !important;
      }
      div[data-testid="stExpander"] summary:hover *,
      div.stExpander summary:hover * {
        color: var(--signal) !important;
      }
      div[data-testid="stExpander"] summary svg,
      div.stExpander summary svg {
        fill: var(--bone-2) !important;
        color: var(--bone-2) !important;
        transition: fill 120ms ease, color 120ms ease !important;
      }
      div[data-testid="stExpander"] summary:hover svg,
      div.stExpander summary:hover svg {
        fill: var(--signal) !important;
        color: var(--signal) !important;
      }
      div[data-testid="stExpander"] div[data-testid="stExpanderDetails"],
      div.stExpander div[data-testid="stExpanderDetails"] {
        background-color: var(--ink-1) !important;
        color: var(--bone) !important;
        border-top: none !important;
        padding: 14px 16px !important;
      }
      div[data-testid="stExpander"] div[data-testid="stExpanderDetails"] * {
        color: var(--bone) !important;
      }

      /* Streamlit Alerts & Status Widgets */
      div[data-testid="stAlert"] {
        background-color: var(--ink-1) !important;
        border: 1px solid var(--line-strong) !important;
        color: var(--bone) !important;
        border-radius: 0px !important;
        margin-top: 14px !important;
        margin-bottom: 14px !important;
        clear: both !important;
      }
      div[data-testid="stAlert"] p, div[data-testid="stAlert"] span, div[data-testid="stAlert"] div {
        color: var(--bone) !important;
      }
      div[data-testid="stStatusWidget"] {
        background-color: var(--ink-1) !important;
        border: 1px solid var(--line) !important;
        color: var(--bone) !important;
        border-radius: 0px !important;
      }
      div[data-testid="stStatusWidget"] * {
        color: var(--bone) !important;
      }

      /* Code blocks (st.code) */
      div[data-testid="stCode"],
      div.stCode {
        background-color: var(--ink-1) !important;
        border: 1px solid var(--line-strong) !important;
        border-radius: 0px !important;
        position: relative !important;
        padding: 2px !important;
      }
      div[data-testid="stCode"] pre,
      div.stCode pre {
        background-color: transparent !important;
        border: none !important;
        border-radius: 0px !important;
        padding: 12px 14px !important;
        margin: 0 !important;
      }
      div[data-testid="stCode"] code,
      div.stCode code,
      div[data-testid="stCode"] code * {
        background-color: transparent !important;
        color: var(--bone) !important;
        border: none !important;
        border-radius: 0px !important;
        font-family: var(--font-mono) !important;
        font-size: 12px !important;
      }

      /* Streamlit Element Toolbars & Copy Buttons (in st.code, tables, charts) */
      div[data-testid="stElementToolbar"],
      div.stElementToolbar {
        background: transparent !important;
        top: 6px !important;
        right: 6px !important;
      }
      div[data-testid="stElementToolbarButtonContainer"],
      div.stElementToolbar > div,
      div[data-testid="stElementToolbar"] > div,
      div[data-testid="stCode"] div:has(> button),
      div[data-testid="stCode"] div:has(> div > button),
      div[data-testid="stCode"] [data-testid="stElementToolbarButton"],
      div[data-testid="stCode"] [class*="ej556a85"],
      div[data-testid="stCode"] [class*="e1db0a191"] {
        background-color: var(--ink-2) !important;
        border: 1px solid var(--line-strong) !important;
        border-radius: 0px !important;
        box-shadow: 0 1px 4px rgba(0, 0, 0, 0.08) !important;
        padding: 2px !important;
      }
      div[data-testid="stCode"] button,
      div[data-testid="stCode"] button[data-testid="stBaseButton-elementToolbar"],
      div[data-testid="stCode"] [data-testid="stElementToolbarButton"] button,
      div[data-testid="stElementToolbarButton"],
      div[data-testid="stElementToolbarButton"] button,
      div[data-testid="stElementToolbar"] button,
      button[data-testid="stElementToolbarButton"],
      button[data-testid="stBaseButton-elementToolbar"],
      button[kind="elementToolbar"],
      button[title*="Copy" i],
      button[aria-label*="Copy" i],
      .stCopyButton,
      .stMenuVersionCopyButton {
        background-color: var(--ink-2) !important;
        color: var(--bone) !important;
        border: none !important;
        border-radius: 0px !important;
        padding: 4px 6px !important;
        box-shadow: none !important;
        transition: background-color 100ms ease, color 100ms ease !important;
      }
      div[data-testid="stCode"] button:hover,
      div[data-testid="stCode"] button[data-testid="stBaseButton-elementToolbar"]:hover,
      div[data-testid="stCode"] [data-testid="stElementToolbarButton"] button:hover,
      div[data-testid="stElementToolbarButton"]:hover,
      div[data-testid="stElementToolbarButton"] button:hover,
      div[data-testid="stElementToolbar"] button:hover,
      button[kind="elementToolbar"]:hover,
      button[data-testid="stBaseButton-elementToolbar"]:hover,
      button[title*="Copy" i]:hover,
      button[aria-label*="Copy" i]:hover,
      .stCopyButton:hover {
        background-color: var(--ink-0) !important;
        color: var(--signal) !important;
      }
      div[data-testid="stCode"] button svg,
      div[data-testid="stCode"] [data-testid="stElementToolbarButtonIcon"] svg,
      div[data-testid="stElementToolbar"] svg,
      div[data-testid="stElementToolbarButton"] svg,
      div[data-testid="stElementToolbarButtonIcon"] svg,
      button[kind="elementToolbar"] svg,
      button[data-testid="stBaseButton-elementToolbar"] svg,
      button[title*="Copy" i] svg,
      button[aria-label*="Copy" i] svg,
      .stCopyButton svg,
      .stMenuVersionCopyButton svg {
        fill: var(--bone) !important;
        color: var(--bone) !important;
        stroke: none !important;
        transition: fill 100ms ease, color 100ms ease !important;
      }
      div[data-testid="stCode"] button:hover svg,
      div[data-testid="stCode"] button[data-testid="stBaseButton-elementToolbar"]:hover svg,
      div[data-testid="stCode"] [data-testid="stElementToolbarButton"]:hover svg,
      div[data-testid="stElementToolbarButton"]:hover svg,
      div[data-testid="stElementToolbarButton"] button:hover svg,
      div[data-testid="stElementToolbar"] button:hover svg,
      button[kind="elementToolbar"]:hover svg,
      button[data-testid="stBaseButton-elementToolbar"]:hover svg,
      button[title*="Copy" i]:hover svg,
      button[aria-label*="Copy" i]:hover svg,
      .stCopyButton:hover svg {
        fill: var(--signal) !important;
        color: var(--signal) !important;
      }

      /* Suppress floating "Copy to clipboard" hover tooltips in code blocks */
      div[data-testid="stCode"] [data-testid="stTooltipHoverTarget"],
      div[data-testid="stCode"] .stTooltipHoverTarget {
        pointer-events: none !important;
      }
      div[data-testid="stCode"] [data-testid="stTooltipHoverTarget"] button,
      div[data-testid="stCode"] button {
        pointer-events: auto !important;
      }
      div[data-testid="stCode"] [data-testid="stTooltipContent"],
      div[data-testid="stCode"] .stTooltipContent,
      div[data-testid="stCode"] [role="tooltip"],
      div[data-testid="stCode"] [class*="e1wa7l460"],
      div[data-testid="stCode"] [class*="e1wa7l463"] {
        display: none !important;
        visibility: hidden !important;
        opacity: 0 !important;
        pointer-events: none !important;
      }

      /* Dataframes / Tables */
      div[data-testid="stDataFrame"] {
        border: 1px solid var(--line) !important;
      }

      /* Tabs: JPL instrument selector style */
      div[data-baseweb="tab-list"] {
        background-color: var(--ink-1) !important;
        border-bottom: 1px solid var(--line) !important;
        gap: 0px !important;
        padding-top: 4px !important;
      }
      button[data-baseweb="tab"] {
        font-family: var(--font-mono) !important;
        font-size: 11px !important;
        letter-spacing: 0.06em !important;
        text-transform: uppercase !important;
        color: var(--bone-3) !important;
        padding: 8px 14px !important;
        border-radius: 0px !important;
        border-bottom: 2px solid transparent !important;
        background: transparent !important;
      }
      button[data-baseweb="tab"][aria-selected="true"] {
        color: var(--signal) !important;
        border-bottom: 2px solid var(--signal) !important;
        font-weight: 600 !important;
        background: rgba(255, 106, 26, 0.08) !important;
      }

      /* Chatbot smooth scroll styling */
      div[data-testid="stVerticalBlockBorderWrapper"]:has(div[data-testid="stChatMessage"]),
      div[data-testid="stVerticalBlockBorderWrapper"]:has(.cs-chat-placeholder) {
        scroll-behavior: smooth !important;
        -webkit-overflow-scrolling: touch !important;
        overflow-anchor: auto !important;
        border: 1px solid var(--line) !important;
        background-color: var(--ink-0) !important;
        padding: 12px 14px !important;
        border-radius: 0px !important;
      }
      div[data-testid="stVerticalBlockBorderWrapper"]::-webkit-scrollbar {
        width: 6px;
      }
      div[data-testid="stVerticalBlockBorderWrapper"]::-webkit-scrollbar-track {
        background: var(--ink-1);
      }
      div[data-testid="stVerticalBlockBorderWrapper"]::-webkit-scrollbar-thumb {
        background: var(--line-strong);
      }
      div[data-testid="stVerticalBlockBorderWrapper"]::-webkit-scrollbar-thumb:hover {
        background: var(--signal);
      }
      div[data-testid="stChatMessage"] {
        background-color: var(--ink-1) !important;
        border: 1px solid var(--line) !important;
        border-radius: 0px !important;
        margin-bottom: 10px !important;
        padding: 12px 14px !important;
        font-family: var(--font-sans) !important;
        font-size: 13.5px !important;
        line-height: 1.5 !important;
        color: var(--bone) !important;
      }
      div[data-testid="stChatMessage"] div[data-testid="stChatMessageContent"] {
        color: var(--bone) !important;
      }
      div[data-testid="stChatMessage"] div[data-testid="stChatMessageContent"] * {
        color: var(--bone) !important;
      }
      div[data-testid="stChatMessage"] p, div[data-testid="stChatMessage"] li {
        color: var(--bone) !important;
      }

      /* Chat Input Bar */
      div[data-testid="stChatInput"],
      div[data-testid="stChatInput"] > div,
      div[data-testid="stChatInput"] div[data-baseweb="base-input"],
      div[data-testid="stChatInput"] textarea {
        background-color: var(--ink-1) !important;
        color: var(--bone) !important;
        border: 1px solid var(--line-strong) !important;
        border-radius: 0px !important;
        box-shadow: none !important;
        font-family: var(--font-sans) !important;
        margin-top: 4px !important;
      }
      div[data-testid="stChatInput"] textarea::placeholder {
        color: var(--bone-3) !important;
      }
      div[data-testid="stChatInput"] button {
        background-color: transparent !important;
        color: var(--signal) !important;
        border: none !important;
      }
      div[data-testid="stChatInput"] button svg {
        fill: var(--signal) !important;
      }

      /* Quick Suggestion Pills & Button Groups (st.pills) */
      div[data-testid="stButtonGroup"],
      div.stButtonGroup,
      div[data-testid="stPills"] {
        background: transparent !important;
      }
      div[data-testid="stButtonGroup"] button,
      div.stButtonGroup button,
      div[data-testid="stPills"] button,
      button[data-variant="pills"],
      button[data-variant="segmented_control"] {
        background-color: var(--ink-1) !important;
        color: var(--bone) !important;
        border: 1px solid var(--line-strong) !important;
        border-radius: 0px !important;
        font-family: var(--font-mono) !important;
        font-size: 11px !important;
        transition: background-color 100ms ease, border-color 100ms ease, color 100ms ease !important;
      }
      div[data-testid="stButtonGroup"] button *,
      div.stButtonGroup button *,
      div[data-testid="stPills"] button *,
      button[data-variant="pills"] *,
      button[data-variant="segmented_control"] * {
        color: var(--bone) !important;
      }
      div[data-testid="stButtonGroup"] button:hover,
      div.stButtonGroup button:hover,
      div[data-testid="stPills"] button:hover,
      button[data-variant="pills"]:hover,
      button[data-variant="segmented_control"]:hover {
        background-color: var(--ink-2) !important;
        border-color: var(--signal) !important;
      }
      div[data-testid="stButtonGroup"] button:hover *,
      div.stButtonGroup button:hover *,
      div[data-testid="stPills"] button:hover *,
      button[data-variant="pills"]:hover *,
      button[data-variant="segmented_control"]:hover * {
        color: var(--signal) !important;
      }
      div[data-testid="stButtonGroup"] button[data-selected="true"],
      div[data-testid="stButtonGroup"] button[aria-checked="true"],
      div[data-testid="stButtonGroup"] button[aria-pressed="true"],
      div.stButtonGroup button[data-selected="true"],
      div[data-testid="stPills"] button[data-selected="true"],
      button[data-variant="pills"][data-selected="true"],
      button[data-variant="segmented_control"][data-selected="true"] {
        background-color: var(--signal) !important;
        border-color: var(--signal) !important;
      }
      div[data-testid="stButtonGroup"] button[data-selected="true"] *,
      div[data-testid="stButtonGroup"] button[aria-checked="true"] *,
      div[data-testid="stButtonGroup"] button[aria-pressed="true"] *,
      div.stButtonGroup button[data-selected="true"] *,
      div[data-testid="stPills"] button[data-selected="true"] *,
      button[data-variant="pills"][data-selected="true"] *,
      button[data-variant="segmented_control"][data-selected="true"] * {
        color: var(--ink-0) !important;
      }

      /* Watched.earth Hero Section */
      .hero-container {
        margin-bottom: 24px;
        padding-bottom: 20px;
        border-bottom: 1px solid var(--line);
      }
      .hero-kicker {
        font-family: var(--font-mono);
        font-size: 10.5px;
        text-transform: uppercase;
        letter-spacing: 0.08em;
        color: var(--bone-3);
        margin-bottom: 10px;
        display: flex;
        align-items: center;
        gap: 8px;
      }
      .hero-kicker-dot {
        width: 6px;
        height: 6px;
        background: var(--signal);
        display: inline-block;
      }
      .hero-title {
        font-family: var(--font-sans);
        font-size: clamp(34px, 4.6vw, 60px);
        font-weight: 520;
        line-height: 0.94;
        letter-spacing: -0.02em;
        color: var(--bone);
        margin: 0 0 12px 0;
      }
      .hero-serif {
        font-family: var(--font-serif);
        font-style: italic;
        font-weight: 400;
        color: var(--signal);
        font-size: 1.05em;
      }
      .hero-sub {
        font-family: var(--font-sans);
        font-size: 15px;
        color: var(--bone-2);
        max-width: 100%;
        line-height: 1.5;
        margin: 0;
      }

      /* App Header Bar */
      .app-header-container,
      div[data-testid="stVerticalBlock"]:has(#cropscope-header-anchor) {
        display: block;
        width: 100% !important;
        padding: 12px 18px !important;
        margin-bottom: 16px !important;
        background-color: var(--ink-1) !important;
        border: 1px solid var(--line) !important;
      }
      .app-header-brand-wrap {
        display: flex;
        align-items: center;
        gap: 12px;
      }
      .app-header-icon {
        font-size: 28px;
        line-height: 1;
      }
      .app-header-title {
        font-family: var(--font-mono);
        font-size: 18px;
        font-weight: 800;
        letter-spacing: 0.1em;
        color: var(--bone);
        text-transform: uppercase;
      }
      .app-header-tagline {
        font-family: var(--font-mono);
        font-size: 11px;
        color: var(--bone-3);
        letter-spacing: 0.04em;
      }
      .app-header-telemetry {
        display: flex;
        align-items: center;
        gap: 8px;
        flex-wrap: wrap;
      }
      .telemetry-chip {
        display: inline-flex;
        align-items: center;
        gap: 6px;
        font-family: var(--font-mono);
        font-size: 10px;
        letter-spacing: 0.05em;
        color: var(--bone-2);
        background: var(--ink-0);
        border: 1px solid var(--line);
        padding: 4px 9px;
        text-transform: uppercase;
      }
      .pulse-dot-live {
        width: 7px;
        height: 7px;
        background-color: #10b981;
        box-shadow: 0 0 6px #10b981;
      }
      .pulse-dot-ai {
        width: 7px;
        height: 7px;
        background-color: var(--signal);
        box-shadow: 0 0 6px var(--signal);
      }

      /* App Footer Bar */
      .app-footer-container {
        margin-top: 48px;
        padding-top: 24px;
        border-top: 1px solid var(--line-strong);
        background: var(--ink-0);
        font-family: var(--font-sans);
      }
      .app-footer-grid {
        display: grid;
        grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
        gap: 24px;
        margin-bottom: 24px;
      }
      .app-footer-col-title {
        font-family: var(--font-mono);
        font-size: 11px;
        font-weight: 600;
        text-transform: uppercase;
        letter-spacing: 0.1em;
        color: var(--signal);
        margin-bottom: 10px;
        display: flex;
        align-items: center;
        gap: 6px;
      }
      .app-footer-text {
        font-size: 12.5px;
        line-height: 1.55;
        color: var(--bone-2);
        margin-bottom: 8px;
      }
      .app-footer-list {
        list-style: none;
        padding: 0;
        margin: 0;
      }
      .app-footer-list li {
        font-family: var(--font-mono);
        font-size: 11px;
        line-height: 1.8;
        color: var(--bone-3);
      }
      .app-footer-list a {
        color: var(--bone-2);
        text-decoration: none;
        transition: color 120ms ease;
      }
      .app-footer-list a:hover {
        color: var(--signal);
      }
      .app-footer-bottom {
        display: flex;
        flex-wrap: wrap;
        align-items: center;
        justify-content: space-between;
        padding: 16px 0;
        border-top: 1px solid var(--line);
        font-family: var(--font-mono);
        font-size: 11px;
        color: var(--bone-3);
        gap: 12px;
      }
      .app-footer-disclaimer {
        background: var(--ink-1);
        border: 1px solid var(--line);
        padding: 10px 14px;
        margin-bottom: 20px;
        font-size: 11px;
        font-family: var(--font-mono);
        color: var(--bone-3);
        line-height: 1.5;
      }
      .app-footer-disclaimer strong {
        color: var(--bone-2);
      }

      /* ── Comprehensive Mobile Responsiveness (§Watched.earth Mobile UX) ── */
      @media (max-width: 900px) {
        .main .block-container,
        [data-testid="stMainBlockContainer"],
        .stMainBlockContainer {
          padding-left: 1rem !important;
          padding-right: 1rem !important;
          padding-top: 0.2rem !important;
        }
        .hero-title {
          font-size: clamp(28px, 6vw, 42px) !important;
        }
      }

      @media (max-width: 768px) {
        /* Container padding */
        .main .block-container,
        [data-testid="stMainBlockContainer"],
        .stMainBlockContainer {
          padding-left: 0.65rem !important;
          padding-right: 0.65rem !important;
          padding-top: 0.15rem !important;
          padding-bottom: 2rem !important;
        }

        /* Responsive Header Bar: stack brand & controls cleanly */
        div[data-testid="stVerticalBlock"]:has(#cropscope-header-anchor) [data-testid="stHorizontalBlock"] {
          flex-direction: column !important;
          gap: 10px !important;
        }
        div[data-testid="stVerticalBlock"]:has(#cropscope-header-anchor) [data-testid="stColumn"] {
          width: 100% !important;
          min-width: 100% !important;
          flex: 1 1 100% !important;
        }
        .app-header-brand-wrap {
          flex-direction: column !important;
          align-items: flex-start !important;
          gap: 6px !important;
        }

        /* Hero Typography */
        .hero-container {
          padding: 16px 0 12px 0 !important;
          margin-bottom: 16px !important;
        }
        .hero-title {
          font-size: clamp(24px, 7vw, 34px) !important;
          line-height: 1.1 !important;
          margin-bottom: 8px !important;
        }
        .hero-sub {
          font-size: 13.5px !important;
          line-height: 1.5 !important;
        }

        /* Radio Mode Selector: fluid chip wrapping */
        div[data-testid="stRadio"] > div[role="radiogroup"] {
          display: flex !important;
          flex-wrap: wrap !important;
          gap: 8px !important;
        }
        div[data-testid="stRadio"] label {
          font-size: 10.5px !important;
          padding: 6px 10px !important;
          background: var(--ink-1) !important;
          border: 1px solid var(--line) !important;
        }

        /* Analyze Action Buttons: stack full width */
        div[data-testid="stHorizontalBlock"]:has(button[kind="primary"]) {
          flex-direction: column !important;
          gap: 8px !important;
        }
        div[data-testid="stHorizontalBlock"]:has(button[kind="primary"]) [data-testid="stColumn"] {
          width: 100% !important;
          min-width: 100% !important;
        }

        /* Metrics / KPIs */
        div[data-testid="stMetric"] {
          padding: 10px 12px !important;
        }
        div[data-testid="stMetricValue"] div {
          font-size: 16px !important;
        }

        /* Responsive Footer */
        .app-footer-grid {
          grid-template-columns: 1fr !important;
          gap: 16px !important;
        }
        .app-footer-bottom {
          flex-direction: column !important;
          align-items: flex-start !important;
          gap: 10px !important;
        }

        /* Maps & Iframes fluid bounding */
        iframe {
          max-width: 100% !important;
        }
      }

      @media (max-width: 480px) {
        .main .block-container,
        [data-testid="stMainBlockContainer"],
        .stMainBlockContainer {
          padding-left: 0.35rem !important;
          padding-right: 0.35rem !important;
        }
        .hero-title {
          font-size: 22px !important;
        }
        .hero-sub {
          font-size: 12.5px !important;
        }
      }
    </style>
    """,
    unsafe_allow_html=True,
)

render_copy_tooltip_suppression_script()


def render_footer(current_lang: str) -> None:
    """Renders the comprehensive application footer with provenance, disclaimers, and links."""
    st.markdown(
        f"""
        <footer class="app-footer-container" data-testid="cropscope-footer">
          <div class="app-footer-disclaimer">
            <strong>⚠️ HONEST SCIENTIFIC BOUNDARY / अस्वीकरण:</strong>
            CropScope is a decision-support prototype. Multispectral vegetation indices (NDVI) indicate canopy greenness and vigor, not specific plant diseases or nutrient deficiencies. Weather forecasts are provided via numerical weather models. This tool does not replace qualified in-field agronomic inspection, soil testing, or local extension advice.
          </div>
          <div class="app-footer-grid">
            <div>
              <div class="app-footer-col-title">🛰️ CropScope Platform</div>
              <div class="app-footer-text">
                Hyperlocal precision farming decision support combining Copernicus Sentinel-2 satellite imagery, gridded agrometeorology, and AI-assisted agronomy.
              </div>
              <div class="app-footer-text" style="font-family: var(--font-mono); font-size: 11px; color: var(--bone-3);">
                Watched.earth Design System &bull; Phase 0–14 Complete
              </div>
            </div>
            <div>
              <div class="app-footer-col-title">📡 Data Provenance</div>
              <ul class="app-footer-list">
                <li>&bull; ESA Copernicus Sentinel-2 L2A (10m)</li>
                <li>&bull; Element 84 Earth Search STAC Catalog</li>
                <li>&bull; Open-Meteo Global Forecast Models</li>
                <li>&bull; NASA GIBS &amp; Esri World Imagery</li>
                <li>&bull; Google Gemini 3.1 Flash-Lite Advisory</li>
              </ul>
            </div>
            <div>
              <div class="app-footer-col-title">🌾 Agronomic Engine</div>
              <ul class="app-footer-list">
                <li>&bull; NDVI Cloud-Masked Canopy Analysis</li>
                <li>&bull; 7-Day Cumulative Water Balance (P &minus; ET₀)</li>
                <li>&bull; Daily Fieldwork Suitability Windows</li>
                <li>&bull; Kisan Mitra Multilingual Chatbot (10 Langs)</li>
                <li>&bull; GeoJSON Boundary &amp; Advisory Report Export</li>
              </ul>
            </div>
            <div>
              <div class="app-footer-col-title">🔗 Project &amp; Links</div>
              <ul class="app-footer-list">
                <li><a href="https://github.com/Shreyash-Shukla/CropScope" target="_blank">💻 GitHub Repository</a></li>
                <li><a href="https://open-meteo.com" target="_blank">🌤️ Open-Meteo Documentation</a></li>
                <li><a href="https://sentinels.copernicus.eu" target="_blank">🛰️ Copernicus Sentinel Handbook</a></li>
                <li><a href="#top">↑ Return to Top</a></li>
              </ul>
            </div>
          </div>
          <div class="app-footer-bottom">
            <div>&copy; 2026 CropScope &bull; Built by Shreyash Shukla &amp; Team &bull; Open-Source Agri-Tech</div>
            <div>STATUS: ALL SYSTEMS NOMINAL &bull; v1.2.0-RELEASE</div>
          </div>
        </footer>
        """,
        unsafe_allow_html=True,
    )


def render_header(current_lang: str) -> bool:
    """Renders the top application telemetry and branding header with integrated controls."""
    app_title = t("app_title", current_lang)
    tagline = t("app_subtitle", current_lang)

    with st.container():
        st.markdown('<span id="cropscope-header-anchor" style="display:none;"></span>', unsafe_allow_html=True)
        head_brand_col, head_controls_col = st.columns([1.5, 1.5], vertical_alignment="center")

        with head_brand_col:
            st.markdown(
                f"""
                <div class="app-header-container" data-testid="cropscope-header" style="border: none; padding: 0; margin: 0; background: transparent; width: 100%;">
                  <div class="app-header-brand-wrap">
                    <span class="app-header-icon">🛰️</span>
                    <div>
                      <div class="app-header-title">{app_title}</div>
                      <div class="app-header-tagline">{tagline}</div>
                    </div>
                  </div>
                  <div class="app-header-telemetry" style="margin-top: 8px;">
                    <span class="telemetry-chip"><span class="pulse-dot-live"></span> STAC / SENTINEL-2 L2A</span>
                    <span class="telemetry-chip"><span class="pulse-dot-live"></span> OPEN-METEO GLOBAL</span>
                    <span class="telemetry-chip"><span class="pulse-dot-ai"></span> KISAN MITRA AI</span>
                  </div>
                </div>
                """,
                unsafe_allow_html=True,
            )

        with head_controls_col:
            auth_col, theme_col, lang_col = st.columns([1.5, 0.7, 0.8], vertical_alignment="center")

            with theme_col:
                def _on_theme_change() -> None:
                    st.session_state["theme"] = st.session_state["theme_selector"]

                theme_options = ["Dark", "Light"]
                active_theme = st.session_state.get("theme", "Dark")
                cur_theme_idx = theme_options.index(active_theme) if active_theme in theme_options else 0
                st.selectbox(
                    "🌓 Theme / थीम",
                    theme_options,
                    index=cur_theme_idx,
                    key="theme_selector",
                    on_change=_on_theme_change,
                    help="Switch between Dark and Light mode interface themes.",
                )

            with lang_col:
                lang_labels = get_language_names()
                default_label = SUPPORTED_LANGUAGES.get(current_lang, {}).get("label", "English")
                try:
                    default_idx = lang_labels.index(default_label)
                except ValueError:
                    default_idx = 0

                def _on_lang_change() -> None:
                    sel = st.session_state.get("language_selector")
                    if sel:
                        st.session_state["selected_language"] = get_code_from_label(sel)

                selected_label = st.selectbox(
                    "🌐 Language / भाषा",
                    lang_labels,
                    index=default_idx,
                    key="language_selector",
                    on_change=_on_lang_change,
                    help="Select language for Kisan Mitra AI field advisory and explanations.",
                )
                current_lang = get_code_from_label(selected_label)
                st.session_state["selected_language"] = current_lang

            with auth_col:
                show_auth = render_auth_header_widget(current_lang)

    return show_auth


if "language_selector" in st.session_state and st.session_state["language_selector"]:
    current_lang = get_code_from_label(st.session_state["language_selector"])
    st.session_state["selected_language"] = current_lang
else:
    current_lang = st.session_state.get("selected_language", "en")

show_auth = render_header(current_lang)
render_orbital_recon_easter_egg()

render_auth_drawer(current_lang, show_auth)

shared_setup_error = _restore_shared_setup()

kicker_txt = t("hero_kicker", current_lang)
prefix_txt = t("hero_title_prefix", current_lang)
crops_txt = t("hero_title_crops", current_lang)
suffix_txt = t("hero_title_suffix", current_lang)
sub_txt = t("hero_sub", current_lang)
st.markdown(
    f"""
    <div class="hero-container" style="border-bottom: none; margin-bottom: 0px; padding-bottom: 0px;">
      <div class="hero-kicker"><span class="hero-kicker-dot"></span> {kicker_txt}</div>
      <div class="hero-title">{prefix_txt}<span class="hero-serif">{crops_txt}</span>{suffix_txt}</div>
      <div class="hero-sub">{sub_txt}</div>
    </div>
    """,
    unsafe_allow_html=True,
)

st.markdown('<div style="border-bottom: 1px solid var(--line); margin-bottom: 24px;"></div>', unsafe_allow_html=True)
if shared_setup_error:
    st.warning(shared_setup_error)

current_farmer = get_current_farmer()
saved_area = None
if current_farmer:
    saved_area = render_farmer_fields_selector(current_farmer["id"], current_lang)

if saved_area:
    area, location_error = saved_area, None
    active_f = get_active_field()
    field_title = f"🌾 {active_f.get('name', 'Saved Field')}" if active_f else "Saved Field"
    preview_area(area, location_title=field_title)
else:
    mode_options = ["Search location", "Enter coordinates", "Use my location", "Draw on map", "Import boundary", "Use sample preset"]
    default_mode_idx = 0
    if st.query_params.get("user_lat") and st.query_params.get("user_lon"):
        default_mode_idx = 2
    elif "location_mode" in st.session_state and st.session_state["location_mode"] in mode_options:
        default_mode_idx = mode_options.index(st.session_state["location_mode"])

    if "location_mode" not in st.session_state or st.session_state["location_mode"] not in mode_options:
        st.session_state["location_mode"] = mode_options[default_mode_idx]

    mode = st.radio(
        t("choose_area_mode", current_lang),
        mode_options,
        index=None if "location_mode_radio" in st.session_state else mode_options.index(st.session_state["location_mode"]),
        format_func=lambda m: format_mode_label(m, current_lang),
        horizontal=True,
        key="location_mode_radio",
    )
    if st.session_state.get("location_mode") != mode:
        st.session_state.location_mode = mode
        st.session_state.map_drawings = []
    if mode == "Search location":
        area, location_error = search_location_area()
    elif mode == "Enter coordinates":
        area, location_error = coordinate_area()
    elif mode == "Use my location":
        area, location_error = my_location_area()
    elif mode == "Draw on map":
        area, location_error = draw_area()
    elif mode == "Import boundary":
        area, location_error = imported_boundary_area()
    else:
        preset_name = st.selectbox(
            "Select sample farmland location",
            list(SAMPLE_PRESETS.keys()),
            index=0,
            help="Pre-configured sample areas in India, Europe, and Australia.",
        )
        st.caption(f"Preset loaded: **{preset_name}**. You can also freely draw or enter coordinates anywhere.")
        area, location_error = SAMPLE_PRESETS[preset_name], None
        preview_area(area, location_title=preset_name)

if location_error:
    st.warning(location_error)
elif area is None:
    st.info("Select one analysis rectangle to continue.")
else:
    latitude, longitude = area.center
    st.success(
        f"Selected area: {area.formatted_area()} · "
        f"South {area.south:.6f}°, West {area.west:.6f}°, "
        f"North {area.north:.6f}°, East {area.east:.6f}° "
        f"(centre {latitude:.5f}°, {longitude:.5f}°)."
    )
    st.caption(f"Approximate rectangle span: {area.width_km:.2f} km east–west × {area.height_km:.2f} km north–south · Perimeter: {area.perimeter_km:.2f} km. This is an analysis extent, not a surveyed boundary.")
    coverage_note = sentinel2_coverage_note(area)
    if coverage_note:
        st.warning(coverage_note)
    shape_note = area_shape_note(area)
    if shape_note:
        st.info(shape_note)
    with st.expander("COORDINATES / Bounding Box & GIS Geometry", expanded=False):
        c1, c2 = st.columns([2, 1])
        with c1:
            st.code(
                f"Bounding Box: [West: {area.west:.6f}, South: {area.south:.6f}, East: {area.east:.6f}, North: {area.north:.6f}]\n"
                f"Center: [{latitude:.6f}, {longitude:.6f}] | Size: {area.formatted_area()}\n"
                f"Center (DMS): {format_dms(latitude, longitude)}\n"
                f"Approximate span: {area.width_km:.3f} km E-W x {area.height_km:.3f} km N-S | Perimeter: {area.perimeter_km:.3f} km",
                language="yaml",
            )
            render_copy_tooltip_suppression_script()
        with c2:
            st.download_button(
                "Export Field Boundary (GeoJSON)",
                data=generate_area_geojson_str(area, "Field Boundary"),
                file_name="crop_field_boundary.geojson",
                mime="application/geo+json",
                use_container_width=True,
            )
    if current_farmer and area:
        render_save_field_widget(current_farmer["id"], area, current_lang)

first, second = st.columns(2)
with first:
    crop_options = ["Select a crop...", *COMMON_CROPS, "Custom / Other..."]
    crop_selection = st.selectbox(
        t("crop_label", current_lang),
        crop_options,
        index=None if "crop_select" in st.session_state else 0,
        key="crop_select",
        format_func=lambda c: format_crop_label(c, current_lang) if c in COMMON_CROPS else (t("select_crop_placeholder", current_lang) if c == "Select a crop..." else c),
        help="Select a common crop or choose 'Custom / Other...' to type any crop name.",
    )
    if crop_selection == "Custom / Other...":
        crop = st.text_input("Custom crop name", placeholder="e.g. sunflower, tomato", max_chars=60, key="custom_crop_input").strip()
    elif crop_selection != "Select a crop...":
        crop = crop_selection
    else:
        crop = ""
with second:
    growth_stage = st.selectbox(
        t("growth_stage_label", current_lang),
        list(GROWTH_STAGE_GUIDANCE.keys()),
        index=None,
        placeholder=t("select_stage_placeholder", current_lang),
        format_func=lambda s: format_stage_label(s, current_lang),
        key="growth_stage_select",
        help="Growth stage informs field checks, water sensitivity, and operational advisories.",
    )
    if growth_stage:
        st.caption(f"GUIDANCE: {get_growth_stage_guidance(growth_stage)}")

first_button, second_button = st.columns(2)
with first_button:
    analyze_live = st.button(t("btn_analyze_live", current_lang), type="primary", use_container_width=True)
with second_button:
    use_saved = st.button(t("btn_use_saved", current_lang), use_container_width=True)

_area_cache = CacheStore(Path(__file__).resolve().parent / "cache",
                         Path(__file__).resolve().parent / "sample_data")
if area is not None:
    _cache_meta = _area_cache.describe_area(area)
    if _cache_meta["weather"] or _cache_meta["satellite"]:
        with st.expander("🗄️ Saved data for this rectangle", expanded=False):
            if _cache_meta["weather"]:
                wm = _cache_meta["weather"]
                st.caption(f"Weather ({wm['origin']}): {wm['date_range']} ({wm['timezone']}) · fetched {wm['fetched_at_utc']}")
            if _cache_meta["satellite"]:
                sm = _cache_meta["satellite"]
                st.caption(f"Satellite ({sm['origin']}): {sm['scene_id']} · acquired {sm['acquired_at_utc']} · fetched {sm['fetched_at_utc']}")
            has_local = any(entry and entry["origin"] == "local" for entry in _cache_meta.values())
            _cache_stats = _area_cache.summary()
            if _cache_stats["total_files"] > 0:
                st.caption(
                    f"Total local cache: {_cache_stats['total_files']} file(s) "
                    f"({_cache_stats['weather_files']} weather, {_cache_stats['satellite_files']} satellite · "
                    f"{_cache_stats['total_bytes'] / 1024:.1f} KB)."
                )
            if has_local and st.button("Clear local cache for this rectangle", key="clear_area_cache_btn"):
                removed = _area_cache.delete_area(area)
                st.success(f"Removed {removed} local cached file(s) for this rectangle. Bundled sample data is preserved.")
                st.rerun()
            if _cache_stats["total_files"] > 0 and st.button("Clear all local cache files", key="clear_all_cache_btn"):
                removed = _area_cache.clear_local()
                st.success(f"Removed {removed} local cached file(s). Bundled sample data is preserved.")
                st.rerun()

current_request = AnalysisRequest(area, crop, growth_stage) if area and crop and growth_stage else None
last_request = st.session_state.get("analysis_request")
if last_request and area and last_request.area != area:
    st.session_state.pop("analysis_outcome", None)
    st.session_state.pop("analysis_request", None)

if analyze_live or use_saved:
    if area is None:
        st.error(location_error or "Select a valid rectangle before analyzing.")
    elif not crop or not growth_stage:
        st.error("Enter a crop and select its growth stage before analyzing.")
    else:
        st.session_state.analysis_request = current_request
        cache = CacheStore(Path(__file__).resolve().parent / "cache",
                           Path(__file__).resolve().parent / "sample_data")
        status_container = st.container()
        overview_slot, weather_slot, satellite_slot, suggestion_slot = st.empty(), st.empty(), st.empty(), st.empty()
        with status_container:
            with st.status("Loading saved area data…" if use_saved else "Fetching live area data…", expanded=True) as progress:
                progress.write("Weather: loading saved result…" if use_saved else "Weather: requesting forecast…")
                def on_weather(state: SourceState) -> None:
                    progress.write("Weather: saved result loaded." if state.cached else
                                   "Weather: ready." if state.result else "Weather: unavailable.")
                    with weather_slot.container():
                        show_weather_state(state, current_request)
                    progress.write("Satellite: loading saved result…" if use_saved else
                                   "Satellite: searching scenes, reading bands, and processing NDVI…")

                def on_satellite(state: SourceState) -> None:
                    progress.write("Satellite: saved result loaded." if state.cached else
                                   "Satellite: ready." if state.result else "Satellite: unavailable.")
                    with satellite_slot.container():
                        show_satellite_state(state)

                outcome = run_analysis(current_request, cache, cached_only=use_saved,
                                       on_weather=on_weather, on_satellite=on_satellite)
                progress.write("Recommendations: validated AI ranking or rule-based fallback complete.")
                progress.update(label="Analysis complete", state="complete")
        st.session_state.analysis_outcome = outcome
        with overview_slot.container():
            show_source_overview(outcome)
        if current_farmer:
            act_field = get_active_field()
            saved_scan = record_scan_outcome(
                outcome,
                farmer_id=current_farmer["id"],
                field_id=act_field["id"] if act_field else None,
            )
            if saved_scan:
                st.session_state["active_scan_id"] = saved_scan["id"]
        with suggestion_slot.container():
            show_suggestions(outcome)
            show_export_section(outcome)
            show_kisan_mitra_chat(outcome)
elif st.session_state.get("analysis_outcome"):
    outcome = st.session_state.analysis_outcome
    if current_request and (outcome.request.crop != current_request.crop or outcome.request.growth_stage != current_request.growth_stage):
        st.info("ℹ️ Inputs have changed. Click 'Analyze / retry live' or 'Use saved result' to update your advisory.")
    show_source_overview(outcome)
    show_weather_state(outcome.weather, outcome.request)
    show_satellite_state(outcome.satellite)
    show_suggestions(outcome)
    show_export_section(outcome)
    show_kisan_mitra_chat(outcome)

if current_farmer:
    act_f = get_active_field()
    render_farm_analytics_panel(
        current_farmer["id"],
        area=area,
        field_id=act_f["id"] if act_f else None,
        current_lang=current_lang,
    )

render_footer(current_lang)
