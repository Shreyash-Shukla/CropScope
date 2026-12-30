"""Dated JSON/PNG cache keyed by the exact selected rectangle."""

import base64
import hashlib
import json
from dataclasses import asdict
from datetime import date, datetime
from pathlib import Path

from models import AnalysisArea, ForecastDay, SatelliteResult, WeatherResult


VERSION = 1


def _area_dict(area: AnalysisArea) -> dict:
    return asdict(area)


def _name(kind: str, area: AnalysisArea) -> str:
    key = json.dumps(_area_dict(area), sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:20]
    return f"{kind}_{digest}.json"


class CacheStore:
    def __init__(self, root: Path, sample_root: Path | None = None):
        self.root = root
        self.sample_root = sample_root

    def _read(self, kind: str, area: AnalysisArea) -> dict | None:
        filename = _name(kind, area)
        for directory in (self.root, self.sample_root):
            if directory is None:
                continue
            try:
                payload = json.loads((directory / filename).read_text(encoding="utf-8"))
                if payload.get("version") == VERSION and payload.get("area") == _area_dict(area):
                    return payload
            except (OSError, ValueError, TypeError, AttributeError):
                continue
        return None

    def _write(self, kind: str, area: AnalysisArea, payload: dict) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        path = self.root / _name(kind, area)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
        temporary.replace(path)

    def _read_with_origin(self, kind: str, area: AnalysisArea) -> tuple[dict, str] | None:
        filename = _name(kind, area)
        for origin, directory in (("local", self.root), ("sample", self.sample_root)):
            if directory is None:
                continue
            try:
                payload = json.loads((directory / filename).read_text(encoding="utf-8"))
                if payload.get("version") == VERSION and payload.get("area") == _area_dict(area):
                    return payload, origin
            except (OSError, ValueError, TypeError, AttributeError):
                continue
        return None

    def has_area(self, area: AnalysisArea) -> bool:
        """Return True when either a weather or satellite cache entry exists for this rectangle."""
        return (
            self._read_with_origin("weather", area) is not None
            or self._read_with_origin("satellite", area) is not None
        )

    def describe_area(self, area: AnalysisArea) -> dict[str, dict[str, str] | None]:
        """Return lightweight provenance metadata for saved entries of one rectangle."""
        info: dict[str, dict[str, str] | None] = {"weather": None, "satellite": None}
        found_weather = self._read_with_origin("weather", area)
        if found_weather is not None:
            payload, origin = found_weather
            days = payload.get("days") or []
            date_range = (
                f"{days[0]['day']} to {days[-1]['day']}"
                if days and isinstance(days[0], dict) and "day" in days[0] and "day" in days[-1]
                else "—"
            )
            info["weather"] = {
                "origin": origin,
                "date_range": date_range,
                "timezone": str(payload.get("timezone", "")),
                "fetched_at_utc": str(payload.get("fetched_at_utc", "")),
            }
        found_sat = self._read_with_origin("satellite", area)
        if found_sat is not None:
            payload, origin = found_sat
            info["satellite"] = {
                "origin": origin,
                "scene_id": str(payload.get("scene_id", "")),
                "acquired_at_utc": str(payload.get("acquired_at_utc", "")),
                "fetched_at_utc": str(payload.get("fetched_at_utc", "")),
            }
        return info

    def delete_area(self, area: AnalysisArea) -> int:
        """Delete local cache files for one exact rectangle without touching sample data."""
        removed = 0
        for kind in ("weather", "satellite"):
            path = self.root / _name(kind, area)
            try:
                if path.is_file():
                    path.unlink()
                    removed += 1
            except OSError:
                continue
        return removed

    def summary(self) -> dict[str, int]:
        """Count local cached weather/satellite entries and bytes without touching sample data."""
        weather_files = 0
        satellite_files = 0
        total_bytes = 0
        if self.root.is_dir():
            for path in self.root.iterdir():
                if not path.is_file() or path.suffix != ".json":
                    continue
                if path.name.startswith("weather_"):
                    weather_files += 1
                elif path.name.startswith("satellite_"):
                    satellite_files += 1
                else:
                    continue
                try:
                    total_bytes += path.stat().st_size
                except OSError:
                    continue
        return {
            "weather_files": weather_files,
            "satellite_files": satellite_files,
            "total_files": weather_files + satellite_files,
            "total_bytes": total_bytes,
        }

    def list_local_entries(self) -> list[dict[str, str | int]]:
        """List metadata for local cached weather and satellite files without loading images."""
        entries: list[dict[str, str | int]] = []
        if not self.root.is_dir():
            return entries
        for path in sorted(self.root.iterdir(), key=lambda p: p.name):
            if not path.is_file() or path.suffix != ".json":
                continue
            if path.name.startswith("weather_"):
                kind = "weather"
            elif path.name.startswith("satellite_"):
                kind = "satellite"
            else:
                continue
            try:
                size_bytes = path.stat().st_size
                payload = json.loads(path.read_text(encoding="utf-8"))
                fetched = str(payload.get("fetched_at_utc", "")) if isinstance(payload, dict) else ""
            except (OSError, ValueError):
                continue
            entries.append({
                "kind": kind,
                "filename": path.name,
                "size_bytes": size_bytes,
                "fetched_at_utc": fetched,
            })
        return entries

    def clear_local(self) -> int:
        """Remove all local cached weather/satellite JSON files without touching sample data."""
        removed = 0
        if not self.root.is_dir():
            return 0
        for path in list(self.root.iterdir()):
            if not path.is_file() or path.suffix != ".json":
                continue
            if not (path.name.startswith("weather_") or path.name.startswith("satellite_")):
                continue
            try:
                path.unlink()
                removed += 1
            except OSError:
                continue
        return removed

    def save_weather(self, result: WeatherResult) -> None:
        self._write("weather", result.area, {
            "version": VERSION, "area": _area_dict(result.area),
            "fetched_at_utc": result.fetched_at_utc.isoformat(),
            "timezone": result.timezone, "source_url": result.source_url,
            "days": [
                {
                    "day": row.day.isoformat(),
                    "rain_mm": row.rain_mm,
                    "max_temp_c": row.max_temp_c,
                    "et0_mm": row.et0_mm,
                    "min_temp_c": row.min_temp_c,
                    "wind_speed_max_kmh": row.wind_speed_max_kmh,
                    "rain_probability_pct": row.rain_probability_pct,
                    "humidity_mean_pct": row.humidity_mean_pct,
                    "wind_direction_deg": row.wind_direction_deg,
                    "sunrise_local": row.sunrise_local,
                    "sunset_local": row.sunset_local,
                    "daylight_seconds": row.daylight_seconds,
                }
                for row in result.days
            ],
        })

    def load_weather(self, area: AnalysisArea) -> WeatherResult | None:
        payload = self._read("weather", area)
        if payload is None:
            return None
        try:
            opt_float = lambda val: float(val) if val is not None else None
            days = tuple(
                ForecastDay(
                    date.fromisoformat(row["day"]),
                    float(row["rain_mm"]),
                    float(row["max_temp_c"]),
                    float(row["et0_mm"]),
                    min_temp_c=opt_float(row.get("min_temp_c")),
                    wind_speed_max_kmh=opt_float(row.get("wind_speed_max_kmh")),
                    rain_probability_pct=opt_float(row.get("rain_probability_pct")),
                    humidity_mean_pct=opt_float(row.get("humidity_mean_pct")),
                    wind_direction_deg=opt_float(row.get("wind_direction_deg")),
                    sunrise_local=row.get("sunrise_local"),
                    sunset_local=row.get("sunset_local"),
                    daylight_seconds=opt_float(row.get("daylight_seconds")),
                )
                for row in payload["days"]
            )
            if len(days) != 7:
                return None
            return WeatherResult(area, days, payload["timezone"],
                                 datetime.fromisoformat(payload["fetched_at_utc"]),
                                 payload["source_url"])
        except (KeyError, TypeError, ValueError):
            return None

    def save_satellite(self, result: SatelliteResult) -> None:
        encode = lambda data: base64.b64encode(data).decode("ascii") if data is not None else None
        self._write("satellite", result.area, {
            "version": VERSION, "area": _area_dict(result.area),
            "scene_id": result.scene_id,
            "acquired_at_utc": result.acquired_at_utc.isoformat(),
            "scene_cloud_percent": result.scene_cloud_percent,
            "catalog_url": result.catalog_url,
            "fetched_at_utc": result.fetched_at_utc.isoformat(),
            "red_preview_png": encode(result.red_preview_png),
            "nir_preview_png": encode(result.nir_preview_png),
            "ndvi_png": encode(result.ndvi_png),
            "mean_ndvi": result.mean_ndvi, "median_ndvi": result.median_ndvi,
            "valid_pixel_percent": result.valid_pixel_percent,
            "quality_message": result.quality_message,
            "width": result.width, "height": result.height,
            "mean_savi": result.mean_savi,
            "canopy_zones": result.canopy_zones,
            "true_color_png": encode(result.true_color_png),
            "scene_thumbnail_png": encode(result.scene_thumbnail_png),
            "scene_thumbnail_url": result.scene_thumbnail_url,
            "platform": result.platform,
            "sun_elevation": result.sun_elevation,
            "sun_azimuth": result.sun_azimuth,
            "mgrs_tile": result.mgrs_tile,
            "ndvi_viridis_png": encode(result.ndvi_viridis_png),
            "ndvi_std": result.ndvi_std,
            "uniformity_score_pct": result.uniformity_score_pct,
            "quadrant_stats": result.quadrant_stats,
        })

    def load_satellite(self, area: AnalysisArea) -> SatelliteResult | None:
        payload = self._read("satellite", area)
        if payload is None:
            return None
        try:
            decode = lambda value: base64.b64decode(value, validate=True) if value is not None else None
            return SatelliteResult(
                area=area, scene_id=payload["scene_id"],
                acquired_at_utc=datetime.fromisoformat(payload["acquired_at_utc"]),
                scene_cloud_percent=float(payload["scene_cloud_percent"]),
                catalog_url=payload["catalog_url"],
                fetched_at_utc=datetime.fromisoformat(payload["fetched_at_utc"]),
                red_preview_png=decode(payload["red_preview_png"]),
                nir_preview_png=decode(payload["nir_preview_png"]),
                ndvi_png=decode(payload["ndvi_png"]),
                mean_ndvi=float(payload["mean_ndvi"]) if payload["mean_ndvi"] is not None else None,
                median_ndvi=float(payload["median_ndvi"]) if payload["median_ndvi"] is not None else None,
                valid_pixel_percent=float(payload["valid_pixel_percent"]),
                quality_message=payload["quality_message"],
                width=int(payload["width"]), height=int(payload["height"]),
                mean_savi=float(payload["mean_savi"]) if payload.get("mean_savi") is not None else None,
                canopy_zones=payload.get("canopy_zones"),
                true_color_png=decode(payload.get("true_color_png")),
                scene_thumbnail_png=decode(payload.get("scene_thumbnail_png")),
                scene_thumbnail_url=payload.get("scene_thumbnail_url"),
                platform=payload.get("platform"),
                sun_elevation=float(payload["sun_elevation"]) if payload.get("sun_elevation") is not None else None,
                sun_azimuth=float(payload["sun_azimuth"]) if payload.get("sun_azimuth") is not None else None,
                mgrs_tile=payload.get("mgrs_tile"),
                ndvi_viridis_png=decode(payload.get("ndvi_viridis_png")),
                ndvi_std=float(payload["ndvi_std"]) if payload.get("ndvi_std") is not None else None,
                uniformity_score_pct=float(payload["uniformity_score_pct"]) if payload.get("uniformity_score_pct") is not None else None,
                quadrant_stats=payload.get("quadrant_stats"),
            )
        except (KeyError, TypeError, ValueError):
            return None
