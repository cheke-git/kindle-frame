from __future__ import annotations

import time
from dataclasses import dataclass, field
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


def _f_to_c(f: float) -> int:
    return round((f - 32.0) * 5.0 / 9.0)


@dataclass
class DailyForecastItem:
    date: str  # YYYY-MM-DD
    weather_code: int
    condition: str
    high_f: int
    low_f: int
    high_c: int
    low_c: int
    precip_prob: int = 0
    uv_max: Optional[float] = None


@dataclass
class WeatherForecast:
    location: str
    resolved_name: str = ""
    available: bool = False
    weather_code: int = -1
    condition: str = "Unavailable"
    temp_f: Optional[int] = None
    temp_c: Optional[int] = None
    feels_like_f: Optional[int] = None
    feels_like_c: Optional[int] = None
    humidity: Optional[int] = None
    wind_mph: Optional[int] = None
    wind_kmh: Optional[int] = None
    uv_max: Optional[float] = None
    sunrise: str = ""
    sunset: str = ""
    days: list[DailyForecastItem] = field(default_factory=list)
    fetched_at: str = ""


class WeatherService:
    """Fetches current + 10-day weather via Open-Meteo (no API key) with 30-min caching."""

    def __init__(self, enabled: bool = True, timeout_seconds: float = 4.0) -> None:
        self.enabled = enabled
        self.timeout_seconds = timeout_seconds
        self._cache: dict[str, tuple[float, WeatherInfo]] = {}
        self._forecast_cache: dict[str, tuple[float, WeatherForecast]] = {}
        self._geo_cache: dict[str, tuple[float, float, str]] = {}

    def _geocode(self, location: str) -> Optional[tuple[float, float, str]]:
        key = location.strip().lower()
        if key in self._geo_cache:
            return self._geo_cache[key]

        def _query(name: str) -> list[dict]:
            resp = requests.get(
                "https://geocoding-api.open-meteo.com/v1/search",
                params={"name": name, "count": 1, "language": "en", "format": "json"},
                timeout=self.timeout_seconds,
            )
            resp.raise_for_status()
            return resp.json().get("results") or []

        results = _query(location)
        if not results and "," in location:
            results = _query(location.split(",", 1)[0].strip())
        if not results:
            return None

        r0 = results[0]
        label = r0.get("name", location)
        admin = r0.get("admin1") or r0.get("country_code") or ""
        resolved = f"{label}, {admin}" if admin and admin.lower() not in label.lower() else label
        coords = (float(r0["latitude"]), float(r0["longitude"]), resolved)
        self._geo_cache[key] = coords
        return coords

    def get_weather(self, location: str) -> WeatherInfo:
        key = location.strip().lower()
        now = time.monotonic()
        cached = self._cache.get(key)
        if cached and (now - cached[0]) < _CACHE_TTL_SECONDS:
            return cached[1]

        if not self.enabled or not key:
            return WeatherInfo(location=location, condition="Unavailable")

        try:
            info = self._fetch_current(location)
            if info is not None:
                self._cache[key] = (now, info)
                return info
        except Exception:
            if cached:
                return cached[1]

        return WeatherInfo(location=location, condition="Unavailable")

    def get_10day_forecast(self, location: str, force_refresh: bool = False) -> WeatherForecast:
        key = location.strip().lower()
        now = time.monotonic()
        cached = self._forecast_cache.get(key)
        if not force_refresh and cached and (now - cached[0]) < _CACHE_TTL_SECONDS:
            return cached[1]

        if not self.enabled or not key:
            return WeatherForecast(location=location, resolved_name=location)

        try:
            fc = self._fetch_10day(location)
            if fc is not None:
                self._forecast_cache[key] = (now, fc)
                return fc
        except Exception:
            if cached:
                return cached[1]

        return WeatherForecast(location=location, resolved_name=location)

    def _fetch_current(self, location: str) -> Optional[WeatherInfo]:
        geo = self._geocode(location)
        if not geo:
            return None
        lat, lon, _ = geo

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

        return WeatherInfo(
            tempF=temp_f,
            tempC=_f_to_c(temp_f),
            condition=_WMO_CODES.get(code, "Clear"),
            highF=high_f,
            lowF=low_f,
            highC=_f_to_c(high_f),
            lowC=_f_to_c(low_f),
            location=location,
            fetchedAt=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        )

    def _fetch_10day(self, location: str) -> Optional[WeatherForecast]:
        geo = self._geocode(location)
        if not geo:
            return None
        lat, lon, resolved = geo

        resp = requests.get(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": lat,
                "longitude": lon,
                "current": "temperature_2m,apparent_temperature,relative_humidity_2m,wind_speed_10m,weather_code",
                "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,uv_index_max,sunrise,sunset",
                "temperature_unit": "fahrenheit",
                "wind_speed_unit": "mph",
                "timezone": "auto",
                "forecast_days": 10,
            },
            timeout=self.timeout_seconds,
        )
        resp.raise_for_status()
        data = resp.json()
        cur = data.get("current", {})
        daily = data.get("daily", {})

        code = int(cur.get("weather_code", -1))
        temp_f = round(cur["temperature_2m"])
        feels_f = round(cur.get("apparent_temperature", temp_f))
        humidity = round(cur["relative_humidity_2m"]) if cur.get("relative_humidity_2m") is not None else None
        wind_mph = round(cur["wind_speed_10m"]) if cur.get("wind_speed_10m") is not None else None
        wind_kmh = round(wind_mph * 1.60934) if wind_mph is not None else None

        times = daily.get("time") or []
        codes = daily.get("weather_code") or []
        maxs = daily.get("temperature_2m_max") or []
        mins = daily.get("temperature_2m_min") or []
        precips = daily.get("precipitation_probability_max") or []
        uvs = daily.get("uv_index_max") or []
        sunrises = daily.get("sunrise") or []
        sunsets = daily.get("sunset") or []

        days: list[DailyForecastItem] = []
        for idx, d_str in enumerate(times[:10]):
            d_code = int(codes[idx]) if idx < len(codes) and codes[idx] is not None else -1
            hi_f = round(maxs[idx]) if idx < len(maxs) and maxs[idx] is not None else temp_f
            lo_f = round(mins[idx]) if idx < len(mins) and mins[idx] is not None else temp_f
            prob = int(precips[idx]) if idx < len(precips) and precips[idx] is not None else 0
            uv = float(uvs[idx]) if idx < len(uvs) and uvs[idx] is not None else None
            days.append(
                DailyForecastItem(
                    date=d_str,
                    weather_code=d_code,
                    condition=_WMO_CODES.get(d_code, "Clear"),
                    high_f=hi_f,
                    low_f=lo_f,
                    high_c=_f_to_c(hi_f),
                    low_c=_f_to_c(lo_f),
                    precip_prob=prob,
                    uv_max=uv,
                )
            )

        sr = sunrises[0].split("T", 1)[1][:5] if sunrises and "T" in sunrises[0] else ""
        ss = sunsets[0].split("T", 1)[1][:5] if sunsets and "T" in sunsets[0] else ""

        return WeatherForecast(
            location=location,
            resolved_name=resolved,
            available=True,
            weather_code=code,
            condition=_WMO_CODES.get(code, "Clear"),
            temp_f=temp_f,
            temp_c=_f_to_c(temp_f),
            feels_like_f=feels_f,
            feels_like_c=_f_to_c(feels_f),
            humidity=humidity,
            wind_mph=wind_mph,
            wind_kmh=wind_kmh,
            uv_max=days[0].uv_max if days else None,
            sunrise=sr,
            sunset=ss,
            days=days,
            fetched_at=datetime.now(timezone.utc).strftime("%H:%M UTC"),
        )
