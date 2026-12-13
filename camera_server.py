#!/usr/bin/env python3
"""Small, shared MJPEG camera server for Raspberry Pi OS Trixie."""

import argparse
import io
import json
import logging
import os
from pathlib import Path
import signal
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
LOG = logging.getLogger("picam-stream")
STALE_SECONDS = 10


class FrameBuffer(io.BufferedIOBase):
    """Keep only the newest JPEG; slow clients never build a frame queue."""

    def __init__(self):
        super().__init__()
        self.condition = threading.Condition()
        self.frame = None
        self.sequence = 0
        self.updated = time.monotonic()

    def writable(self):
        return True

    def write(self, frame):
        with self.condition:
            if self.closed:
                return len(frame)
            self.frame = bytes(frame)
            self.sequence += 1
            self.updated = time.monotonic()
            self.condition.notify_all()
        return len(frame)

    def next_frame(self, previous, timeout=3):
        with self.condition:
            ready = self.condition.wait_for(
                lambda: self.closed or self.sequence != previous, timeout
            )
            if not ready or self.closed:
                return None
            return self.sequence, self.frame

    def status(self):
        with self.condition:
            age = time.monotonic() - self.updated
            return {
                "healthy": not self.closed and self.frame is not None and age < STALE_SECONDS,
                "frame_age_seconds": round(age, 2),
            }

    def close(self):
        with self.condition:
            super().close()
            self.condition.notify_all()


class DemoCamera:
    def __init__(self, output, fps):
        self.output = output
        self.fps = fps
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)

    def start(self):
        self.thread.start()

    def run(self):
        frames = [(ROOT / "demo" / f"{i}.jpg").read_bytes() for i in range(2)]
        index = 0
        while not self.stop_event.is_set():
            self.output.write(frames[index % 2])
            index += 1
            self.stop_event.wait(1 / self.fps)

    def close(self):
        self.stop_event.set()
        self.thread.join(timeout=3)


class PiCamera:
    def __init__(self, output, width, height, fps, quality, camera_index):
        # Import lazily so demo mode and HTTP tests work on any computer.
        from picamera2 import Picamera2
        from picamera2.encoders import JpegEncoder
        from picamera2.outputs import FileOutput

        self.camera = Picamera2(camera_num=camera_index)
        try:
            self.camera.configure(self.camera.create_video_configuration(
                main={"size": (width, height), "format": "RGB888"},
                controls={"FrameRate": fps},
                buffer_count=4,
            ))
            self.encoder = JpegEncoder(num_threads=2, q=quality)
            self.output = FileOutput(output)
        except Exception:
            self.camera.close()
            raise

    def start(self):
        self.camera.start_recording(self.encoder, self.output)

    def close(self):
        try:
            self.camera.stop_recording()
        finally:
            self.camera.close()


class CameraServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, output, demo=False, max_viewers=8):
        self.output = output
        self.demo = demo
        self.viewers = threading.BoundedSemaphore(max_viewers)
        super().__init__(address, CameraHandler)

    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(10)
        return connection, address


class CameraHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        # Each health poll should not write to the SD card.
        LOG.debug("%s: " + format, self.client_address[0], *args)

    def reply(self, status, body, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        try:
            self.handle_get()
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass

    def handle_get(self):
        path = urlsplit(self.path).path
        if path == "/api/status":
            status = self.server.output.status()
            status["demo"] = self.server.demo
            self.reply(200 if status["healthy"] else 503,
                       json.dumps(status).encode(), "application/json")
        elif path == "/stream.mjpg":
            self.stream()
        elif path == "/favicon.ico":
            self.reply(204, b"", "image/x-icon")
        elif path in ("/", "/app.js", "/style.css"):
            name, mime = {
                "/": ("index.html", "text/html; charset=utf-8"),
                "/app.js": ("app.js", "text/javascript; charset=utf-8"),
                "/style.css": ("style.css", "text/css; charset=utf-8"),
            }[path]
            self.reply(200, (ROOT / "web" / name).read_bytes(), mime)
        else:
            self.reply(404, b"Not found\n", "text/plain")

    def stream(self):
        if not self.server.output.status()["healthy"]:
            self.reply(503, b"Camera is unavailable\n", "text/plain")
            return
        if not self.server.viewers.acquire(blocking=False):
            self.reply(503, b"Too many viewers. Try again shortly.\n", "text/plain")
            return
        try:
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Connection", "close")
            self.end_headers()
            sequence = -1
            while True:
                item = self.server.output.next_frame(sequence)
                if item is None:
                    break
                sequence, frame = item
                self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                                 + str(len(frame)).encode() + b"\r\n\r\n" + frame + b"\r\n")
                self.wfile.flush()
        finally:
            self.close_connection = True
            self.server.viewers.release()


def arguments(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default=os.getenv("HOST", "0.0.0.0"))
    parser.add_argument("--port", type=int, default=int(os.getenv("PORT", "8080")))
    parser.add_argument("--width", type=int, default=int(os.getenv("WIDTH", "640")))
    parser.add_argument("--height", type=int, default=int(os.getenv("HEIGHT", "480")))
    parser.add_argument("--fps", type=int, default=int(os.getenv("FPS", "10")))
    parser.add_argument("--quality", type=int, default=int(os.getenv("QUALITY", "75")))
    parser.add_argument("--camera", type=int, default=int(os.getenv("CAMERA", "0")))
    parser.add_argument("--max-viewers", type=int, default=int(os.getenv("MAX_VIEWERS", "8")))
    parser.add_argument("--demo", action="store_true", help="Use bundled test images, without camera hardware")
    args = parser.parse_args(argv)
    if not (1 <= args.port <= 65535 and 1 <= args.fps <= 60
            and 1 <= args.quality <= 95 and 1 <= args.max_viewers <= 32
            and 16 <= args.width <= 4056 and 16 <= args.height <= 3040 and args.camera >= 0):
        parser.error("Invalid port, size, fps, quality, camera index, or viewer limit")
    return args


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    args = arguments()
    output = FrameBuffer()
    camera = server = worker = None
    stopping = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stopping.set())
    try:
        camera = (DemoCamera(output, args.fps) if args.demo else
                  PiCamera(output, args.width, args.height, args.fps, args.quality, args.camera))
        camera.start()
        server = CameraServer((args.host, args.port), output, args.demo, args.max_viewers)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        LOG.info("Listening on http://%s:%s%s", args.host, args.port, " (DEMO)" if args.demo else "")
        while not stopping.wait(0.5):
            if not worker.is_alive():
                raise RuntimeError("HTTP server stopped unexpectedly")
            if time.monotonic() - output.updated > STALE_SECONDS:
                raise RuntimeError("Camera stopped producing frames; restarting service")
    except Exception:
        LOG.exception("Camera service failed. Check the ribbon cable and run rpicam-hello --list-cameras")
        return 1
    finally:
        output.close()
        if worker is not None:
            server.shutdown()
            worker.join(timeout=3)
        if server is not None:
            server.server_close()
        if camera is not None:
            try:
                camera.close()
            except Exception:
                LOG.exception("Could not cleanly close camera")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
