"""Assisted maintenance routes (slice D): rescan, diff, repairs and gate G4."""
import subprocess
from uuid import UUID

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app import storage
from app.maintenance import (RepairApplyError, apply_locator_repair, diff_inspections, propose_repairs,
                             reconcile_with_code)
from app.runner_client import run_inspection
from app.schemas import Inspection, Locator, RepairAnswer, RescanRequest

router = APIRouter()


def error(status: int, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": message})


def latest_code(code_id: str) -> tuple[int, dict]:
    versions = storage.list_versions("code", code_id)
    if not versions:
        raise FileNotFoundError("Code not found")
    version = versions[-1]["version"]
    return version, storage.get_version("code", code_id, version)["payload"]


@router.post("/api/rescan")
def rescan(body: RescanRequest):
    """Tester-triggered: store a NEW inspection (the old one is kept), diff and propose repairs."""
    try:
        UUID(body.inspectionId)
    except ValueError:
        return error(404, "Inspection not found")
    try:
        old = storage.load_inspection(body.inspectionId)
        code = latest_code(body.codeId) if body.codeId else None
        payload = run_inspection(old["sourceUrl"], old.get("scope"))
        payload.setdefault("scope", old.get("scope"))
        new = storage.save_inspection(Inspection.model_validate(payload).model_dump(exclude_none=True))
        old_model, new_model = Inspection.model_validate(old), Inspection.model_validate(new)
        diff = diff_inspections(old_model, new_model)
        repairs = []
        if code:
            version, code_payload = code
            proposed = propose_repairs(body.codeId, version, code_payload.get("locatorsUsed", []),
                                       old_model, new_model)
            proposed = reconcile_with_code(proposed, code_payload["source"], new_model)
            repairs = storage.save_repairs([r.model_dump() for r in proposed])
        return {"newInspectionId": new["inspectionId"], "diff": diff.model_dump(), "repairs": repairs}
    except FileNotFoundError as exc:
        return error(404, str(exc))
    except subprocess.TimeoutExpired:
        return error(504, "Inspection timed out")
    except ValueError as exc:
        return error(400, str(exc))


@router.get("/api/diff")
def get_diff(old: str, new: str):
    try:
        return diff_inspections(Inspection.model_validate(storage.load_inspection(old)),
                                Inspection.model_validate(storage.load_inspection(new))).model_dump()
    except (FileNotFoundError, ValueError):
        return error(404, "Inspection not found")


@router.get("/api/repairs")
def list_repairs(codeId: str | None = None):
    return storage.list_repairs(code_id=codeId)


@router.get("/api/repairs/{repair_id}")
def get_repair(repair_id: str):
    try:
        return storage.get_repair(repair_id)
    except FileNotFoundError:
        return error(404, "Repair not found")


@router.post("/api/repairs/{repair_id}/answer")
def answer_repair(repair_id: str, body: RepairAnswer):
    try:
        repair = storage.get_repair(repair_id)
        if repair["status"] != "needs_clarification":
            return error(409, f"Repair is {repair['status']}, nothing to clarify")
        chosen = [c for c in repair["candidates"] if c["newElementId"] == body.chosenElementId]
        if not chosen:
            return error(422, "chosenElementId must be one of the candidates")
        return storage.update_repair(repair_id, {"status": "proposed", "candidates": chosen,
                                                 "chosenElementId": body.chosenElementId},
                                     "needs_clarification")
    except FileNotFoundError:
        return error(404, "Repair not found")
    except storage.RepairStatusConflict as exc:
        return error(409, str(exc))


@router.post("/api/repairs/{repair_id}/reject")
def reject_repair(repair_id: str):
    try:
        repair = storage.get_repair(repair_id)
        return storage.update_repair(repair_id, {"status": "rejected"}, repair["status"])
    except FileNotFoundError:
        return error(404, "Repair not found")
    except storage.RepairStatusConflict as exc:
        return error(409, str(exc))


@router.post("/api/repairs/{repair_id}/approve")
def approve_repair(repair_id: str):
    """Gate G4: apply ONE approved repair as a new code version; only the locator changes."""
    try:
        repair = storage.get_repair(repair_id)
        if repair["status"] != "proposed" or len(repair["candidates"]) != 1:
            return error(409, f"Repair is {repair['status']}; only a proposed repair with one candidate can be approved")
        version, code = latest_code(repair["codeId"])
        if version != repair["codeVersion"]:
            return error(409, "The code changed since this repair was proposed; rescan")
        after = Locator.model_validate(repair["candidates"][0]["locator"])
        # Compute the new source first so a refusal changes nothing.
        source = apply_locator_repair(code["source"], repair["oldElementId"],
                                      Locator.model_validate(repair["locatorBefore"]), after)
        storage.update_repair(repair_id, {"status": "approved", "locatorAfter": after.model_dump()}, "proposed")
        try:
            saved = storage.save_version(
                "code", repair["codeId"], {**code, "source": source, "version": version + 1, "status": "approved"},
                note=f"Repair {repair_id}: locator of {repair['oldElementId']}", base_version=version)
        except Exception:
            storage.update_repair(repair_id, {"status": "proposed"}, "approved")
            raise
        return storage.update_repair(repair_id, {"status": "applied", "appliedCodeVersion": saved["version"]},
                                     "approved")
    except FileNotFoundError as exc:
        return error(404, str(exc))
    except (storage.RepairStatusConflict, storage.VersionConflict, RepairApplyError) as exc:
        return error(409, str(exc))
