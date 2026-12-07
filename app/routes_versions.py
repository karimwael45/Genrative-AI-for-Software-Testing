"""Shared history for test plans, generated code, and code versions made by repairs."""
import json
from difflib import unified_diff

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app import storage
from app.schemas import ArtifactType, PlanId, VersionNumber, VersionRestore
from model.code_validation import validate_code

router = APIRouter(prefix="/api/versions")


def _artifact_text(kind: str, payload) -> str:
    if isinstance(payload, str):
        return payload
    content = payload
    if isinstance(payload, dict):
        if kind == "code" and isinstance(payload.get("source"), str):
            return payload["source"]
        content = {key: value for key, value in payload.items() if key not in {"version", "status", "approvedAt"}}
    return json.dumps(content, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


@router.get("")
def version_history(type: ArtifactType, artifactId: PlanId):
    return {"versions": storage.list_versions(type, artifactId)}


@router.get("/diff")
def compare_versions(type: ArtifactType, artifactId: PlanId, a: VersionNumber, b: VersionNumber):
    try:
        before = _artifact_text(type, storage.get_version(type, artifactId, a)["payload"])
        after = _artifact_text(type, storage.get_version(type, artifactId, b)["payload"])
    except FileNotFoundError as exc:
        return JSONResponse(status_code=404, content={"error": str(exc)})
    lines = unified_diff(before.splitlines(keepends=True), after.splitlines(keepends=True),
                         fromfile=f"{artifactId} v{a}", tofile=f"{artifactId} v{b}")
    return {"diff": "".join(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n"
                            for line in lines)}


@router.post("/restore")
def restore_version(body: VersionRestore):
    try:
        old = storage.get_version(body.type, body.artifactId, body.version)["payload"]
        if isinstance(old, dict):
            old = {**old, "status": "draft", "approvedAt": None}
            if body.type == "code" and "source" in old and "inspectionId" in old:
                inspection = storage.load_inspection(old["inspectionId"])
                old = {**old, "validation": validate_code(old["source"], inspection), "createdBy": "tester"}
        return storage.save_version(body.type, body.artifactId, old, f"Restored from version {body.version}",
                                    base_version=body.baseVersion, stamp_version=isinstance(old, dict))
    except storage.VersionConflict as exc:
        return JSONResponse(status_code=409, content={"error": str(exc)})
    except (FileNotFoundError, ValueError) as exc:
        return JSONResponse(status_code=404, content={"error": str(exc)})
