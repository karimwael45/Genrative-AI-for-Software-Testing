"""Start the isolated runner with a bounded timeout.

The backend never imports Playwright or runner code: it checks the URL,
starts the runner as a separate process in a restricted working directory
with a minimal environment (no API keys), and exchanges JSON over stdin/stdout.
"""
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit
import yaml

ROOT = Path(__file__).resolve().parents[1]
WORK_DIR = ROOT / "data" / "runner_work"

# Only what Python, Playwright and a visible browser need. Secrets such as
# GROQ_API_KEY are deliberately not passed to the runner.
ENV_ALLOWLIST = (
    "PATH", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "TEMP", "TMP",
    "LOCALAPPDATA", "APPDATA", "USERPROFILE", "HOME",
    "PLAYWRIGHT_BROWSERS_PATH", "DISPLAY", "XAUTHORITY", "WAYLAND_DISPLAY",
)
STDERR_TAIL = 500
SHUTDOWN_GRACE_SECONDS = 2


def load_settings() -> dict:
    return yaml.safe_load((ROOT / "config/settings.yaml").read_text())


def check_allowed_url(url: str, settings: dict) -> str:
    """Backend-side allowlist check (the runner repeats it as a second line of defense)."""
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"} or not parts.netloc or parts.username or parts.password:
        raise ValueError("A valid HTTP(S) demo URL is required")
    origin = f"{parts.scheme}://{parts.netloc}"
    if origin not in settings["allowed_origins"]:
        raise ValueError("URL origin is not in the configured allowlist")
    return url


def runner_env() -> dict:
    env = {key: os.environ[key] for key in ENV_ALLOWLIST if key in os.environ}
    env["PYTHONPATH"] = str(ROOT)
    return env


def parse_runner_output(result: subprocess.CompletedProcess) -> dict:
    try:
        payload = json.loads(result.stdout)
    except (json.JSONDecodeError, TypeError):
        payload = None
    if not isinstance(payload, dict):
        detail = (result.stderr or "").strip()[-STDERR_TAIL:]
        raise ValueError("Runner returned no valid JSON" + (f": {detail}" if detail else ""))
    if result.returncode or "error" in payload:
        raise ValueError(payload.get("error", "Runner failed"))
    return payload


def _read_response(process: subprocess.Popen, stream, timeout: float) -> bytes:
    deadline = time.monotonic() + timeout
    response = bytearray()
    while True:
        response.extend(stream.read())
        if response.endswith(b"\n"):
            return bytes(response)
        if process.poll() is not None:
            response.extend(stream.read())
            return bytes(response)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise subprocess.TimeoutExpired(process.args, timeout)
        time.sleep(min(0.05, remaining))


def _finish_worker(process: subprocess.Popen, grace: float) -> int | None:
    """Return the exit status, or None when a wedged worker had to be stopped."""
    try:
        return process.wait(timeout=grace)
    except subprocess.TimeoutExpired:
        pass

    # Stopping only the Python launcher on Windows can leave the actual interpreter,
    # Playwright's Node driver, and Chromium running. Target only this worker's tree.
    try:
        if os.name == "nt":
            taskkill = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "taskkill.exe"
            subprocess.run(
                [str(taskkill), "/PID", str(process.pid), "/T", "/F"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        else:
            os.killpg(process.pid, signal.SIGKILL)
    except (OSError, subprocess.TimeoutExpired):
        # The process may have already exited. Still reap the direct child below.
        pass
    if process.poll() is None:
        process.kill()
    process.wait(timeout=5)
    return None


def _run_worker(command: list[str], request: str, *, cwd: Path, env: dict, timeout: float) -> subprocess.CompletedProcess:
    """Read the snapshot independently of browser shutdown, then reap the worker."""
    # File-backed streams avoid Windows communicate() waiting for inherited pipes
    # after a timeout. Opening the reader separately gives it its own file position.
    with tempfile.TemporaryDirectory(prefix="inspection-", dir=cwd) as directory:
        stdout_path = Path(directory) / "response.json"
        with (
            tempfile.TemporaryFile(dir=directory) as stdin,
            tempfile.TemporaryFile(dir=directory) as stderr,
            stdout_path.open("wb") as stdout,
            stdout_path.open("rb") as reader,
        ):
            stdin.write(request.encode("utf-8"))
            stdin.seek(0)
            process = subprocess.Popen(
                command, stdin=stdin, stdout=stdout, stderr=stderr, cwd=cwd, env=env,
                start_new_session=os.name != "nt",
            )
            response = None
            try:
                response = _read_response(process, reader, timeout)
            finally:
                exit_code = _finish_worker(process, SHUTDOWN_GRACE_SECONDS if response is not None else 0)
            stderr_size = stderr.seek(0, os.SEEK_END)
            stderr.seek(max(0, stderr_size - STDERR_TAIL))
            return subprocess.CompletedProcess(
                command, 0 if exit_code is None else exit_code,
                response.decode("utf-8", errors="replace"), stderr.read().decode("utf-8", errors="replace"),
            )


def run_inspection(url: str, scope: dict | None = None) -> dict:
    settings = load_settings()
    check_allowed_url(url, settings)
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    result = _run_worker(
        [sys.executable, "-m", "runner.runner_main"], json.dumps({"url": url, "scope": scope}),
        cwd=WORK_DIR, env=runner_env(), timeout=settings["runner_timeout_seconds"],
    )
    payload = parse_runner_output(result)
    if len(payload.get("elements", [])) > settings["max_elements"]:
        raise ValueError("Inspection exceeds the configured element limit")
    return payload


def run_approved(source: str, settings: dict) -> dict:
    """Run a single G3 snapshot in a fresh private directory."""
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=WORK_DIR) as folder:
        env = runner_env()
        env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
        request = {"source": source, "allowed_origins": settings["allowed_origins"]}
        result = _run_worker(
            [sys.executable, "-m", "runner.execute"], json.dumps(request),
            cwd=Path(folder), env=env, timeout=settings["runner_timeout_seconds"],
        )
        return parse_runner_output(result)
