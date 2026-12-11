"""Version history per recording: Layer 2 of the recovery system (see
database_recovery_system.md).

A version is a saved copy of one recording's whole review (beats with their
flags and decisions, bad-data marks, arrhythmia ranges, manual beat edits,
the channel, settings and source report). Versions are made:

- before any action that replaces the review (event versions: a report
  replacing it, a restore, a re-detection that drops reviewed beats, a channel
  switch, Start fresh, continuing an earlier version, a recovery from a
  database snapshot), inside the same transaction as the action;
- automatically while the review changes (checkpoints: every few minutes of
  changes, when the user leaves the recording, when the app quits);
- on request (manual versions, optionally named).

The review is stored as one compressed, columnar payload (numpy arrays and
JSON in an .npz, never pickle) in `review_version_payloads`, keyed by a hash
of its content, so identical reviews are stored once however many versions
point at them. `review_versions` holds one row per version with the counts
the timeline shows, so listing never opens a payload.

Versions are kept by age, not by count (see `to_thin`); restoring one keeps
the review it replaces as a version first, and the restored version stays.

`files.review_revision` counts every change to a recording's review (see
db.TRIGGERS_SQL and db.mark_review_changed), and `files.versioned_revision`
is the revision version history last dealt with: a review changed since when
the first is above the second, found without reading any beats. Each change
is looked at once, so recordings with only detected beats (no version made)
cost nothing after.
"""

from __future__ import annotations

import hashlib
import io
import itertools
import json
import logging
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import numpy as np

from backend import db
from backend.locks import path_lock

log = logging.getLogger(__name__)

PAYLOAD_FORMAT = 1

KIND_EVENT = "event"
KIND_CHECKPOINT = "checkpoint"
KIND_MANUAL = "manual"

REASON_REPORT = "report"
REASON_RESTORE = "restore"
REASON_REDETECT = "redetect"
REASON_CHANNEL = "channel"
REASON_FRESH = "fresh"
REASON_EARLIER = "earlier"
REASON_SNAPSHOT = "snapshot"
# Brought back from a storage cleanup archive (backend/storage.py).
REASON_ARCHIVE = "archive"
REASON_CHECKPOINT = "checkpoint"
REASON_LEAVE = "leave"
REASON_QUIT = "quit"
REASON_MANUAL = "manual"
# The review as it was at a moment, rebuilt from the action log.
REASON_REBUILT = "rebuilt"
CHECKPOINT_REASONS = (REASON_CHECKPOINT, REASON_LEAVE, REASON_QUIT)

LABEL_MAX = 120

_STATES = ("unreviewed", "reviewed", "confirmed", "rejected")
_STATE_CODE = {name: code for code, name in enumerate(_STATES)}
_FLAG_COLUMNS = (
    "bradycardia_absolute",
    "tachycardia_absolute",
    "skipped_beat",
    "prem_beat",
    "abn_cluster",
    "any_arrhythmia",
    "other_arrhythmia",
)
_META_KEYS = (
    "channel",
    "beat_settings_json",
    "arrhythmia_settings_json",
    "source_report",
    "source_report_at",
    "file_updated_at",
)


# ---------------------------------------------------------------------------
# The review as data
# ---------------------------------------------------------------------------


@dataclass
class Review:
    """One recording's whole review, as stored in a version."""

    # channel, beat/arrhythmia settings JSON, source report (and when), and
    # file_updated_at (when the review was last saved).
    meta: dict = field(default_factory=dict)
    # ts, rr, r_amplitude, hr (float64); one int8 array per flag column (-1:
    # not evaluated); state (int8, see _STATES); uncertain (int8).
    beats: dict = field(default_factory=dict)
    # beat index -> reassigned_category / manual_added_at (few beats have one)
    categories: dict = field(default_factory=dict)
    manual_added: dict = field(default_factory=dict)
    marks: list = field(default_factory=list)
    ranges: list = field(default_factory=list)
    edits: list = field(default_factory=list)

    def counts(self) -> dict:
        state = self.beats.get("state", np.zeros(0, dtype=np.int8))
        uncertain = self.beats.get("uncertain", np.zeros(0, dtype=np.int8))
        return {
            "beats": int(len(state)),
            "reviewed": int((state != 0).sum()),
            "decided": int(((state == 2) | (state == 3)).sum()),
            "uncertain": int((uncertain != 0).sum()),
            "bad_data_marks": len(self.marks),
            "arrhythmia_ranges": len(self.ranges),
        }


_BEAT_FIELDS = (
    "ts",
    "rr",
    "r_amplitude",
    "hr",
    "review_state",
    "uncertain",
    "reassigned_category",
    "manual_added_at",
    *_FLAG_COLUMNS,
)
_MARK_FIELDS = ("start", "stop", "created_at", "updated_at")
_RANGE_FIELDS = ("start", "stop", "categories", "uncertain", "note", "created_at", "updated_at")
_EDIT_FIELDS = ("ts", "kind", "r_amplitude", "created_at")


def _read(conn: sqlite3.Connection, schema: str, table: str, fields, where: str, value, order: str) -> list[tuple]:
    """`fields` of the rows of `schema.table` where `where` = `value`, as
    plain tuples (a 150k-beat review reads several times faster than through
    sqlite3.Row). A column an older database lacks reads as NULL."""
    have = {row[1] for row in conn.execute(f"PRAGMA {schema}.table_info({table})")}
    columns = ", ".join(f'"{name}"' if name in have else "NULL" for name in fields)
    cursor = conn.cursor()
    cursor.row_factory = None
    return cursor.execute(
        f"SELECT {columns} FROM {schema}.{table} WHERE {where}=? ORDER BY {order}", (value,)
    ).fetchall()


def _review_from_rows(meta: dict, beat_rows, mark_rows, range_rows, edit_rows) -> Review:
    """A Review from rows read with `_read` (fields in the _*_FIELDS order)."""
    columns = dict(zip(_BEAT_FIELDS, zip(*beat_rows))) if beat_rows else {name: () for name in _BEAT_FIELDS}
    n = len(beat_rows)
    beats = {
        name: np.array(columns[name], dtype=np.float64).reshape(n) for name in ("ts", "rr", "r_amplitude", "hr")
    }
    beats["state"] = np.fromiter(
        (_STATE_CODE.get(value, 0) for value in columns["review_state"]), dtype=np.int8, count=n
    )
    beats["uncertain"] = np.fromiter((1 if value else 0 for value in columns["uncertain"]), dtype=np.int8, count=n)
    for name in _FLAG_COLUMNS:
        beats[name] = np.fromiter(
            (-1 if value is None else (1 if value else 0) for value in columns[name]), dtype=np.int8, count=n
        )
    return Review(
        meta={key: meta.get(key) for key in _META_KEYS},
        beats=beats,
        categories={i: value for i, value in enumerate(columns["reassigned_category"]) if value},
        manual_added={i: value for i, value in enumerate(columns["manual_added_at"]) if value},
        marks=[dict(zip(_MARK_FIELDS, row)) for row in mark_rows],
        ranges=[{**dict(zip(_RANGE_FIELDS, row)), "uncertain": int(row[3] or 0)} for row in range_rows],
        edits=[dict(zip(_EDIT_FIELDS, row)) for row in edit_rows],
    )


def _file_meta(file_row) -> dict:
    keys = file_row.keys()
    return {
        "channel": file_row["channel"],
        "beat_settings_json": file_row["beat_settings_json"],
        "arrhythmia_settings_json": file_row["arrhythmia_settings_json"],
        "source_report": file_row["source_report"] if "source_report" in keys else None,
        "source_report_at": file_row["source_report_at"] if "source_report_at" in keys else None,
        "file_updated_at": file_row["updated_at"],
    }


def load_review(conn: sqlite3.Connection, file_row, source: str = "main") -> Review:
    """The review saved for `file_row` in the database `source` ('main', or
    an attached snapshot 'snap'). Read it inside one transaction for a
    consistent copy."""
    if source not in ("main", "snap"):
        raise ValueError(f"Unknown review source: {source}")
    file_id = file_row["id"]
    return _review_from_rows(
        _file_meta(file_row),
        _read(conn, source, "beats", _BEAT_FIELDS, "file_id", file_id, "ts"),
        _read(conn, source, "bad_data_marks", _MARK_FIELDS, "file_id", file_id, "id"),
        _read(conn, source, "arrhythmia_ranges", _RANGE_FIELDS, "file_id", file_id, "id"),
        _read(conn, source, "manual_beat_edits", _EDIT_FIELDS, "file_id", file_id, "id"),
    )


def _meta_document(review: Review, *, for_hash: bool) -> dict:
    meta = dict(review.meta)
    if for_hash:
        # When the review was last saved is not part of what it holds.
        meta.pop("file_updated_at", None)
    return {
        "meta": meta,
        "categories": {str(i): v for i, v in sorted(review.categories.items())},
        "manual_added": {str(i): v for i, v in sorted(review.manual_added.items())},
        "marks": review.marks,
        "ranges": review.ranges,
        "edits": review.edits,
    }


def content_hash(review: Review) -> str:
    digest = hashlib.sha256()
    for name in sorted(review.beats):
        array = np.ascontiguousarray(review.beats[name])
        digest.update(name.encode())
        digest.update(array.dtype.str.encode())
        digest.update(array.tobytes())
    digest.update(json.dumps(_meta_document(review, for_hash=True), sort_keys=True).encode())
    return digest.hexdigest()


def encode(review: Review) -> bytes:
    buffer = io.BytesIO()
    document = json.dumps(_meta_document(review, for_hash=False), sort_keys=True).encode()
    np.savez_compressed(buffer, _doc=np.frombuffer(document, dtype=np.uint8), **review.beats)
    return buffer.getvalue()


def decode(payload: bytes, payload_format: int = PAYLOAD_FORMAT) -> Review:
    if payload_format != PAYLOAD_FORMAT:
        raise ValueError(f"This version was saved in a format this app cannot read ({payload_format}).")
    with np.load(io.BytesIO(payload), allow_pickle=False) as data:
        document = json.loads(bytes(data["_doc"]).decode())
        beats = {name: data[name] for name in data.files if name != "_doc"}
    return Review(
        meta=document["meta"],
        beats=beats,
        categories={int(i): v for i, v in document["categories"].items()},
        manual_added={int(i): v for i, v in document["manual_added"].items()},
        marks=document["marks"],
        ranges=document["ranges"],
        edits=document["edits"],
    )


def write_review(conn: sqlite3.Connection, file_id: int, review: Review) -> None:
    """Insert `review`'s beats, marks, ranges and manual edits as the review
    of `file_id` (the caller clears what was there and commits)."""
    db.mark_review_changed(conn, file_id)
    b = review.beats
    n = len(b["ts"])

    def flag_list(column):
        values = b.get(column)
        if values is None:
            return [None] * n
        return [None if v < 0 else v for v in values.tolist()]

    conn.executemany(
        "INSERT INTO beats (file_id, ts, rr, r_amplitude, hr, "
        + ", ".join(_FLAG_COLUMNS)
        + ", review_state, reassigned_category, manual_added_at, uncertain) VALUES ("
        + ", ".join("?" for _ in range(9 + len(_FLAG_COLUMNS)))
        + ")",
        zip(
            itertools.repeat(file_id),
            b["ts"].tolist(),
            b["rr"].tolist(),
            b["r_amplitude"].tolist(),
            b["hr"].tolist(),
            *(flag_list(column) for column in _FLAG_COLUMNS),
            (_STATES[code] for code in b["state"].tolist()),
            (review.categories.get(i) for i in range(n)),
            (review.manual_added.get(i) for i in range(n)),
            b["uncertain"].tolist(),
        ),
    )
    conn.executemany(
        "INSERT INTO bad_data_marks (file_id, start, stop, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
        [(file_id, m["start"], m["stop"], m["created_at"], m["updated_at"]) for m in review.marks],
    )
    conn.executemany(
        "INSERT INTO arrhythmia_ranges (file_id, start, stop, categories, uncertain, note, "
        "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (file_id, r["start"], r["stop"], r["categories"], r["uncertain"], r["note"], r["created_at"], r["updated_at"])
            for r in review.ranges
        ],
    )
    conn.executemany(
        "INSERT INTO manual_beat_edits (file_id, ts, kind, r_amplitude, created_at) VALUES (?, ?, ?, ?, ?)",
        [(file_id, e["ts"], e["kind"], e["r_amplitude"], e["created_at"]) for e in review.edits],
    )


# ---------------------------------------------------------------------------
# Versions
# ---------------------------------------------------------------------------


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def has_review_work(conn: sqlite3.Connection, file_id: int) -> bool:
    """Whether the recording's saved review holds anything a person did (not
    only detected beats): worth an automatic version."""
    return bool(
        conn.execute(
            "SELECT EXISTS(SELECT 1 FROM beats WHERE file_id=:id AND review_state != 'unreviewed') "
            "OR EXISTS(SELECT 1 FROM bad_data_marks WHERE file_id=:id) "
            "OR EXISTS(SELECT 1 FROM arrhythmia_ranges WHERE file_id=:id) "
            "OR EXISTS(SELECT 1 FROM manual_beat_edits WHERE file_id=:id)",
            {"id": file_id},
        ).fetchone()[0]
    )


def _store_payload(conn: sqlite3.Connection, digest: str, review: Review) -> None:
    if conn.execute(
        "SELECT 1 FROM main.review_version_payloads WHERE hash=?", (digest,)
    ).fetchone():
        return
    payload = encode(review)
    conn.execute(
        "INSERT INTO main.review_version_payloads (hash, payload_format, payload, payload_bytes) "
        "VALUES (?, ?, ?, ?)",
        (digest, PAYLOAD_FORMAT, payload, len(payload)),
    )


def insert_version(
    conn: sqlite3.Connection,
    key: tuple[str, int, float],
    review: Review,
    kind: str,
    reason: str,
    *,
    replaced_by: str | None = None,
    label: str | None = None,
    revision: int | None = None,
    created_at: str | None = None,
    digest: str | None = None,
) -> sqlite3.Row:
    """Add a version of `review` for the recording `key` (path, size, mtime).
    Part of the caller's transaction: nothing is committed here."""
    digest = digest or content_hash(review)
    _store_payload(conn, digest, review)
    counts = review.counts()
    path, size, mtime = key
    cursor = conn.execute(
        "INSERT INTO main.review_versions (path, size, mtime, created_at, kind, reason, "
        "replaced_by, label, pinned, revision, content_hash, beats, reviewed, decided, "
        "uncertain, bad_data_marks, arrhythmia_ranges, channel, source_report, file_updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            path,
            size,
            mtime,
            created_at or _now_iso(),
            kind,
            reason,
            replaced_by,
            label,
            revision,
            digest,
            counts["beats"],
            counts["reviewed"],
            counts["decided"],
            counts["uncertain"],
            counts["bad_data_marks"],
            counts["arrhythmia_ranges"],
            review.meta.get("channel"),
            review.meta.get("source_report"),
            review.meta.get("file_updated_at"),
        ),
    )
    return conn.execute("SELECT * FROM main.review_versions WHERE id=?", (cursor.lastrowid,)).fetchone()


def create_version(
    conn: sqlite3.Connection,
    file_row,
    kind: str,
    reason: str,
    *,
    replaced_by: str | None = None,
    label: str | None = None,
    source: str = "main",
    key: tuple[str, int, float] | None = None,
) -> sqlite3.Row:
    """Save the review of `file_row` (in database `source`) as a version of
    the recording `key` (default: the file row's own). Part of the caller's
    transaction: nothing is committed here."""
    review = load_review(conn, file_row, source)
    revision = file_row["review_revision"] if "review_revision" in file_row.keys() and source == "main" else None
    return insert_version(
        conn,
        key or (file_row["path"], file_row["size"], file_row["mtime"]),
        review,
        kind,
        reason,
        replaced_by=replaced_by,
        label=label,
        revision=revision,
    )


def list_versions(conn: sqlite3.Connection, path: str, size: int, mtime: float) -> list[sqlite3.Row]:
    """Every version of the recording, newest first."""
    return conn.execute(
        "SELECT * FROM review_versions WHERE path=? AND size=? AND mtime=? ORDER BY created_at DESC, id DESC",
        (path, size, mtime),
    ).fetchall()


def get_version(conn: sqlite3.Connection, version_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM review_versions WHERE id=?", (version_id,)).fetchone()


def newest_version(conn: sqlite3.Connection, key) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM review_versions WHERE path=? AND size=? AND mtime=? "
        "ORDER BY created_at DESC, id DESC LIMIT 1",
        key,
    ).fetchone()


def read_review(conn: sqlite3.Connection, version_row) -> Review:
    row = conn.execute(
        "SELECT payload, payload_format FROM review_version_payloads WHERE hash=?",
        (version_row["content_hash"],),
    ).fetchone()
    if row is None:
        raise LookupError("This version's contents are missing.")
    return decode(row["payload"], row["payload_format"])


def payload_bytes(conn: sqlite3.Connection, version_row) -> int:
    row = conn.execute(
        "SELECT payload_bytes FROM review_version_payloads WHERE hash=?", (version_row["content_hash"],)
    ).fetchone()
    return row[0] if row else 0


def keep_until(row, settings) -> str | None:
    """Until when retention keeps an event or manual version (None: pinned,
    or a checkpoint, which is thinned by age instead)."""
    if row["pinned"] or row["kind"] == KIND_CHECKPOINT:
        return None
    created = _parse(row["created_at"])
    if created is None:
        return None
    return (created + timedelta(days=settings.version_event_days)).isoformat()


def details(conn: sqlite3.Connection, row, settings, newest_id: int | None = None) -> dict:
    """What the app shows about a version."""
    return {
        "id": row["id"],
        "created_at": row["created_at"],
        "kind": row["kind"],
        "reason": row["reason"],
        "replaced_by": row["replaced_by"],
        "label": row["label"],
        "pinned": bool(row["pinned"]),
        "beats": row["beats"],
        "reviewed": row["reviewed"],
        "decided": row["decided"],
        "uncertain": row["uncertain"],
        "bad_data_marks": row["bad_data_marks"],
        "arrhythmia_ranges": row["arrhythmia_ranges"],
        "channel": row["channel"],
        "source_report": row["source_report"],
        "payload_bytes": payload_bytes(conn, row),
        "keep_until": keep_until(row, settings),
        "newest": newest_id is not None and row["id"] == newest_id,
    }


def info(conn: sqlite3.Connection, row, db_path: str, newest_id: int | None = None) -> dict | None:
    """`details` with the recovery settings of the database at `db_path`
    (None for no version)."""
    if row is None:
        return None
    from backend import snapshots

    return details(conn, row, snapshots.load_settings(db_path), newest_id)


def update_version(conn: sqlite3.Connection, version_id: int, *, pinned=None, label=db._UNSET) -> sqlite3.Row | None:
    sets, args = [], []
    if pinned is not None:
        sets.append("pinned=?")
        args.append(int(bool(pinned)))
    if label is not db._UNSET:
        text = (label or "").strip()[:LABEL_MAX] or None
        sets.append("label=?")
        args.append(text)
    if sets:
        conn.execute(f"UPDATE review_versions SET {', '.join(sets)} WHERE id=?", (*args, version_id))
        conn.commit()
    return get_version(conn, version_id)


def move_versions(conn: sqlite3.Connection, path: str, old: tuple[int, float], new: tuple[int, float]) -> None:
    """The recording was saved again on disk and its review moved with it
    (db.adopt_previous_version): its versions follow. Part of the caller's
    transaction."""
    conn.execute(
        "UPDATE review_versions SET size=?, mtime=? WHERE path=? AND size=? AND mtime=?",
        (new[0], new[1], path, old[0], old[1]),
    )


# ---------------------------------------------------------------------------
# Restoring
# ---------------------------------------------------------------------------


def restore_version(conn: sqlite3.Connection, version_row, log=None) -> tuple[int, sqlite3.Row | None]:
    """Make the version the recording's saved review, in one transaction. The
    review saved now is kept as a version first (when it holds anything), so
    a restore can itself be undone; the restored version stays in the
    timeline. Returns (the file's id, the version kept of the replaced
    review). Raises LookupError if the version is gone.

    The action log records it as a restore, or as `log(conn, kept)` says (an
    undo of an action that replaced the review), in the same transaction."""
    # Decoded in full before anything changes.
    review = read_review(conn, version_row)
    key = (version_row["path"], version_row["size"], version_row["mtime"])
    try:
        conn.execute("BEGIN IMMEDIATE")
        if get_version(conn, version_row["id"]) is None:
            raise LookupError("That version is no longer kept.")
        current = db.get_file_row(conn, *key)
        kept = None
        if current is not None:
            if db.has_saved_review(conn, current["id"]):
                kept = create_version(conn, current, KIND_EVENT, REASON_RESTORE)
            db.clear_file_rows(conn, current["id"])
        meta = review.meta
        file_id = db.upsert_file(
            conn,
            *key,
            channel=meta.get("channel"),
            beat_settings_json=meta.get("beat_settings_json"),
            arrhythmia_settings_json=meta.get("arrhythmia_settings_json"),
            source_report=meta.get("source_report"),
            source_report_at=meta.get("source_report_at"),
            commit=False,
        )
        write_review(conn, file_id, review)
        if meta.get("file_updated_at"):
            conn.execute("UPDATE files SET updated_at=? WHERE id=?", (meta["file_updated_at"], file_id))
        # The review now is the restored version: no checkpoint of it needed.
        revision = conn.execute("SELECT review_revision FROM files WHERE id=?", (file_id,)).fetchone()[0]
        _mark_versioned(conn, file_id, revision, commit=False)
        if log is None:
            from backend import actions

            actions.record_bulk(conn, key, REASON_RESTORE, kept, commit=False)
        else:
            log(conn, kept)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return file_id, kept


def review_database(review: Review, key: tuple[str, int, float]) -> tuple[sqlite3.Connection, sqlite3.Row]:
    """A throwaway in-memory database holding only `review`, as the review of
    `key`: for code that reads a review from the database (writing a report
    of a version). Returns (the connection, the files row)."""
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(db.SCHEMA_SQL)
    meta = review.meta
    file_id = db.upsert_file(
        conn,
        *key,
        channel=meta.get("channel"),
        beat_settings_json=meta.get("beat_settings_json"),
        arrhythmia_settings_json=meta.get("arrhythmia_settings_json"),
        source_report=meta.get("source_report"),
        source_report_at=meta.get("source_report_at"),
        commit=False,
    )
    write_review(conn, file_id, review)
    if meta.get("file_updated_at"):
        conn.execute("UPDATE files SET updated_at=? WHERE id=?", (meta["file_updated_at"], file_id))
    conn.commit()
    return conn, db.get_file_row(conn, *key)


# ---------------------------------------------------------------------------
# Comparing
# ---------------------------------------------------------------------------


def _ts_keys(review: Review) -> np.ndarray:
    return np.round(review.beats["ts"], 6)


def compare(version: Review, current: Review | None) -> dict:
    """What differs between a version and the review now (`current`, None
    when nothing is saved): what restoring the version would change."""
    current = current or Review(beats={k: v[:0] for k, v in version.beats.items()})
    v_ts, c_ts = _ts_keys(version), _ts_keys(current)
    common, v_idx, c_idx = np.intersect1d(v_ts, c_ts, assume_unique=False, return_indices=True)
    out = {
        "beats_only_in_version": int(len(v_ts) - len(common)),
        "beats_only_now": int(len(c_ts) - len(common)),
        "decisions_differ": int((version.beats["state"][v_idx] != current.beats["state"][c_idx]).sum()),
        "uncertain_differ": int((version.beats["uncertain"][v_idx] != current.beats["uncertain"][c_idx]).sum()),
        "categories_differ": 0,
    }
    flags_differ = np.zeros(len(common), dtype=bool)
    for column in _FLAG_COLUMNS:
        if column in version.beats and column in current.beats:
            flags_differ |= version.beats[column][v_idx] != current.beats[column][c_idx]
    chosen_differ = np.array(
        [version.categories.get(int(i)) != current.categories.get(int(j)) for i, j in zip(v_idx, c_idx)],
        dtype=bool,
    )
    out["categories_differ"] = int((flags_differ | chosen_differ).sum()) if len(common) else 0

    def spans(items, keys):
        return {tuple(item.get(k) for k in keys) for item in items}

    mark_keys = ("start", "stop")
    range_keys = ("start", "stop", "categories", "uncertain", "note")
    v_marks, c_marks = spans(version.marks, mark_keys), spans(current.marks, mark_keys)
    v_ranges, c_ranges = spans(version.ranges, range_keys), spans(current.ranges, range_keys)
    out.update(
        marks_only_in_version=len(v_marks - c_marks),
        marks_only_now=len(c_marks - v_marks),
        ranges_only_in_version=len(v_ranges - c_ranges),
        ranges_only_now=len(c_ranges - v_ranges),
        channel_differs=version.meta.get("channel") != current.meta.get("channel") and bool(current.beats["ts"].size),
        settings_differ=(
            version.meta.get("beat_settings_json") != current.meta.get("beat_settings_json")
            or version.meta.get("arrhythmia_settings_json") != current.meta.get("arrhythmia_settings_json")
        )
        and bool(current.beats["ts"].size),
    )
    out["identical"] = not any(
        v for k, v in out.items() if k not in ("identical",)
    )
    return out


# ---------------------------------------------------------------------------
# Retention
# ---------------------------------------------------------------------------


def _parse(text) -> datetime | None:
    try:
        moment = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def to_thin(rows, settings, now: datetime | None = None) -> list[int]:
    """The ids retention drops from one recording's versions `rows`:

    - checkpoints: all from the last `checkpoint_all_hours`, then the newest
      per day up to `checkpoint_daily_days`, then the newest per week up to
      `checkpoint_weekly_days`; older ones go;
    - event and manual versions: kept `version_event_days`;
    - pinned versions, the recording's newest version, and any whose date
      cannot be read are always kept."""
    now = now or datetime.now(timezone.utc)
    ordered = sorted(rows, key=lambda r: (r["created_at"] or "", r["id"]), reverse=True)
    if not ordered:
        return []
    drop = []
    days_seen: set = set()
    weeks_seen: set = set()
    for index, row in enumerate(ordered):
        moment = _parse(row["created_at"])
        if index == 0 or row["pinned"] or moment is None:
            continue
        age = now - moment
        if row["kind"] != KIND_CHECKPOINT:
            if age > timedelta(days=settings.version_event_days):
                drop.append(row["id"])
            continue
        if age <= timedelta(hours=settings.checkpoint_all_hours):
            continue
        local = moment.astimezone()
        if age <= timedelta(days=settings.checkpoint_daily_days):
            day = local.date()
            if day in days_seen:
                drop.append(row["id"])
            days_seen.add(day)
            continue
        if age <= timedelta(days=settings.checkpoint_weekly_days):
            week = local.isocalendar()[:2]
            if week in weeks_seen:
                drop.append(row["id"])
            weeks_seen.add(week)
            continue
        drop.append(row["id"])
    return drop


def _collect_garbage(conn: sqlite3.Connection) -> None:
    conn.execute(
        "DELETE FROM review_version_payloads WHERE NOT EXISTS "
        "(SELECT 1 FROM review_versions v WHERE v.content_hash = review_version_payloads.hash)"
    )


def thin(conn: sqlite3.Connection, settings, key=None) -> int:
    """Apply retention to one recording's versions (`key`), or to every
    recording's. Commits. Returns how many versions went."""
    if key is not None:
        groups = [list_versions(conn, *key)]
    else:
        rows = conn.execute("SELECT * FROM review_versions ORDER BY path, size, mtime").fetchall()
        groups = [list(g) for _, g in itertools.groupby(rows, key=lambda r: (r["path"], r["size"], r["mtime"]))]
    ids = [i for group in groups for i in to_thin(group, settings)]
    if ids:
        for start in range(0, len(ids), 500):
            chunk = ids[start : start + 500]
            conn.execute(f"DELETE FROM review_versions WHERE id IN ({', '.join('?' for _ in chunk)})", chunk)
        _collect_garbage(conn)
    conn.commit()
    if ids:
        db.reclaim_space(conn)
    return len(ids)


def usage(conn: sqlite3.Connection) -> dict:
    row = conn.execute(
        "SELECT COUNT(*) AS payloads, COALESCE(SUM(payload_bytes), 0) AS bytes FROM review_version_payloads"
    ).fetchone()
    versions = conn.execute("SELECT COUNT(*) FROM review_versions").fetchone()[0]
    recordings = conn.execute(
        "SELECT COUNT(*) FROM (SELECT 1 FROM review_versions GROUP BY path, size, mtime)"
    ).fetchone()[0]
    return {"bytes": row["bytes"], "versions": versions, "recordings": recordings}


def thin_to_budget(conn: sqlite3.Connection, budget_bytes: int) -> int:
    """Remove the oldest checkpoints that are not pinned and not a
    recording's newest version until version history fits `budget_bytes`
    (or none are left). Commits. Returns how many went."""
    removed = 0
    newest = {
        r["id"]
        for r in conn.execute(
            "SELECT id FROM review_versions v WHERE id = (SELECT id FROM review_versions w "
            "WHERE w.path=v.path AND w.size=v.size AND w.mtime=v.mtime "
            "ORDER BY created_at DESC, id DESC LIMIT 1)"
        )
    }
    candidates = conn.execute(
        "SELECT id FROM review_versions WHERE kind=? AND pinned=0 ORDER BY created_at, id", (KIND_CHECKPOINT,)
    ).fetchall()
    for row in candidates:
        if usage(conn)["bytes"] <= budget_bytes:
            break
        if row["id"] in newest:
            continue
        conn.execute("DELETE FROM review_versions WHERE id=?", (row["id"],))
        _collect_garbage(conn)
        removed += 1
    conn.commit()
    if removed:
        db.reclaim_space(conn)
    return removed


# ---------------------------------------------------------------------------
# Checkpoints
# ---------------------------------------------------------------------------


def checkpoint(db_path: str, key: tuple[str, int, float], reason: str = REASON_CHECKPOINT) -> sqlite3.Row | None:
    """Save the recording's review as a checkpoint, unless it holds no review
    work or has not changed since its newest version. Read in one read
    transaction (writers are not held up), then inserted in a short write
    one under the recording's lock, which checks again that the change is
    still not dealt with: a leave or quit checkpoint racing the background
    one makes one version, not two, and a database restore (which holds
    every lock) is never written into half-way. Returns the version, or None
    when none was needed."""
    conn = db.connect(db_path)
    try:
        conn.execute("BEGIN")
        row = db.get_file_row(conn, *key)
        if row is None or row["versioned_revision"] >= row["review_revision"]:
            conn.rollback()
            return None
        revision = row["review_revision"]
        if not has_review_work(conn, row["id"]):
            conn.rollback()
            _mark_versioned(conn, row["id"], revision)
            return None
        newest = newest_version(conn, key)
        review = load_review(conn, row)
        conn.rollback()  # end the read transaction
        digest = content_hash(review)
        if newest is not None and newest["content_hash"] == digest:
            # Changed and changed back: nothing new to keep.
            _mark_versioned(conn, row["id"], revision)
            return None
        with path_lock(key[0]):
            conn.execute("BEGIN IMMEDIATE")
            now = db.get_file_row(conn, *key)
            if now is None or now["id"] != row["id"] or now["versioned_revision"] >= revision:
                conn.rollback()
                return None
            version = insert_version(conn, key, review, KIND_CHECKPOINT, reason, revision=revision, digest=digest)
            _mark_versioned(conn, row["id"], revision, commit=False)
            conn.commit()
            return version
    except BaseException:
        if conn.in_transaction:
            conn.rollback()
        raise
    finally:
        conn.close()


def _mark_versioned(conn: sqlite3.Connection, file_id: int, revision: int, *, commit: bool = True) -> None:
    """Version history has dealt with the review up to `revision`."""
    conn.execute(
        "UPDATE files SET versioned_revision = MAX(versioned_revision, ?) WHERE id=?", (revision, file_id)
    )
    if commit:
        conn.commit()


def changed_recordings(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Files rows whose review changed since version history last dealt with
    it."""
    return conn.execute("SELECT * FROM files WHERE review_revision > versioned_revision").fetchall()


def checkpoint_all(db_path: str, reason: str) -> int:
    """A checkpoint of every recording changed since its newest version
    (when the app quits). Returns how many were made."""
    conn = db.connect(db_path)
    try:
        keys = [(r["path"], r["size"], r["mtime"]) for r in changed_recordings(conn)]
    finally:
        conn.close()
    made = 0
    for key in keys:
        try:
            if checkpoint(db_path, key, reason) is not None:
                made += 1
        except Exception:
            log.exception("Checkpoint of %s failed", key[0])
    return made


class Checkpointer:
    """Background checkpoints: a recording whose review has been changing for
    `checkpoint_minutes` gets a checkpoint, then the timer starts again with
    the next change. Also thins version history at startup and after each
    checkpoint. Looks every `poll` seconds: what changed is read from
    `files.review_revision`, kept up by triggers, so no write path needs to
    call in here."""

    def __init__(self, db_path: str, load_settings, poll: float = 60, first_delay: float = 30):
        self.db_path = db_path
        self.load_settings = load_settings
        self.poll = poll
        self.first_delay = first_delay
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        # key -> when its review was first seen changed since its last version
        self._dirty_since: dict = {}
        # files.id -> the revision last looked at
        self._seen: dict = {}

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="version-checkpointer", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def _run(self) -> None:
        if self._stop.wait(self.first_delay):
            return
        try:
            self.thin_all()
        except Exception:
            log.exception("Thinning version history failed")
        while True:
            try:
                self.tick()
            except Exception:
                log.exception("Checkpoint pass failed")
            if self._stop.wait(self.poll):
                return

    def thin_all(self) -> None:
        conn = db.connect(self.db_path)
        try:
            thin(conn, self.load_settings())
        finally:
            conn.close()

    def tick(self, now: float | None = None) -> int:
        settings = self.load_settings()
        now = time.monotonic() if now is None else now
        conn = db.connect(self.db_path)
        try:
            for row in changed_recordings(conn):
                key = (row["path"], row["size"], row["mtime"])
                if self._seen.get(row["id"]) != row["review_revision"]:
                    self._seen[row["id"]] = row["review_revision"]
                    self._dirty_since.setdefault(key, now)
        finally:
            conn.close()
        made = 0
        due = [k for k, since in self._dirty_since.items() if now - since >= settings.checkpoint_minutes * 60]
        for key in due:
            self._dirty_since.pop(key, None)
            try:
                version = checkpoint(self.db_path, key)
            except Exception:
                log.exception("Checkpoint of %s failed", key[0])
                continue
            if version is not None:
                made += 1
                conn = db.connect(self.db_path)
                try:
                    thin(conn, settings, key)
                finally:
                    conn.close()
        return made


# ---------------------------------------------------------------------------
# Migration from review backups (schema 5 -> 6)
# ---------------------------------------------------------------------------

_OLD_REASONS = {
    "(continued the review of an earlier version)": REASON_EARLIER,
    "(recovered from a database snapshot)": REASON_SNAPSHOT,
    "(restored an earlier review)": REASON_RESTORE,
    "(beat detection was run again)": REASON_REDETECT,
    "(switched channel)": REASON_CHANNEL,
    "(started fresh)": REASON_FRESH,
}
_OLD_TABLES = (
    "backup_beats",
    "backup_bad_data_marks",
    "backup_arrhythmia_ranges",
    "backup_manual_beat_edits",
    "review_backups",
)


def migrate_backups(conn: sqlite3.Connection) -> int:
    """Turn every review backup into an event version with the same reason,
    time, report and contents, then drop the backup tables. Part of the
    schema upgrade's transaction. Returns how many were converted."""
    if not conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='review_backups'"
    ).fetchone():
        return 0
    converted = 0
    for backup in conn.execute("SELECT * FROM review_backups ORDER BY id").fetchall():
        reason = _OLD_REASONS.get(backup["replaced_by"], REASON_REPORT)
        meta = {
            "channel": backup["channel"],
            "beat_settings_json": backup["beat_settings_json"],
            "arrhythmia_settings_json": backup["arrhythmia_settings_json"],
            "source_report": backup["source_report"],
            "source_report_at": backup["source_report_at"],
            "file_updated_at": backup["file_updated_at"],
        }
        bid = backup["id"]
        review = _review_from_rows(
            meta,
            _read(conn, "main", "backup_beats", _BEAT_FIELDS, "backup_id", bid, "ts"),
            _read(conn, "main", "backup_bad_data_marks", _MARK_FIELDS, "backup_id", bid, "rowid"),
            _read(conn, "main", "backup_arrhythmia_ranges", _RANGE_FIELDS, "backup_id", bid, "rowid"),
            _read(conn, "main", "backup_manual_beat_edits", _EDIT_FIELDS, "backup_id", bid, "rowid"),
        )
        insert_version(
            conn,
            (backup["path"], backup["size"], backup["mtime"]),
            review,
            KIND_EVENT,
            reason,
            replaced_by=backup["replaced_by"] if reason == REASON_REPORT else None,
            created_at=backup["created_at"],
        )
        converted += 1
    for table in _OLD_TABLES:
        conn.execute(f"DROP TABLE IF EXISTS {table}")
    return converted
