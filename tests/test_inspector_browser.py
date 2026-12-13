"""Opt-in real-browser regression: RUN_BROWSER_TESTS=1 python -m pytest tests/test_inspector_browser.py."""
import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from playwright.sync_api import sync_playwright

from model.codegen import pick_locator
from runner.inspector import inspect_page


class FixtureHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(b'''<form>
          <input name="email" placeholder="Email Address" data-qa="login-email">
          <input name="email" placeholder="Email Address" data-qa="signup-email">
          <input name="email" placeholder="Email Address" data-test="backup-email">
          <input name="email" placeholder="Email Address" data-cy="other-email">
          <input type="submit" name="submit" value="Send">
        </form><a href="/one">View Product</a><a href="/two">View Product</a>''')

    def log_message(self, *args):
        pass


@unittest.skipUnless(os.environ.get("RUN_BROWSER_TESTS") == "1", "requires installed Chromium")
class InspectorBrowserTests(unittest.TestCase):
    def test_duplicate_fields_have_unique_working_locators_and_submit_is_button(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), FixtureHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        origin = f"http://127.0.0.1:{server.server_port}"
        try:
            with patch("runner.inspector._allowed_origins", return_value=[origin]):
                with inspect_page(origin) as snapshot:
                    fields = [e for e in snapshot["elements"] if e["attributes"].get("name") == "email"]
                    self.assertEqual(len(fields), 4)
                    locators = [pick_locator(e) for e in fields]
                    self.assertTrue(all(c and c["strategy"] == "css" for c in locators))
                    self.assertEqual(len({c["value"] for c in locators}), 4)
                    submit = next(e for e in snapshot["elements"] if e["attributes"].get("name") == "submit")
                    self.assertEqual(submit["role"], "button")
                    links = [e for e in snapshot["elements"] if e["tag"] == "a"]
                    self.assertEqual([pick_locator(e)["value"] for e in links],
                                     ['a[href="/one"]', 'a[href="/two"]'])
            # Prove the emitted selectors operate on the intended fields independently.
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=False)
                try:
                    page = browser.new_page()
                    page.goto(origin)
                    for i, candidate in enumerate(locators):
                        page.locator(candidate["value"]).fill(f"field-{i}")
                    self.assertEqual(page.locator('input[name="email"]').evaluate_all(
                        "els => els.map(e => e.value)"), [f"field-{i}" for i in range(4)])
                finally:
                    browser.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
