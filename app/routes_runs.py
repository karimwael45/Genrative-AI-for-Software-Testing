"""G3 admission, execution and evidence for an immutable code snapshot."""
import base64
import json
import logging
import subprocess
import time
from uuid import uuid4

from fastapi import APIRouter, BackgroundTasks, Header, Response
from fastapi.responses import JSONResponse

from app import storage
from app.runner_client import check_allowed_url, load_settings, run_approved
from app.schemas import PlanId, RunFeedback, RunList, RunRequest, TestRun
from model.code_validation import locator_table, validate_code

router = APIRouter(prefix="/api/runs")


def error(message, status=409):
    return JSONResponse({"error": message}, status_code=status)


def expire(db):
    # Recover abandoned runs after a backend restart.
    db.execute("""UPDATE runs SET expires=NULL, payload=json_set(payload,
        '$.status','error','$.finishedAt',?,'$.error','Execution interrupted')
        WHERE expires IS NOT NULL AND expires < ?""", (storage.now(), time.time()))


def lookup(db, run_id):
    row = db.execute("SELECT payload FROM runs WHERE id=?", (run_id,)).fetchone()
    return TestRun.model_validate_json(row[0]) if row else None


def finish(run, code, settings):
    images = {}
    try:
        result = run_approved(code["source"], settings)
        result["tests"].extend(
            dict(testId=item["id"], title=item["reason"], status="skipped")
            for item in (code.get("spec") or {}).get("skipped", [])
        )
        completed = TestRun(**{
            **run.model_dump(), "status": result["status"], "tests": result["tests"],
            "durationMs": result["durationMs"], "artifacts": result["artifacts"],
            "error": result.get("message"),
        })
        images = {a.artifactId: base64.b64decode(result["images"][a.artifactId], validate=True)
                  for a in completed.artifacts}
        run = completed
    except subprocess.TimeoutExpired:
        run.status, run.error = "error", "Execution timed out"
    except Exception as exc:
        logging.exception("Worker failed for %s", run.runId)
        run.status, run.error = "error", str(exc)[:1000]
    run.finishedAt = storage.now()
    with storage.connect() as db:
        saved = db.execute("UPDATE runs SET payload=?, expires=NULL WHERE id=? AND expires IS NOT NULL",
                           (run.model_dump_json(), run.runId))
        if saved.rowcount:
            db.executemany("INSERT INTO run_images VALUES (?,?,?)",
                           [(run.runId, key, image) for key, image in images.items()])


def submit(body, tasks, key, parent_id=None):
    settings = load_settings()
    consent = key or f"{parent_id}:{body.codeId}:{body.codeVersion}"
    with storage.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        expire(db)
        if parent_id:
            parent = lookup(db, parent_id)
            if not parent:
                return error("Run not found", 404)
            if parent.codeId != body.codeId or parent.status in ("queued", "running"):
                return error("Select a finished run of this code")
        row = db.execute("""SELECT version,payload FROM artifact_versions
            WHERE artifact_type='code' AND artifact_id=? ORDER BY version DESC LIMIT 1""",
                         (body.codeId,)).fetchone()
        if not row:
            return error("Code not found", 404)
        version, code = row[0], json.loads(row[1])
        if (version != body.codeVersion or code.get("status") != "approved"
                or not code.get("validation", {}).get("ok")):
            return error("Review and approve the latest valid code version")
        snapshot = db.execute("SELECT payload FROM inspections WHERE id=?",
                              (code.get("inspectionId"),)).fetchone()
        if not snapshot:
            return error("Missing inspection")
        inspection = json.loads(snapshot[0])
        try:
            check_allowed_url(inspection["sourceUrl"], settings)
            report = validate_code(code["source"], inspection, settings["allowed_origins"])
            if not report["ok"] or set(locator_table(code["source"])) != set(code["locatorsUsed"]):
                return error("Code or locator validation failed")
        except (ValueError, KeyError, TypeError):
            return error("Invalid inspection, origin or code")
        if db.execute("SELECT 1 FROM runs WHERE consent=? OR (code_id=? AND expires IS NOT NULL)",
                      (consent, body.codeId)).fetchone():
            return error("Approval already used or execution in progress")
        run = TestRun(runId=uuid4().hex, codeId=body.codeId, codeVersion=version,
                      status="running", startedAt=storage.now())
        deadline = time.time() + settings["runner_timeout_seconds"] + 15
        db.execute("INSERT INTO runs VALUES (?,?,?,?,?)",
                   (run.runId, run.codeId, consent, deadline, run.model_dump_json()))
    tasks.add_task(finish, run, code, settings)
    return run


@router.post("", status_code=202, response_model=TestRun)
def create(body: RunRequest, tasks: BackgroundTasks, idempotency_key: PlanId | None = Header(None)):
    return submit(body, tasks, idempotency_key)


@router.post("/{run_id}/rerun", status_code=202, response_model=TestRun)
def rerun(run_id: str, body: RunRequest, tasks: BackgroundTasks,
          idempotency_key: PlanId | None = Header(None)):
    return submit(body, tasks, idempotency_key, run_id)


@router.get("", response_model=RunList)
def history(codeId: PlanId):
    with storage.connect() as db:
        expire(db)
        rows = db.execute("SELECT payload FROM runs WHERE code_id=? ORDER BY rowid DESC", (codeId,))
        return RunList(runs=[TestRun.model_validate_json(row[0]) for row in rows])


@router.get("/{run_id}", response_model=TestRun)
def get_run(run_id: str):
    with storage.connect() as db:
        expire(db)
        return lookup(db, run_id) or error("Run not found", 404)


@router.post("/{run_id}/feedback", response_model=TestRun)
def feedback(run_id: str, body: RunFeedback):
    with storage.connect() as db:
        expire(db)
        run = lookup(db, run_id)
        if not run:
            return error("Run not found", 404)
        if run.status in ("running", "queued"):
            return error("Wait for the run to finish")
        run.feedback = body.feedback
        db.execute("UPDATE runs SET payload=? WHERE id=?", (run.model_dump_json(), run_id))
        return run


@router.get("/{run_id}/artifacts/{artifact_id}")
def artifact(run_id: str, artifact_id: str):
    with storage.connect() as db:
        row = db.execute("SELECT png FROM run_images WHERE run_id=? AND artifact_id=?",
                         (run_id, artifact_id)).fetchone()
        if not row:
            return error("Screenshot not found", 404)
        return Response(row[0], media_type="image/png",
                        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})
