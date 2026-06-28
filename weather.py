"""Outdoor weather via the free Open-Meteo API (no API key required).

A configured place name (e.g. "Helsinki") is resolved to coordinates once via
Open-Meteo's geocoding endpoint, then current temperature and relative
humidity are polled from the forecast endpoint. Everything uses the standard
library so the exporter gains no extra dependencies.
"""

import json
import logging
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Optional, Tuple

log = logging.getLogger("ruuvi.weather")

GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
HTTP_TIMEOUT = 15  # seconds


def _get_json(url: str, params: dict) -> dict:
    full = f"{url}?{urllib.parse.urlencode(params)}"
    with urllib.request.urlopen(full, timeout=HTTP_TIMEOUT) as resp:
        return json.load(resp)


def geocode(location: str) -> Tuple[float, float, str]:
    """Resolve a place name to (latitude, longitude, resolved_name).

    Raises ValueError if the name cannot be resolved.
    """
    data = _get_json(GEOCODE_URL, {"name": location, "count": 1, "format": "json"})
    results = data.get("results") or []
    if not results:
        raise ValueError(f"could not geocode location {location!r}")
    top = results[0]
    return float(top["latitude"]), float(top["longitude"]), top.get("name", location)


@dataclass
class OutsideReading:
    """A single outdoor measurement from Open-Meteo."""

    temperature_c: Optional[float]
    humidity_pct: Optional[float]
    pressure_hpa: Optional[float]


def fetch_current(lat: float, lon: float) -> OutsideReading:
    """Fetch the current outdoor temperature, relative humidity and pressure."""
    data = _get_json(
        FORECAST_URL,
        {
            "latitude": lat,
            "longitude": lon,
            "current": "temperature_2m,relative_humidity_2m,surface_pressure",
        },
    )
    current = data.get("current") or {}
    return OutsideReading(
        temperature_c=current.get("temperature_2m"),
        humidity_pct=current.get("relative_humidity_2m"),
        pressure_hpa=current.get("surface_pressure"),
    )
