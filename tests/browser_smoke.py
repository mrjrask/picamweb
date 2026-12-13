"""Real browser smoke test against the dependency-free demo camera."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import urllib.request

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def demo_server():
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    process = subprocess.Popen([
        sys.executable, str(ROOT / "camera_server.py"), "--demo",
        "--host", "127.0.0.1", "--port", str(port),
    ], cwd=ROOT)
    url = f"http://127.0.0.1:{port}"
    try:
        for _ in range(100):
            if process.poll() is not None:
                raise RuntimeError("Demo server exited before becoming ready")
            try:
                with urllib.request.urlopen(url + "/api/status", timeout=1) as response:
                    if json.load(response)["healthy"]:
                        break
            except OSError:
                pass
            time.sleep(0.1)
        else:
            raise TimeoutError("Demo server did not become ready")
        yield url
    finally:
        process.terminate()
        try:
            process.wait(timeout=8)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def main():
    artifacts = ROOT / "artifacts"
    artifacts.mkdir(exist_ok=True)
    with demo_server() as url, sync_playwright() as playwright:
        launch = {"headless": True}
        if os.getenv("CHROMIUM_PATH"):
            launch["executable_path"] = os.environ["CHROMIUM_PATH"]
        browser = playwright.chromium.launch(**launch)
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 1000})
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(url, wait_until="domcontentloaded")
            page.wait_for_function("() => document.querySelector('#video').naturalWidth === 640 && document.querySelector('#placeholder').hidden")
            assert page.locator("#status-text").inner_text() == "Demo"
            assert page.locator("#angle").inner_text() == "0°"

            right = page.get_by_role("button", name="Rotate video right 90 degrees")
            left = page.get_by_role("button", name="Rotate video left 90 degrees")
            for angle in (90, 180, 270, 0, 90):
                right.click()
                assert page.locator("#angle").inner_text() == f"{angle}°"
                assert f"rotate({angle}deg)" in page.locator("#video").get_attribute("style")
            page.reload(wait_until="domcontentloaded")
            page.wait_for_function("() => document.querySelector('#video').naturalWidth === 640")
            assert page.locator("#angle").inner_text() == "90°"
            left.click()
            assert page.locator("#angle").inner_text() == "0°"
            left.click()
            assert page.locator("#angle").inner_text() == "270°"
            page.get_by_role("button", name="Reset", exact=True).click()
            assert page.locator("#angle").inner_text() == "0°"
            page.wait_for_function("() => document.querySelector('#placeholder').hidden")
            page.screenshot(path=str(artifacts / "desktop.png"), full_page=True)

            page.set_viewport_size({"width": 375, "height": 812})
            right.click()
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
            page.screenshot(path=str(artifacts / "mobile.png"), full_page=True)

            # Viewers in a separate browser context have their own orientation.
            independent = browser.new_page()
            independent.goto(url, wait_until="domcontentloaded")
            assert independent.locator("#angle").inner_text() == "0°"
            independent.close()

            page.route("**/api/status", lambda route: route.abort())
            page.wait_for_function("() => document.querySelector('#status-text').textContent === 'Reconnecting'")
            assert page.locator("#placeholder").is_visible()
            page.unroute("**/api/status")
            page.wait_for_function("() => document.querySelector('#status-text').textContent === 'Demo' && document.querySelector('#placeholder').hidden")
            assert not errors, errors
            print("Browser checks passed: JPEG video, rotation, reset, persistence, independent viewers, mobile layout, and reconnect.")
        finally:
            browser.close()


if __name__ == "__main__":
    main()
