"""Fake Groq (OpenAI-style) and Ollama endpoints for the UI end-to-end tests.

Behaviour is chosen by the Groq Bearer key: good, bad (401), limit (429), slow,
garbage (non-JSON text), shape (unexpected JSON), clarify, ungrounded.
Ollama always answers well. Usage: python fake_providers.py [port]
"""
import json, re, sys, time
from http.server import BaseHTTPRequestHandler, HTTPServer

def section(user, start, end):
    """The part of the prompt between two markers (empty when the first is absent)."""
    a = user.find(start)
    if a == -1:
        return ""
    b = user.find(end, a)
    return user[a:b if b != -1 else len(user)]


def allowed_ids(user):
    m = re.search(r'"allowedElementIds": (\[.*?\])', user)
    return json.loads(m.group(1)) if m else []


def assist_reply(user, mode):
    m = re.search(r'"selectedElementIds": (\[.*?\])', user)
    ids = json.loads(m.group(1)) if m else []
    if mode == "ungrounded":
        ids = ["el-99"]
    return {"summary": f"Fake model summary for {len(ids)} element(s).",
            "observations": [{"elementId": i, "note": "fake observation"} for i in ids],
            "nextAction": {"description": "Fake next step.", "elementIds": ids[:1]},
            "clarification": "What should happen after a valid email is entered?" if mode == "clarify" and 'TESTER ANSWER TO YOUR PREVIOUS' not in user else None,
            "assumptions": []}


def codegen_reply(user, mode):
    """Assertions for each approved test case (slice B asks only for assertions, never code)."""
    target = (allowed_ids(user) or ["el-1"])[0]
    cases = re.findall(r'"id": "([^"]+)"', section(user, "APPROVED TEST CASES", "OBSERVED PAGE DATA"))
    checks = [{"kind": "visible", "elementId": target}, {"kind": "text_visible", "text": "Welcome"}]
    if mode == "ungrounded":  # one invented element: the assistant must drop it and warn
        checks = [{"kind": "visible", "elementId": "el-99"}] + checks
    return {"assertions": {case: list(checks) for case in cases}, "unassertable": {}}


def revise_reply(user, mode):
    """Add one check to the first test, keeping the ones already there."""
    block = section(user, "CURRENT TESTS:", "OBSERVED PAGE DATA")
    try:
        tests = json.loads(block[block.index("["):block.rindex("]") + 1])
    except (ValueError, json.JSONDecodeError):
        return {"tests": {}, "notes": ["fake model could not read the current tests"]}
    extra = {"kind": "enabled", "elementId": (allowed_ids(user) or ["el-1"])[-1]}
    first = tests[0]
    assertions = [a for a in first["assertions"] if a != extra] + [extra]
    return {"tests": {first["id"]: {"steps": first["steps"], "assertions": assertions}},
            "notes": ["fake revision: added an enabled check"], "unclear": {}}


def reply_for(user, mode):
    if "TESTER FEEDBACK:" in user:
        return json.dumps(revise_reply(user, mode))
    if "APPROVED TEST CASES" in user:
        return json.dumps(codegen_reply(user, mode))
    return json.dumps(assist_reply(user, mode))

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def _send(self, code, obj=None, raw=None):
        data = raw if raw is not None else json.dumps(obj).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        user = payload["messages"][-1]["content"]
        if self.path.endswith("/chat/completions"):  # Groq
            key = self.headers.get("Authorization", "").replace("Bearer ", "")
            if key == "bad": return self._send(401, {"error": "invalid api key"})
            if key == "limit": return self._send(429, {"error": "rate limit"})
            if key == "slow": time.sleep(4)
            if key == "garbage": return self._send(200, {"choices": [{"message": {"content": "not json at all"}}], "usage": {"prompt_tokens": 10, "completion_tokens": 3}})
            if key == "shape": return self._send(200, {"unexpected": True})
            mode = key if key in ("clarify", "ungrounded") else "good"
            return self._send(200, {"model": "fake-groq-model", "choices": [{"message": {"content": reply_for(user, mode)}}],
                                    "usage": {"prompt_tokens": 321, "completion_tokens": 45}})
        if self.path == "/api/chat":  # Ollama
            return self._send(200, {"model": "fake-ollama", "message": {"content": reply_for(user, "good")}, "prompt_eval_count": 200, "eval_count": 30})
        self._send(404, {"error": "nope"})

from http.server import ThreadingHTTPServer
ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1]) if len(sys.argv) > 1 else 9100), H).serve_forever()
