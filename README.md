# ruuvitag-exporter

[![standard-readme compliant](https://img.shields.io/badge/standard--readme-OK-green.svg?style=flat-square)](https://github.com/RichardLitt/standard-readme)

Export RuuviTag BLE sensor data to CSV and Prometheus on a Linux host.

## What is ruuvitag-exporter?

`ruuvitag-exporter` reads [RuuviTag](https://ruuvi.com/) BLE sensor advertisements
on a Linux host and does two things with them:

- appends each reading to a **CSV** file (the header is written only when the file is
  empty or new), and
- serves them as a **Prometheus / OpenTelemetry** metrics endpoint (`/metrics` on port
  `9105`).

A separate **discovery** step finds nearby tags and writes a ready-to-edit config —
you only fill in the friendly names.

```
discover  -->  config.yaml (you add names)  -->  exporter  -->  CSV + /metrics
```

It runs as a Docker container, threading the host Bluetooth stack through to the
container over D-Bus.

## Table of Contents

- [Install](#install)
  - [Host Bluetooth setup](#host-bluetooth-setup)
  - [Build the image](#build-the-image)
- [Usage](#usage)
  - [Discover tags & generate config](#discover-tags--generate-config)
  - [Run the exporter](#run-the-exporter)
  - [Metrics exposed](#metrics-exposed)
- [Troubleshooting](#troubleshooting)
- [Maintainers](#maintainers)
- [Contributing](#contributing)
- [License](#license)

## Install

### Host Bluetooth setup

The BLE backend ([`bleak`](https://github.com/hbldh/bleak)) talks to the host's
`bluetoothd` over D-Bus, so the host needs BlueZ running and an adapter that is
powered on and not `rfkill`-blocked:

```sh
bluetoothctl show | grep Powered   # should report "Powered: yes"
rfkill list bluetooth              # should report "Soft blocked: no"
```

If either check fails, `sudo rfkill unblock bluetooth` and `bluetoothctl power on`
fix it for the current boot. Making that persistent across reboots depends on the
host's configuration.

### Build the image

With Bluetooth set up, build the container image:

```sh
docker build -t ruuvitag-exporter:local .
```

## Usage

The container talks to the host's `bluetoothd` over D-Bus, so every `docker run` below
bind-mounts the system D-Bus socket, sets `DBUS_SYSTEM_BUS_ADDRESS`, and runs
`--privileged` so the pure-Python BLE backend (`bleak`/`dbus-fast`) can reach it. The
host keeps owning the adapter — no `--network host` or raw HCI access is needed.

### Discover tags & generate config

Run discovery as a one-off container, overriding the entrypoint and writing the config
into the current directory:

```sh
docker run --rm -it \
  --privileged \
  -v /var/run/dbus:/var/run/dbus \
  -e DBUS_SYSTEM_BUS_ADDRESS=unix:path=/var/run/dbus/system_bus_socket \
  -v "$(pwd)":/out \
  --entrypoint python \
  ruuvitag-exporter:local discover.py --seconds 20 --out /out/config.yaml
```

This prints every RuuviTag it hears and writes `config.yaml` with each MAC mapped to
a placeholder name (the MAC itself). Re-running it later **merges**: existing names are
kept, new tags are appended. Edit the names:

```yaml
tags:
  "F1:23:45:67:89:AB": "living-room"
  "C0:FF:EE:00:11:22": "bedroom"
```

### Run the exporter

Mount your edited `config.yaml` at `/config/config.yaml` (the image's default
`RUUVI_CONFIG`) and a host directory at `/data` for the CSV, then publish port `9105`.
The container is named `ruuvi` and the CSV lives in `/srv/ruuvi` on the host:

```sh
docker run -d --name ruuvi \
  --restart unless-stopped \
  --privileged \
  -v /var/run/dbus:/var/run/dbus \
  -e DBUS_SYSTEM_BUS_ADDRESS=unix:path=/var/run/dbus/system_bus_socket \
  -v "$(pwd)"/config.yaml:/config/config.yaml:ro \
  -v /srv/ruuvi:/data \
  -p 9105:9105 \
  ruuvitag-exporter:local

# CSV grows at /srv/ruuvi/ruuvitag.csv; metrics at http://<host>:9105/metrics
curl -s localhost:9105/metrics | grep ruuvitag_temperature
```

The `/data` host directory must exist first: `mkdir -p /srv/ruuvi`.

CSV rows are throttled to one per tag per `log_interval_seconds` (default 60s) so the
file stays manageable; Prometheus metrics update on every advertisement regardless.

#### Disabling the CSV file

If you only want the Prometheus metrics, append `--no-csv` to skip CSV logging
entirely. No CSV is written or opened, so you can drop the `/data` volume mount too:

```sh
docker run -d --name ruuvi \
  --restart unless-stopped \
  --privileged \
  -v /var/run/dbus:/var/run/dbus \
  -e DBUS_SYSTEM_BUS_ADDRESS=unix:path=/var/run/dbus/system_bus_socket \
  -v "$(pwd)"/config.yaml:/config/config.yaml:ro \
  -p 9105:9105 \
  ruuvitag-exporter:local --no-csv
```

> BlueZ doesn't share an adapter well, so run only one consumer at a time — don't run
> host-level scanning (or a second container) against the same adapter.

### Metrics exposed

All metrics carry the labels `mac` and `name`.

| Metric | Unit |
|---|---|
| `ruuvitag_temperature_celsius` | °C |
| `ruuvitag_humidity_relative_percent` | % |
| `ruuvitag_absolute_humidity_gm3` (derived from temp + RH) | g/m³ |
| `ruuvitag_pressure_hpa` | hPa |
| `ruuvitag_battery_volts` | V |
| `ruuvitag_acceleration_mg` (extra label `axis=x\|y\|z`) | mg |
| `ruuvitag_movement_counter` | count |
| `ruuvitag_measurement_sequence_number` | count |
| `ruuvitag_tx_power_dbm` | dBm |
| `ruuvitag_rssi_dbm` | dBm |
| `ruuvitag_last_seen_timestamp_seconds` | unix time (for staleness alerts) |

Outdoor conditions are fetched from the free [Open-Meteo](https://open-meteo.com/)
API (no API key) and exposed with a single `location` label:

| Metric | Unit |
|---|---|
| `outside_temperature_celsius` | °C |
| `outside_humidity_relative_percent` | % |
| `outside_absolute_humidity_gm3` (derived from temp + RH) | g/m³ |
| `outside_pressure_hpa` | hPa |

Set `location` in the config to any place name (default `Helsinki`); it is resolved
to coordinates once at startup. Polling cadence is `weather_interval_seconds`
(default 300). Set `location` to null to disable outdoor metrics.

## Troubleshooting

Bluetooth has to reach from the host's `bluetoothd` through to the container over
D-Bus, so most problems are adapter or D-Bus visibility issues:

- **No tags found at all:** `bluetoothctl show` should list a powered adapter, and
  `rfkill list` must show Bluetooth unblocked (see [Host Bluetooth setup](#host-bluetooth-setup)).
- **Works on host, not in the container:** confirm the socket is visible inside the
  container: `docker exec ruuvi ls -l /var/run/dbus/system_bus_socket`.
  If missing, the `-v /var/run/dbus:/var/run/dbus` mount didn't take.
- **D-Bus permission denied:** ensure the container runs with `--privileged`.
- **Only one consumer:** BlueZ doesn't share an adapter well — run a single container
  and don't run host-level scanning at the same time.

## Maintainers

[@kfkonrad](https://github.com/kfkonrad)

## Contributing

PRs accepted.

Small note: If editing the README, please conform to the
[standard-readme](https://github.com/RichardLitt/standard-readme) specification.

## License

[MIT](LICENSE) © 2026 Kevin F. Konrad
