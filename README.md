# Raspberry Pi camera stream

[![CI](https://github.com/mrjrask/picamweb/actions/workflows/ci.yml/badge.svg)](https://github.com/mrjrask/picamweb/actions/workflows/ci.yml)

A small live camera webpage for **Raspberry Pi Zero 2 W running Raspberry Pi OS Trixie**, including Lite (32-bit or 64-bit). Uses a ribbon-connected CSI camera supported by libcamera/Picamera2. No desktop, external web assets, pip packages, or cloud service required.

Features:

- Shared MJPEG feed: one camera capture and JPEG encoder, regardless of viewer count.
- Rotate left/right in 90° steps or reset; remembers orientation per browser.
- Responsive page with camera status and automatic reconnect.
- Unprivileged systemd service, starts at boot and restarts after camera failure.
- Low initial settings for the Zero 2 W: 640 × 480, 10 FPS, JPEG quality 75.

## Install on the Pi

1. Shut the Pi down and unplug power before connecting the camera. The Zero 2 W needs the narrow **22-pin Pi Zero camera ribbon** at the board end. Boot the Pi and connect it to your Wi-Fi/network.
2. Download the repository on the Pi:

   ```sh
   sudo apt-get update
   sudo apt-get install -y git
   git clone https://github.com/mrjrask/picamweb.git
   ```

3. On the Pi, run:

   ```sh
   cd picamweb
   sudo bash install.sh
   ```

   The installer uses apt to install `python3`, `python3-picamera2`, and `rpicam-apps-lite`. It installs the app in `/opt/pi-camera-stream`, creates the `picam-stream` service account with camera device group access, and enables the service. It checks for live camera frames before reporting success. Internet access is needed for apt. You can also copy the entire project folder to the Pi instead of using Git.

4. Open **http://raspberrypi.local:8080** on a device on the same network. Substitute your Pi's hostname if it differs, or use `http://PI_IP_ADDRESS:8080`. Run `hostname -I` on the Pi to find its IP. `.local` requires mDNS support on the viewing device.

This serves the page over the Pi's existing network connection; it does not create a Wi-Fi hotspot. The service has no login or HTTPS and is intended for a trusted LAN. Anyone who can reach port 8080 can view the camera. Use a VPN for remote access; do not forward this port to the internet.

## Rotate the image

Use the two arrow buttons under the feed to select **0°, 90°, 180°, or 270°**. Reset returns to 0°. Rotation happens in the browser so it adds no image processing on the Pi. Each viewer has an independent saved orientation; the raw `/stream.mjpg` stream is unrotated. Browser storage must be enabled to remember the setting after a reload.

## Configure and manage

```sh
sudo nano /etc/default/picam-stream
sudo systemctl restart picam-stream
sudo systemctl status picam-stream
journalctl -u picam-stream -f
```

| Variable | Default | Purpose |
| --- | --- | --- |
| `HOST` | `0.0.0.0` | Listen on all IPv4 interfaces; set to `127.0.0.1` for local access only |
| `PORT` | `8080` | HTTP port (use an unprivileged port, 1024–65535, in the service) |
| `WIDTH`, `HEIGHT` | `640`, `480` | Requested camera frame size |
| `FPS` | `10` | Requested frame rate |
| `QUALITY` | `75` | JPEG quality, 1–95 |
| `CAMERA` | `0` | Picamera2 camera index |
| `MAX_VIEWERS` | `8` | Concurrent video connection limit |

Capture and JPEG encoding run continuously while the service runs. Actual frame rate depends on camera exposure, CPU, resolution, and Wi-Fi. Start with the defaults on the Zero 2 W. If needed, lower FPS to 5 or use 320 × 240. Higher resolution or multiple viewers use more bandwidth. At typical JPEG sizes, each viewer may use several megabits per second; MJPEG favors compatibility over compression. Audio and recording are not included.

To stop or disable automatic startup:

```sh
sudo systemctl disable --now picam-stream
```

To update, run `git pull --ff-only` in the downloaded repository and rerun `sudo bash install.sh`. The existing `/etc/default/picam-stream` is preserved.

## Troubleshoot

**No camera detected / service keeps restarting:**

```sh
sudo systemctl stop picam-stream
rpicam-hello --list-cameras
rpicam-still --nopreview --timeout 2000 -o /tmp/camera-test.jpg
journalctl -u picam-stream -n 60 --no-pager
sudo systemctl start picam-stream
```

Stop the service before opening the camera with another program; only one process can own it. If camera listing is empty, power off and check the cable orientation and seating at both ends. Standard Raspberry Pi cameras use automatic detection (`camera_auto_detect=1` in `/boot/firmware/config.txt`). Some third-party cameras need vendor-specific overlays. Use the modern Trixie camera stack; legacy `raspistill` and the old camera-enable instructions do not apply. Reboot after changing boot configuration.

**Permission errors:** the installer adds `picam-stream` to `video` and, when present, `render`. Confirm with `id picam-stream`, then restart the service. Manual runs use your current user's device permissions. Do not run another camera application concurrently.

**Page cannot load:** check `systemctl status picam-stream`, try the IP address, and check Wi-Fi client isolation/firewall rules. Allow the configured TCP port on your LAN if a firewall is enabled. Health is available at `/api/status` (HTTP 200 when frames are fresh, 503 otherwise).

**Stream pauses or turns black:** reduce resolution/FPS, check power supply and Wi-Fi signal, and inspect service logs. If frames stop for 10 seconds, the process exits so systemd can restart it after 5 seconds. The page retries automatically. A viewer above the connection limit will also retry.

## Demo and development

Run on any computer with Python 3.9 or newer; no camera or extra dependencies needed:

```sh
python3 camera_server.py --demo --host 127.0.0.1 --port 3000
```

Open http://127.0.0.1:3000. The bundled demo alternates two labeled test images; it is not a real camera feed. Stop with Ctrl+C. You can also run the real camera manually on the Pi with `/usr/bin/python3 camera_server.py` after stopping the systemd service.

```sh
python3 -m unittest discover -s tests -v
bash -n install.sh
```

The automated tests cover HTTP health, streaming framing and fan-out, stalled capture, connection limits, safe static paths, and shutdown. Real camera capture and apt/systemd installation require a Raspberry Pi and must be verified there.

For browser tests, use a development virtual environment (these dependencies are not needed on the Pi):

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m playwright install chromium
python tests/browser_smoke.py
```

Set `CHROMIUM_PATH` to use an existing Chromium executable. Browser tests start and stop their own demo server and save desktop/mobile screenshots in `artifacts/`.

GitHub Actions runs on pushes and pull requests: server tests on Python 3.11 and Trixie's Python 3.13; installer syntax/ShellCheck, systemd, and JavaScript validation; and real Chromium tests for video, rotation, saved settings, mobile layout, independent viewers, and reconnect. CI does not install the service on the runner or require camera hardware.

## Uninstall

```sh
sudo systemctl disable --now picam-stream
sudo rm /etc/systemd/system/picam-stream.service
sudo systemctl daemon-reload
sudo rm -r /opt/pi-camera-stream
sudo rm /etc/default/picam-stream
sudo userdel picam-stream
```

Installed Raspberry Pi OS packages remain available for other camera applications.
