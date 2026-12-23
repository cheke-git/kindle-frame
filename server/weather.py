from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Optional

import requests

from .models import WeatherInfo

_WMO_CODES: dict[int, str] = {
    0: "Clear",
    1: "Mostly Clear",
    2: "Partly Cloudy",
    3: "Overcast",
    45: "Fog",
    48: "Rime Fog",
    51: "Light Drizzle",
    53: "Drizzle",
    55: "Heavy Drizzle",
    61: "Light Rain",
    63: "Rain",
    65: "Heavy Rain",
    71: "Light Snow",
    73: "Snow",
    75: "Heavy Snow",
    77: "Snow Grains",
    80: "Rain Showers",
    81: "Showers",
    82: "Heavy Showers",
    85: "Snow Showers",
    86: "Heavy Snow Showers",
    95: "Thunderstorm",
    96: "T-Storm w/ Hail",
    99: "Severe T-Storm",
}

_CACHE_TTL_SECONDS = 1800  # 30 minutes


class WeatherService:
    """Fetches current weather via Open-Meteo (no API key) with in-memory caching & offline fallback."""

    def __init__(self, enabled: bool = True, timeout_seconds: float = 3.0) -> None:
        self.enabled = enabled
        self.timeout_seconds = timeout_seconds
        self._cache: dict[str, tuple[float, WeatherInfo]] = {}

    def get_weather(self, location: str) -> WeatherInfo:
        key = location.strip().lower()
        now = time.monotonic()
        cached = self._cache.get(key)
        if cached and (now - cached[0]) < _CACHE_TTL_SECONDS:
            return cached[1]

        if not self.enabled or not key:
            return WeatherInfo(location=location, condition="Unavailable")

        try:
            info = self._fetch_open_meteo(location)
            if info is not None:
                self._cache[key] = (now, info)
                return info
        except Exception:
            # Offline or timeout: return stale cache if we have one, else graceful fallback
            if cached:
                return cached[1]

        return WeatherInfo(location=location, condition="Unavailable")

    def _fetch_open_meteo(self, location: str) -> Optional[WeatherInfo]:
        # Strip state/country suffix for cleaner Open-Meteo geocoding query if needed
        geo_resp = requests.get(
            "https://geocoding-api.open-meteo.com/v1/search",
            params={"name": location, "count": 1, "language": "en", "format": "json"},
            timeout=self.timeout_seconds,
        )
        geo_resp.raise_for_status()
        results = geo_resp.json().get("results") or []
        if not results and "," in location:
            city_only = location.split(",", 1)[0].strip()
            geo_resp = requests.get(
                "https://geocoding-api.open-meteo.com/v1/search",
                params={"name": city_only, "count": 1, "language": "en", "format": "json"},
                timeout=self.timeout_seconds,
            )
            geo_resp.raise_for_status()
            results = geo_resp.json().get("results") or []

        if not results:
            return None

        lat = results[0]["latitude"]
        lon = results[0]["longitude"]

        fc_resp = requests.get(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": lat,
                "longitude": lon,
                "current": "temperature_2m,weather_code",
                "daily": "temperature_2m_max,temperature_2m_min",
                "temperature_unit": "fahrenheit",
                "timezone": "auto",
                "forecast_days": 1,
            },
            timeout=self.timeout_seconds,
        )
        fc_resp.raise_for_status()
        data = fc_resp.json()
        current = data.get("current", {})
        daily = data.get("daily", {})

        temp_f = round(current["temperature_2m"])
        high_f = round(daily["temperature_2m_max"][0])
        low_f = round(daily["temperature_2m_min"][0])
        code = int(current.get("weather_code", -1))

        def f_to_c(f: int) -> int:
            return round((f - 32) * 5 / 9)

        return WeatherInfo(
            tempF=temp_f,
            tempC=f_to_c(temp_f),
            condition=_WMO_CODES.get(code, "Clear"),
            highF=high_f,
            lowF=low_f,
            highC=f_to_c(high_f),
            lowC=f_to_c(low_f),
            location=location,
            fetchedAt=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        )
