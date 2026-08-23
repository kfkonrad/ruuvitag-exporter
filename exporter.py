#!/usr/bin/env python3
"""RuuviTag -> Prometheus/OpenTelemetry exporter.

Reads BLE advertisements from configured RuuviTags and exposes the latest
values as Prometheus metrics on an HTTP endpoint.

The Prometheus endpoint is directly scrapeable by Prometheus and by an
OpenTelemetry Collector's ``prometheus`` receiver, so it covers both.

Usage:
    python exporter.py --config config.yaml
Environment overrides:
    RUUVI_CONFIG   path to config file (default: config.yaml)
"""

import argparse
import asyncio
import logging
import os
import signal
import sys
import time

from prometheus_client import Gauge, start_http_server

import weather
from ruuvi_common import Reading, absolute_humidity_gm3, load_config, name_for

# RuuviTagSensor import is deferred until after ruuvi_common pins the adapter.
from ruuvitag_sensor.ruuvi import RuuviTagSensor

log = logging.getLogger("ruuvi.exporter")

# --- Metrics ---------------------------------------------------------------
# All gauges are labelled by mac + name so dashboards can group either way.
LABELS = ["mac", "name"]
M_TEMP = Gauge("ruuvitag_temperature_celsius", "Temperature in degrees Celsius", LABELS)
M_HUMID = Gauge("ruuvitag_humidity_relative_percent", "Relative humidity in percent", LABELS)
M_ABS_HUMID = Gauge(
    "ruuvitag_absolute_humidity_gm3",
    "Absolute humidity in grams per cubic metre (derived from temp + RH)",
    LABELS,
)
M_PRESSURE = Gauge("ruuvitag_pressure_hpa", "Air pressure in hectopascals", LABELS)
M_BATTERY = Gauge("ruuvitag_battery_volts", "Battery voltage in volts", LABELS)
M_ACCEL = Gauge("ruuvitag_acceleration_mg", "Acceleration in milli-g", LABELS + ["axis"])
M_MOVEMENT = Gauge("ruuvitag_movement_counter", "Cumulative movement counter", LABELS)
M_SEQ = Gauge("ruuvitag_measurement_sequence_number", "Measurement sequence number", LABELS)
M_TXPOWER = Gauge("ruuvitag_tx_power_dbm", "Advertised TX power in dBm", LABELS)
M_RSSI = Gauge("ruuvitag_rssi_dbm", "Received signal strength in dBm", LABELS)
M_LAST_SEEN = Gauge(
    "ruuvitag_last_seen_timestamp_seconds",
    "Unix timestamp of the last received advertisement (use for staleness alerts)",
    LABELS,
)

# Outdoor weather (Open-Meteo), labelled by the resolved place name.
M_OUT_TEMP = Gauge(
    "outside_temperature_celsius", "Outdoor temperature in degrees Celsius", ["location"]
)
M_OUT_HUMID = Gauge(
    "outside_humidity_relative_percent", "Outdoor relative humidity in percent", ["location"]
)
M_OUT_ABS_HUMID = Gauge(
    "outside_absolute_humidity_gm3",
    "Outdoor absolute humidity in grams per cubic metre (derived from temp + RH)",
    ["location"],
)
M_OUT_PRESSURE = Gauge(
    "outside_pressure_hpa", "Outdoor surface air pressure in hectopascals", ["location"]
)


def _set(gauge: Gauge, mac: str, name: str, value, *extra_labels) -> None:
    if value is not None:
        gauge.labels(mac, name, *extra_labels).set(value)


def update_metrics(r: Reading) -> None:
    _set(M_TEMP, r.mac, r.name, r.temperature_c)
    _set(M_HUMID, r.mac, r.name, r.humidity_pct)
    _set(M_ABS_HUMID, r.mac, r.name, absolute_humidity_gm3(r.temperature_c, r.humidity_pct))
    _set(M_PRESSURE, r.mac, r.name, r.pressure_hpa)
    _set(M_BATTERY, r.mac, r.name, r.battery_v)
    _set(M_ACCEL, r.mac, r.name, r.acceleration_x_mg, "x")
    _set(M_ACCEL, r.mac, r.name, r.acceleration_y_mg, "y")
    _set(M_ACCEL, r.mac, r.name, r.acceleration_z_mg, "z")
    _set(M_MOVEMENT, r.mac, r.name, r.movement_counter)
    _set(M_SEQ, r.mac, r.name, r.measurement_sequence_number)
    _set(M_TXPOWER, r.mac, r.name, r.tx_power_dbm)
    _set(M_RSSI, r.mac, r.name, r.rssi_dbm)
    M_LAST_SEEN.labels(r.mac, r.name).set(time.time())


async def run(config_path: str) -> None:
    cfg = load_config(config_path)
    tags = cfg["tags"]
    if not tags:
        log.warning(
            "No tags configured in %s — nothing will be exported. "
            "Run discover.py to generate a config.",
            config_path,
        )

    start_http_server(int(cfg["metrics_port"]))
    log.info("Prometheus metrics on :%s/metrics", cfg["metrics_port"])
    log.info("Watching %d tag(s): %s", len(tags), ", ".join(tags.values()) or "-")

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)

    # get_data_async yields (mac, payload) tuples forever. We filter to known
    # tags; unknown ones are logged once at debug level.
    macs = list(tags.keys())
    adapter = cfg.get("bluetooth_adapter") or ""
    log.info("Scanning on %s", adapter or "BlueZ's default adapter")
    gen = RuuviTagSensor.get_data_async(macs, bt_device=adapter)
    consumer = asyncio.ensure_future(_consume(gen, cfg))

    tasks = [consumer]
    location = cfg.get("location")
    if location:
        tasks.append(
            asyncio.ensure_future(
                _poll_weather(location, float(cfg["weather_interval_seconds"]), stop)
            )
        )
    else:
        log.info("No location configured; outdoor weather disabled")

    await stop.wait()
    log.info("Shutting down...")
    for task in tasks:
        task.cancel()
    for task in tasks:
        try:
            await task
        except asyncio.CancelledError:
            pass


async def _poll_weather(location: str, interval: float, stop: asyncio.Event) -> None:
    """Resolve the location once, then poll Open-Meteo until shutdown.

    Network calls are blocking stdlib HTTP, so they run in a thread to avoid
    stalling the event loop / BLE consumer.
    """
    try:
        lat, lon, name = await asyncio.to_thread(weather.geocode, location)
    except Exception:
        log.exception("could not resolve location %r; outdoor metrics disabled", location)
        return
    log.info("Outdoor weather for %s (%.4f, %.4f) every %ss", name, lat, lon, interval)

    while not stop.is_set():
        try:
            reading = await asyncio.to_thread(weather.fetch_current, lat, lon)
            if reading.temperature_c is not None:
                M_OUT_TEMP.labels(name).set(reading.temperature_c)
            if reading.humidity_pct is not None:
                M_OUT_HUMID.labels(name).set(reading.humidity_pct)
            if reading.pressure_hpa is not None:
                M_OUT_PRESSURE.labels(name).set(reading.pressure_hpa)
            abs_h = absolute_humidity_gm3(reading.temperature_c, reading.humidity_pct)
            if abs_h is not None:
                M_OUT_ABS_HUMID.labels(name).set(abs_h)
            log.debug(
                "outdoor: %s°C, %s%% rh", reading.temperature_c, reading.humidity_pct
            )
        except Exception:
            log.exception("failed to fetch outdoor weather")
        # Sleep until the next poll, but wake immediately on shutdown.
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval)
        except asyncio.TimeoutError:
            pass


async def _consume(gen, cfg) -> None:
    async for mac, data in gen:
        name = name_for(cfg, mac)
        if name is None:
            log.debug("ignoring unknown tag %s", mac)
            continue
        reading = Reading.from_payload(mac, name, data)
        update_metrics(reading)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--config",
        default=os.environ.get("RUUVI_CONFIG", "config.yaml"),
        help="path to config YAML (default: config.yaml or $RUUVI_CONFIG)",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="debug logging")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

    try:
        asyncio.run(run(args.config))
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
