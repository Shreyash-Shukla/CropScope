# CropScope

CropScope is a small precision-farming decision-support prototype. A user can select a **rectangular analysis area anywhere on the map**, fetch a live seven-day weather forecast for its centre, retrieve a recent Sentinel-2 Level-2A scene with cloud-masked NDVI, and see up to three evidence-backed field checks. Gemini can rank the checks when a local key is configured; a labeled rule-based fallback works without one.

## Run locally

Requires Python 3.13 and an internet connection. In PowerShell:

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m streamlit run app.py
```

Open the local URL printed by Streamlit. Weather, satellite results, and rule-based checks need no key. To enable Gemini ranking, copy `.env.example` to `.env` and set `GEMINI_API_KEY` in that ignored local file, or set the variable in the shell that starts Streamlit. Do not put the key in a tracked file or chat message. A live Gemini ranking was verified on 31 October 2026.

## Select an area and analyze

1. Choose **Draw on map**. Zoom to the field, select the rectangle tool at the top left of the map, and drag across the land. Use the layer control icon at the top right of the map to switch between **Day/Light**, **Night/Dark**, and **Satellite View** basemap layers. Use the trash tool to remove an old drawing before drawing another. The map shows the outline, and CropScope shows its approximate area and edge coordinates.
2. Alternatively, choose **Enter coordinates** and supply north, south, east, and west in decimal degrees. A preview map shows the outline. **Use sample preset** provides pre-configured sample locations in India (Karnal), France (Beauce), and Australia (Riverina).
   **Import boundary** accepts one valid rectangular GeoJSON Polygon or Feature, including a FeatureCollection with one rectangle and optional point waypoints. It also accepts a KML file containing one rectangle polygon and optional point markers, including CropScope's own KML export. A CropScope offline ZIP bundle can restore its `boundary.geojson` rectangle; bundled observations are ignored. Importing previews the area and never starts analysis automatically.
3. Choose from common crop presets (e.g. Wheat, Rice, Corn, Soybean, Cotton) or enter a custom crop, select its growth stage with operational guidance, then click **Analyze / retry live**. The weather request uses the rectangle's centre. The satellite catalog search uses all four rectangle edges, and image reads are limited to the selected area. Crop and stage inform action wording, but do not change or verify the source observations.

The supported rectangle size is 0.01–9 km², with each side at most 5 km. A rectangle must have south below north and west left of east. Rectangles crossing the 180° meridian need to be drawn on one side at a time. These limits keep later 10 m satellite reads practical. The selected rectangle is an **analysis area**, not a surveyed field boundary; it may include non-crop land.

After selection, CropScope shows approximate east–west width, north–south height, and perimeter in addition to area and bounds, plus degrees–minutes–seconds (DMS) center coordinates in the GIS geometry box, and advises when a rectangle is highly elongated (4:1 or narrower) due to 10 m border-pixel mixing. These values are calculated from the geographic rectangle and appear in the advisory and GeoJSON exports; they are not surveyed field measurements.

## Current results

The app shows seven local dates, daily forecast rain (mm), rain probability (%), maximum and minimum 2 m air temperature (°C), peak 10 m wind speed (km/h), daily dominant wind direction (degrees and compass point), local sunrise/sunset and daylight length (including polar-day/night handling), mean relative humidity (%), 7-day Growing Degree Days (GDD base 10 °C), and FAO reference evapotranspiration ET₀ (mm), with an instant **Metric (°C, mm, km/h) / Imperial (°F, in, mph) unit toggle**. It displays field area in **hectares (ha), acres (ac), and km²**, provides **At-a-Glance Weather Risk Alerts & Highlights** (heavy rain, thermal stress, frost/cold nights, spray drift wind risk, and humid microclimate cues), calculates both **7-day net atmospheric water balance (P − ET₀)** and **crop-specific FAO-56 water demand (ETc = Kc × ET₀)** with field-scaled deficit volume (`m³` and `L/acre`), shows a **cumulative rain versus estimated crop demand chart** so the forecast balance can be followed by date, provides a **Field Operations Planner** with dedicated 7-day windows for machinery access, wind-safe chemical spraying, and field scouting, and categorizes each day's **fieldwork suitability window**. The table and charts identify the source, forecast time zone, and UTC fetch time. The forecast comes from the [Open-Meteo Forecast API](https://open-meteo.com/en/docs), which returns a gridded reading for the selected centre. It is predicted weather, not a field measurement. ET₀ and FAO-56 ETc are atmospheric estimates and are **not** in-situ soil moisture readings or irrigation prescriptions. If the weather service fails, the app shows an error and allows a retry for the same area.

A complete, dated **Field Advisory Report** can be exported in **Markdown, JSON, or self-contained printable HTML** (with embedded True Color & NDVI imagery for offline Print-to-PDF) directly from the app, alongside a **seven-day forecast CSV** (metric daily values, original time zone, fetch time, and saved-result label), an **all-day fieldwork calendar (.ics)** for forecast machinery, spraying, and scouting windows, a **localized WhatsApp / SMS Field Brief** (which labels saved historical data in English, Hindi, and Punjabi), a **CSV Scan History export** (with multi-scan NDVI/water trends and multi-parcel comparison for signed-in farmers), and a standard **RFC 7946 GeoJSON boundary** for GIS tools (QGIS, ArcGIS, Google Earth Pro, John Deere Operations Center). Calendar entries are daily planning cues, not verified safe hours; check conditions before fieldwork. The suggested actions also have a session checklist: mark field follow-ups and download a Markdown copy with the supporting evidence and source dates. A single ZIP bundle collects the reports, boundary, available forecast files, checklist, satellite PNGs, and a manifest with source dates. After analysis, a shareable setup link can restore the same rectangle, crop, and growth stage on this CropScope deployment; it does not include observations or run a new analysis automatically.

The ZIP manifest records SHA-256 hashes for every bundled file, and an included `README.txt` summarizes the source status, included artifacts, and honest limitations for offline viewing. When a ZIP is imported as a boundary, CropScope checks the boundary against its hash if the manifest provides one. Older bundles without hashes remain importable; only the boundary is loaded.

The crop water planner also shows a seven-row daily rain, ET₀, ETc, and rain-minus-ETc budget. Its CSV export includes cumulative values, the selected coefficient and crop stage, forecast time zone, fetch time, and saved-result status; the ZIP bundle includes it when weather is available.

The planner highlights the longest consecutive run of forecast dates when rain falls below estimated crop ETc, with its combined rain-minus-ETc gap. The advisory reports include the same dated run. This compares atmospheric estimates and forecast rainfall; it does not measure soil water or prescribe irrigation.

A daily balance chart shows each forecast date's rain minus ETc above or below zero, and highlights the largest single-day shortfall and number of deficit dates. The advisory reports include that dated summary. These remain forecast estimates, not soil moisture measurements.

The crop water planner also compares estimated 7-day ETc, balance, and deficit volume across all five canonical growth stages for the selected crop, highlighting the active stage. A downloadable CSV (also bundled in the offline ZIP when weather is available) exports that comparison with provenance and saved-result status. This illustrates coefficient sensitivity under the same forecast rather than predicting crop stage or prescribing irrigation.

When forecast minimum temperatures are available for all seven days, the weather panel plots accumulated growing degree days above a 10°C base. The forecast CSV includes daily and cumulative heat units; older saved forecasts without minimum temperatures leave those cells blank. GDD is a thermal indicator, not a prediction of crop growth stage.

The export section also provides a KML field map with the selected rectangle and any available quadrant-center scouting markers, plus a compact emoji-free plain-text summary (`.txt`). The offline ZIP includes both files. The KML boundary is approximate, and the markers are navigation cues rather than verified stress locations.

The field checks panel accepts optional scouting notes (up to 1,000 characters) and shows session progress across follow-up checkboxes. They stay in the current app session and appear under clearly labeled user-entered sections in the downloadable checklist and ZIP bundle.

The operations planner lists a dated candidate matrix for machinery, spraying, and scouting, with forecast reasons, plus a weekly daylight summary (shortest day, longest day, and first-to-last minute change). Its CSV and ZIP copy retain the source time zone, fetch time, saved-result status, and a planning-only label. Candidate days are all-day cues; verify actual conditions and field access before work.

It also highlights **all-clear candidate days** where all three screening rules pass on the same date, calling out if any such date lacks wind data so it is not treated as verified calm conditions.

An **Inspect one forecast day** selector shows that date's rain, high temperature, peak wind, rain chance, and the specific threshold reasons for each operation. The operations CSV includes the same reasons. Missing wind data is called out explicitly rather than presented as verified spray safety.

When daily rain probabilities are available, an expandable seven-day chart highlights their pattern and the highest day. These are Open-Meteo's daily maximum precipitation probabilities, distinct from forecast rain amounts and from the chance during a specific work hour. Older saved forecasts without this optional series omit the chart.

The weather panel also identifies the longest consecutive stretch with less than 1 mm of forecast rain on each local date. The dated stretch appears in the advisory reports. A low-rain daily total does not guarantee rain-free hours or suitable conditions for fieldwork.

A two-day comparison lets the user select distinct local forecast dates and view rain, high and low temperature, reference ET₀, peak wind, and maximum rain chance side by side, with second-minus-first changes. Missing optional values are omitted, and the unit toggle applies to the comparison.

When daily peak wind is available, an expandable chart compares each date with CropScope's 15 km/h spraying screening rule and counts dates at or above it. The reports include the same dated summary. When dominant wind direction is available, an expandable breakdown counts how many dates share each compass point. Daily peaks and dominant directions are not verified hourly spray conditions; check on-site wind and product labels.

When daily mean relative humidity is available, an expandable chart plots each date against CropScope's 80% humid microclimate screening line and counts dates reaching it. A daily mean does not measure leaf wetness or diagnose disease; inspect the canopy on site.

When daily minimum temperatures are available, an expandable chart summarizes the day-minus-night temperature swing (metric or imperial units), the widest day, and dates reaching 15 °C (27 °F). Diurnal spread is a forecast thermal cue, not a frost, dew, or disease guarantee.

When any forecast high reaches 32 °C (89.6 °F), an expandable heat stress outlook highlights the peak day and counts dates at or above 35 °C and 38 °C. Gridded air temperatures do not measure leaf temperature.

When any forecast minimum drops to 5 °C (41 °F) or below, an expandable cold and frost risk outlook highlights the coldest date and counts dates at or below 5 °C and 2 °C, noting any missing minimum-temperature dates.

The satellite section searches the previous 35 days in the [Element 84 Earth Search STAC catalog](https://github.com/Element84/earth-search), considers scenes with at most 60% **scene-wide** cloud metadata, and attempts up to four promising scenes. It shows the chosen scene ID, acquisition and fetch times, cloud metadata, and cropped 10 m red (B04) and near-infrared (B08) previews. Each preview is contrast-enhanced for viewing. In addition, CropScope fetches and displays the **actual natural-color optical photograph (True Color Image / TCI)** taken by Sentinel-2's Multi-Spectral Instrument (MSI) at 10-meter ground resolution (sRGB composite of Band 4 Red, Band 3 Green, and Band 2 Blue) matching the JPL/Watched.earth design system. Users can inspect the real photograph, download both the True Color photo and the NDVI map as PNGs, toggle a **colorblind-safe Viridis palette**, overlay the cloud-masked NDVI directly onto the **interactive georeferenced Folium field map**, inspect the **Field Canopy Uniformity & 4-Quadrant Scouting Compass (NW/NE/SW/SE)** to locate weak patches, and view the ~100 km regional overflight swath. NDVI uses each asset's STAC scale and offset to convert band values to reflectance, aligns the 20 m scene-classification layer to the 10 m red grid by nearest-neighbor resampling, and excludes no-data, cloud, shadow, snow, uncertain, and invalid-reflectance pixels. Clear vegetation, bare soil, and water pixels are eligible. The app displays the usable-pixel percentage within the rectangle, mean and median NDVI, mean SAVI (Soil-Adjusted Vegetation Index for low-canopy / early-emergence fields), a **visual stacked canopy proportion breakdown bar** with a plain-language canopy health summary, a 5-tier canopy health distribution breakdown (% dense, moderate, sparse, bare soil, and water/negative), and a transparent-masked NDVI image. If fewer than 10% of pixels are usable, it tries another candidate scene and otherwise shows a quality message without a vegetation summary. Scene-wide cloud metadata alone does not measure quality in the selected rectangle. NDVI describes greenness; one image cannot identify a disease, prove crop type, or measure yield.

The satellite result also shows the scene's age, approximate usable versus masked hectares, and the cropped raster pixel grid count and approximate ground spacing within the selected rectangle. These are pixel-based coverage estimates, not surveyed crop area. The heading uses the actual acquisition date because a clear selected scene may be older than seven days. A mean-minus-median NDVI cue flags when a smaller patch of bare soil, water, borders, or dense cover pulls the average away from the typical clear pixel. When quadrant statistics exist, the Spatial Scouting panel shows approximate center coordinates and exports a GeoJSON field boundary with quadrant-center waypoints and scene provenance. Waypoints guide inspection of a quadrant; they do not pinpoint a stressed plant.

When at least 10% of a quadrant's pixels are usable, the panel ranks those quadrants from lower to higher mean NDVI for a suggested scouting order. Any quadrants excluded for having less than 10% usable pixels are listed explicitly with their coverage percentage in the panel and scouting field cards. The rank and scene date also appear in the advisory reports. Low greenness may reflect bare soil or non-crop land; this is a cue to inspect, not a diagnosis.

A comparison chart places each eligible quadrant's mean NDVI beside the whole-area mean, summarizes the spread between the lowest and highest eligible quadrants, and shows the numeric difference in the scouting table. The reports carry the comparison too. The whole-area mean covers all clear pixels, so unequal quadrant coverage can affect this comparison.

The georeferenced NDVI overlay now places numbered markers at eligible quadrant centers in scouting priority order. Quadrants with too little usable data keep a gray, unranked marker. The markers guide inspection of an area, not a particular plant.

The scouting panel can download those eligible quadrant summaries as a CSV with rank, center coordinates, NDVI difference, usable-pixel percentage, scene dates, and rectangle bounds. The offline ZIP includes the CSV only when at least one quadrant qualifies.

The Spatial Scouting panel also exports those eligible quadrant centers as GPX 1.1 waypoints for a GPS app. Waypoint names follow the suggested inspection order, and descriptions retain the scene ID, acquisition time, and NDVI summary. The offline ZIP includes the GPX when eligible quadrants exist. These are navigation cues, not an optimized route or verified stressed-plant locations.

A downloadable Markdown scouting field card lists the same eligible centers in inspection order, with scene provenance and blank prompts for observations, photos, and follow-up. It is also included in the offline ZIP when eligible quadrants exist. Entries remain blank until someone checks the field.

The same field card is available as a self-contained printable HTML file. Open it offline in a browser to print or save as PDF; the ZIP includes it when eligible quadrants exist. User-entered notes and visit status appear with their unverified labels.

The Spatial Scouting panel now accepts a separate visit note for each eligible quadrant. Notes remain in the current app session and appear as user-entered, unverified observations in the downloaded field card and ZIP copy. They are tied to the scene and area, so switching to another observation does not mix notes.

Each eligible quadrant also has a **Visited on site** checkbox, a session progress indicator, and a copyable list of only the remaining unvisited quadrant stops. The field card and its ZIP copy show the user-marked visit status. The checkboxes record a person's claim of inspection; they do not verify a field visit automatically.

Weather and satellite requests have separate loading and failure states: a failure in one still allows the other result to appear. Open-Meteo and catalog requests have 20-second network timeouts; image reads have 15-second network timeouts and a four-scene, 90-second candidate budget. If no recent suitable scene fully covers the rectangle, the app explains that and leaves the weather result available. Sentinel-2 systematic land coverage is approximately 56°S–84°N, and CropScope warns before analysis when a selected rectangle extends beyond that latitude band. The public catalog and image assets are best-effort services, so retrying may help after an outage.

A two-row source status view above the results lists weather and satellite availability, live versus saved status, original forecast or acquisition dates, fetch times, and any source error. It also warns when live and saved sources are mixed or when the satellite scene was acquired more than 14 days before the forecast window begins; the same warnings appear in Markdown, JSON, and printable HTML reports. It makes partial results and saved fallbacks visible before the detailed panels.

Code proposes a finite set of checks based on available forecast or usable NDVI evidence. Gemini 3.1 Flash-Lite, when configured, can only rank those checks and select their evidence IDs. Its request has a 30-second timeout. The app validates every ID and displays code-controlled wording, so a malformed response falls back to the labeled rule order. If both sources fail and no same-area cache exists, it shows no recommendation. Suggestions do not assert soil moisture, diagnose disease, or prescribe irrigation or fertilizer amounts.

Each successful live source is saved locally under `cache/`. When saved entries exist for the selected rectangle, an expandable **Saved data for this rectangle** panel displays their original dates, fetch times, and origin (`local` or `sample`), and lets users clear only the local cache files without touching bundled sample data. A failed live request may display a saved result **only for the exact same rectangle**; **Use saved result for this rectangle** loads it without a network request. Saved results are explicitly labeled and retain the original forecast, acquisition, and fetch dates. A dated Karnal example is bundled in `sample_data/` for an offline demo. It is never substituted for a different rectangle. An old saved forecast is historical, not a current prediction.

The weather panel checks the forecast's local date window against today and warns when that window has ended. It also labels forecasts fetched at least 24 hours ago, including saved results, so historical data is not mistaken for current planning guidance.

The saved Karnal example is **29.748–29.752° N, 77.048–77.052° E**. `sample_data/karnal_scene.json` retains the Phase 2 reference metadata; the keyed JSON files contain the dated Phase 5 weather and NDVI demo cache. [Karnal NDVI](screenshots/karnal_ndvi.png) and [rule-based suggestions](screenshots/karnal_suggestions.png) are screenshots from a live app run on 30 October 2026, before the key was configured. A separate [Gemini-ranked result](screenshots/karnal_gemini.png) was captured on 31 October from the explicitly labeled saved same-area data. The [two-minute demo script](DEMO.md) identifies what to show and how to use the backup cache. The [updated presentation](presentation/CropScope_Demo_2026-10-31.pptx) uses the observed results and records the later live Gemini validation.

To run focused checks:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe scripts\live_check.py
.\.venv\Scripts\python.exe scripts\check_gemini.py
```

The live check writes only to ignored `cache/`. Add `--refresh-demo-cache` to intentionally replace the dated Karnal sample in `sample_data/` after checking its provenance.

## Scope and secrets

The [build plan](BUILD_PLAN.md) records the implementation and acceptance gates. Live weather and satellite checks completed for distinct rectangles in India, France, and Australia on 30 October 2026. A live Gemini 3.1 Flash-Lite call completed on 31 October 2026 and returned verified action and evidence IDs. No IoT hardware or model training is in scope.

API keys belong in local environment variables or the ignored `.env` file. Never commit a key.
