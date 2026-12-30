# CropScope — build plan

**Scope agreed on 25 October 2026; status updated December 2026.** Build a small, separate Python application called **CropScope**. Phases 0–14 are complete on this branch. Three map-drawn areas in India, France, and Australia returned live weather and satellite results. A live Gemini 3.1 Flash-Lite call ranked three code-defined checks using only their required evidence IDs. The app retains a labeled rule-based fallback when Gemini is unavailable. Phase 6 adds 7-day net water balance (P − ET₀), fieldwork suitability windows, and downloadable Markdown & JSON field advisory reports.

## 1. What the finished prototype will do

For a user-selected agricultural analysis area, CropScope will combine:

1. A dated seven-day weather forecast: daily rain, maximum temperature, and reference evapotranspiration (ET₀).
2. A dated Sentinel-2 Level-2A observation: red and near-infrared imagery, a cloud-masked NDVI image, a vegetation summary, and the percentage of usable pixels.
3. The user's crop and growth stage, entered manually.
4. AI-ranked, plain-language management suggestions tied to the observations shown on screen.

The demo should answer: **“What is happening in this area, what weather is coming, and what should the farmer check or consider next?”** It is a decision-support prototype, not an automated agronomy or irrigation system.

### Main demo path

Zoom to any supported agricultural location on an interactive world map → choose **Draw rectangle** → click and drag across the land to be analyzed, like a desktop selection box → see the outlined area and its approximate size → select crop and growth stage → click **Analyze**. As an accessibility/precision alternative, enter the rectangle's north, south, east, and west coordinates. A single point is not enough to define the satellite analysis area. A saved example is only a one-click demo shortcut, never a replacement for a user's selection.

### Honest boundaries

- The selected rectangle is an **analysis area**, not a surveyed field boundary. It can contain non-crop pixels and should be drawn tightly around one field. Show the rectangle on the map and let the user redraw it. Very large or tiny rectangles will receive a size warning or require resizing before analysis.
- Sentinel-2 does not systematically image every latitude: the initial satellite feature supports its land-coverage zone (roughly 56°S to 83–84°N, depending on the mission document). Outside coverage, or where no sufficiently clear recent scene exists, explain that satellite analysis is unavailable rather than inventing a result. Weather can still be shown if available.
- NDVI indicates vegetation greenness; one image cannot identify a disease, prove a crop type, or measure yield.
- Without soil measurements, suggestions may say “check soil moisture” but cannot assert soil moisture or prescribe exact irrigation volume or fertilizer dose.
- No IoT, blockchain, accounts, database, model training, disease classifier, yield prediction, automated actuation, or mobile app in this build.
- The demo will distinguish live results from a dated cached result. It will never present cached observations as current.

## 2. Technical design

| Component | Choice | Reason |
| --- | --- | --- |
| User interface | Streamlit | A single Python application is fast to build and easy to demonstrate locally. |
| Weather | Open-Meteo Forecast API | A seven-day JSON forecast with the required daily variables. |
| Satellite search | Element 84 Earth Search STAC, Sentinel-2 Level-2A | Public searchable scene metadata and cloud-optimized band assets. |
| Location selection | Folium Draw rectangle in Streamlit, plus four-corner coordinate entry | The user can visibly select the whole area at any supported location. |
| Image processing | Rasterio + NumPy | Read only the area of interest, align/mask pixels, and calculate NDVI. |
| AI | Gemini API via `google-genai` | One API call ranks and explains safe candidate actions; no training. |
| Reproducibility | Small dated local demo cache | Keeps the presentation usable during a network or public-API outage. |

**Data flow:** drawn/entered rectangle → validate its geographic extent and size → use its centre for the area-representative weather forecast while searching STAC with the whole rectangle → crop/mask satellite pixels inside the rectangle → small rule set proposes candidate actions → AI ranks/explains those actions from structured evidence → validation → results page. The weather source is a gridded forecast, so its centre-point reading is not a separate measurement at every pixel.

### Availability, latency, and failure behaviour

Both services can be queried for a newly drawn area. Open-Meteo's default forecast provides global coordinate coverage. Its free API allows non-commercial educational use without a key or sign-up, requires attribution, and currently limits free use to fewer than 10,000 calls per day. Sentinel data are free and open; Earth Search exposes a free public STAC catalog and public imagery assets, but operates on a best-effort basis. Neither source guarantees uninterrupted service. Sentinel-2's systematic land coverage does not include every latitude and cloud-free pixels are not guaranteed on a particular date.

**Measurements on 25 October 2026 from this computer (three arbitrary regions; small requests; not a service guarantee):**

| Region | Seven-day weather JSON | Sentinel catalog search | Red + NIR + classification image-window reads |
| --- | ---: | ---: | ---: |
| Near Karnal, India | 1.40 s | 0.92 s | 7.93 s |
| Farmland in France | 0.24 s | 0.49 s | 8.71 s |
| Farmland in Australia | 0.20 s | 1.11 s | 8.42 s |

The last column reads only a roughly 400 m-wide image window. It does not include searching several cloudy candidates, NDVI processing, AI latency, or page rendering. **Planning expectation:** weather often appears in a few seconds, while a first uncached satellite analysis may take tens of seconds. We will measure full end-to-end time after implementation rather than promise a fixed completion time. Repeating an identical request should be quicker through caching.

Fetch weather and satellite data independently, show progress labels (weather → searching scenes → reading bands → processing → AI), and show each section as soon as it is ready. Set finite request/time budgets and offer **Retry**. If weather fails, show satellite results and only satellite-supported suggestions. If imagery is unavailable, show weather and only weather-supported suggestions. If both fail, show a clear unavailable state and no generated recommendation. A cached result can be shown only for the **same selected rectangle**, with its original observation/fetch date and an explicit cached label; never substitute the demo area's data for another area. Search a wider recent date window and a few candidate scenes when clouds obstruct the first scene, but show the image date and stop after a bounded effort.

**Satellite correctness requirements:** use the red and near-infrared asset scale *and offset* supplied in STAC metadata before calculating `(NIR − Red) / (NIR + Red)`; align the scene-classification raster to the 10 m bands with nearest-neighbor resampling; mask no-data, clouds, shadows, and other invalid pixels. Display the selected scene ID, acquisition date, scene cloud metadata, and valid-pixel percentage. Scene-wide cloud percentage alone is insufficient to judge the selected area.

**AI guardrails:** code generates a finite list of action IDs from the weather, crop/stage, and vegetation observations. AI returns a structured ranking and supporting evidence IDs. Code supplies the displayed action wording and evidence explanation, preventing generated measurements or input prescriptions from reaching the page. Code rejects unknown action IDs, missing evidence, and malformed output. If the AI service fails, show a clearly marked rule-based fallback; the final project must also demonstrate at least one successful live AI call.

## 3. Phases and acceptance gates

| Phase | Work | Done when |
| --- | --- | --- |
| **0 — Foundation** (about 1–2 hours) | Create a clean `CropScope` project and virtual environment; pin a small dependency set; define rectangle/coordinate validation, data structures, and secret handling; confirm one example scene. | The app starts locally; analysis geometry is represented independently of any example; no secret appears in the repository. |
| **1 — Draw area + weather vertical slice** (about 5–7 hours) | Build the draggable map rectangle, north/south/east/west entry, redraw/size validation, crop/stage form, and results layout; fetch seven daily rows of rain, maximum temperature, and ET₀; show dates, units, source, and errors. | A user draws a new area, sees its outline, and receives its own real, dated forecast. This is the earliest honest progress demo. |
| **2 — Satellite acquisition** (about 1 day) | Search scenes from the submitted area's geometry in a recent date window, choose a suitable intersecting scene, record provenance, read only small cloud-optimized GeoTIFF windows, and save one dated example. | Two user-selected locations in different regions return their own scene metadata and cropped visuals, or a clear no-scene message. |
| **3 — Vegetation processing** (about 1 day) | Apply band scale/offset, align the scene-classification layer, mask unusable pixels, calculate NDVI and mean/median/valid fraction, render the image, handle no-data scenes. | A known-value pixel check matches the expected NDVI; two geographically distinct user-selected areas produce their own image/summary or an honest quality message. |
| **4 — Recommendations and AI** (about 1 day) | Generate safe candidate actions with transparent rules; send structured observations to Gemini; validate the structured reply; display up to three ranked suggestions and their evidence. | One live AI call completes; suggestions use only supplied facts and survive a malformed or unavailable AI response. |
| **5 — Finish and present** (about 1 day) | Add independent loading/failure states, finite timeouts, same-area cache labels, credits, run instructions, focused tests, screenshots, and a two-minute demo script. Update the presentation only with results actually obtained. | At least three drawn agricultural areas in different parts of the world are exercised; weather-only, satellite-only, neither-source, fresh, and same-area cached cases behave correctly; another student can run the project from the README. |
| **6 — Agro-climatic indicators & advisory export** | Add 7-day cumulative water balance (P − ET₀), daily fieldwork suitability guidance (spraying / machinery windows), and downloadable Markdown & JSON field advisory reports. | Full unit test coverage for agronomy calculations and report generation; reports include complete evidence, parameters, and honest boundaries. |
| **7 — Zero-cost farmer intelligence & spatial scouting** | Add microclimate weather (wind drift, min temp/frost, humidity, rain probability, GDD), FAO-56 crop water demand (ETc) & field volume planner, 4-quadrant spatial scouting & georeferenced NDVI map overlay, multi-scan trends & CSV export, and localized WhatsApp/HTML advisory exports. | All 145 unit and Streamlit UI tests pass without new paid APIs or extra external requests. |
| **8 — Field workflow export batch** | Add forecast CSV, all-day fieldwork calendar, satellite observation coverage and age, an evidence-backed scouting checklist, and a one-click offline ZIP bundle. | Each feature is committed and pushed before the next; exports preserve source dates and saved-result labels, and partial-source results contain only available artifacts. |
| **9 — Field insight and sharing batch** | Add cumulative crop water balance, daily dominant wind direction, local sunrise/sunset and daylight length, quadrant-center scouting waypoints, and shareable area setup links. | Each feature is committed and pushed before starting the next. Weather extras are optional for older caches; exports keep source dates; shared links restore validated inputs without transferring observations or triggering analysis. |
| **10 — Field planning and GIS batch** | Add daily crop water budget table/CSV, cumulative base-10°C GDD chart, KML field map with available scouting centers, session field notes in checklist exports, and dated operations planner matrix/CSV. | Each feature is committed and pushed before starting the next. Exports include source dates and saved-result labels; weather-only exports remain available without satellite imagery, while missing forecast data does not produce invented values. |
| **11 — Field import and scouting batch** | Import a single GeoJSON rectangle; rank eligible quadrants for scouting; chart daily maximum rain chance; inspect the rules for one forecast day; export ranked quadrant centers as GPX waypoints. | Each of the five features is committed and pushed to `main` before the next starts. Imports validate geometry without triggering analysis; rankings and GPX require at least 10% usable pixels per quadrant; weather views use available dated forecast data only. |
| **12 — Field comparison and handoff batch** | Import a KML rectangle; show a dated forecast low-rain stretch; identify the longest run with rain below estimated crop ETc; compare eligible quadrant NDVI with the whole-area mean; export a scouting field card. | Each feature is committed and pushed to `main` before the next starts. Imported KML validates as a single rectangle without starting analysis; forecast comparisons keep source dates and uncertainty labels; the field card includes only eligible quadrants and leaves observations blank. |
| **13 — Forecast clarity and scouting handoff batch** | Warn on expired or aged forecasts; compare two forecast dates; record quadrant-specific visit notes; export eligible quadrant summaries as CSV; restore a rectangle from a CropScope ZIP bundle. | Five feature commits are pushed to `main` in sequence. Forecast views retain source dates and uncertainty labels; notes are user-entered session data; CSV and field card include only eligible quadrants; ZIP import restores only a validated boundary and starts no analysis. |
| **14 — Field clarity and offline handoff batch** | Show approximate rectangle dimensions; chart daily peak wind against the app's spray rule; chart daily crop water gaps; track user-marked quadrant visits; export a printable HTML field card; number scouting priorities on the NDVI overlay; hash bundle artifacts; show a combined source-status ledger. | Eight feature commits are pushed to `main` in sequence. Calculations use available dated observations, visit markers remain user-entered session data, exports carry provenance, and an unavailable source stays visibly unavailable. |
| **15 — Weather timelines, coverage transparency, and alignment batch** | Chart daily relative humidity timeline; summarize diurnal temperature swing; compare crop water demand across growth stages; highlight all-clear fieldwork days; show mean-vs-median NDVI skew cue; warn outside Sentinel-2 coverage; show approximate rectangle perimeter; list excluded low-coverage quadrants; track checklist follow-up progress; flag mixed provenance and scene-to-forecast date gaps. | Ten feature commits are pushed to `main` in sequence. Each feature preserves strict source dates and honest uncertainty boundaries, handles missing optional data gracefully, and passes unit and UI tests. |
| **16 — Offline provenance, wind/daylight summaries, and GIS clarity batch** | Label saved historical sources in WhatsApp briefs; add `README.txt` inside analysis ZIP bundles; export crop stage water comparison CSV; summarize weekly daylight range; summarize dominant wind directions; include extended weather outlooks in JSON reports; show satellite pixel grid footprint; show eligible quadrant NDVI spread; format rectangle centers in DMS; include source-alignment warnings in advisory reports. | Ten feature commits are pushed to `main` in sequence. Offline exports stay aligned with UI diagnostics and honest provenance warnings, and the full test suite passes. |
| **17 — Risk outlooks, check grounding, cache helpers, and field handoff batch** | Highlight forecast heat-stress dates; highlight cold and frost-night exposure; add humid-canopy scouting check; include scene age in check evidence; add cache inspect/clear helpers; add DMS center and perimeter to Markdown/HTML/KML exports; add JSON schema version and source flags; warn on elongated rectangles; export remaining unvisited scouting stops text; summarize suggestion evidence coverage. | Ten feature commits are pushed to `main` in sequence. All new checks stay strictly grounded in observed data with honest caveats, and the full test suite passes. |
| **18 — Cache controls, water/thermal rates, solar cues, and parcel coverage batch** | Surface saved cache status and local-clear action in UI; compute average daily rain and ET₀ rates; summarize weekly temperature envelope; show rain share of crop demand (ETc); add solar elevation quality cue; display active vegetation cover total; add Haversine distance helper; include quadrant distance from field center; summarize multi-parcel scan coverage; export daily water rates, rain coverage %, and temperature envelope in advisory JSON. | Ten feature commits are pushed to `main` in sequence. All new metrics preserve honest caveats, optional fields stay safe for legacy caches, and the full test suite passes. |
| **19 — Analytics polish, sharing validation, wind/ET₀ labels, and report parity batch** | Show multi-parcel scan coverage in analytics UI; validate inputs in `build_setup_url` and add `build_setup_summary`; export formula-safe parcel comparison CSV; add Beaufort wind descriptor; classify daily ET₀ demand tier; identify P − ET₀ extremes; show dominant canopy cover tier; sync extended satellite diagnostics to JSON; sync weather rates to Markdown; add rain-coverage, all-clear, and dominant-wind KPIs to printable HTML report. | Ten feature commits are pushed to `main` in sequence. Markdown, JSON, and printable HTML exports stay aligned with the UI diagnostics, and the full test suite passes. |
| **20 — Report parity, plain-text exports, sharing UX, and spray-window batch** | Show setup summary inside Share Setup panel; sync extended satellite diagnostics to Markdown and printable HTML; bundle `remaining_scouting_stops.txt` in analysis ZIP; add `distance_from_center_m` to quadrant CSV; sync water extremes and Beaufort wind to Markdown and HTML; add emoji-free plain-text summary generator, `.txt` download button, and bundled `advisory_summary.txt`; add spray-window share summary. | Ten feature commits are pushed to `main` in sequence. Every offline report and export format carries full parity and honest caveats, and the full test suite passes. |
| **21 — Location lookup, microclimate ranges, GIS metadata parity, and operations shares batch** | Add case-insensitive district search helper; summarize daily peak wind mean and range; summarize daily mean humidity range; summarize daily crop ETc min/mean/max; add `distance_from_center_m` to GPX and GeoJSON waypoints; add priority rank and center distance to KML markers; add DMS center and aspect ratio to boundary GeoJSON; add provenance headers to ICS calendar; add scene cloud and usable-pixel context to quadrant CSV; summarize candidate day shares across all operations. | Ten feature commits are pushed to `main` in sequence. GIS, calendar, CSV, and planner views carry consistent provenance and honest coverage notes, and the full test suite passes. |
| **22 — Export parity, ZIP provenance, field card detail, geometry, daylight, and thermal risk batch** | Add diurnal temperature range and Beaufort wind labels to forecast CSV; add daily deficit volume to crop water CSV; add source-alignment warnings and schema metadata to ZIP README/manifest; add coverage, spread, and center distance to printable/text field cards; add cardinal edge midpoint helper; compute mean weekly daylight duration; summarize local sunrise and sunset range; add thermal risk day-count summary helper. | Ten feature commits are pushed to `main` in sequence. Offline bundles, CSVs, field cards, daylight summaries, and risk counts preserve strict provenance and honest caveats, and the full test suite passes. |
| **23 — Bearing orientation, thermal/daylight report parity, operations CSV, and NDVI variability batch** | Add cardinal bearing and compass helpers; include bearing and compass from center in scouting waypoints (JSON, GPX, KML); sync thermal risk counts and daylight summaries to JSON, Markdown, HTML, and plain-text reports; add min temp, humidity, and rain probability columns to operations CSV; sync wind, humidity, and daily ETc ranges to JSON; add NDVI variability note helper and sync to Markdown, JSON, and HTML reports. | Ten feature commits are pushed to `main` in sequence. Waypoints, reports, and CSVs stay grounded and aligned with honest variability caveats, and the full test suite passes. |
| **24 — Full export parity, thermal flags, daylight ICS, shape notes, and parcel alerts batch** | Add bearing and compass to scouting field cards, remaining stops text, and quadrant CSV; add thermal risk and all-clear cues to WhatsApp brief; add NDVI skew and variability to plain-text summary and scouting field cards; sync wind, humidity, and daily ETc ranges to Markdown and HTML reports; sync suggestion evidence coverage to JSON, Markdown, HTML, and ZIP manifest/README; add thermal risk flags and daylight label to forecast CSV; add rain coverage and daily ETc to crop stage CSV; add local daylight notes to ICS events; add area shape and Sentinel-2 coverage notes to JSON/Markdown; add `scene_age_days` helper; add `optional_data_coverage` helper and sync to JSON; add `summarize_parcel_alerts` helper. | Twenty feature commits are pushed to `main` in sequence. Offline reports, CSVs, field cards, calendars, and parcel analytics stay fully aligned with honest provenance and caveats, and the full test suite passes. |
| **25 — UI surfacing, cache/location/agronomy helpers, diurnal check, and headline parity batch** | Surface NDVI variability note and optional weather coverage cue in UI; surface parcel attention alerts in analytics UI; add `CacheStore.summary()` and `clear_local()`; add `area_summary_dict()` and `area_contains_point()`; add `wind_direction_on_calm_days()`, `deficit_severity_tier()`, and `rain_days_summary()`; add `forecast_date_span()` and `temperature_extremes()`; add `priority_label()` and wide diurnal swing scouting check; add `outcome_headline()`; sync priority labels to JSON/checklist, deficit severity tier to JSON/Markdown, calm-day wind directions to JSON, wet/dry day summary to JSON/Markdown, and outcome headline to ZIP manifest. | Twenty feature commits are pushed to `main` in sequence. UI diagnostics, core helpers, recommendations, and offline bundles share consistent, honestly caveated summaries, and the full test suite passes. |
| **26 — UI polish, validation/DB/sharing helpers, and full priority/wind/rain parity batch** | Surface priority labels on suggestion cards, deficit severity tier in crop water planner, calm-day wind directions in wind drift expander, wet/dry split in low-rain expander, and local cache inventory with clear-all button in UI; add `find_states()`, `validate_field_name()`, and `validate_crop_name()`; add `count_scans_for_farmer()`, `count_fields_for_farmer()`, and `total_saved_area_ha()`; add `parse_setup_url()` and `setup_params_dict()`; sync priority labels to HTML, Markdown, plain-text, and WhatsApp exports; sync deficit severity tier and rain days to HTML/plain-text; sync calm-day wind directions to Markdown and HTML reports. | Twenty feature commits are pushed to `main` in sequence. Core UI, DB, validation, sharing, and offline report formats stay consistent with honest provenance and caveats, and the full test suite passes. |
| **27 — Circular import fix, chat/i18n/globe/cache/weather/agronomy/satellite helpers, and JSON/WhatsApp parity batch** | Break circular import between `db.farmers` and `auth.validation` so `tests.test_db` runs standalone; add `count_chat_sessions_for_farmer()`, `count_chat_messages_for_session()`, and `rename_chat_session()`; add `supported_language_codes()`, `is_supported_language()`, and `twilight_phase()`; add `validate_point()` and `rectangle_corners()`; add `CacheStore.has_area()` and `list_local_entries()`; add `forecast_is_stale()` and `rain_and_et0_totals()`; add `heavy_rain_days()`, `frost_days()`, and `best_spray_dates()`; add `canopy_cover_summary()`; sync priority labels and deficit severity tier to WhatsApp briefs; sync `canopy_cover_summary` and `is_stale` to advisory JSON. | Twenty commits are pushed to `main` in sequence. Standalone DB tests work cleanly, helper coverage spans every core module, and the full test suite passes. |
| **28 — SQLite connection cleanup, full DB lifecycle helpers, overlap/extreme/threshold helpers, and export parity batch** | Cache and close thread-local SQLite connections cleanly to eliminate leaked-handle warnings; add `delete_chat_session()`, `unarchive_chat_session()`, `unarchive_field()`, `latest_scan_for_field()`, `latest_scan_for_farmer()`, and `farmer_overview_stats()`; add `format_area_bounds()`, `areas_overlap()`, and `area_overlap_ratio()`; add `wettest_day()`, `windiest_day()`, and `highest_et0_day()`; add `heat_days()`, `windy_days()`, and `humid_days()`; add `scene_is_aged()` and `valid_area_ha()`; sync `best_spray_dates`, `scene_age_days`, `is_aged`, and `valid_area_ha` to JSON and ranked spray dates to Markdown. | Twenty commits are pushed to `main` in sequence. DB tests run with zero leaked-connection warnings, geometry/weather/agronomy/satellite helpers are complete, and the full test suite passes. |
| **29 — UI surfacing, full export parity, degree-day/NDVI band helpers, and ICS/CSV metadata batch** | Surface ranked `best_spray_dates`, aged-scene caution, clear observed hectares, stale-forecast banner, and weekly peak rain/wind/ET₀ dates in UI; sync best spray dates to HTML/plain-text/ICS header, scene age and valid area to Markdown/HTML/quadrant CSV, stale-forecast notice to Markdown/HTML, peak/threshold date lists to JSON, bounds summary to plain-text, and canopy cover summary to HTML; add `dry_days()`, `cooling_degree_days_base18()`, `gdd_summary()`, `mean_temp_max_c()`, `mean_temp_min_c()`, and `ndvi_band_label()`; sync `gdd_summary` and `ndvi_band` to JSON. | Twenty commits are pushed to `main` in sequence. UI, reports, CSVs, and ICS calendar stay fully aligned with honest provenance and caveats, and the full test suite passes. |

The phases are sequential. Arbitrary location selection is **core scope**, not a stretch feature. If time becomes tight, simplify crop-specific wording or visual polish, but keep the ability to submit any valid location. The saved example only protects the live presentation from an external-service outage.

## 4. Proposed project layout

```text
CropScope/
  app.py                 # Streamlit inputs, charts/images, result states
  agronomy.py            # Water balance, FAO-56 ETc planner, fieldwork windows, alerts
  analysis.py            # Independent source execution and fallback orchestration
  cache.py               # Same-area JSON/PNG local cache
  chatbot.py             # Kisan Mitra grounded RAG advisor (10 languages)
  globe.py               # 3D orbital visualization
  i18n.py                # 10-language localization dictionaries
  location.py            # Drawn rectangle GeoJSON, coordinate entry, validation
  weather.py             # Open-Meteo fetch and validation
  satellite.py           # STAC search, band windows, masks, NDVI/SAVI, quadrants
  recommendations.py     # Finite, inspectable candidate-action rules
  reporting.py           # Markdown, JSON, printable HTML, and WhatsApp brief exports
  ai.py                  # Gemini request, structured output, validation
  models.py              # Small typed input/result structures
  auth/                  # Farmer session, saved parcels, scan trend analytics
  db/                    # SQLite / Supabase persistence layer
  sample_data/           # Dated, attributed demo cache
  tests/                 # Unit, DB, and Streamlit AppTest suite
  requirements.txt
  .env.example           # Variable names only
  README.md              # Setup, data sources, demo, limitations
```

This repository is the farming implementation, separate from the presentation workspace and the previous carbon-credit project. The app runs on Python 3.13 with Rasterio 1.4.4.

## 5. What each teammate can own

| Shreyash | Parth | Shared review |
| --- | --- | --- |
| Streamlit page, weather request, final integration and live demo | Satellite search, NDVI pipeline, sample scene metadata | AI action wording, screenshots, README, and checking that presentation claims match the code |

This is a suggested split, not a dependency: either person can take either module. Agree on the `WeatherResult` and `SatelliteResult` fields before working separately so integration is a simple function call.

## 6. Checks worth doing

- NDVI: test known red/NIR values **after scale and offset**, division by zero, and the cloud/invalid-pixel mask.
- External data: test invalid/inverted rectangle coordinates, a changed drawing, oversize/tiny rectangle, an area crossing a map boundary, incomplete forecast response, no STAC scene, and a scene with too few usable pixels.
- Global path: draw farmland rectangles in India, Europe, and a Southern Hemisphere region. Verify that each request uses its own geometry and never silently substitutes the saved example.
- Failure path: simulate weather-only, satellite-only, neither-source, timeout, and same-area cached results; ensure the AI cannot cite missing observations.
- AI: test unknown action/evidence IDs, invalid JSON or schema, and service failure.
- Demo: run once with live services and once with the clearly dated local cache; verify all visible dates and source labels.

## 7. Decisions needed before or during the build

1. **Name:** CropScope — selected.
2. **Location:** user-drawn rectangles are required. A checked area near Karnal, Haryana, will be included only as a convenient demo example. If you have a real plot you can identify, we can use it for the scripted demo.
3. **Crop/stage:** manual user input in the app. For the scripted demo, choose a crop and stage that match the selected area's season; do not infer crop type from the satellite scene.
4. **AI key:** a Gemini API key will be needed by Phase 4, stored in a local environment variable. It must not be sent to me or committed.
5. **Presentation:** keep the current proposal deck's Results/Demo slide as “features in progress” until the corresponding phase works. Then replace it with screenshots and observed results.

## 8. Source documentation

- Open-Meteo forecast variables and API: https://open-meteo.com/en/docs
- Element 84 Earth Search STAC API: https://github.com/Element84/earth-search/blob/main/README.md
- Sentinel-2 NDVI formula background: https://www.usgs.gov/landsat-missions/landsat-normalized-difference-vegetation-index
- Gemini API setup: https://ai.google.dev/gemini-api/docs/get-started
- Gemini structured output: https://ai.google.dev/gemini-api/docs/structured-output
- Streamlit installation and execution: https://docs.streamlit.io/get-started/installation
- Streamlit-Folium map interaction: https://github.com/randyzwitch/streamlit-folium
- Folium's rectangle drawing tool: https://python-visualization.github.io/folium/v0.19.5/user_guide/plugins/draw.html
- Sentinel-2 geographic coverage: https://sentinels.copernicus.eu/documents/247904/685211/Sentinel-2_User_Handbook
- Open-Meteo free API terms: https://open-meteo.com/en/terms
- Copernicus free and open Sentinel data: https://sentinels.copernicus.eu/sentinel-data-access-description
