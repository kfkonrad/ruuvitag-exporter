# ruuvitag-exporter

[![standard-readme compliant](https://img.shields.io/badge/standard--readme-OK-green.svg?style=flat-square)](https://github.com/RichardLitt/standard-readme)

Export RuuviTag BLE sensor data to Prometheus on a Linux host.

## What is ruuvitag-exporter?

`ruuvitag-exporter` reads [RuuviTag](https://ruuvi.com/) BLE sensor advertisements
on a Linux host and serves them as a **Prometheus / OpenTelemetry** metrics
endpoint (`/metrics` on port `9105`).

A separate **discovery** step finds nearby tags and writes a ready-to-edit config —
you only fill in the friendly names.

```
discover  -->  config.yaml (you add names)  -->  exporter  -->  /metrics
```

It runs as a Docker container, threading the host Bluetooth stack through to the
container over D-Bus.

## Table of Contents

- [Install](#install)
  - [Host Bluetooth setup](#host-bluetooth-setup)
  - [Build the image](#build-the-image)
- [Usage](#usage)
  - [Discover tags & generate config](#discover-tags--generate-config)
  - [Choosing a Bluetooth adapter](#choosing-a-bluetooth-adapter)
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
docker compose build
```

## Usage

Everything runs through `docker-compose.yaml`, which defines two services:

| Service | Purpose |
|---|---|
| `ruuvi` | the long-running exporter (default service) |
| `discover` | one-off tag discovery, behind the `discover` profile |

Both talk to the host's `bluetoothd` over D-Bus, so both bind-mount the system D-Bus
socket, set `DBUS_SYSTEM_BUS_ADDRESS`, and run privileged so the pure-Python BLE
backend (`bleak`/`dbus-fast`) can reach it. The host keeps owning the adapter — no host
networking or raw HCI access is needed.

### Discover tags & generate config

Run the `discover` service as a one-off container; it writes the config into the
current directory:

```sh
docker compose run --rm discover
```

Pass a different scan window by appending arguments:

```sh
docker compose run --rm discover --seconds 60 --out /out/config.yaml
```

This prints every RuuviTag it hears and writes `config.yaml` with each MAC mapped to
a placeholder name (the MAC itself). Re-running it later **merges**: existing names are
kept, new tags are appended. Edit the names:

```yaml
tags:
  "F1:23:45:67:89:AB": "living-room"
  "C0:FF:EE:00:11:22": "bedroom"
```

### Choosing a Bluetooth adapter

With more than one adapter on the host (e.g. a USB adapter alongside an
onboard radio), pick one explicitly with `bluetooth_adapter` in the config —
both the exporter and discovery honour it:

```yaml
bluetooth_adapter: "hci1"   # null/empty = let BlueZ choose its default
```

`hciconfig -a` lists the adapters and which bus each one is on (e.g. `UART`
or `USB`). Discovery can override the config for a one-off
scan, which is the quickest way to compare two adapters:

```sh
docker compose run --rm discover --seconds 120 --adapter hci0 --stdout
docker compose run --rm discover --seconds 120 --adapter hci1 --stdout
```

`--stdout` prints the merged config instead of writing it, so a comparison run
leaves `config.yaml` alone. Compare the reported `rssi=` values per tag: less
negative is stronger. Stop the exporter first (`docker compose stop ruuvi`) so it
isn't scanning at the same time.

### Run the exporter

With your edited `config.yaml` in place (compose mounts it read-only at
`/config/config.yaml`, the image's default `RUUVI_CONFIG`), start the exporter:

```sh
docker compose up -d

# metrics at http://<host>:9105/metrics
curl -s localhost:9105/metrics | grep ruuvitag_temperature
```

Day-to-day: `docker compose logs -f`, `docker compose restart` after a config edit,
`docker compose up -d --build` after a code change, `docker compose down` to stop.
The container restarts automatically (`restart: unless-stopped`), including at boot.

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
  container: `docker compose exec ruuvi ls -l /var/run/dbus/system_bus_socket`.
  If missing, the `/var/run/dbus` mount didn't take.
- **D-Bus permission denied:** ensure `privileged: true` is still set on the service.
- **Only one consumer:** BlueZ doesn't share an adapter well — run a single container
  and don't run host-level scanning at the same time.
- **Some tags missing / only found on long scans:** a tag near the noise floor
  (`rssi` around -90 and worse) is heard only occasionally, so a 20s scan misses it
  while a 120s one finds it. Compare adapters (see
  [Choosing a Bluetooth adapter](#choosing-a-bluetooth-adapter)) before assuming the
  radio is at fault, and prefer moving the host or the tag closer together.

## Maintainers

[@kfkonrad](https://github.com/kfkonrad)

## Contributing

PRs accepted.

Small note: If editing the README, please conform to the
[standard-readme](https://github.com/RichardLitt/standard-readme) specification.

## License

[MIT](LICENSE) © 2026 Kevin F. Konrad
