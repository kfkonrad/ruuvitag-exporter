"""Shared helpers for the RuuviTag exporter and discovery scripts.

Importing this module also pins the BLE backend to ``bleak`` (the D-Bus /
BlueZ client) unless the caller already chose one. ``bleak`` is the backend
that works cleanly inside containers because the heavy lifting (the actual
BLE scan) happens in the host's ``bluetoothd``; we only talk to it over the
system D-Bus socket.
"""

import math
import os

# Must be set before ``ruuvitag_sensor`` is imported anywhere.
os.environ.setdefault("RUUVI_BLE_ADAPTER", "bleak")

from dataclasses import dataclass
from typing import Any, Dict, Optional

import yaml


def absolute_humidity_gm3(temp_c: Optional[float], rh_pct: Optional[float]) -> Optional[float]:
    """Absolute humidity in g/m³ from temperature (°C) and relative humidity (%).

    Uses the Magnus-formula saturation vapour pressure and the ideal gas law
    for water vapour, which is the standard approximation behind the usual
    conversion tables (accurate to well under 0.1 g/m³ for normal conditions).
    Returns None if either input is missing.
    """
    if temp_c is None or rh_pct is None:
        return None
    # Saturation vapour pressure (hPa) via Magnus, then actual vapour pressure.
    sat_hpa = 6.112 * math.exp((17.62 * temp_c) / (243.12 + temp_c))
    vapour_pa = sat_hpa * 100.0 * (rh_pct / 100.0)
    # Ideal gas law for water vapour: AH = e / (Rw * T), Rw = 461.5 J/(kg·K).
    ah_kg_m3 = vapour_pa / (461.5 * (273.15 + temp_c))
    return ah_kg_m3 * 1000.0  # kg/m³ -> g/m³

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

DEFAULT_CONFIG = {
    "csv_path": "/data/ruuvitag.csv",
    "metrics_port": 9105,
    # Minimum seconds between CSV rows *per tag*. RuuviTags broadcast a few
    # times per second; without throttling the CSV would explode. Prometheus
    # metrics are always updated on every reading regardless of this value.
    "log_interval_seconds": 60,
    # Outdoor weather via the free Open-Meteo API (no API key needed). The
    # place name is resolved to coordinates once at startup; set to null/empty
    # to disable outdoor metrics entirely.
    "location": "Helsinki",
    # How often to poll Open-Meteo for the current outdoor reading.
    "weather_interval_seconds": 300,
    # Tags stop being exported (their last_seen stops advancing) when they go
    # away; this is just the map of MAC -> friendly name.
    "tags": {},
}


def load_config(path: str) -> Dict[str, Any]:
    """Load YAML config, filling in defaults for anything omitted."""
    cfg = dict(DEFAULT_CONFIG)
    with open(path, "r", encoding="utf-8") as fh:
        loaded = yaml.safe_load(fh) or {}
    cfg.update(loaded)
    # Normalise tag MACs to upper case so matching is case-insensitive.
    cfg["tags"] = {
        str(mac).upper(): (name or str(mac).upper())
        for mac, name in (cfg.get("tags") or {}).items()
    }
    return cfg


def name_for(cfg: Dict[str, Any], mac: str) -> Optional[str]:
    """Return the friendly name for a MAC, or None if not in the config."""
    return cfg["tags"].get(mac.upper())


# ---------------------------------------------------------------------------
# Reading model
# ---------------------------------------------------------------------------

# CSV columns, in order. Keep this in sync with Reading.as_csv_row().
CSV_HEADER = [
    "timestamp",
    "name",
    "mac",
    "temperature_c",
    "humidity_pct",
    "pressure_hpa",
    "battery_v",
    "acceleration_x_mg",
    "acceleration_y_mg",
    "acceleration_z_mg",
    "movement_counter",
    "measurement_sequence_number",
    "tx_power_dbm",
    "rssi_dbm",
    "data_format",
]


@dataclass
class Reading:
    """A single normalised RuuviTag measurement."""

    mac: str
    name: str
    timestamp: str  # ISO-8601, UTC
    temperature_c: Optional[float]
    humidity_pct: Optional[float]
    pressure_hpa: Optional[float]
    battery_v: Optional[float]
    acceleration_x_mg: Optional[float]
    acceleration_y_mg: Optional[float]
    acceleration_z_mg: Optional[float]
    movement_counter: Optional[int]
    measurement_sequence_number: Optional[int]
    tx_power_dbm: Optional[int]
    rssi_dbm: Optional[int]
    data_format: Optional[int]

    @classmethod
    def from_payload(cls, mac: str, name: str, timestamp: str, data: Dict[str, Any]) -> "Reading":
        battery_mv = data.get("battery")
        return cls(
            mac=mac.upper(),
            name=name,
            timestamp=timestamp,
            temperature_c=data.get("temperature"),
            humidity_pct=data.get("humidity"),
            pressure_hpa=data.get("pressure"),
            battery_v=(battery_mv / 1000.0) if battery_mv is not None else None,
            acceleration_x_mg=data.get("acceleration_x"),
            acceleration_y_mg=data.get("acceleration_y"),
            acceleration_z_mg=data.get("acceleration_z"),
            movement_counter=data.get("movement_counter"),
            measurement_sequence_number=data.get("measurement_sequence_number"),
            tx_power_dbm=data.get("tx_power"),
            rssi_dbm=data.get("rssi"),
            data_format=data.get("data_format"),
        )

    def as_csv_row(self) -> list:
        return [
            self.timestamp,
            self.name,
            self.mac,
            self.temperature_c,
            self.humidity_pct,
            self.pressure_hpa,
            self.battery_v,
            self.acceleration_x_mg,
            self.acceleration_y_mg,
            self.acceleration_z_mg,
            self.movement_counter,
            self.measurement_sequence_number,
            self.tx_power_dbm,
            self.rssi_dbm,
            self.data_format,
        ]
