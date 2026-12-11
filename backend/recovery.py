"""Routes for database snapshots (Layer 1 of the recovery system, see
database_recovery_system.md and backend/snapshots.py): the recovery settings,
listing and making snapshots, restoring the whole database, recovering one
recording's review from a snapshot, and the startup integrity check. Also
starts the snapshot scheduler and the version checkpointer (Layer 2, see
backend/versions.py)."""

import logging
import os
import sqlite3
import threading

from fastapi import APIRouter, Request

from backend import snapshots, versions
from backend.locks import all_path_locks, bump_beat_epoch
from backend.models import (
    DatabaseIntegrityResult,
    RecoverySettingsModel,
    RecoverySettingsResult,
    ReviewVersionInfo,
    SecondLocationStatus,
    SnapshotCreateResult,
    SnapshotInfo,
    SnapshotListResult,
    SnapshotRecording,
    SnapshotRecordingsResult,
    SnapshotRecoverRequest,
    SnapshotRecoverResult,
    SnapshotRef,
    SnapshotRestoreResult,
)

log = logging.getLogger(__name__)

router = APIRouter(tags=["recovery"])


def snapshot_info(item: dict | None) -> SnapshotInfo | None:
    if item is None:
        return None
    return SnapshotInfo(**{key: item[key] for key in SnapshotInfo.model_fields if key in item})


def maintain_later(db_path: str) -> None:
    """Retention and the second location, in the background: copying to a
    network folder can take a while and must not hold up the request."""

    def run():
        try:
            snapshots.apply_retention(db_path)
            snapshots.sync_second_location(db_path)
        except Exception:
            log.exception("Snapshot maintenance failed")

    threading.Thread(target=run, name="snapshot-maintenance", daemon=True).start()


# ---------------------------------------------------------------------------
# App lifetime: startup clean-up, the integrity check and the scheduler
# ---------------------------------------------------------------------------


def start(app) -> None:
    """Called when the server starts (not when an app object is merely
    created, as tests do)."""
    db_path = app.state.db_path
    snapshots.cleanup_at_startup(db_path)
    app.state.integrity = {"status": "checking", "detail": None, "checked_at": None}

    def check():
        app.state.integrity = snapshots.check_integrity(db_path)
        if app.state.integrity["status"] != "ok":
            log.error("The review database failed its integrity check: %s", app.state.integrity["detail"])

    threading.Thread(target=check, name="integrity-check", daemon=True).start()
    app.state.snapshot_scheduler = snapshots.Scheduler(db_path)
    app.state.snapshot_scheduler.start()
    app.state.checkpointer = versions.Checkpointer(db_path, lambda: snapshots.load_settings(db_path))
    app.state.checkpointer.start()


def stop(app) -> None:
    for name in ("checkpointer", "snapshot_scheduler"):
        worker = getattr(app.state, name, None)
        if worker is not None:
            worker.stop()


@router.get("/settings/database/integrity", response_model=DatabaseIntegrityResult)
def get_integrity(request: Request) -> DatabaseIntegrityResult:
    """Whether the live database passed its startup check (`checking` while
    it runs), and the snapshot restoring would use when it failed."""
    state = request.app.state
    integrity = getattr(state, "integrity", None)
    if integrity is None:
        # Started without the server's startup (tests): check now.
        integrity = state.integrity = snapshots.check_integrity(state.db_path)
    newest = (
        snapshot_info(snapshots.newest_good(state.db_path))
        if integrity["status"] == "failed"
        else None
    )
    return DatabaseIntegrityResult(
        status="ok",
        integrity=integrity["status"],
        detail=integrity.get("detail"),
        checked_at=integrity.get("checked_at"),
        newest_good=newest,
    )


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------


def _settings_model(settings: snapshots.RecoverySettings) -> RecoverySettingsModel:
    return RecoverySettingsModel(**settings.__dict__)


@router.get("/settings/recovery", response_model=RecoverySettingsResult)
def get_recovery_settings(request: Request) -> RecoverySettingsResult:
    db_path = request.app.state.db_path
    settings = snapshots.load_settings(db_path)
    return RecoverySettingsResult(
        status="ok", settings=_settings_model(settings), archive_dir=snapshots.archive_dir(db_path, settings)
    )


_LIMIT_TEXT = {
    "daily_keep": "Keep between {low} and {high} daily snapshots.",
    "weekly_keep": "Keep between {low} and {high} weekly snapshots.",
    "event_days": "Keep other snapshots for {low} to {high} days.",
    "checkpoint_minutes": "Make a checkpoint every {low} to {high} minutes of changes.",
    "checkpoint_all_hours": "Keep every checkpoint for {low} to {high} hours.",
    "checkpoint_daily_days": "Keep one checkpoint a day for {low} to {high} days.",
    "checkpoint_weekly_days": "Keep one checkpoint a week for {low} to {high} days.",
    "version_event_days": "Keep other versions for {low} to {high} days.",
    "version_budget_mb": "The version history budget must be {low} to {high} MB (0: no budget).",
    "cleanup_after_months": "Suggest cleanup after {low} to {high} months (0: never).",
}


def _inside(path: str, folder: str) -> bool:
    path = os.path.normcase(os.path.abspath(path))
    folder = os.path.normcase(os.path.abspath(folder))
    try:
        return os.path.commonpath([path, folder]) == folder
    except ValueError:  # different drives
        return False


@router.put("/settings/recovery", response_model=RecoverySettingsResult)
def put_recovery_settings(payload: RecoverySettingsModel, request: Request) -> RecoverySettingsResult:
    db_path = request.app.state.db_path
    for name, (low, high) in snapshots.LIMITS.items():
        if not low <= getattr(payload, name) <= high:
            return RecoverySettingsResult(
                status="error", error=_LIMIT_TEXT[name].format(low=low, high=high)
            )
    second = (payload.second_location or "").strip() or None
    if second is not None:
        if not os.path.isdir(second):
            return RecoverySettingsResult(status="error", error=f"The folder does not exist: {second}")
        if not os.access(second, os.W_OK):
            return RecoverySettingsResult(status="error", error=f"The folder cannot be written to: {second}")
        if _inside(second, snapshots.data_dir(db_path)):
            return RecoverySettingsResult(
                status="error",
                error="Choose a folder outside the app's own data folder: a second copy there "
                "would be lost with the first.",
            )
    archive = (payload.archive_folder or "").strip() or None
    if archive is not None:
        if not os.path.isdir(archive):
            return RecoverySettingsResult(status="error", error=f"The folder does not exist: {archive}")
        if not os.access(archive, os.W_OK):
            return RecoverySettingsResult(status="error", error=f"The folder cannot be written to: {archive}")
    settings = snapshots.normalize_settings(
        {**payload.model_dump(), "second_location": second, "archive_folder": archive}
    )
    try:
        snapshots.save_settings(db_path, settings)
    except OSError as e:
        return RecoverySettingsResult(status="error", error=f"Could not save the settings: {e}")
    maintain_later(db_path)
    return RecoverySettingsResult(
        status="ok", settings=_settings_model(settings), archive_dir=snapshots.archive_dir(db_path, settings)
    )


# ---------------------------------------------------------------------------
# Snapshots
# ---------------------------------------------------------------------------


@router.get("/settings/database/snapshots", response_model=SnapshotListResult)
def list_snapshots(request: Request) -> SnapshotListResult:
    db_path = request.app.state.db_path
    settings = snapshots.load_settings(db_path)
    state = snapshots.read_state(db_path)
    items = snapshots.list_snapshots(snapshots.snapshot_dir(db_path), "local")
    second = None
    if settings.second_location:
        items += snapshots.list_second_location(settings)
        second = SecondLocationStatus(
            path=settings.second_location,
            folder=snapshots.second_folder(settings),
            available=os.path.isdir(settings.second_location),
            error=state.get("second_error"),
            synced_at=state.get("second_synced_at"),
        )
    return SnapshotListResult(
        status="ok",
        directory=snapshots.snapshot_dir(db_path),
        snapshots=[snapshot_info(item) for item in items],
        second_location=second,
        last_error=state.get("last_error"),
        last_error_at=state.get("last_error_at"),
    )


@router.post("/settings/database/snapshots", response_model=SnapshotCreateResult)
def create_snapshot(request: Request) -> SnapshotCreateResult:
    """Back up now."""
    db_path = request.app.state.db_path
    try:
        item = snapshots.create_snapshot(db_path, snapshots.REASON_MANUAL)
    except (snapshots.SnapshotError, OSError, sqlite3.DatabaseError) as e:
        return SnapshotCreateResult(status="error", error=str(e))
    maintain_later(db_path)
    return SnapshotCreateResult(status="ok", snapshot=snapshot_info(item))


def _find(db_path: str, ref: SnapshotRef) -> dict:
    if ref.name is None:
        item = snapshots.newest_good(db_path)
        if item is None:
            raise snapshots.SnapshotError("There is no snapshot to restore.")
        return item
    return snapshots.find_snapshot(db_path, ref.name, ref.location, ref.host)


def _forget_database_state(state) -> None:
    """In-memory state that described the old database (as Reset database
    drops it). Detection runs in flight are told the beats were replaced."""
    state.beat_cache.clear()
    state.typical_rr_cache.clear()
    getattr(state, "recording_settings", {}).clear()
    getattr(state, "fresh_beats", set()).clear()
    for path in list(state.imported_files):
        bump_beat_epoch(state, path)
    # The snapshot was checked when it was unpacked: not read again here,
    # where every recording's edits wait on the locks held.
    state.integrity = {"status": "ok", "detail": None, "checked_at": snapshots._now_iso()}


@router.post("/settings/database/snapshots/restore", response_model=SnapshotRestoreResult)
def restore_snapshot(payload: SnapshotRef, request: Request) -> SnapshotRestoreResult:
    """Make a snapshot the live database. The database as it is now is kept as
    a `before-restore` snapshot first. The screen reloads afterwards."""
    state = request.app.state
    try:
        item = _find(state.db_path, payload)
        if not item["restorable"]:
            raise snapshots.SnapshotError(
                "This snapshot cannot be restored: it is damaged, or was made by a newer version of the app."
            )
        kept = snapshots.restore(
            state.db_path,
            item,
            gate=all_path_locks,
            after_swap=lambda: _forget_database_state(state),
        )
    except (snapshots.SnapshotError, OSError, sqlite3.DatabaseError) as e:
        return SnapshotRestoreResult(status="error", error=str(e))
    maintain_later(state.db_path)
    return SnapshotRestoreResult(status="ok", restored=snapshot_info(item), kept=snapshot_info(kept))


@router.get("/settings/database/snapshots/recordings", response_model=SnapshotRecordingsResult)
def snapshot_recordings(
    name: str, request: Request, location: str = "local", host: str | None = None
) -> SnapshotRecordingsResult:
    """The recordings whose reviews a snapshot holds, to recover one."""
    db_path = request.app.state.db_path
    try:
        item = snapshots.find_snapshot(db_path, name, location, host)
        recordings = snapshots.snapshot_recordings(snapshots.open_snapshot(db_path, item))
    except (snapshots.SnapshotError, OSError, sqlite3.DatabaseError) as e:
        return SnapshotRecordingsResult(status="error", error=str(e))
    return SnapshotRecordingsResult(
        status="ok",
        snapshot=snapshot_info(item),
        recordings=[SnapshotRecording(**r) for r in recordings],
    )


@router.post("/settings/database/snapshots/recover", response_model=SnapshotRecoverResult)
def recover_recording(payload: SnapshotRecoverRequest, request: Request) -> SnapshotRecoverResult:
    """Copy one recording's review out of a snapshot as a version of that
    recording: Version history in the review then restores it. The rest of
    the database is untouched."""
    db_path = request.app.state.db_path
    if payload.name is None:
        return SnapshotRecoverResult(status="error", error="Choose a snapshot.")
    try:
        item = snapshots.find_snapshot(db_path, payload.name, payload.location, payload.host)
        row, details = snapshots.recover_recording(
            db_path,
            snapshots.open_snapshot(db_path, item),
            payload.file_id,
        )
    except (snapshots.SnapshotError, OSError, sqlite3.DatabaseError) as e:
        return SnapshotRecoverResult(status="error", error=str(e))
    return SnapshotRecoverResult(
        status="ok", path=row["path"], version=ReviewVersionInfo(**details)
    )
