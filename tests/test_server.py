import http.client
import json
from pathlib import Path
import sys
import threading
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from camera_server import CameraServer, FrameBuffer

JPEG = (Path(__file__).resolve().parents[1] / "demo" / "0.jpg").read_bytes()


class CameraServiceTests(unittest.TestCase):
    def setUp(self):
        self.output = FrameBuffer()
        self.server = CameraServer(("127.0.0.1", 0), self.output, demo=True, max_viewers=2)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.clients = []

    def tearDown(self):
        self.output.close()
        for connection in self.clients:
            connection.close()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def get(self, path):
        connection = http.client.HTTPConnection(*self.server.server_address, timeout=3)
        self.clients.append(connection)
        connection.request("GET", path)
        return connection.getresponse()

    def read_frame(self, response):
        self.assertEqual(response.readline(), b"--frame\r\n")
        self.assertEqual(response.readline(), b"Content-Type: image/jpeg\r\n")
        length = int(response.readline().split(b": ")[1])
        self.assertEqual(response.readline(), b"\r\n")
        frame = response.read(length)
        self.assertEqual(response.read(2), b"\r\n")
        return frame

    def test_unavailable_camera_is_not_reported_as_live(self):
        response = self.get("/api/status")
        self.assertEqual(response.status, 503)
        self.assertFalse(json.load(response)["healthy"])
        response = self.get("/stream.mjpg")
        self.assertEqual(response.status, 503)
        response.read()

    def test_health_distinguishes_fresh_and_stalled_capture(self):
        self.output.write(JPEG)
        response = self.get("/api/status")
        self.assertEqual(response.status, 200)
        self.assertTrue(json.load(response)["demo"])
        self.output.updated = time.monotonic() - 12
        response = self.get("/api/status")
        self.assertEqual(response.status, 503)
        self.assertFalse(json.load(response)["healthy"])

    def test_two_viewers_receive_same_complete_jpeg_and_latest_frame(self):
        self.output.write(JPEG)
        first, second = self.get("/stream.mjpg"), self.get("/stream.mjpg")
        self.assertEqual(first.status, 200)
        self.assertIn("boundary=frame", first.getheader("Content-Type"))
        self.assertEqual(self.read_frame(first), JPEG)
        self.assertEqual(self.read_frame(second), JPEG)
        other = (Path(__file__).resolve().parents[1] / "demo" / "1.jpg").read_bytes()
        self.output.write(other)
        self.assertEqual(self.read_frame(first), other)
        self.assertEqual(self.read_frame(second), other)

    def test_viewer_limit_recovers_when_stream_closes(self):
        self.output.write(JPEG)
        first, second = self.get("/stream.mjpg"), self.get("/stream.mjpg")
        self.read_frame(first)
        self.read_frame(second)
        rejected = self.get("/stream.mjpg")
        self.assertEqual(rejected.status, 503)
        rejected.read()
        # Close the shared buffer: waiting streams must wake and release slots.
        self.output.close()
        self.assertEqual(first.read(), b"")
        self.assertEqual(second.read(), b"")
        self.assertTrue(self.server.viewers.acquire(timeout=1))
        self.assertTrue(self.server.viewers.acquire(timeout=1))
        self.server.viewers.release()
        self.server.viewers.release()

    def test_static_page_assets_and_unknown_paths(self):
        for path, content_type in (("/", "text/html"), ("/app.js", "text/javascript"), ("/style.css", "text/css")):
            with self.subTest(path=path):
                response = self.get(path)
                self.assertEqual(response.status, 200)
                self.assertIn(content_type, response.getheader("Content-Type"))
                self.assertEqual(response.getheader("Cache-Control"), "no-store")
                self.assertTrue(response.read())
        for path in ("/../camera_server.py", "/%2e%2e/camera_server.py", "/config/picam-stream"):
            response = self.get(path)
            self.assertEqual(response.status, 404)
            response.read()

    def test_closed_capture_is_unhealthy_and_unblocks_waiters(self):
        self.output.write(JPEG)
        result = []
        waiter = threading.Thread(target=lambda: result.append(self.output.next_frame(1, timeout=3)))
        waiter.start()
        self.output.close()
        waiter.join(timeout=1)
        self.assertFalse(waiter.is_alive())
        self.assertEqual(result, [None])
        self.assertEqual(self.get("/api/status").status, 503)

    def test_waiting_for_camera_has_a_timeout(self):
        start = time.monotonic()
        self.assertIsNone(self.output.next_frame(0, timeout=0.02))
        self.assertLess(time.monotonic() - start, 1)


if __name__ == "__main__":
    unittest.main()
