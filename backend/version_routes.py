"""Routes for version history (Layer 2 of the recovery system, see
database_recovery_system.md and backend/versions.py): a recording's
timeline, saving a version, restoring, comparing, pinning and naming, and
exporting one as a report; checkpoints when the user leaves a recording or
the app quits; the storage used and thinning it to the budget."""

import sqlite3

from fastapi import APIRouter, Request

from backend import db, recording_settings, snapshots, versions
from backend.db_routes import _cache_frame, version_info, version_infos, write_report
from backend.locks import bump_beat_epoch, path_lock
from backend.models import (
    ReportResult,
    VersionCheckpointAllRequest,
    VersionCheckpointAllResult,
    VersionCreateRequest,
    VersionCreateResult,
    VersionDiff,
    VersionDiffResult,
    VersionExportRequest,
    VersionListResult,
    VersionPathRequest,
    VersionRestoreResult,
    VersionResult,
    VersionUpdateRequest,
    VersionUsageResult,
)

router = APIRouter(prefix="/files", tags=["versions"])


class _VersionError(Exception):
    pass


def _imported(request: Request, path: str):
    imported = request.app.state.imported_files.get(path)
    if imported is None or imported.status != "ok":
        raise _VersionError(f"File not imported: {path}")
    return imported


def _key(imported, path: str) -> tuple[str, int, float]:
    return (path, imported.size, imported.modified_time)


def _version_of(conn, version_id: int, key) -> sqlite3.Row:
    """The version, if it belongs to the recording `key` (never another
    recording's, whatever id is sent)."""
    row = versions.get_version(conn, version_id)
    if row is None or (row["path"], row["size"], row["mtime"]) != key:
        raise _VersionError("That version is no longer kept.")
    return row


def _thin(db_path: str, key) -> None:
    conn = db.connect(db_path)
    try:
        versions.thin(conn, snapshots.load_settings(db_path), key)
    finally:
        conn.close()


def after_restore(state, path: str, beat_rows) -> None:
    """The in-memory state follows a restored review: its beats are the
    recording's beats now (none: nothing detected yet when it was saved).
    Call under the path's lock."""
    if beat_rows:
        state.beat_cache[path] = _cache_frame(beat_rows)
    else:
        state.beat_cache.pop(path, None)
    state.typical_rr_cache.pop(path, None)
    getattr(state, "fresh_beats", set()).discard(path)
    recording_settings.forget_used(state, path)
    bump_beat_epoch(state, path)


@router.get("/versions", response_model=VersionListResult)
def list_versions(path: str, request: Request) -> VersionListResult:
    try:
        imported = _imported(request, path)
    except _VersionError as e:
        return VersionListResult(status="error", error=str(e))
    conn = db.connect(request.app.state.db_path)
    try:
        return VersionListResult(
            status="ok", versions=version_infos(conn, path, imported, request.app.state.db_path)
        )
    finally:
        conn.close()


@router.post("/versions", response_model=VersionCreateResult)
def create_version(payload: VersionCreateRequest, request: Request) -> VersionCreateResult:
    """Save a version: `manual` (Save a version, always made, optionally
    named), or `leave` (the user moved to another recording: a checkpoint,
    made only when the review changed since its newest version)."""
    db_path = request.app.state.db_path
    try:
        key = _key(_imported(request, payload.path), payload.path)
        if payload.reason == "leave":
            version = versions.checkpoint(db_path, key, versions.REASON_LEAVE)
        else:
            with path_lock(payload.path):
                conn = db.connect(db_path)
                try:
                    conn.execute("BEGIN IMMEDIATE")
                    row = db.get_file_row(conn, *key)
                    if row is None or not db.has_saved_review(conn, row["id"]):
                        conn.rollback()
                        raise _VersionError("Nothing is saved for this recording yet.")
                    label = (payload.label or "").strip()[: versions.LABEL_MAX] or None
                    version = versions.create_version(
                        conn, row, versions.KIND_MANUAL, versions.REASON_MANUAL, label=label
                    )
                    conn.commit()
                finally:
                    conn.close()
    except (_VersionError, sqlite3.DatabaseError, OSError, ValueError) as e:
        return VersionCreateResult(status="error", error=str(e))
    if version is None:
        return VersionCreateResult(status="ok")
    _thin(db_path, key)
    conn = db.connect(db_path)
    try:
        row = versions.get_version(conn, version["id"])
        newest = versions.newest_version(conn, key)
        return VersionCreateResult(
            status="ok", version=version_info(conn, row, db_path, newest["id"] if newest else None)
        )
    finally:
        conn.close()


@router.post("/versions/checkpoint-all", response_model=VersionCheckpointAllResult)
def checkpoint_all(payload: VersionCheckpointAllRequest, request: Request) -> VersionCheckpointAllResult:
    """A checkpoint of every recording changed since its newest version (the
    app is quitting)."""
    try:
        made = versions.checkpoint_all(request.app.state.db_path, payload.reason)
    except (sqlite3.DatabaseError, OSError) as e:
        return VersionCheckpointAllResult(status="error", error=str(e))
    return VersionCheckpointAllResult(status="ok", made=made)


@router.get("/versions/usage", response_model=VersionUsageResult)
def get_usage(request: Request) -> VersionUsageResult:
    db_path = request.app.state.db_path
    budget = snapshots.load_settings(db_path).version_budget_mb * 1024 * 1024
    conn = db.connect(db_path)
    try:
        used = versions.usage(conn)
    finally:
        conn.close()
    return VersionUsageResult(
        status="ok", **used, budget_bytes=budget, over_budget=bool(budget) and used["bytes"] > budget
    )


@router.post("/versions/thin", response_model=VersionUsageResult)
def thin_to_budget(request: Request) -> VersionUsageResult:
    """Remove the oldest automatic checkpoints until version history fits the
    storage budget (pinned versions and each recording's newest stay)."""
    db_path = request.app.state.db_path
    budget = snapshots.load_settings(db_path).version_budget_mb * 1024 * 1024
    if not budget:
        return VersionUsageResult(status="error", error="No storage budget is set.")
    conn = db.connect(db_path)
    try:
        removed = versions.thin_to_budget(conn, budget)
        used = versions.usage(conn)
    except sqlite3.DatabaseError as e:
        return VersionUsageResult(status="error", error=str(e))
    finally:
        conn.close()
    return VersionUsageResult(
        status="ok", **used, budget_bytes=budget, over_budget=used["bytes"] > budget, removed=removed
    )


@router.get("/versions/{version_id}/diff", response_model=VersionDiffResult)
def diff_version(version_id: int, path: str, request: Request) -> VersionDiffResult:
    """What restoring the version would change, against the review now."""
    conn = db.connect(request.app.state.db_path)
    try:
        key = _key(_imported(request, path), path)
        row = _version_of(conn, version_id, key)
        version = versions.read_review(conn, row)
        conn.execute("BEGIN")
        file_row = db.get_file_row(conn, *key)
        current = versions.load_review(conn, file_row) if file_row is not None else None
        conn.rollback()
        return VersionDiffResult(status="ok", diff=VersionDiff(**versions.compare(version, current)))
    except (_VersionError, LookupError, ValueError, sqlite3.DatabaseError) as e:
        return VersionDiffResult(status="error", error=str(e))
    finally:
        conn.close()


@router.patch("/versions/{version_id}", response_model=VersionResult)
def update_version(version_id: int, payload: VersionUpdateRequest, request: Request) -> VersionResult:
    """Pin or unpin a version (a pinned one is never removed by retention),
    or name it."""
    db_path = request.app.state.db_path
    conn = db.connect(db_path)
    try:
        key = _key(_imported(request, payload.path), payload.path)
        _version_of(conn, version_id, key)
        label = payload.label if "label" in payload.model_fields_set else db._UNSET
        row = versions.update_version(conn, version_id, pinned=payload.pinned, label=label)
        newest = versions.newest_version(conn, key)
        return VersionResult(status="ok", version=version_info(conn, row, db_path, newest["id"] if newest else None))
    except (_VersionError, sqlite3.DatabaseError) as e:
        return VersionResult(status="error", error=str(e))
    finally:
        conn.close()


@router.post("/versions/{version_id}/restore", response_model=VersionRestoreResult)
def restore_version(version_id: int, payload: VersionPathRequest, request: Request) -> VersionRestoreResult:
    """Make the version the recording's saved review. What is saved now is
    kept as a version first, and the restored one stays in the history. The
    in-memory beats become the restored ones."""
    state = request.app.state
    with path_lock(payload.path):
        conn = db.connect(state.db_path)
        try:
            key = _key(_imported(request, payload.path), payload.path)
            row = _version_of(conn, version_id, key)
            file_id, kept = versions.restore_version(conn, row)
            restored_info = version_info(conn, row, state.db_path)
            kept_info = version_info(conn, kept, state.db_path)
            beat_rows = conn.execute("SELECT * FROM beats WHERE file_id=? ORDER BY ts", (file_id,)).fetchall()
        except (_VersionError, LookupError, ValueError, sqlite3.DatabaseError) as e:
            return VersionRestoreResult(status="error", error=str(e))
        finally:
            conn.close()
        after_restore(state, payload.path, beat_rows)
    _thin(state.db_path, key)
    return VersionRestoreResult(status="ok", restored=restored_info, kept=kept_info)


@router.post("/versions/{version_id}/export", response_model=ReportResult)
def export_version(version_id: int, payload: VersionExportRequest, request: Request) -> ReportResult:
    """Write the version as an .xlsx report without restoring it."""
    conn = db.connect(request.app.state.db_path)
    try:
        imported = _imported(request, payload.path)
        key = _key(imported, payload.path)
        review = versions.read_review(conn, _version_of(conn, version_id, key))
    except (_VersionError, LookupError, ValueError, sqlite3.DatabaseError) as e:
        return ReportResult(status="error", error=str(e))
    finally:
        conn.close()
    if not (review.meta.get("beat_settings_json") and review.meta.get("arrhythmia_settings_json")):
        return ReportResult(status="error", error="This version holds no detected beats to report.")
    memory, file_row = versions.review_database(review, key)
    try:
        return write_report(request, payload.path, imported, memory, file_row, payload.output_path)
    finally:
        memory.close()
