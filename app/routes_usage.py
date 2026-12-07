"""GET /api/usage: per-call usage, and averages per kind, page and session (slice B)."""
from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app import storage
from app.usage import summarize

router = APIRouter()
SESSION_STARTED_AT = storage.now()  # the server process start; "session" averages cover calls since then


@router.get("/api/usage")
def usage(inspectionId: str | None = None, sourceUrl: str | None = None):
    entries = storage.list_logs(inspectionId)
    if sourceUrl:
        entries = [e for e in entries if e.get("sourceUrl") == sourceUrl]
    result = summarize(entries, SESSION_STARTED_AT)
    if inspectionId:
        try:
            result["browserTimeMs"] = {"inspection": storage.load_inspection(inspectionId).get("inspectionTimeMs")}
        except (FileNotFoundError, ValueError):
            return JSONResponse(status_code=404, content={"error": "Inspection not found"})
    return result
