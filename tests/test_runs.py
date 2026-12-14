"""G3, real Chromium evidence and the G4 -> rerun handoff."""
import os
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app import runner_client, storage
from app.app import app
from test_routes_maintenance import CODE, OLD, RENAMED

BODY = {"codeId": "code-sample", "codeVersion": 1, "approved": True}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DATA_DIR", tmp_path)
    monkeypatch.setattr(runner_client, "WORK_DIR", tmp_path / "worker")
    inspection = storage.save_inspection(OLD)
    code = dict(CODE, inspectionId=inspection["inspectionId"], validation={"ok": True})
    storage.save_version("code", BODY["codeId"], code)
    return TestClient(app)


def test_gates(client):
    with patch("app.routes_runs.run_approved") as worker:
        for consent in [False, 1, None, "true"]:
            assert client.post("/api/runs", json=dict(BODY, approved=consent)).status_code == 422
        original = client.get("/api/code/code-sample").json()
        for changes in [{"status": "draft"}, {"validation": {"ok": False}},
                        {"locatorsUsed": []}, {"source": CODE["source"].replace("#email", "#other")}]:
            version = storage.save_version("code", BODY["codeId"], {**original, **changes},
                                           stamp_version=True)["version"]
            assert client.post("/api/runs", json=dict(BODY, codeVersion=version)).status_code == 409
        worker.assert_not_called()


def test_feedback_replay_and_approved_repair(client):
    with patch("app.routes_runs.run_approved", side_effect=subprocess.TimeoutExpired("worker", 1)) as worker:
        initial = client.post("/api/runs", json=BODY)
        assert initial.status_code == 202, initial.text
        url = "/api/runs/" + initial.json()["runId"]
        assert client.get(url).json()["error"] == "Execution timed out"
        assert client.post("/api/runs", json=BODY).status_code == 409
        assert client.post(url + "/feedback", json={"feedback": " "}).status_code == 422
        assert client.post(url + "/feedback", json={"feedback": "Check ID"}).status_code == 200
        assert client.get(url).json()["feedback"] == "Check ID"
        code = client.get("/api/code/code-sample").json()
        with patch("app.routes_maintenance.run_inspection", return_value=RENAMED):
            scan = client.post("/api/rescan", json={"inspectionId": code["inspectionId"],
                                                   "codeId": code["codeId"]}).json()
        repair = scan["repairs"][0]["repairId"]
        approved = client.post(f"/api/repairs/{repair}/approve")
        assert approved.json()["appliedCodeStatus"] == "approved", approved.text
        assert client.post(url + "/rerun", json=BODY).status_code == 409
        rerun = client.post(url + "/rerun", json=dict(BODY, codeVersion=2))
        assert rerun.status_code == 202
        latest = client.get("/api/code/code-sample").json()
        assert "#user-email" in latest["source"]
        assert [call.args[0] for call in worker.call_args_list] == [code["source"], latest["source"]]
        history = client.get("/api/runs?codeId=code-sample").json()["runs"]
        assert [r["codeVersion"] for r in history] == [2, 1]


@pytest.mark.skipif(os.getenv("RUN_BROWSER_TESTS") != "1", reason="requires Chromium")
def test_browser_evidence_and_network(client, monkeypatch):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append(self.path)
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(f'<title>Demo</title><img src="http://localhost:{server.server_port}/blocked">'.encode())

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        origin = f"http://127.0.0.1:{server.server_port}"
        inspection = storage.save_inspection({"sourceUrl": origin, "elements": []})
        source = f'''BASE_URL = "{origin}"
LOCATORS = {{}}
def test_title(page):
    """TC-1: Page title"""
    page.goto(BASE_URL)
    assert page.title() == "Demo"

def test_wrong_title(page):
    page.goto(BASE_URL)
    assert page.title() == "Wrong"
'''
        storage.save_version("code", "browser", dict(status="approved", source=source,
                             validation={"ok": True}, inspectionId=inspection["inspectionId"], locatorsUsed=[]))
        settings = dict(allowed_origins=[origin], runner_timeout_seconds=25)
        monkeypatch.setenv("GROQ_API_KEY", "private")
        assert "GROQ_API_KEY" not in runner_client.runner_env()
        with patch("app.routes_runs.load_settings", return_value=settings):
            response = client.post("/api/runs", json=dict(BODY, codeId="browser"))
        server.shutdown()
    assert response.status_code == 202, response.text
    url = "/api/runs/" + response.json()["runId"]
    result = client.get(url).json()
    assert result["status"] == "failed", result
    assert [t["status"] for t in result["tests"]] == ["passed", "failed"]
    assert result["tests"][0]["testId"] == "TC-1"
    assert "Wrong" in result["tests"][1]["error"]
    assert requests.count("/") == 2 and "/blocked" not in requests
    assert len(result["artifacts"]) == 2
    assert client.get(url + "/artifacts/shot-2").content.startswith(b"\x89PNG")
    assert client.get("/api/runs/other/artifacts/shot-2").status_code == 404
    assert not list(runner_client.WORK_DIR.iterdir())
