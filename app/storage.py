"""SQLite storage: inspection snapshots, model-call logs, artifact versions and repairs.

Every connection is opened, committed (or rolled back) and closed by connect().
Older local databases are migrated in place: missing columns are added and
filled from the stored JSON payloads.
"""
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4

DATA_DIR = Path(__file__).resolve().parents[1] / "data"
DB_NAME = "assistant.sqlite3"
ARTIFACT_TYPES = {"testcases", "code"}

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS runs (
        id TEXT PRIMARY KEY, code_id TEXT NOT NULL, consent TEXT UNIQUE NOT NULL,
        expires REAL, payload TEXT NOT NULL)""",
    """CREATE INDEX IF NOT EXISTS runs_code ON runs(code_id)""",
    """CREATE TABLE IF NOT EXISTS run_images (
        run_id TEXT, artifact_id TEXT, png BLOB NOT NULL, PRIMARY KEY(run_id, artifact_id))""",
    """CREATE TABLE IF NOT EXISTS inspections (
        id TEXT PRIMARY KEY, source_url TEXT, inspected_at TEXT, payload TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS logs (
        id INTEGER PRIMARY KEY, inspection_id TEXT, logged_at TEXT, payload TEXT NOT NULL)""",
    # Phase 2: versions of test cases and generated code (diff and restore).
    """CREATE TABLE IF NOT EXISTS artifact_versions (
        id INTEGER PRIMARY KEY, artifact_type TEXT NOT NULL, artifact_id TEXT NOT NULL,
        version INTEGER NOT NULL, created_at TEXT NOT NULL, note TEXT, payload TEXT NOT NULL,
        UNIQUE (artifact_type, artifact_id, version))""",
    # Phase 2 (maintenance): proposed locator repairs; status is also kept in the payload.
    """CREATE TABLE IF NOT EXISTS repairs (
        id TEXT PRIMARY KEY, code_id TEXT, code_version INTEGER, old_inspection_id TEXT,
        new_inspection_id TEXT, old_element_id TEXT, status TEXT NOT NULL,
        created_at TEXT NOT NULL, payload TEXT NOT NULL)""",
)

# Columns added after the first starter version: column -> JSON field to backfill from.
MIGRATIONS = {
    "inspections": {"source_url": "$.sourceUrl", "inspected_at": "$.inspectedAt"},
    "logs": {"inspection_id": "$.inspectionId", "logged_at": "$.loggedAt"},
}


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def ensure_schema(db: sqlite3.Connection) -> None:
    for statement in SCHEMA:
        db.execute(statement)
    for table, columns in MIGRATIONS.items():
        existing = {row[1] for row in db.execute(f"PRAGMA table_info({table})")}
        for column, json_path in columns.items():
            if column not in existing:
                db.execute(f"ALTER TABLE {table} ADD COLUMN {column} TEXT")
                db.execute(f"UPDATE {table} SET {column} = json_extract(payload, ?)", (json_path,))


@contextmanager
def connect():
    DATA_DIR.mkdir(exist_ok=True)
    db = sqlite3.connect(DATA_DIR / DB_NAME)
    try:
        ensure_schema(db)
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


# ---------- Inspections ----------

def save_inspection(inspection: dict) -> dict:
    snapshot = {**inspection, "inspectionId": str(uuid4()), "inspectedAt": now()}
    with connect() as db:
        db.execute(
            "INSERT INTO inspections (id, source_url, inspected_at, payload) VALUES (?, ?, ?, ?)",
            (snapshot["inspectionId"], snapshot.get("sourceUrl"), snapshot["inspectedAt"], json.dumps(snapshot)),
        )
    return snapshot


def load_inspection(inspection_id: str) -> dict:
    key = str(UUID(inspection_id))
    with connect() as db:
        row = db.execute("SELECT payload FROM inspections WHERE id = ?", (key,)).fetchone()
    if row:
        return json.loads(row[0])
    # Keep snapshots created by the original starter readable.
    legacy = DATA_DIR / f"{key}.json"
    if legacy.exists():
        return json.loads(legacy.read_text(encoding="utf-8"))
    raise FileNotFoundError("Inspection not found")


def list_inspections(source_url: str | None = None) -> list[dict]:
    """Stored inspections, newest first (used to find the previous scan for a rescan diff)."""
    query = "SELECT id, source_url, inspected_at FROM inspections"
    params: tuple = ()
    if source_url:
        query += " WHERE source_url = ?"
        params = (source_url,)
    with connect() as db:
        rows = db.execute(query + " ORDER BY inspected_at DESC, rowid DESC", params).fetchall()
    return [{"inspectionId": r[0], "sourceUrl": r[1], "inspectedAt": r[2]} for r in rows]


# ---------- Model-call logs ----------

def save_log(entry: dict) -> int:
    """Store one model-call record (goal, selected IDs, usage, timing) and return its ID."""
    record = {"loggedAt": now(), **entry}
    with connect() as db:
        cursor = db.execute(
            "INSERT INTO logs (inspection_id, logged_at, payload) VALUES (?, ?, ?)",
            (record.get("inspectionId"), record["loggedAt"], json.dumps(record)),
        )
        return cursor.lastrowid


def list_logs(inspection_id: str | None = None) -> list[dict]:
    query = "SELECT id, payload FROM logs"
    params: tuple = ()
    if inspection_id:
        query += " WHERE inspection_id = ?"
        params = (inspection_id,)
    with connect() as db:
        rows = db.execute(query + " ORDER BY id", params).fetchall()
    return [{"logId": row[0], **json.loads(row[1])} for row in rows]


# ---------- Artifact versions (Phase 2) ----------

def _check_type(artifact_type: str) -> None:
    if artifact_type not in ARTIFACT_TYPES:
        raise ValueError(f"artifact_type must be one of {sorted(ARTIFACT_TYPES)}")


class VersionConflict(ValueError):
    """The artifact changed after the tester opened it."""


def _latest_number(db, artifact_type: str, artifact_id: str) -> int:
    return db.execute(
        "SELECT COALESCE(MAX(version), 0) FROM artifact_versions WHERE artifact_type = ? AND artifact_id = ?",
        (artifact_type, artifact_id),
    ).fetchone()[0]


def _lock_versions(db) -> None:
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")


def save_version(artifact_type: str, artifact_id: str, payload, note: str | None = None,
                 *, base_version: int | None = None, stamp_version: bool = False) -> dict:
    """Store a new version; numbers start at 1 per artifact. Restoring = saving an old payload again."""
    _check_type(artifact_type)
    created_at = now()
    with connect() as db:
        _lock_versions(db)
        latest = _latest_number(db, artifact_type, artifact_id)
        if base_version is not None and latest != base_version:
            raise VersionConflict("The artifact has changed. Reload the latest version and try again.")
        if stamp_version:
            payload = {**payload, "version": latest + 1}
        cursor = db.execute(
            "INSERT INTO artifact_versions (artifact_type, artifact_id, version, created_at, note, payload) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (artifact_type, artifact_id, latest + 1, created_at, note, json.dumps(payload)),
        )
    return {"versionId": cursor.lastrowid, "artifactType": artifact_type, "artifactId": artifact_id,
            "version": latest + 1, "createdAt": created_at, "note": note, "payload": payload}


def list_versions(artifact_type: str, artifact_id: str) -> list[dict]:
    """Version metadata (no payloads), oldest first."""
    _check_type(artifact_type)
    with connect() as db:
        rows = db.execute(
            "SELECT id, version, created_at, note FROM artifact_versions "
            "WHERE artifact_type = ? AND artifact_id = ? ORDER BY version",
            (artifact_type, artifact_id),
        ).fetchall()
    return [{"versionId": r[0], "artifactType": artifact_type, "artifactId": artifact_id,
             "version": r[1], "createdAt": r[2], "note": r[3]} for r in rows]


def get_version(artifact_type: str, artifact_id: str, version: int | None = None) -> dict:
    """Read the specified version or the latest version in one query."""
    _check_type(artifact_type)
    params = (artifact_type, artifact_id)
    clause = " ORDER BY version DESC LIMIT 1"
    if version is not None:
        params += (version,)
        clause = " AND version = ?"
    with connect() as db:
        row = db.execute(
            "SELECT id, created_at, note, payload, version FROM artifact_versions "
            "WHERE artifact_type = ? AND artifact_id = ?" + clause,
            params,
        ).fetchone()
    if not row:
        raise FileNotFoundError("Version not found")
    return {"versionId": row[0], "artifactType": artifact_type, "artifactId": artifact_id,
            "version": row[4], "createdAt": row[1], "note": row[2], "payload": json.loads(row[3])}


def update_version_payload(artifact_type: str, artifact_id: str, version: int, updates: dict,
                           *, require_latest: bool = False) -> dict:
    """Merge status or review metadata (for example approval) into one stored version.

    The reviewed content itself is immutable: "source" can never be changed here. A tester's
    edit is saved as a NEW version with save_version.
    """
    _check_type(artifact_type)
    if "source" in updates:
        raise ValueError("A stored version's source cannot be changed; save a new version instead")
    if artifact_type == "testcases" and updates.keys() - {"status", "approvedAt"}:
        raise ValueError("Save a new version to change the plan's contents")
    with connect() as db:
        _lock_versions(db)
        if require_latest and _latest_number(db, artifact_type, artifact_id) != version:
            raise VersionConflict("The artifact has changed. Reload the latest version and try again.")
        row = db.execute(
            "SELECT payload FROM artifact_versions WHERE artifact_type = ? AND artifact_id = ? AND version = ?",
            (artifact_type, artifact_id, version),
        ).fetchone()
        if not row:
            raise FileNotFoundError("Version not found")
        payload = {**json.loads(row[0]), **updates}
        db.execute(
            "UPDATE artifact_versions SET payload = ? WHERE artifact_type = ? AND artifact_id = ? AND version = ?",
            (json.dumps(payload), artifact_type, artifact_id, version),
        )
    return get_version(artifact_type, artifact_id, version)


# ---------- Repairs (Phase 2, maintenance) ----------

# Allowed status moves. update_repair enforces them, so gate G4 also holds below the routes.
REPAIR_TRANSITIONS = {
    "needs_clarification": {"proposed", "rejected"},
    "proposed": {"approved", "rejected"},
    "approved": {"applied", "proposed"},  # back to proposed only if applying the repair failed
    "no_candidate": set(),
    "rejected": set(),
    "applied": set(),
}


class RepairStatusConflict(Exception):
    """The repair is not in the expected status, or the move is not allowed."""


def save_repairs(repairs: list[dict]) -> list[dict]:
    """Store proposed repairs (dicts shaped like the Repair model); returns them with repairId and createdAt."""
    created_at = now()
    saved = []
    with connect() as db:
        for repair in repairs:
            if repair.get("status") not in REPAIR_TRANSITIONS:
                raise ValueError(f"Unknown repair status: {repair.get('status')}")
            record = {**repair, "repairId": str(uuid4()), "createdAt": created_at}
            db.execute(
                "INSERT INTO repairs (id, code_id, code_version, old_inspection_id, new_inspection_id, "
                "old_element_id, status, created_at, payload) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (record["repairId"], record.get("codeId"), record.get("codeVersion"),
                 record.get("oldInspectionId"), record.get("newInspectionId"), record.get("oldElementId"),
                 record["status"], created_at, json.dumps(record)),
            )
            saved.append(record)
    return saved


def get_repair(repair_id: str) -> dict:
    try:
        key = str(UUID(repair_id))
    except ValueError:
        raise FileNotFoundError("Repair not found") from None
    with connect() as db:
        row = db.execute("SELECT payload FROM repairs WHERE id = ?", (key,)).fetchone()
    if not row:
        raise FileNotFoundError("Repair not found")
    return json.loads(row[0])


def list_repairs(code_id: str | None = None, new_inspection_id: str | None = None,
                 status: str | None = None) -> list[dict]:
    """Stored repairs, oldest first, optionally filtered."""
    conditions, params = [], []
    for column, value in (("code_id", code_id), ("new_inspection_id", new_inspection_id), ("status", status)):
        if value is not None:
            conditions.append(f"{column} = ?")
            params.append(value)
    query = "SELECT payload FROM repairs" + (" WHERE " + " AND ".join(conditions) if conditions else "")
    with connect() as db:
        rows = db.execute(query + " ORDER BY created_at, rowid", params).fetchall()
    return [json.loads(row[0]) for row in rows]


def update_repair(repair_id: str, changes: dict, expected_status: str) -> dict:
    """Apply changes only if the repair is still in expected_status (guard for gate G4).

    The UPDATE matches on the stored status and payload, so two concurrent approvals
    cannot both succeed. Raises RepairStatusConflict when the guard or the status move fails.
    """
    current = get_repair(repair_id)
    new_status = changes.get("status", expected_status)
    if current["status"] != expected_status:
        raise RepairStatusConflict(f"Repair is {current['status']}, expected {expected_status}")
    if new_status != expected_status and new_status not in REPAIR_TRANSITIONS[expected_status]:
        raise RepairStatusConflict(f"Cannot move a repair from {expected_status} to {new_status}")
    updated = {**current, **changes, "repairId": current["repairId"], "createdAt": current["createdAt"]}
    with connect() as db:
        cursor = db.execute(
            "UPDATE repairs SET status = ?, payload = ? WHERE id = ? AND status = ? AND payload = ?",
            (new_status, json.dumps(updated), current["repairId"], expected_status, json.dumps(current)),
        )
        if cursor.rowcount != 1:
            raise RepairStatusConflict("Repair was changed by someone else; reload it")
    return updated
