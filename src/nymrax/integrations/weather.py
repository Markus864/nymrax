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


@tool("weather", "Current weather plus a daily forecast. Args: place (optional), days (1-7, default 1; "
      "use 2 for tomorrow).",
      integration="weather",
      triggers=(r"\bweather\b(?:\s+(?:in|for|at)\s+(?P<place>[\w ,.'-]+))?", r"\b(?:forecast|temperature outside)\b"),
      args_from_text=_place_from_text)
def weather(place: str = "", days: int = 1) -> str:
    cfg = config.load().integration("weather")
    vague = re.sub(r"[^a-z ]", "", (place or "").lower()).strip()
    if not vague or vague in {"home", "here", "local", "my location", "current location", "my area", "my city"} \
            or "owner" in vague or vague.startswith(("my ", "current")):
        place = ""
    place = place or cfg.get("location") or "New York"
    if config.load().demo:
        return f"{place}: 68 F and partly cloudy, high 72, low 55 (demo data)."
    days = max(1, min(int(days or 1), 7))
    units = cfg.get("units", "fahrenheit")
    try:
        lat, lon, label = _geocode(place)
    except Exception:  # noqa: BLE001 - a vague place ("home", "here") falls back to the owner's location
        home = cfg.get("location") or "New York"
        if place == home:
            raise
        lat, lon, label = _geocode(home)
    r = requests.get("https://api.open-meteo.com/v1/forecast", timeout=15, params={
        "latitude": lat, "longitude": lon, "current": "temperature_2m,weather_code",
        "daily": "temperature_2m_max,temperature_2m_min,weather_code,precipitation_probability_max",
        "timezone": "auto", "temperature_unit": units, "forecast_days": days,
    })
    r.raise_for_status()
    d = r.json()
    unit = "F" if units == "fahrenheit" else "C"
    cur = d["current"]
    daily = d["daily"]
    out = (f"{label}: {round(cur['temperature_2m'])} {unit} and {_CODES.get(cur['weather_code'], 'mixed')}, "
           f"high {round(daily['temperature_2m_max'][0])}, low {round(daily['temperature_2m_min'][0])}.")
    for i in range(1, len(daily.get("time", []))):
        rain = (daily.get("precipitation_probability_max") or [None] * 8)[i]
        out += (f"\n{daily['time'][i]}: {_CODES.get(daily['weather_code'][i], 'mixed')}, "
                f"high {round(daily['temperature_2m_max'][i])}, low {round(daily['temperature_2m_min'][i])}"
                + (f", {rain}% chance of rain/snow" if rain is not None else "") + ".")
    return out


def health() -> tuple[bool, str]:
    r = requests.get("https://api.open-meteo.com/v1/forecast",
                     params={"latitude": 0, "longitude": 0, "current": "temperature_2m"}, timeout=10)
    return r.ok, f"HTTP {r.status_code}"
