"""Routes for the action log (Layer 3 of the recovery system, see
database_recovery_system.md and backend/actions.py): undo and redo, what
they would do now, a recording's or one beat's / mark's / range's history,
and the review as it was at a moment, kept as a version."""

import sqlite3

import pandas as pd
from fastapi import APIRouter, Request

from backend import actions, categories, db, versions
from backend.db_routes import _mark_model, _range_model, _to_bool, version_info
from backend.locks import path_lock
from backend.version_routes import _thin, after_restore
from backend.models import (
    ActionListResult,
    PersistedBeat,
    ReviewAction,
    UndoRequest,
    UndoResult,
    UndoStateResult,
    VersionAtRequest,
    VersionCreateResult,
)

router = APIRouter(prefix="/files", tags=["actions"])


def _key(request: Request, path: str):
    imported = request.app.state.imported_files.get(path)
    if imported is None or imported.status != "ok":
        raise LookupError(f"File not imported: {path}")
    return (path, imported.size, imported.modified_time)


def _action(entry: dict | None) -> ReviewAction | None:
    return ReviewAction(**entry) if entry else None


def _state(conn, key) -> dict:
    now = actions.undo_state(conn, key)
    return {"undo": _action(now["undo"]), "redo": _action(now["redo"])}


@router.get("/actions/state", response_model=UndoStateResult)
def undo_state(path: str, request: Request) -> UndoStateResult:
    try:
        key = _key(request, path)
    except LookupError as e:
        return UndoStateResult(status="error", error=str(e))
    conn = db.connect(request.app.state.db_path)
    try:
        return UndoStateResult(status="ok", **_state(conn, key))
    finally:
        conn.close()


@router.get("/actions", response_model=ActionListResult)
def list_actions(
    path: str,
    request: Request,
    target: str | None = None,
    beat: float | None = None,
    limit: int = 200,
) -> ActionListResult:
    """The recording's log, newest first; only `target`'s (beat:<ts>,
    mark:<id>, range:<id>) when given, or the beat's at time `beat`."""
    try:
        key = _key(request, path)
    except LookupError as e:
        return ActionListResult(status="error", error=str(e))
    if beat is not None:
        target = actions.beat_target(beat)
    conn = db.connect(request.app.state.db_path)
    try:
        entries = actions.list_actions(conn, key, target, max(1, min(limit, 1000)))
        return ActionListResult(status="ok", actions=[ReviewAction(**entry) for entry in entries])
    finally:
        conn.close()


def _persisted(row) -> PersistedBeat:
    return PersistedBeat(
        ts=row["ts"],
        rr=row["rr"],
        r_amplitude=row["r_amplitude"],
        hr=row["hr"],
        manual_added_at=row["manual_added_at"],
        **{col: _to_bool(row[col]) for col in categories.ALL_OPTIONAL_COLUMNS},
        review_state=row["review_state"],
        reassigned_category=row["reassigned_category"],
        uncertain=bool(row["uncertain"]),
    )


def _patch_cache(state, path: str, beat_rows: dict[float, sqlite3.Row | None]) -> None:
    """Bring the in-memory beats in line with the rows undo / redo changed
    (`beat_rows`: ts -> its row now, None: gone). Works on a copy that then
    replaces the cache entry, like every other edit: window requests may be
    reading the cached frame. No cache entry: nothing to do."""
    cached = state.beat_cache.get(path)
    if cached is None or not beat_rows:
        return
    frame = cached.copy()
    gone = [ts for ts, row in beat_rows.items() if row is None]
    if gone:
        frame = frame[~frame["ts"].isin(gone)]
    present = {ts: row for ts, row in beat_rows.items() if row is not None}
    known = set(frame["ts"].tolist())
    added = [row for ts, row in present.items() if ts not in known]
    if added:
        if "manual_added_at" not in frame.columns and any(row["manual_added_at"] for row in added):
            frame = frame.assign(manual_added_at=None)
        new_rows = []
        for row in added:
            item = {column: None for column in frame.columns}
            item.update(ts=row["ts"], RR=row["rr"], R_amplitude=row["r_amplitude"], HR=row["hr"])
            if "beats" in item:
                item["beats"] = 1
            new_rows.append(item)
        frame = pd.concat([frame, pd.DataFrame(new_rows, columns=frame.columns)], ignore_index=True)
    frame = frame.sort_values("ts").reset_index(drop=True)
    if present and "uncertain" not in frame.columns:
        frame["uncertain"] = False
    for ts, row in present.items():
        mask = frame["ts"] == ts
        if not mask.any():
            continue
        values = {
            "RR": row["rr"],
            "R_amplitude": row["r_amplitude"],
            "HR": row["hr"],
            "review_state": row["review_state"],
            "reassigned_category": row["reassigned_category"],
            "uncertain": bool(row["uncertain"]),
        }
        if "manual_added_at" in frame.columns:
            values["manual_added_at"] = row["manual_added_at"]
        for col in categories.ALL_OPTIONAL_COLUMNS:
            value = _to_bool(row[col])
            if col not in frame.columns:
                if value is None:
                    continue
                frame[col] = None
            # A plain bool column can't hold a NULL flag.
            if value is None and frame[col].dtype == bool:
                frame[col] = frame[col].astype(object)
            values[col] = value
        for col, value in values.items():
            if col in ("review_state", "reassigned_category", "manual_added_at") and col in frame.columns:
                if frame[col].dtype != object:
                    frame[col] = frame[col].astype(object)
            frame.loc[mask, col] = value
    state.beat_cache[path] = frame


def _undo_by_restore(request: Request, payload: UndoRequest) -> UndoResult:
    """Undo an action that replaced the whole review: restore the version it
    points at (the review saved now is kept as a version first)."""
    state = request.app.state
    with path_lock(payload.path):
        conn = db.connect(state.db_path)
        try:
            key = _key(request, payload.path)
            entry = actions.next_undo(conn, key)
            if entry is None or entry["action"] != actions.ACTION_BULK:
                return UndoResult(status="error", error="The last change is not one that replaced the review.", **_state(conn, key))
            version = versions.get_version(conn, entry["version_id"]) if entry["version_id"] else None
            if version is None:
                return UndoResult(status="error", error="Can't undo further: the review before that was not kept.", **_state(conn, key))
            file_id, _kept = versions.restore_version(
                conn, version, log=lambda c, kept: actions.undo_bulk(c, key, entry["id"], kept)
            )
            beat_rows = conn.execute("SELECT * FROM beats WHERE file_id=? ORDER BY ts", (file_id,)).fetchall()
            after_restore(state, payload.path, beat_rows)
            result = UndoResult(
                status="ok",
                action=_action(actions.entry_of(entry)),
                version=version_info(conn, version, state.db_path),
                **_state(conn, key),
            )
        except (LookupError, ValueError) as e:
            return UndoResult(status="error", error=str(e))
        except sqlite3.DatabaseError as e:
            return UndoResult(status="error", error=str(e))
        finally:
            conn.close()
    _thin(state.db_path, key)
    return result


def _step(request: Request, payload: UndoRequest, redo: bool) -> UndoResult:
    if payload.restore and not redo:
        return _undo_by_restore(request, payload)
    state = request.app.state
    with path_lock(payload.path):
        conn = db.connect(state.db_path)
        try:
            key = _key(request, payload.path)
            file_row = db.get_file_row(conn, *key)
            if file_row is None:
                # Nothing saved now (Start fresh): only a bulk entry can be
                # undone, by restoring the version it points at.
                file_row = {"id": None, "path": key[0], "size": key[1], "mtime": key[2]}
            try:
                outcome = actions.redo(conn, file_row) if redo else actions.undo(conn, file_row)
            except actions.UndoError as e:
                word = "redo" if redo else "undo"
                return UndoResult(
                    status="error",
                    error=f"Can't {word} the last change: {e}.",
                    **_state(conn, key),
                )
            if isinstance(outcome, dict):
                version = versions.get_version(conn, outcome["version_id"]) if outcome["version_id"] else None
                info = version_info(conn, version, state.db_path)
                if info is None:
                    return UndoResult(
                        status="error",
                        error="Can't undo further: the review before that was not kept.",
                        action=_action(outcome),
                        **_state(conn, key),
                    )
                return UndoResult(status="needs_restore", action=_action(outcome), version=info, **_state(conn, key))
            file_id = outcome.file_id
            if file_id is not None:
                db._touch_file(conn, file_id)
                conn.commit()
            times = actions.changed_beat_times(outcome.changes)
            rows = {
                ts: conn.execute("SELECT * FROM beats WHERE file_id=? AND ts=?", (file_id, ts)).fetchone()
                for ts in times
            }
            tables = actions.changed_tables(outcome.changes)
            marks = ranges = None
            if "bad_data_marks" in tables:
                marks = [
                    _mark_model(row)
                    for row in conn.execute(
                        "SELECT * FROM bad_data_marks WHERE file_id=? ORDER BY id", (file_id,)
                    ).fetchall()
                ]
            if "arrhythmia_ranges" in tables:
                ranges = [_range_model(row) for row in db.list_arrhythmia_ranges(conn, file_id)]
            _patch_cache(state, payload.path, rows)
            return UndoResult(
                status="ok",
                action=_action(outcome.entry),
                beats=[_persisted(row) for row in rows.values() if row is not None],
                removed_beats=[ts for ts, row in rows.items() if row is None],
                bad_data_marks=marks,
                arrhythmia_ranges=ranges,
                **_state(conn, key),
            )
        except LookupError as e:
            return UndoResult(status="error", error=str(e))
        except sqlite3.DatabaseError as e:
            return UndoResult(status="error", error=str(e))
        finally:
            conn.close()


@router.post("/undo", response_model=UndoResult)
def undo(payload: UndoRequest, request: Request) -> UndoResult:
    """Undo the recording's latest review action (a beat's review, a beat
    added or removed, a bad-data mark or arrhythmia range). An action that
    replaced the whole review answers `needs_restore` with the version to
    restore instead."""
    return _step(request, payload, redo=False)


@router.post("/redo", response_model=UndoResult)
def redo(payload: UndoRequest, request: Request) -> UndoResult:
    return _step(request, payload, redo=True)


@router.post("/versions/at", response_model=VersionCreateResult)
def version_at(payload: VersionAtRequest, request: Request) -> VersionCreateResult:
    """Rebuild the review as it was at `time` and keep it as a version
    (reason `rebuilt`), to compare, export or restore like any other."""
    db_path = request.app.state.db_path
    with path_lock(payload.path):
        conn = db.connect(db_path)
        try:
            key = _key(request, payload.path)
            conn.execute("BEGIN")
            if payload.before_action is not None:
                moment = actions.moment_before(conn, key, payload.before_action)
            else:
                moment = payload.time or ""
            review = actions.review_at(conn, key, moment)
            conn.rollback()
            if not len(review.beats.get("ts", ())) and not review.marks and not review.ranges:
                return VersionCreateResult(status="error", error="Nothing was saved for this recording then.")
            label = (payload.label or "").strip()[: versions.LABEL_MAX] or None
            conn.execute("BEGIN IMMEDIATE")
            row = versions.insert_version(conn, key, review, versions.KIND_MANUAL, versions.REASON_REBUILT, label=label)
            conn.commit()
            newest = versions.newest_version(conn, key)
            return VersionCreateResult(
                status="ok", version=version_info(conn, row, db_path, newest["id"] if newest else None)
            )
        except (LookupError, actions.RebuildError, ValueError) as e:
            if conn.in_transaction:
                conn.rollback()
            return VersionCreateResult(status="error", error=str(e))
        except sqlite3.DatabaseError as e:
            if conn.in_transaction:
                conn.rollback()
            return VersionCreateResult(status="error", error=str(e))
        finally:
            conn.close()
