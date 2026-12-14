"""Real Chromium UI checks with explicitly simulated execution API responses.

RUN_BROWSER_TESTS=1 python -m pytest tests/test_execution_ui.py -q
No generated tests are executed by these fixtures.
"""
import json
import os
import threading
import unittest
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from app.schemas import RunList, RunRequest, TestRun as RunSchema


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@unittest.skipUnless(os.environ.get("RUN_BROWSER_TESTS") == "1", "requires installed Chromium")
class ExecutionUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parents[1]
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), partial(QuietHandler, directory=str(root)))
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = f"http://127.0.0.1:{cls.server.server_port}/web/index.html#execution-panel"
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch(headless=False)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def setUp(self):
        self.context = self.browser.new_context(viewport={"width": 1280, "height": 900})
        self.page = self.context.new_page()
        self.errors = []
        self.page.on("pageerror", lambda error: self.errors.append(str(error)))
        self.code = {"codeId": "code-check", "version": 1, "status": "approved", "source": "# reviewed",
                     "validation": {"ok": True, "syntaxOk": True, "locatorReport": []}, "inspectionId": "inspection-check"}
        self.runs = []
        self.posts = []
        self.mode = "normal"
        self.polls = 0
        self.page.route("**/api/**", self.route)
        self.page.goto(self.url)

    def tearDown(self):
        self.context.close()
        self.assertEqual(self.errors, [])

    def result(self, status="failed"):
        return RunSchema(runId="run-check", codeId=self.code["codeId"], codeVersion=self.code["version"],
                         status=status, durationMs=1234, tests=[{
                             "testId": "TC-1", "title": "<img src=x onerror=alert(1)>",
                             "status": "failed", "error": "Expected welcome, found error", "durationMs": 1234}],
                         artifacts=[{"artifactId": "shot-1", "name": "Failure screenshot"}]).model_dump()

    def route(self, route):
        path = route.request.url.split("/api/", 1)[1]
        method = route.request.method
        body, status = {}, 200
        if path.startswith("code/"):
            body = self.code
        elif path.startswith("versions"):
            body = {"versions": []}
        elif path.startswith("usage"):
            body = {"calls": [], "fresh": 0, "cachedCalls": 0, "byKind": {}, "byPage": []}
        elif path == "runs" and method == "POST":
            request = RunRequest.model_validate(route.request.post_data_json)
            self.posts.append(request.model_dump())
            if self.mode == "conflict":
                body, status = {"error": "Version changed"}, 409
            elif self.mode == "disconnect":
                route.abort()
                return
            else:
                body = self.result("running")
                self.runs = [body]
        elif path.startswith("runs?"):
            if self.mode == "unavailable":
                body, status = {"detail": "Not Found"}, 404
            else:
                body = RunList(runs=self.runs).model_dump()
        elif path == "runs/run-check":
            self.polls += 1
            body = self.result()
            self.runs = [body]
        else:
            body, status = {"error": "Not found"}, 404
        route.fulfill(status=status, content_type="application/json", body=json.dumps(body))

    def load(self):
        self.page.locator("#execution-code-id").fill("code-check")
        self.page.locator("#execution-refresh").click()

    def ready(self):
        self.load()
        expect(self.page.locator("#execution-consent")).to_be_enabled()

    def test_unavailable_backend_never_allows_execution(self):
        self.mode = "unavailable"
        self.load()
        expect(self.page.locator("#execution-status")).to_contain_text("Execution unavailable")
        expect(self.page.locator("#execution-run")).to_be_disabled()
        expect(self.page.locator("#execution-consent")).to_be_disabled()
        self.assertEqual(self.posts, [])

    def test_draft_and_invalid_code_cannot_run(self):
        self.code["status"] = "draft"
        self.load()
        expect(self.page.locator("#execution-status")).to_contain_text("G2")
        expect(self.page.locator("#execution-run")).to_be_disabled()
        self.code["status"] = "approved"
        self.code["validation"]["ok"] = False
        self.load()
        expect(self.page.locator("#execution-status")).to_contain_text("validation errors")
        expect(self.page.locator("#execution-consent")).to_be_disabled()

    def test_run_poll_history_evidence_and_fresh_rerun_consent(self):
        self.ready()
        expect(self.page.locator("#execution-run")).to_be_disabled()
        self.page.locator("#execution-consent").check()
        self.page.locator("#execution-run").click()
        self.page.locator("#execution-confirm").click()
        expect(self.page.locator("#execution-summary")).to_contain_text("Version 1: failed")
        expect(self.page.locator("#execution-summary")).to_contain_text("1234.0 ms")
        expect(self.page.locator("#execution-tests")).to_contain_text("<img src=x onerror=alert(1)>")
        self.assertEqual(self.page.locator("#execution-tests img").count(), 0)
        expect(self.page.locator("#execution-artifacts a")).to_have_attribute("href", "/api/runs/run-check/artifacts/shot-1")
        expect(self.page.locator("#execution-run")).to_have_text("Approve and rerun")
        expect(self.page.locator("#execution-run")).to_be_disabled()
        self.assertEqual(self.posts, [{"codeId": "code-check", "codeVersion": 1, "approved": True}])
        self.assertGreater(self.polls, 0)
        self.page.locator("#execution-feedback").click()
        expect(self.page.locator("#revise-failure")).to_have_value("Run run-check · version 1\nTC-1: <img src=x onerror=alert(1)>\nExpected welcome, found error")

    def test_stale_approval_is_refused_without_automatic_retry(self):
        self.mode = "conflict"
        self.ready()
        self.page.locator("#execution-consent").check()
        self.page.locator("#execution-run").click()
        self.page.locator("#execution-confirm").click()
        expect(self.page.locator("#execution-status")).to_contain_text("Run refused")
        expect(self.page.locator("#execution-consent")).to_be_disabled()
        self.assertEqual(len(self.posts), 1)

    def test_uncertain_post_requires_refresh(self):
        self.mode = "disconnect"
        self.ready()
        self.page.locator("#execution-consent").check()
        self.page.locator("#execution-run").click()
        self.page.locator("#execution-confirm").click()
        expect(self.page.locator("#execution-status")).to_contain_text("Refresh run history")
        expect(self.page.locator("#execution-consent")).to_be_disabled()
        self.assertEqual(len(self.posts), 1)

    def test_unsaved_editor_changes_invalidate_consent(self):
        self.ready()
        self.page.evaluate("code => document.dispatchEvent(new CustomEvent('code:state', {detail: {code, latest: 1, dirty: false, busy: false}}))", self.code)
        expect(self.page.locator("#execution-consent")).to_be_enabled()
        self.page.locator("#execution-consent").check()
        self.page.evaluate("code => document.dispatchEvent(new CustomEvent('code:state', {detail: {code, latest: 1, dirty: true, busy: false}}))", self.code)
        expect(self.page.locator("#execution-consent")).not_to_be_checked()
        expect(self.page.locator("#execution-run")).to_be_disabled()

    def test_historical_results_and_mobile_layout(self):
        self.runs = [self.result()]
        self.code["version"] = 2
        self.page.set_viewport_size({"width": 390, "height": 844})
        self.ready()
        expect(self.page.locator("#execution-summary")).to_contain_text("Historical result")
        expect(self.page.locator("#execution-feedback")).to_be_disabled()
        self.assertTrue(self.page.locator("#execution-panel").evaluate("e => e.scrollWidth <= e.clientWidth"))
        evidence = Path(__file__).resolve().parents[1] / "data" / "execution-ui"
        evidence.mkdir(parents=True, exist_ok=True)
        self.page.locator("#execution-panel").screenshot(path=str(evidence / "mobile-simulated.png"))
        self.page.set_viewport_size({"width": 1280, "height": 1000})
        self.page.locator("#execution-panel").screenshot(path=str(evidence / "desktop-simulated.png"))

    def test_changing_code_id_requires_loading_before_approval(self):
        self.ready()
        self.page.locator("#execution-consent").check()
        self.page.locator("#execution-code-id").fill("code-other")
        expect(self.page.locator("#execution-run")).to_be_disabled()
        expect(self.page.locator("#execution-consent")).not_to_be_checked()
