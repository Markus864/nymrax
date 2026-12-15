"""Weather via Open-Meteo (free, no key). Reference example for writing integrations."""
from __future__ import annotations

import re
from typing import Any

import requests

from .. import config
from ..tools import tool
from .base import Integration

INTEGRATION = Integration(
    name="weather",
    label="Weather (Open-Meteo)",
    category="info",
    description="Current weather and today's forecast for your town. Free, no account.",
    settings={"enabled": True, "location": "New York", "units": "fahrenheit"},
    docs="integrations/info.md",
)

_CODES = {0: "clear", 1: "mostly clear", 2: "partly cloudy", 3: "overcast", 45: "fog", 48: "fog",
          51: "light drizzle", 61: "light rain", 63: "rain", 65: "heavy rain", 71: "light snow",
          73: "snow", 75: "heavy snow", 80: "showers", 95: "thunderstorms"}


def _geocode(place: str) -> tuple[float, float, str]:
    r = requests.get("https://geocoding-api.open-meteo.com/v1/search",
                     params={"name": place, "count": 1}, timeout=15)
    r.raise_for_status()
    hits = r.json().get("results") or []
    if not hits:
        raise ValueError(f"could not find '{place}'")
    h = hits[0]
    return h["latitude"], h["longitude"], f"{h['name']}, {h.get('admin1') or h.get('country', '')}"


def _place_from_text(text: str, m: re.Match[str]) -> dict[str, Any]:
    place = (m.groupdict().get("place") or "").strip(" ?.")
    return {"place": place} if place else {}


@tool("weather", "Current weather and today's high/low. Args: place (optional).",
      integration="weather",
      triggers=(r"\bweather\b(?:\s+(?:in|for|at)\s+(?P<place>[\w ,.'-]+))?", r"\b(?:forecast|temperature outside)\b"),
      args_from_text=_place_from_text)
def weather(place: str = "") -> str:
    cfg = config.load().integration("weather")
    place = place or cfg.get("location") or "New York"
    if config.load().demo:
        return f"{place}: 68 F and partly cloudy, high 72, low 55 (demo data)."
    units = cfg.get("units", "fahrenheit")
    lat, lon, label = _geocode(place)
    r = requests.get("https://api.open-meteo.com/v1/forecast", timeout=15, params={
        "latitude": lat, "longitude": lon, "current": "temperature_2m,weather_code",
        "daily": "temperature_2m_max,temperature_2m_min", "timezone": "auto",
        "temperature_unit": units, "forecast_days": 1,
    })
    r.raise_for_status()
    d = r.json()
    unit = "F" if units == "fahrenheit" else "C"
    cur = d["current"]
    return (f"{label}: {round(cur['temperature_2m'])} {unit} and {_CODES.get(cur['weather_code'], 'mixed')}, "
            f"high {round(d['daily']['temperature_2m_max'][0])}, low {round(d['daily']['temperature_2m_min'][0])}.")


def health() -> tuple[bool, str]:
    r = requests.get("https://api.open-meteo.com/v1/forecast",
                     params={"latitude": 0, "longitude": 0, "current": "temperature_2m"}, timeout=10)
    return r.ok, f"HTTP {r.status_code}"
