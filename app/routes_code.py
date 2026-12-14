"""Test implementation routes (slice B): generate POM code from an approved plan, edit, revise, approve (G2)."""
from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app import storage
from model.code_validation import locator_table, validate_code
from model.codegen import CodegenError, generate_code, revise_code
from model.providers import ProviderError
from app.schemas import CodeEdit, CodeRequest, CodeRevise

router = APIRouter()


def error(status: int, message: str, **extra) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": message, **extra})


def latest_version(code_id: str) -> tuple[int, dict]:
    versions = storage.list_versions("code", code_id)
    if not versions:
        raise FileNotFoundError("Code not found")
    number = versions[-1]["version"]
    return number, storage.get_version("code", code_id, number)["payload"]


def _log_usage(usage: dict | None, inspection: dict, goal: str, **ids) -> int | None:
    if not usage:
        return None
    return storage.save_log({"inspectionId": inspection["inspectionId"], "sourceUrl": inspection["sourceUrl"],
                             "goal": goal, **ids, **usage})


def _save(code_id: str, payload: dict, note: str) -> dict:
    saved = storage.save_version("code", code_id, {**payload, "codeId": code_id}, note=note, stamp_version=True)
    return saved["payload"]


@router.post("/api/code")
def create_code(body: CodeRequest):
    """Generate code from an APPROVED test plan (gate G1). Regenerating adds a new version."""
    try:
        plan = storage.get_version("testcases", body.planId)["payload"]
        if plan.get("status") != "approved":
            return error(409, "The test plan is not approved yet (gate G1); approve it before generating code")
        if plan.get("inspectionId") and body.inspectionId and body.inspectionId != plan["inspectionId"]:
            return error(409, "Use the inspection attached to the approved test plan")
        inspection = storage.load_inspection(body.inspectionId or plan.get("inspectionId") or "")
    except FileNotFoundError as exc:
        return error(404, "Test plan not found" if str(exc) == "Version not found" else "Inspection not found")
    except ValueError:
        return error(404, "Inspection not found")
    plan = {**plan, "planId": body.planId}
    try:
        out = generate_code(plan, inspection)
    except CodegenError as exc:
        return error(422, str(exc), warnings=exc.warnings)
    except ProviderError as exc:
        return error(503, str(exc))
    code_id = f"code-{body.planId}"
    validation = validate_code(out["source"], inspection)
    payload = _save(code_id, {
        "planId": body.planId, "inspectionId": inspection["inspectionId"], "status": "draft",
        "source": out["source"], "spec": out["spec"], "locatorsUsed": out["locatorsUsed"],
        "validation": validation, "warnings": out["warnings"], "createdBy": "model",
    }, note=f"Generated from plan {body.planId}")
    log_id = _log_usage(out["usage"], inspection, f"Generate code for plan {body.planId}",
                        codeId=code_id, codeVersion=payload["version"])
    return {**payload, "usage": out["usage"], "logId": log_id}


@router.get("/api/code/{code_id}")
def get_code(code_id: str, version: int | None = None):
    try:
        if version is None:
            return latest_version(code_id)[1]
        return storage.get_version("code", code_id, version)["payload"]
    except FileNotFoundError:
        return error(404, "Code not found")


@router.put("/api/code/{code_id}")
def edit_code(code_id: str, body: CodeEdit):
    """The tester edits the code: validated against the stored inspection and saved as a NEW draft version."""
    try:
        _, current = latest_version(code_id)
        inspection = storage.load_inspection(current["inspectionId"])
    except (FileNotFoundError, ValueError, KeyError):
        return error(404, "Code or inspection not found")
    validation = validate_code(body.source, inspection)
    table = locator_table(body.source)
    return _save(code_id, {
        **current, "status": "draft", "source": body.source, "spec": None, "warnings": [],
        "locatorsUsed": list(table) if table else [], "validation": validation, "createdBy": "tester",
        "approvedAt": None,
    }, note=body.note or "Edited by the tester")


@router.post("/api/code/{code_id}/approve")
def approve_code(code_id: str, version: int | None = None):
    """Gate G2: only code that passes validation can be approved, and only the tester can approve it."""
    try:
        number, current = latest_version(code_id)
        if version is not None and number != version:
            return error(409, "The code changed since review. Reload the latest version.")
        inspection = storage.load_inspection(current["inspectionId"])
    except (FileNotFoundError, ValueError, KeyError):
        return error(404, "Code or inspection not found")
    validation = validate_code(current["source"], inspection)
    if not validation["ok"]:
        return error(409, "The code does not pass validation; fix it before approving", validation=validation)
    try:
        return storage.update_version_payload("code", code_id, number, {
            "status": "approved", "approvedAt": storage.now(), "validation": validation}, require_latest=True)["payload"]
    except storage.VersionConflict as exc:
        return error(409, str(exc))


@router.post("/api/code/{code_id}/revise")
def revise(code_id: str, body: CodeRevise):
    """Revise the tests from tester feedback (and optional run failure). Saved as a NEW draft version."""
    try:
        _, current = latest_version(code_id)
        inspection = storage.load_inspection(current["inspectionId"])
    except (FileNotFoundError, ValueError, KeyError):
        return error(404, "Code or inspection not found")
    try:
        out = revise_code(current, body.feedback, body.runResult, inspection)
    except CodegenError as exc:
        return error(409, str(exc), warnings=exc.warnings)
    except ProviderError as exc:
        return error(503, str(exc))
    log_id = _log_usage(out["usage"], inspection, f"Revise code {code_id}: {body.feedback[:80]}", codeId=code_id)
    if body.runResult and any(change["removed"] or change["weakened"] for change in out["assertionChanges"]):
        return error(409, "Revision would remove or weaken a check. Keep the original assertions.", logId=log_id)
    extras = {k: out[k] for k in ("assertionChanges", "unclear", "notes", "usage")} | {"logId": log_id}
    if out["source"] == current["source"]:
        return {**current, **extras, "warnings": out["warnings"], "saved": False}
    validation = validate_code(out["source"], inspection)
    payload = _save(code_id, {
        **current, "status": "draft", "source": out["source"], "spec": out["spec"],
        "locatorsUsed": out["locatorsUsed"], "validation": validation, "warnings": out["warnings"],
        "createdBy": "revision", "approvedAt": None,
    }, note=f"Revision: {body.feedback[:120]}")
    return {**payload, **extras, "saved": True}
