"""Private JSON worker. Only the backend selects and supplies approved source."""
import base64
import contextlib
import json
import os
import sys
import time
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import pytest
from playwright.sync_api import sync_playwright, Error


class Execution:
    def __init__(self, browser, allowed):
        self.browser = browser
        self.allowed = set(allowed)
        self.results = {}
        self.images = {}
        self.artifacts = []

    def permitted(self, url):
        parts = urlsplit(url)
        return (parts.scheme in ("http", "https") and parts.username is None
                and f"{parts.scheme}://{parts.netloc}" in self.allowed)

    def route(self, route):
        url = route.request.url
        if not self.permitted(url):
            return route.abort("blockedbyclient")
        # Chromium can follow redirects without calling page.route again.
        try:
            response = route.fetch(max_redirects=0)
            try:
                location = response.headers.get("location")
                if 300 <= response.status < 400 and location:
                    if not self.permitted(urljoin(url, location)):
                        return route.abort("blockedbyclient")
                route.fulfill(response=response)
            finally:
                response.dispose()
        except Error:
            route.abort()

    @pytest.fixture
    def page(self, request):
        with self.browser.new_context(service_workers="block") as context:
            context.route("**/*", self.route)
            context.route_web_socket("**/*", lambda ws: ws.close())
            page = context.new_page()
            page.route("**/*", self.route)
            page.set_default_timeout(5000)
            yield page
            key = f"shot-{len(self.images) + 1}"
            image = page.screenshot(timeout=3000)
            self.images[key] = base64.b64encode(image).decode()
            self.artifacts.append({"artifactId": key, "name": request.node.name + ".png"})

    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_makereport(self, item, call):
        report = (yield).get_result()
        label = (item.obj.__doc__ or item.name).strip().splitlines()[0]
        case, _, title = label.partition(": ")
        result = self.results.setdefault(item.nodeid, {
            "testId": case if title else item.name, "title": title or label,
            "status": "passed", "durationMs": 0, "error": None,
        })
        result["durationMs"] += round(report.duration * 1000, 2)
        if report.failed or report.skipped:
            if report.failed:
                result["status"] = "failed" if report.when == "call" else "error"
            elif result["status"] == "passed":
                result["status"] = "skipped"
            result["error"] = (result["error"] or "") + report.longreprtext[-4000:]


def execute(request):
    Path("test_approved.py").write_bytes(request["source"].encode("utf-8"))
    headless = sys.platform.startswith("linux") and not os.getenv("DISPLAY")
    with sync_playwright() as driver:
        browser = driver.chromium.launch(headless=headless)
        plugin = Execution(browser, request["allowed_origins"])
        start = time.monotonic()
        with contextlib.redirect_stdout(sys.stderr):
            rc = pytest.main(["-q", "--noconftest", "-p", "no:cacheprovider",
                              "--tb=short", "test_approved.py"], plugins=[plugin])
        duration = round((time.monotonic() - start) * 1000, 2)
        browser.close()
    tests = list(plugin.results.values())
    statuses = {t["status"] for t in tests}
    if rc not in (0, 1) or not tests:
        raise ValueError(f"pytest could not run the module (exit {int(rc)})")
    status = "error" if "error" in statuses else "failed" if rc or "failed" in statuses else "passed"
    if statuses == {"skipped"}:
        status = "error"
    return dict(status=status, tests=tests, durationMs=duration, artifacts=plugin.artifacts,
                images=plugin.images, message="All tests skipped" if statuses == {"skipped"} else None)


if __name__ == "__main__":
    try:
        print(json.dumps(execute(json.load(sys.stdin))), flush=True)
    except Exception as exc:
        print(json.dumps({"error": str(exc)[-2500:]}), flush=True)
        sys.exit(1)
