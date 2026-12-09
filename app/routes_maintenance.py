"""Assisted maintenance routes (slice D): rescan, diff, repairs and gate G4."""
import subprocess
from uuid import UUID

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app import storage
from app.maintenance import (STALE_PREFIX, RepairApplyError, apply_locator_repair, current_locators,
                             diff_inspections, element_id_map, is_stale, propose_repairs, reconcile_with_code,
                             rename_element_ids, rename_in_spec)
from app.runner_client import run_inspection
from app.schemas import Inspection, Locator, RepairAnswer, RescanRequest
from model.code_validation import validate_code

router = APIRouter()


def error(status: int, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": message})


def latest_code(code_id: str) -> tuple[int, dict]:
    versions = storage.list_versions("code", code_id)
    if not versions:
        raise FileNotFoundError("Code not found")
    version = versions[-1]["version"]
    return version, storage.get_version("code", code_id, version)["payload"]


def same_rescan_since(repair: dict, latest: int) -> bool:
    """True if every code version after the repair's was made by a repair of the same rescan."""
    if latest <= repair["codeVersion"]:
        return False
    for number in range(repair["codeVersion"] + 1, latest + 1):
        payload = storage.get_version("code", repair["codeId"], number)["payload"]
        if not isinstance(payload, dict) or payload.get("createdBy") != "repair" \
                or (payload.get("repairOf") or {}).get("newInspectionId") != repair["newInspectionId"]:
            return False
    return True


@router.post("/api/rescan")
def rescan(body: RescanRequest):
    """Tester-triggered: store a NEW inspection (the old one is kept), diff and propose repairs.

    With a codeId the baseline is always the inspection the code is built on, because
    element IDs only mean something in that scan. A different typed ID is replaced, with a note.
    """
    try:
        code = latest_code(body.codeId) if body.codeId else None
    except FileNotFoundError as exc:
        return error(404, str(exc))
    baseline, note = body.inspectionId.strip(), None
    code_inspection = code[1].get("inspectionId") if code else None
    if code_inspection and code_inspection != baseline:
        note = (f"Compared against inspection {code_inspection}, the one code {body.codeId} "
                f"version {code[0]} is built on" + (f" (not {baseline})." if baseline else "."))
        baseline = code_inspection
    try:
        UUID(baseline)
    except ValueError:
        return error(404, "Inspection not found")
    try:
        old = storage.load_inspection(baseline)
        payload = run_inspection(old["sourceUrl"], old.get("scope"))
        payload.setdefault("scope", old.get("scope"))
        new = storage.save_inspection(Inspection.model_validate(payload).model_dump(exclude_none=True))
        old_model, new_model = Inspection.model_validate(old), Inspection.model_validate(new)
        diff = diff_inspections(old_model, new_model)
        repairs = []
        if code:
            version, code_payload = code
            # stale-<id> entries were already missing from the baseline scan: nothing to match them with.
            used = [i for i in code_payload.get("locatorsUsed", []) if not is_stale(i)]
            proposed = propose_repairs(body.codeId, version, used, old_model, new_model)
            proposed = reconcile_with_code(proposed, code_payload["source"], new_model)
            repairs = storage.save_repairs([r.model_dump() for r in proposed])
        return {"newInspectionId": new["inspectionId"], "baselineInspectionId": baseline, "note": note,
                "diff": diff.model_dump(), "repairs": repairs}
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
        if version != repair["codeVersion"] and not same_rescan_since(repair, version):
            return error(409, "The code changed since this repair was proposed; rescan")
        after = Locator.model_validate(repair["candidates"][0]["locator"])
        chosen = repair["candidates"][0]["newElementId"]
        new_inspection = Inspection.model_validate(storage.load_inspection(repair["newInspectionId"]))
        # Compute the whole new version first so a refusal changes nothing.
        if version == repair["codeVersion"]:
            # First repair of this rescan: move every element ID to the new scan's numbering.
            if code.get("inspectionId") not in (None, repair["oldInspectionId"]):
                return error(409, "The code was built from another inspection; rescan")
            key = repair["oldElementId"]
            old_inspection = Inspection.model_validate(storage.load_inspection(repair["oldInspectionId"]))
            old_ids = element_id_map(old_inspection, new_inspection)
            source = apply_locator_repair(code["source"], key, Locator.model_validate(repair["locatorBefore"]), after)
            mapping = {k: k if is_stale(k) else old_ids.get(k, STALE_PREFIX + k)
                       for k in (current_locators(source) or {})}
            mapping[key] = chosen
            id_map = dict(mapping)
        else:
            # A later repair of the same rescan: the IDs already follow the new scan.
            id_map = dict(code.get("idMap") or {})
            key = id_map.get(repair["oldElementId"], repair["oldElementId"])
            source = apply_locator_repair(code["source"], key, Locator.model_validate(repair["locatorBefore"]), after)
            mapping = {key: chosen}
            id_map[repair["oldElementId"]] = chosen
        source = rename_element_ids(source, mapping)
        spec = rename_in_spec(code.get("spec"), mapping)
        used = [mapping.get(i, i) for i in code.get("locatorsUsed", [])]
        validation = validate_code(source, new_inspection.model_dump(exclude_none=True))
        new_version = {
            **code, "source": source, "spec": spec, "locatorsUsed": used, "version": version + 1,
            "inspectionId": repair["newInspectionId"], "validation": validation, "createdBy": "repair",
            "idMap": id_map, "repairOf": {"oldInspectionId": repair["oldInspectionId"],
                                          "newInspectionId": repair["newInspectionId"]},
            # Gate G2 still holds: repaired code is approved only if it passes validation.
            "status": "approved" if validation["ok"] else "draft",
            "approvedAt": storage.now() if validation["ok"] else None,
        }
        storage.update_repair(repair_id, {"status": "approved", "locatorAfter": after.model_dump()}, "proposed")
        try:
            saved = storage.save_version(
                "code", repair["codeId"], new_version,
                note=f"Repair {repair_id}: locator of {repair['oldElementId']}", base_version=version)
        except Exception:
            storage.update_repair(repair_id, {"status": "proposed"}, "approved")
            raise
        return storage.update_repair(repair_id, {"status": "applied", "appliedCodeVersion": saved["version"],
                                                 "appliedCodeStatus": new_version["status"]}, "approved")
    except FileNotFoundError as exc:
        return error(404, str(exc))
    except (storage.RepairStatusConflict, storage.VersionConflict, RepairApplyError) as exc:
        return error(409, str(exc))
