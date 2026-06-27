FROM python:3.12-slim

# bleak talks to BlueZ over D-Bus using dbus-fast (pure Python with prebuilt
# aarch64 wheels), so no system Bluetooth packages are needed in the image.
# The actual BLE scanning runs in the host's bluetoothd.

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY ruuvi_common.py exporter.py discover.py weather.py ./

# Config is mounted in; CSV is written to a mounted volume.
ENV RUUVI_CONFIG=/config/config.yaml \
    RUUVI_BLE_ADAPTER=bleak \
    PYTHONUNBUFFERED=1

EXPOSE 9105

ENTRYPOINT ["python", "exporter.py"]
