# ruuvitag-exporter

Reads RuuviTag BLE sensor data on a Linux host and:

- appends it to a **CSV** file (header written only when the file is empty/new), and
- serves it as a **Prometheus / OpenTelemetry** metrics endpoint (`/metrics` on port `9105`).

A separate **discovery** script finds nearby tags and writes a ready-to-edit config —
you only fill in the friendly names.

```
discover.py  --> config.yaml (you add names) --> exporter.py --> CSV + /metrics
```

## 0. Host Bluetooth setup (once per host)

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

---

## 1. Local setup (run directly on the host first)

With Bluetooth set up (section 0), install the Python deps:

```sh
sudo apt install -y python3-venv

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### Discover tags & generate config

```sh
python discover.py --seconds 20 --out config.yaml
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

```sh
python exporter.py --config config.yaml
# CSV grows at the configured csv_path; metrics at http://<host>:9105/metrics
curl -s localhost:9105/metrics | grep ruuvitag_temperature
```

The `/data` host directory must exist first: `mkdir -p /srv/ruuvi`.

CSV rows are throttled to one per tag per `log_interval_seconds` (default 60s) so the
file stays manageable; Prometheus metrics update on every advertisement regardless.

### Metrics exposed (labels: `mac`, `name`)

| Metric | Unit |
|---|---|
| `ruuvitag_temperature_celsius` | °C |
| `ruuvitag_humidity_relative_percent` | % |
| `ruuvitag_pressure_hpa` | hPa |
| `ruuvitag_battery_volts` | V |
| `ruuvitag_acceleration_mg` (extra label `axis=x\|y\|z`) | mg |
| `ruuvitag_movement_counter` | count |
| `ruuvitag_measurement_sequence_number` | count |
| `ruuvitag_tx_power_dbm` | dBm |
| `ruuvitag_rssi_dbm` | dBm |
| `ruuvitag_last_seen_timestamp_seconds` | unix time (for staleness alerts) |

---

## Troubleshooting Bluetooth

- **No tags found at all:** `bluetoothctl show` should list a powered
  adapter. `rfkill list` must show Bluetooth unblocked.
- **D-Bus permission denied:** when running in a container, ensure it runs privileged.
- **Only one consumer:** BlueZ doesn't share an adapter well — run a single exporter
  and don't run host-level scanning at the same time.
