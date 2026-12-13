#!/usr/bin/env bash
set -Eeuo pipefail

# Run on the Raspberry Pi, not on the computer used to download these files.
if [[ ${EUID} -ne 0 ]]; then
    echo "Run with sudo: sudo bash install.sh" >&2
    exit 1
fi
SOURCE_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
INSTALL_DIR=/opt/pi-camera-stream
SERVICE_USER=picam-stream

if [[ ! -r /etc/os-release ]]; then
    echo "This installer requires Raspberry Pi OS Trixie." >&2
    exit 1
fi
# shellcheck disable=SC1091
. /etc/os-release
if [[ ${VERSION_CODENAME:-} != trixie ]]; then
    echo "Expected Raspberry Pi OS Trixie; found ${PRETTY_NAME:-unknown OS}." >&2
    exit 1
fi
if [[ ! -r /proc/device-tree/model ]] || ! tr -d '\0' </proc/device-tree/model | grep -q 'Raspberry Pi'; then
    echo "Run this installer on your Raspberry Pi." >&2
    exit 1
fi
for file in camera_server.py web/index.html web/style.css web/app.js config/picam-stream systemd/picam-stream.service; do
    if [[ ! -f "$SOURCE_DIR/$file" ]]; then
        echo "Missing $file. Extract the entire project before installing." >&2
        exit 1
    fi
done

export DEBIAN_FRONTEND=noninteractive
apt-get update
# Use OS packages: Picamera2 must match Trixie's libcamera. No pip or venv needed.
apt-get install -y --no-install-recommends python3 python3-picamera2 rpicam-apps-lite

if ! id "$SERVICE_USER" >/dev/null 2>&1; then
    useradd --system --user-group --no-create-home --home-dir /nonexistent \
        --shell /usr/sbin/nologin "$SERVICE_USER"
fi
CAMERA_GROUPS=video
if getent group render >/dev/null; then CAMERA_GROUPS=video,render; fi
usermod -a -G "$CAMERA_GROUPS" "$SERVICE_USER"

install -d -o root -g root -m 755 "$INSTALL_DIR" "$INSTALL_DIR/web"
if [[ "$SOURCE_DIR" != "$INSTALL_DIR" ]]; then
    install -o root -g root -m 644 "$SOURCE_DIR/camera_server.py" "$INSTALL_DIR/camera_server.py"
    for file in index.html style.css app.js; do
        install -o root -g root -m 644 "$SOURCE_DIR/web/$file" "$INSTALL_DIR/web/$file"
    done
    if [[ -d "$SOURCE_DIR/demo" ]]; then
        install -d -o root -g root -m 755 "$INSTALL_DIR/demo"
        install -o root -g root -m 644 "$SOURCE_DIR"/demo/*.jpg "$INSTALL_DIR/demo/"
    fi
fi
if [[ ! -e /etc/default/picam-stream ]]; then
    install -o root -g root -m 644 "$SOURCE_DIR/config/picam-stream" /etc/default/picam-stream
fi
install -o root -g root -m 644 "$SOURCE_DIR/systemd/picam-stream.service" /etc/systemd/system/picam-stream.service
systemctl daemon-reload
systemctl enable picam-stream.service
systemctl restart picam-stream.service

# Check the camera, not just whether systemd has launched a process.
if ! /usr/bin/python3 - <<'PY'
import json
import socket
import subprocess
import time
import urllib.request

# Read the port from systemd's actual process environment (also handles overrides).
for _ in range(20):
    try:
        pid = int(subprocess.check_output([
            'systemctl', 'show', 'picam-stream.service', '--property=MainPID', '--value'
        ], text=True))
        with open(f'/proc/{pid}/environ', 'rb') as source:
            env = dict(item.split(b'=', 1) for item in source.read().split(b'\0') if b'=' in item)
        host = env.get(b'HOST', b'0.0.0.0').decode()
        host = '127.0.0.1' if host == '0.0.0.0' else host
        port = int(env.get(b'PORT', b'8080'))
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f'http://{host}:{port}/api/status', timeout=1) as response:
            if json.load(response)['healthy']:
                print(f'Camera is ready. Open http://{socket.gethostname()}.local:{port}')
                raise SystemExit(0)
    except (OSError, ValueError):
        pass
    time.sleep(0.5)
raise SystemExit(1)
PY
then
    echo "Installed, but the camera is not ready. Recent service logs:" >&2
    journalctl -u picam-stream.service -n 30 --no-pager
    echo "Check: rpicam-hello --list-cameras (see README.md for troubleshooting)." >&2
    exit 1
fi
echo "Installed and enabled at boot. Find the Pi's IP with: hostname -I"
echo "Configuration: /etc/default/picam-stream"
