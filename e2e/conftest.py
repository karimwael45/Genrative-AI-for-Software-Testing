"""UI end-to-end tests: a visible Chromium clicks through the real web page.

Run (from the repo root, with the project venv):
    $env:RUN_E2E = "1"; python -m pytest e2e -v
Skipped in the normal `python -m pytest` run, because they need a desktop,
port 8000 free and about 5 minutes.

What the fixtures start (all stopped at the end):
- the demo site on http://localhost:8000/login.html (the only allowed origin);
  `site.show("v2a")` swaps the page version between scans;
- fake Groq + Ollama servers on port 9100 (no real model, no API key needed);
- one real app server per model mode, each with its own scratch database.
Set E2E_SLOWMO (ms, default 120) to slow the clicks down when watching.
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

collect_ignore_glob = [] if os.environ.get("RUN_E2E") == "1" else ["test_*.py"]

E2E = Path(__file__).resolve().parent
ROOT = E2E.parent
PY = sys.executable
FAKE_PORT = 9100
SITE_URL = "http://localhost:8000/login.html"

# mode -> (port, GROQ_API_KEY, OLLAMA_BASE_URL, extra model config)
LIVE_OLLAMA = f"http://127.0.0.1:{FAKE_PORT}"
DEAD_OLLAMA = "http://127.0.0.1:9199"
MODES = {
    "good": (5101, "good", LIVE_OLLAMA, {}),
    "clarify": (5102, "clarify", LIVE_OLLAMA, {}),
    "ungrounded": (5103, "ungrounded", LIVE_OLLAMA, {}),
    "bad_key": (5104, "bad", LIVE_OLLAMA, {}),
    "rate_limit": (5105, "limit", LIVE_OLLAMA, {}),
    "missing_key": (5106, "", LIVE_OLLAMA, {}),
    "timeout": (5107, "slow", LIVE_OLLAMA, {}),
    "garbage": (5108, "garbage", LIVE_OLLAMA, {}),
    "bad_shape": (5109, "shape", LIVE_OLLAMA, {}),
    "mock_last": (5110, "bad", DEAD_OLLAMA, {}),
    "no_fallback": (5111, "bad", LIVE_OLLAMA, {"fallbacks": []}),
}


def wait_port(port, proc=None, timeout=40):
    end = time.time() + timeout
    while time.time() < end:
        if proc is not None and proc.poll() is not None:
            raise RuntimeError(f"server for port {port} exited early")
        with socket.socket() as sock:
            if sock.connect_ex(("127.0.0.1", port)) == 0:
                return
        time.sleep(0.2)
    raise RuntimeError(f"port {port} did not open")


def port_free(port):
    with socket.socket() as sock:
        return sock.connect_ex(("127.0.0.1", port)) != 0


class Processes:
    def __init__(self, logs):
        self.procs, self.logs = [], logs

    def start(self, name, args, port, env=None, cwd=None):
        if not port_free(port):
            raise RuntimeError(f"port {port} is busy; stop whatever uses it first")
        log = open(self.logs / f"{name}.log", "w")
        proc = subprocess.Popen(args, cwd=cwd or ROOT, env={**os.environ, **(env or {})},
                                stdout=log, stderr=subprocess.STDOUT)
        self.procs.append((proc, log))
        wait_port(port, proc)
        return proc

    def stop(self):
        for proc, log in self.procs:
            proc.terminate()
            try:
                proc.wait(10)
            except subprocess.TimeoutExpired:
                proc.kill()
            log.close()


@pytest.fixture(scope="session")
def scratch(tmp_path_factory):
    return tmp_path_factory.mktemp("e2e")


@pytest.fixture(scope="session")
def procs(scratch):
    logs = scratch / "logs"
    logs.mkdir()
    p = Processes(logs)
    yield p
    p.stop()


class Site:
    """The demo site. show(version) copies site/<version>.html to login.html."""

    def __init__(self, folder):
        self.folder = folder
        self.url = SITE_URL

    def show(self, version):
        shutil.copy(E2E / "site" / f"{version}.html", self.folder / "login.html")


@pytest.fixture(scope="session")
def site(scratch, procs):
    folder = scratch / "site"
    folder.mkdir()
    s = Site(folder)
    s.show("v1")
    procs.start("site", [PY, "-m", "http.server", "8000"], 8000, cwd=folder)
    return s


@pytest.fixture(scope="session")
def fake_models(procs):
    procs.start("fake_models", [PY, str(E2E / "servers" / "fake_providers.py"), str(FAKE_PORT)], FAKE_PORT)


class App:
    def __init__(self, mode, port, dbdir):
        self.mode, self.port, self.dbdir = mode, port, dbdir
        self.base = f"http://127.0.0.1:{port}"

    def api(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, method=method, data=data,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                return resp.status, json.load(resp)
        except urllib.error.HTTPError as exc:
            return exc.code, json.load(exc)

    def storage(self):
        """The app's storage module pointed at THIS server's scratch database."""
        sys.path.insert(0, str(ROOT))
        from app import storage
        storage.DATA_DIR = self.dbdir
        return storage


@pytest.fixture(scope="session")
def app_server(scratch, procs, site, fake_models):
    started = {}

    def get(mode="good"):
        if mode not in started:
            port, key, ollama, cfg = MODES[mode]
            dbdir = scratch / f"db_{mode}"
            model_cfg = {"timeout_seconds": 2,
                         "providers": {"groq": {"base_url": f"http://127.0.0.1:{FAKE_PORT}"}}, **cfg}
            env = {"PORT": str(port), "DBDIR": str(dbdir), "CFG": json.dumps(model_cfg),
                   "GROQ_API_KEY": key, "OLLAMA_BASE_URL": ollama, "PYTHONUNBUFFERED": "1"}
            procs.start(f"app_{mode}", [PY, str(E2E / "servers" / "serve_app.py")], port, env=env)
            started[mode] = App(mode, port, dbdir)
        return started[mode]

    return get


@pytest.fixture(scope="session")
def browser():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        b = pw.chromium.launch(headless=False, slow_mo=int(os.environ.get("E2E_SLOWMO", "120")))
        yield b
        b.close()


@pytest.fixture
def page(browser):
    context = browser.new_context(viewport={"width": 1400, "height": 1000})
    pg = context.new_page()
    pg.set_default_timeout(60_000)
    errors = []
    pg.on("pageerror", lambda exc: errors.append(str(exc)))
    yield pg
    context.close()
    assert not errors, f"JavaScript errors on the page: {errors}"
