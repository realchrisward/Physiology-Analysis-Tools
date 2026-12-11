import bisect
import itertools
import logging
import os
import re
import shutil
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from typing import NamedTuple

import pandas as pd

from backend import categories

_UNSET = object()

OPTIONAL_BEAT_COLUMNS = categories.ALL_OPTIONAL_COLUMNS

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    path TEXT NOT NULL,
    size INTEGER NOT NULL,
    mtime REAL NOT NULL,
    channel TEXT,
    beat_settings_json TEXT,
    arrhythmia_settings_json TEXT,
    updated_at TEXT NOT NULL,
    -- The report this file's review was taken from ("Replace my review with
    -- this report"), and when. Cleared when beats are detected afresh.
    source_report TEXT,
    source_report_at TEXT,
    -- Counts every change to the file's review (beats, bad-data marks,
    -- arrhythmia ranges, manual edits): kept up by the triggers in
    -- TRIGGERS_SQL. Version history compares it to tell a review changed.
    review_revision INTEGER NOT NULL DEFAULT 0,
    -- The review_revision version history last dealt with: the review as it
    -- was then is in a version, or held nothing worth one. Below
    -- review_revision: changed since (see versions.checkpoint).
    versioned_revision INTEGER NOT NULL DEFAULT 0,
    -- When the review was last opened (GET /files/state), and last written
    -- as a report, with the review_revision it had then: storage cleanup
    -- (backend/storage.py) tells from them what is old and what was
    -- exported since its last change. ISO, UTC; NULL: not known.
    last_opened_at TEXT,
    last_exported_at TEXT,
    exported_revision INTEGER,
    UNIQUE(path, size, mtime)
);

CREATE TABLE IF NOT EXISTS beats (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    ts REAL NOT NULL,
    rr REAL NOT NULL,
    r_amplitude REAL NOT NULL,
    hr REAL NOT NULL,
    bradycardia_absolute INTEGER,
    tachycardia_absolute INTEGER,
    skipped_beat INTEGER,
    prem_beat INTEGER,
    abn_cluster INTEGER,
    any_arrhythmia INTEGER,
    other_arrhythmia INTEGER,
    review_state TEXT NOT NULL DEFAULT 'unreviewed',
    reassigned_category TEXT,
    manual_added_at TEXT,
    -- The reviewer was unsure. Only ever 1 on a confirmed/rejected beat: the
    -- mark is saved with a decision, it does not replace one.
    uncertain INTEGER NOT NULL DEFAULT 0,
    UNIQUE(file_id, ts)
);

-- Beats the technician added or removed by hand. Kept apart from `beats`
-- (which a re-detect rewrites wholesale) so they can be re-applied to the
-- fresh detection result instead of being lost.
CREATE TABLE IF NOT EXISTS manual_beat_edits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    ts REAL NOT NULL,
    kind TEXT NOT NULL,
    r_amplitude REAL,
    created_at TEXT NOT NULL
);

-- created_at / updated_at (ISO, UTC) are NULL for marks saved before they
-- were recorded.
CREATE TABLE IF NOT EXISTS bad_data_marks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    start REAL NOT NULL,
    stop REAL NOT NULL,
    created_at TEXT,
    updated_at TEXT
);

-- Arrhythmia episodes the reviewer marked: the stretch from one beat to
-- another (a run of premature beats, a bradycardia episode, ...), noted like
-- a rhythm annotation. The beats inside keep their own labels: not every beat
-- of an episode is abnormal (bigeminy alternates normal and premature beats).
-- `categories` is comma-separated like beats.reassigned_category (at least
-- one); `uncertain` is the reviewer's "not sure" mark.
CREATE TABLE IF NOT EXISTS arrhythmia_ranges (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    start REAL NOT NULL,
    stop REAL NOT NULL,
    categories TEXT NOT NULL,
    uncertain INTEGER NOT NULL DEFAULT 0,
    note TEXT,
    created_at TEXT,
    updated_at TEXT
);

-- Display names the technician gave a file's channels. Keyed by path, not by
-- the files row (path, size, mtime), so a name survives the recording being
-- re-saved; `channel` is the extractor's own name, which stays the key
-- everywhere else.
CREATE TABLE IF NOT EXISTS channel_labels (
    path TEXT NOT NULL,
    channel TEXT NOT NULL,
    label TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (path, channel)
);

-- Version history (backend/versions.py): saved copies of a recording's whole
-- review, made before an action replaces it, automatically while it changes,
-- and on request. Keyed like `files` (path, size, mtime), not by files.id: a
-- version outlives the review it copied. The review itself is one compressed
-- payload, stored once per distinct content (`content_hash`).
CREATE TABLE IF NOT EXISTS review_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    path TEXT NOT NULL,
    size INTEGER NOT NULL,
    mtime REAL NOT NULL,
    created_at TEXT NOT NULL,
    -- event | checkpoint | manual
    kind TEXT NOT NULL,
    -- event: report | restore | redetect | channel | fresh | earlier |
    -- snapshot; checkpoint: checkpoint | leave | quit; manual: manual
    reason TEXT NOT NULL,
    -- The report that replaced the review (reason report).
    replaced_by TEXT,
    label TEXT,
    pinned INTEGER NOT NULL DEFAULT 0,
    -- files.review_revision when it was taken (NULL: not known).
    revision INTEGER,
    content_hash TEXT NOT NULL REFERENCES review_version_payloads(hash),
    beats INTEGER NOT NULL DEFAULT 0,
    reviewed INTEGER NOT NULL DEFAULT 0,
    decided INTEGER NOT NULL DEFAULT 0,
    uncertain INTEGER NOT NULL DEFAULT 0,
    bad_data_marks INTEGER NOT NULL DEFAULT 0,
    arrhythmia_ranges INTEGER NOT NULL DEFAULT 0,
    channel TEXT,
    source_report TEXT,
    file_updated_at TEXT
);

CREATE TABLE IF NOT EXISTS review_version_payloads (
    hash TEXT PRIMARY KEY,
    payload_format INTEGER NOT NULL,
    payload BLOB NOT NULL,
    payload_bytes INTEGER NOT NULL
);

-- The action log (backend/actions.py): every review action, with what it
-- changed, for undo / redo, rebuilding a review at any moment, and the audit
-- trail. Keyed by the recording like versions.
CREATE TABLE IF NOT EXISTS review_actions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    path TEXT NOT NULL,
    size INTEGER NOT NULL,
    mtime REAL NOT NULL,
    -- ISO, UTC
    at TEXT NOT NULL,
    -- The OS user name, and the app's version.
    user TEXT,
    app_version TEXT,
    -- confirm | reject | reassign | set_categories | set_uncertain | seen |
    -- clear_decision | unreview | remove_flag | add_beat | delete_beat |
    -- add_mark | move_mark | delete_mark | add_range | edit_range |
    -- delete_range | bulk | undo | redo
    action TEXT NOT NULL,
    -- beat:<ts> | mark:<id> | range:<id> (bulk: its reason)
    target TEXT,
    -- JSON: the target's state before and after (what the audit shows).
    before TEXT,
    after TEXT,
    -- JSON: every row it changed, before and after (what undo, redo and
    -- rebuilding apply). NULL for bulk.
    changes TEXT,
    -- bulk: the version kept of the review it replaced (NULL: none).
    version_id INTEGER,
    -- undo / redo: the action undone or redone.
    ref INTEGER,
    -- 0: in effect; 1: undone (can be redone); 2: undone, then superseded by
    -- a new action (can no longer be redone).
    undone INTEGER NOT NULL DEFAULT 0
);

-- A file's summary counts (review_counts), stored so the file lists need not
-- count every beat of every recording each time. Valid while `revision`
-- equals files.review_revision, which every change to the review moves.
CREATE TABLE IF NOT EXISTS file_summaries (
    file_id INTEGER PRIMARY KEY REFERENCES files(id) ON DELETE CASCADE,
    revision INTEGER NOT NULL,
    beats INTEGER NOT NULL,
    mean_hr REAL,
    arrhythmia_beats INTEGER NOT NULL,
    to_review INTEGER NOT NULL,
    reviewed INTEGER NOT NULL,
    decided INTEGER NOT NULL,
    -- Beats anybody looked at or decided (any review state but unreviewed).
    touched INTEGER NOT NULL,
    uncertain INTEGER NOT NULL,
    bad_data_marks INTEGER NOT NULL,
    arrhythmia_ranges INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_review_actions_key ON review_actions(path, size, mtime, id);
CREATE INDEX IF NOT EXISTS idx_review_versions_key ON review_versions(path, size, mtime, created_at);
CREATE INDEX IF NOT EXISTS idx_review_versions_hash ON review_versions(content_hash);
-- Sizes of version contents, read without reading the contents themselves
-- (payload_bytes comes after the payload in the row).
CREATE INDEX IF NOT EXISTS idx_review_version_payloads_bytes ON review_version_payloads(hash, payload_bytes);
CREATE INDEX IF NOT EXISTS idx_arrhythmia_ranges_file ON arrhythmia_ranges(file_id);
CREATE INDEX IF NOT EXISTS idx_bad_data_marks_file ON bad_data_marks(file_id);
CREATE INDEX IF NOT EXISTS idx_manual_beat_edits_file ON manual_beat_edits(file_id);
"""


# Every change to a file's review counts in files.review_revision (see the
# column). Mostly by triggers, so no edit path can miss it: every change to
# bad-data marks, arrhythmia ranges and manual edits, and every beat update
# (the review decisions). Not beat inserts and deletes: those come in bulk
# (150k rows on detection, a report or a restore), and a trigger on each row
# makes SQLite journal every statement, several times slower; the few
# functions that add or remove beats call mark_review_changed once instead.
_TRIGGERS = (
    ("beats", ("UPDATE",)),
    ("bad_data_marks", ("INSERT", "UPDATE", "DELETE")),
    ("arrhythmia_ranges", ("INSERT", "UPDATE", "DELETE")),
    ("manual_beat_edits", ("INSERT", "UPDATE", "DELETE")),
)
TRIGGERS_SQL = "\n".join(
    f"CREATE TRIGGER IF NOT EXISTS {table}_{event.lower()}_revision AFTER {event} ON {table} "
    f"BEGIN UPDATE files SET review_revision = review_revision + 1 "
    f"WHERE id = {'OLD' if event == 'DELETE' else 'NEW'}.file_id; END;"
    for table, events in _TRIGGERS
    for event in events
)


def mark_review_changed(conn: sqlite3.Connection, file_id: int) -> None:
    """Count a change to the file's review that no trigger sees (beats added
    or removed). Part of the caller's transaction."""
    conn.execute("UPDATE files SET review_revision = review_revision + 1 WHERE id=?", (file_id,))


def default_db_path() -> str:
    """The app's own per-user data folder (not next to raw recordings)."""
    directory = os.path.join(os.path.expanduser("~"), ".physiology_analysis_tools")
    os.makedirs(directory, exist_ok=True)
    return os.path.join(directory, "state.db")


# Stored in the database file itself (PRAGMA user_version), so a file that is
# deleted and recreated (Settings > reset database) is correctly seen as
# un-initialised again, which a per-path in-process flag would not notice.
SCHEMA_VERSION = 8
_schema_lock = threading.Lock()

# How long a connection waits on another writer before "database is locked".
# The default (5 s) is shorter than a large persist or a burst of them.
BUSY_TIMEOUT_SECONDS = 30


def connect(db_path: str, *, upgrade_snapshot: bool = True) -> sqlite3.Connection:
    """A connection to the review database, created or upgraded to the
    current schema. An upgrade of a database that holds data takes a snapshot
    of it first (see backend/snapshots.py); `upgrade_snapshot=False` for a
    copy that is not the app's own database (an unpacked snapshot)."""
    conn = sqlite3.connect(db_path, timeout=BUSY_TIMEOUT_SECONDS)
    try:
        conn.row_factory = sqlite3.Row
        # A new database gives the space of deleted rows back to the disk
        # (reclaim_space). Only takes effect before the first table, and
        # before WAL mode is set.
        if not conn.execute("SELECT EXISTS(SELECT 1 FROM sqlite_master)").fetchone()[0]:
            conn.execute("PRAGMA auto_vacuum=INCREMENTAL")
        # WAL lets readers and the one writer run side by side instead of
        # every write locking everyone out. It is stored in the database file,
        # so this is a no-op after the first connection to a file.
        journal_mode = conn.execute("PRAGMA journal_mode=WAL").fetchone()[0]
        if str(journal_mode).lower() == "wal":
            # Safe (no corruption) in WAL mode; only the last commits can be
            # lost on power failure. Not worth the fsync per commit here.
            conn.execute("PRAGMA synchronous=NORMAL")
        if conn.execute("PRAGMA user_version").fetchone()[0] < SCHEMA_VERSION:
            _init_schema(conn, db_path if upgrade_snapshot else None)
        # Deleting a files row deletes its review rows (ON DELETE CASCADE).
        # Set per connection, after the upgrade (which rebuilds tables).
        conn.execute("PRAGMA foreign_keys=ON")
    except BaseException:
        conn.close()
        raise
    return conn


def _init_schema(conn: sqlite3.Connection, snapshot_path: str | None = None) -> None:
    """Create/upgrade the tables. Runs once per database file, not per request.
    Upgrading a database that already has tables snapshots `snapshot_path`
    first, so a failed upgrade can be undone."""
    with _schema_lock:
        # Another thread may have finished while this one waited for the lock.
        if conn.execute("PRAGMA user_version").fetchone()[0] >= SCHEMA_VERSION:
            return
        if snapshot_path is not None and conn.execute(
            "SELECT EXISTS(SELECT 1 FROM sqlite_master WHERE type='table')"
        ).fetchone()[0]:
            from backend import snapshots

            try:
                snapshots.create_snapshot(
                    snapshot_path, snapshots.REASON_UPGRADE, raw_fallback=True
                )
            except Exception:
                # The upgrade still runs: without it the app cannot open the
                # database at all.
                logging.getLogger(__name__).exception(
                    "Could not snapshot the database before upgrading it"
                )
        conn.executescript(SCHEMA_SQL)
        # Databases created before manual beat editing / the uncertain mark /
        # replacing a review with a report / dated bad-data marks lack these
        # columns; CREATE TABLE IF NOT EXISTS above will not add them to an
        # existing table.
        for table, column, definition in (
            ("beats", "manual_added_at", "TEXT"),
            ("beats", "uncertain", "INTEGER NOT NULL DEFAULT 0"),
            ("files", "source_report", "TEXT"),
            ("files", "source_report_at", "TEXT"),
            ("bad_data_marks", "created_at", "TEXT"),
            ("bad_data_marks", "updated_at", "TEXT"),
            ("files", "review_revision", "INTEGER NOT NULL DEFAULT 0"),
            ("files", "versioned_revision", "INTEGER NOT NULL DEFAULT 0"),
            ("files", "last_opened_at", "TEXT"),
            ("files", "last_exported_at", "TEXT"),
            ("files", "exported_revision", "INTEGER"),
        ):
            existing = {
                row["name"] for row in conn.execute(f"PRAGMA table_info({table})")
            }
            if column in existing:
                continue
            try:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
            except sqlite3.OperationalError as e:
                # Another process upgraded the file between the check and here.
                if "duplicate column" not in str(e).lower():
                    raise
        if _rebuild_for_cascade(conn):
            # The rebuilt tables' indexes.
            conn.executescript(SCHEMA_SQL)
        conn.executescript(TRIGGERS_SQL)
        # Review backups (schema 5 and before) become event versions.
        from backend import versions

        versions.migrate_backups(conn)
        conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        conn.commit()
        _convert_auto_vacuum(conn)


# The tables whose rows belong to a files row, deleted with it.
_CASCADE_TABLES = ("beats", "manual_beat_edits", "bad_data_marks", "arrhythmia_ranges")


def _table_definition(table: str) -> str:
    match = re.search(rf"CREATE TABLE IF NOT EXISTS {table} \((.*?)\n\);", SCHEMA_SQL, re.S)
    if match is None:
        raise LookupError(table)
    return match.group(1)


def _rebuild_for_cascade(conn: sqlite3.Connection) -> bool:
    """Schema 8: tables made before their rows were deleted with their files
    row (ON DELETE CASCADE) are rebuilt with it, in one transaction (SQLite
    cannot change a foreign key in place). Rows of a files row that no longer
    exists, which nothing could reach, are left out. Ids and the AUTOINCREMENT
    counters are kept. Returns whether any table was rebuilt."""
    stale = [
        table
        for table in _CASCADE_TABLES
        if any(
            fk["table"] == "files" and str(fk["on_delete"]).upper() != "CASCADE"
            for fk in conn.execute(f"PRAGMA foreign_key_list({table})")
        )
    ]
    if not stale:
        return False
    conn.execute("BEGIN IMMEDIATE")
    try:
        for table in stale:
            seq = conn.execute("SELECT seq FROM sqlite_sequence WHERE name=?", (table,)).fetchone()
            conn.execute(f"DROP TABLE IF EXISTS {table}_rebuild")
            conn.execute(f"CREATE TABLE {table}_rebuild ({_table_definition(table)})")
            old_columns = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
            columns = ", ".join(
                row["name"]
                for row in conn.execute(f"PRAGMA table_info({table}_rebuild)")
                if row["name"] in old_columns
            )
            conn.execute(
                f"INSERT INTO {table}_rebuild ({columns}) SELECT {columns} FROM {table} "
                "WHERE file_id IN (SELECT id FROM files)"
            )
            conn.execute(f"DROP TABLE {table}")
            conn.execute(f"ALTER TABLE {table}_rebuild RENAME TO {table}")
            if seq is not None:
                now = conn.execute("SELECT seq FROM sqlite_sequence WHERE name=?", (table,)).fetchone()
                if now is None:
                    conn.execute("INSERT INTO sqlite_sequence (name, seq) VALUES (?, ?)", (table, seq[0]))
                elif now[0] < seq[0]:
                    conn.execute("UPDATE sqlite_sequence SET seq=? WHERE name=?", (seq[0], table))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return True


# Databases up to this size are switched to incremental auto-vacuum during
# the upgrade (a VACUUM, which rewrites the file and needs as much free disk
# space again; the schema 8 upgrade with it measured 14 s for 270 MB).
# Larger ones are switched from Settings > Database > Storage (Compact the
# database), when the user chooses.
AUTO_VACUUM_CONVERT_MAX_BYTES = 512 << 20


def database_file(conn: sqlite3.Connection) -> str | None:
    """The main database's file (None: in memory)."""
    for row in conn.execute("PRAGMA database_list"):
        if row[1] == "main":
            return row[2] or None
    return None


def compact(conn: sqlite3.Connection) -> None:
    """Rewrite the database file without its free space (VACUUM), switching
    it to incremental auto-vacuum on the way, so deleted data gives its space
    back from then on (reclaim_space). Needs no transaction open, and waits
    for other connections' writes. Raises sqlite3.Error."""
    if conn.in_transaction:
        conn.commit()
    conn.execute("PRAGMA auto_vacuum=INCREMENTAL")
    conn.execute("VACUUM")


def _convert_auto_vacuum(conn: sqlite3.Connection) -> None:
    """Switch a database made before schema 8 to incremental auto-vacuum,
    when it is small enough to do it now (best effort)."""
    try:
        if conn.execute("PRAGMA auto_vacuum").fetchone()[0] != 0:
            return
        path = database_file(conn)
        if path is None:
            return
        size = os.path.getsize(path)
        if size > AUTO_VACUUM_CONVERT_MAX_BYTES:
            return
        if shutil.disk_usage(os.path.dirname(os.path.abspath(path))).free < 2 * size + (64 << 20):
            return
        compact(conn)
    except (OSError, sqlite3.Error):
        logging.getLogger(__name__).exception("Could not switch the database to auto-vacuum")


def reclaim_space(conn: sqlite3.Connection) -> None:
    """Give the disk space of deleted rows back (incremental auto-vacuum; a
    database not switched to it keeps the space for reuse). Best effort, after
    the caller's commit."""
    try:
        if conn.in_transaction:
            return
        conn.execute("PRAGMA incremental_vacuum").fetchall()
    except sqlite3.Error:
        logging.getLogger(__name__).warning("Could not reclaim free space", exc_info=True)


def get_channel_labels(
    conn: sqlite3.Connection, paths: list[str]
) -> dict[str, dict[str, str]]:
    """{path: {channel: label}} for the given paths (paths with none are left out)."""
    labels: dict[str, dict[str, str]] = {}
    # Chunked: SQLite caps the number of bound parameters per statement.
    unique = list(dict.fromkeys(paths))
    for start in range(0, len(unique), 500):
        chunk = unique[start : start + 500]
        rows = conn.execute(
            "SELECT path, channel, label FROM channel_labels "
            f"WHERE path IN ({', '.join('?' for _ in chunk)})",
            chunk,
        )
        for row in rows:
            labels.setdefault(row["path"], {})[row["channel"]] = row["label"]
    return labels


def set_channel_label(
    conn: sqlite3.Connection, paths: list[str], channel: str, label: str | None
) -> None:
    """Name `channel` `label` in every one of `paths`, in one transaction;
    `None` goes back to the original name."""
    with conn:
        if label is None:
            conn.executemany(
                "DELETE FROM channel_labels WHERE path=? AND channel=?",
                [(path, channel) for path in paths],
            )
        else:
            updated_at = datetime.now(timezone.utc).isoformat()
            conn.executemany(
                "INSERT INTO channel_labels (path, channel, label, updated_at) "
                "VALUES (?, ?, ?, ?) ON CONFLICT(path, channel) DO UPDATE SET "
                "label=excluded.label, updated_at=excluded.updated_at",
                [(path, channel, label, updated_at) for path in paths],
            )


def get_file_row(
    conn: sqlite3.Connection, path: str, size: int, mtime: float
) -> sqlite3.Row | None:
    cursor = conn.execute(
        "SELECT * FROM files WHERE path=? AND size=? AND mtime=?",
        (path, size, mtime),
    )
    return cursor.fetchone()


def previous_version_row(
    conn: sqlite3.Connection, path: str, size: int, mtime: float
) -> sqlite3.Row | None:
    """The newest saved review of `path` made while the file had another size
    or modification time (it was saved again on disk since), if there is one
    with any beats or bad-data marks."""
    for row in conn.execute(
        "SELECT * FROM files WHERE path=? AND NOT (size=? AND mtime=?) "
        "ORDER BY updated_at DESC",
        (path, size, mtime),
    ).fetchall():
        if has_saved_review(conn, row["id"]):
            return row
    return None


def adopt_previous_version(
    conn: sqlite3.Connection, row: sqlite3.Row, size: int, mtime: float
) -> sqlite3.Row | None:
    """Make the saved review in `row` (an earlier version of the file) the
    review of the file as it is now (`size`, `mtime`), with its version
    history.

    A review the file as it is now already has (the one started since it was
    opened) makes way: it is kept as a version first when it holds review
    work (reason `earlier`), then removed. Returns that version, if any."""
    from backend import actions, versions

    try:
        conn.execute("BEGIN IMMEDIATE")
        kept = None
        current = get_file_row(conn, row["path"], size, mtime)
        if current is not None:
            # Only review work is worth keeping, not beats merely detected.
            if versions.has_review_work(conn, current["id"]):
                kept = versions.create_version(
                    conn, current, versions.KIND_EVENT, versions.REASON_EARLIER
                )
            clear_file_rows(conn, current["id"])
            conn.execute("DELETE FROM files WHERE id=?", (current["id"],))
        conn.execute("UPDATE files SET size=?, mtime=? WHERE id=?", (size, mtime, row["id"]))
        versions.move_versions(conn, row["path"], (row["size"], row["mtime"]), (size, mtime))
        actions.move_actions(conn, row["path"], (row["size"], row["mtime"]), (size, mtime))
        if current is not None:
            actions.record_bulk(conn, (row["path"], size, mtime), versions.REASON_EARLIER, kept, commit=False)
        conn.commit()
        return kept
    except BaseException:
        conn.rollback()
        raise


def latest_file_row(conn: sqlite3.Connection, path: str) -> sqlite3.Row | None:
    """The most recently saved review of `path`, whichever version of the file
    it belongs to (for a file that is no longer on disk)."""
    return conn.execute(
        "SELECT * FROM files WHERE path=? ORDER BY updated_at DESC LIMIT 1", (path,)
    ).fetchone()


_SUMMARY_COLUMNS = (
    "beats",
    "mean_hr",
    "arrhythmia_beats",
    "to_review",
    "reviewed",
    "decided",
    "touched",
    "uncertain",
    "bad_data_marks",
    "arrhythmia_ranges",
)


def _count_review(conn: sqlite3.Connection, file_id: int) -> sqlite3.Row:
    return conn.execute(
        "SELECT COUNT(*) AS beats, AVG(hr) AS mean_hr, "
        "COALESCE(SUM((any_arrhythmia = 1 AND review_state != 'rejected') "
        "OR review_state = 'confirmed'), 0) AS arrhythmia_beats, "
        "COALESCE(SUM(any_arrhythmia = 1 AND review_state = 'unreviewed'), 0) AS to_review, "
        "COALESCE(SUM(review_state IN ('confirmed', 'rejected') "
        "OR (review_state = 'reviewed' AND any_arrhythmia = 1)), 0) AS reviewed, "
        "COALESCE(SUM(review_state IN ('confirmed', 'rejected')), 0) AS decided, "
        "COALESCE(SUM(review_state != 'unreviewed'), 0) AS touched, "
        "COALESCE(SUM(uncertain = 1), 0) AS uncertain, "
        "(SELECT COUNT(*) FROM bad_data_marks WHERE file_id = :id) AS bad_data_marks, "
        "(SELECT COUNT(*) FROM arrhythmia_ranges WHERE file_id = :id) AS arrhythmia_ranges "
        "FROM beats WHERE file_id = :id",
        {"id": file_id},
    ).fetchone()


def _revision_of(conn: sqlite3.Connection, file_id: int) -> int | None:
    row = conn.execute("SELECT review_revision FROM files WHERE id=?", (file_id,)).fetchone()
    return None if row is None else row[0]


def review_counts(conn: sqlite3.Connection, file_id: int) -> sqlite3.Row:
    """Counts over a file's saved beats: beats, mean HR, arrhythmia beats
    (flagged and not rejected, or confirmed), flagged beats nobody has looked
    at yet (to review), reviewed flagged beats (a decision, or looked at), and
    uncertain beats, decided beats (confirmed or rejected), beats in any
    review state but unreviewed (touched), plus bad-data marks and arrhythmia
    ranges.

    Read from file_summaries while the review has not changed since they were
    counted (files.review_revision), else counted and stored there: the file
    lists then cost one row per recording instead of a pass over its beats."""
    try:
        revision = _revision_of(conn, file_id)
        if revision is not None:
            stored = conn.execute(
                "SELECT * FROM file_summaries WHERE file_id=? AND revision=?", (file_id, revision)
            ).fetchone()
            if stored is not None:
                return stored
    except sqlite3.OperationalError:
        # No file_summaries table (a database read without upgrading it).
        revision = None
    counts = _count_review(conn, file_id)
    # Stored only if nothing changed the review while it was counted (every
    # change moves the revision, in the same transaction).
    if revision is not None and _revision_of(conn, file_id) == revision:
        _store_counts(conn, file_id, revision, counts)
    return counts


def _store_counts(conn: sqlite3.Connection, file_id: int, revision: int, counts) -> None:
    write_quietly(
        conn,
        f"INSERT INTO file_summaries (file_id, revision, {', '.join(_SUMMARY_COLUMNS)}) "
        f"VALUES (?, ?, {', '.join('?' for _ in _SUMMARY_COLUMNS)}) "
        "ON CONFLICT(file_id) DO UPDATE SET revision=excluded.revision, "
        + ", ".join(f"{c}=excluded.{c}" for c in _SUMMARY_COLUMNS),
        (file_id, revision, *(counts[c] for c in _SUMMARY_COLUMNS)),
    )


def write_quietly(conn: sqlite3.Connection, sql: str, params=()) -> bool:
    """A small bookkeeping write (stored counts, when a recording was opened)
    that must never fail or hold up the request making it: another write
    going on is not waited for long, and an error is dropped. Commits, unless
    the caller has a transaction open (then it is part of it). Returns
    whether it was written."""
    own = not conn.in_transaction
    try:
        if own:
            conn.execute("PRAGMA busy_timeout=200")
        conn.execute(sql, params)
        if own:
            conn.commit()
        return True
    except sqlite3.Error:
        if own:
            try:
                conn.rollback()
            except sqlite3.Error:
                pass
        return False
    finally:
        if own:
            try:
                conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_SECONDS * 1000}")
            except sqlite3.Error:
                pass


def mark_opened(conn: sqlite3.Connection, file_id: int) -> None:
    """The review was opened now (storage cleanup's "last opened")."""
    write_quietly(conn, "UPDATE files SET last_opened_at=? WHERE id=?", (_utc_now(), file_id))


def mark_exported(conn: sqlite3.Connection, file_id: int, revision: int) -> None:
    """The review, as it was at `revision`, was written as a report now."""
    write_quietly(
        conn,
        "UPDATE files SET last_exported_at=?, exported_revision=? WHERE id=?",
        (_utc_now(), revision, file_id),
    )


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def upsert_file(
    conn: sqlite3.Connection,
    path: str,
    size: int,
    mtime: float,
    *,
    channel=_UNSET,
    beat_settings_json=_UNSET,
    arrhythmia_settings_json=_UNSET,
    source_report=_UNSET,
    source_report_at=_UNSET,
    commit: bool = True,
) -> int:
    """Insert or update the `files` row for (path, size, mtime).

    Only columns explicitly passed a value (not the `_UNSET` sentinel) are
    overwritten on conflict, so e.g. persisting a channel choice doesn't
    blow away beat/arrhythmia settings JSON a prior persist already saved,
    and vice versa.

    `commit` defaults to True (standalone-call behavior). Pass
    `commit=False` when this call is one half of a larger transaction the
    caller will commit (or roll back) itself.
    """
    updated_at = datetime.now(timezone.utc).isoformat()

    columns = ["path", "size", "mtime", "updated_at"]
    values = [path, size, mtime, updated_at]
    update_clauses = ["updated_at=excluded.updated_at"]

    optional = {
        "channel": channel,
        "beat_settings_json": beat_settings_json,
        "arrhythmia_settings_json": arrhythmia_settings_json,
        "source_report": source_report,
        "source_report_at": source_report_at,
    }
    for column, value in optional.items():
        if value is not _UNSET:
            columns.append(column)
            values.append(value)
            update_clauses.append(f"{column}=excluded.{column}")

    conn.execute(
        f"INSERT INTO files ({', '.join(columns)}) "
        f"VALUES ({', '.join('?' for _ in columns)}) "
        f"ON CONFLICT(path, size, mtime) DO UPDATE SET {', '.join(update_clauses)}",
        values,
    )
    if commit:
        conn.commit()

    # sqlite's last_insert_rowid() isn't reliably updated when an upsert
    # takes the ON CONFLICT DO UPDATE branch, so look the row back up by its
    # natural key rather than trusting cursor.lastrowid.
    row = get_file_row(conn, path, size, mtime)
    return row["id"]


CATEGORY_COLUMNS = categories.REASSIGNABLE_CATEGORIES

UNCERTAIN_NEEDS_DECISION = (
    "Choose Arrhythmia or Not arrhythmia for this beat first — the uncertain mark is saved with that decision."
)


UNCERTAIN_KEEPS_DECISION = (
    "Untick Unsure first — an unsure beat keeps its Arrhythmia or Not arrhythmia decision."
)


ARRHYTHMIA_NEEDS_CATEGORY = (
    "An arrhythmia beat needs at least one category — tick another one before removing this one."
)

NOT_ARRHYTHMIA_HAS_NO_CATEGORIES = (
    "A beat marked Not arrhythmia has no categories — mark it Arrhythmia to choose them."
)


class ReviewRuleError(Exception):
    """A review action the beat's current review does not allow (the message
    says why, for the reviewer)."""


class UncertainNeedsDecisionError(ReviewRuleError):
    """`set_uncertain` on a beat that is not confirmed or rejected, or taking
    the decision off a beat that is marked uncertain."""


def parse_categories(text) -> list[str]:
    """The categories in a `reassigned_category` value: one name, or several
    separated by commas (or semicolons), in the usual category order. Unknown
    names and blanks are left out."""
    if not isinstance(text, str) or not text.strip():
        return []
    names = {part.strip() for part in text.replace(";", ",").split(",")}
    return [name for name in CATEGORY_COLUMNS if name in names]


def join_categories(names) -> str | None:
    """The `reassigned_category` value for `names` (None for none)."""
    chosen = [name for name in CATEGORY_COLUMNS if name in set(names or [])]
    return ",".join(chosen) if chosen else None


def _set_categories_sql(chosen: list[str]) -> str:
    return ", ".join(f"{col}={1 if col in chosen else 0}" for col in CATEGORY_COLUMNS)


def update_beat_category(
    conn: sqlite3.Connection,
    file_id: int,
    ts: float,
    action: str,
    category: str | None = None,
    uncertain: bool | None = None,
    categories: list[str] | None = None,
) -> sqlite3.Row | None:
    """Apply a review `action` to the beat at (file_id, ts) and return the
    updated row, or None if no beat exists at that timestamp.

    Categories: an arrhythmia (confirmed) beat always has at least one.
    `"set_categories"` sets the beat's categories to exactly `categories`
    (validated by the caller) and records them as the reviewer's choice in
    `reassigned_category` (comma-separated), so a re-run of detection keeps
    them. It is refused (ReviewRuleError) with none on a confirmed beat, and
    on a rejected beat at all; on an unreviewed beat it also marks it
    reviewed (it was looked at). `"confirm"` may carry `categories` to set in
    the same step; without them, a beat that has no category gets
    'other_arrhythmia'. `"remove_flag"` is refused for a confirmed beat's last
    category.

    `uncertain` is the reviewer's "not sure" mark. `"confirm"`, `"reject"` and
    `"reassign"` store it in the same statement as the decision (None keeps
    the beat's current value); `"set_uncertain"` changes only the mark, and is
    refused (UncertainNeedsDecisionError) unless the beat is already confirmed
    or rejected, so the mark never exists on a beat without a decision.

    `"reject"` leaves the category flags as they are (the detector's), as the
    original desktop app did: the decision lives in `review_state`, and the
    report still shows what was detected next to label -1. Everything that
    shows or navigates flagged beats treats a rejected beat as normal.

    Review states: 'unreviewed' (not looked at), 'reviewed' (looked at, no
    decision), 'confirmed' (Arrhythmia) and 'rejected' (Not arrhythmia).
    `"seen"` marks an unreviewed beat reviewed (selecting it does this) and
    leaves any other state alone. `"clear_decision"` takes the decision off a
    confirmed/rejected beat, leaving it reviewed; `"unreview"` puts any beat
    back to unreviewed (dropping the reviewer's categories as a saved choice;
    the flags stay). Both are refused
    (UncertainNeedsDecisionError) while the beat is marked uncertain: that
    mark only exists next to a decision.

    `"remove_flag"` is narrower than all three: it clears exactly one
    auto-detected category column (`category`, already validated by the
    caller against `REASSIGNABLE_CATEGORIES` before it reaches here — never
    interpolate an unvalidated value into the column-name SQL below) and
    recomputes `any_arrhythmia` from whatever flags remain, WITHOUT
    touching `review_state`/`reassigned_category`/`uncertain` — this corrects the
    detector's raw output, it isn't a confirm/reject/reassign review
    decision the way the other three actions are.
    """
    row = conn.execute(
        "SELECT id FROM beats WHERE file_id=? AND ts=?", (file_id, ts)
    ).fetchone()
    if row is None:
        return None
    beat_id = row["id"]

    # Appended to the three decision updates below so the mark and the decision
    # land in one statement; left out entirely when the caller sent no value,
    # which keeps whatever the beat already has.
    uncertain_set, uncertain_args = (
        ("", ()) if uncertain is None else (", uncertain=?", (int(uncertain),))
    )

    if action == "confirm":
        chosen = parse_categories(join_categories(categories))
        if chosen:
            conn.execute(
                "UPDATE beats SET "
                + _set_categories_sql(chosen)
                + ", any_arrhythmia=1, reassigned_category=?, review_state='confirmed'"
                + uncertain_set
                + " WHERE id=?",
                (join_categories(chosen), *uncertain_args, beat_id),
            )
        else:
            current = conn.execute(
                "SELECT " + ", ".join(CATEGORY_COLUMNS) + " FROM beats WHERE id=?",
                (beat_id,),
            ).fetchone()
            # An arrhythmia always has a category: 'other' when none is known,
            # (with_reviewer_categories gives it back if a re-run drops it).
            fallback = (
                ", other_arrhythmia=1, any_arrhythmia=1"
                if not any(current[col] for col in CATEGORY_COLUMNS)
                else ""
            )
            conn.execute(
                "UPDATE beats SET review_state='confirmed'"
                + fallback
                + uncertain_set
                + " WHERE id=?",
                (*uncertain_args, beat_id),
            )
    elif action == "reject":
        # The categories (the detector's, or the reviewer's) stay with the beat.
        conn.execute(
            "UPDATE beats SET review_state='rejected'" + uncertain_set + " WHERE id=?",
            (*uncertain_args, beat_id),
        )
    elif action == "set_categories":
        current = conn.execute(
            "SELECT review_state FROM beats WHERE id=?", (beat_id,)
        ).fetchone()
        chosen = parse_categories(join_categories(categories))
        if current["review_state"] == "rejected":
            raise ReviewRuleError(NOT_ARRHYTHMIA_HAS_NO_CATEGORIES)
        if current["review_state"] == "confirmed" and not chosen:
            raise ReviewRuleError(ARRHYTHMIA_NEEDS_CATEGORY)
        conn.execute(
            "UPDATE beats SET "
            + _set_categories_sql(chosen)
            + ", any_arrhythmia=?, reassigned_category=?, review_state=CASE "
            "WHEN review_state='unreviewed' THEN 'reviewed' ELSE review_state END "
            "WHERE id=?",
            (1 if chosen else 0, join_categories(chosen), beat_id),
        )
    elif action == "reassign":
        set_clauses = [
            f"{col}=1" if col == category else f"{col}=0"
            for col in CATEGORY_COLUMNS
        ]
        conn.execute(
            "UPDATE beats SET "
            + ", ".join(set_clauses)
            + ", any_arrhythmia=1, review_state='confirmed', "
            "reassigned_category=?" + uncertain_set + " WHERE id=?",
            (category, *uncertain_args, beat_id),
        )
    elif action == "set_uncertain":
        # The state check is part of the UPDATE, not a separate read, so the
        # mark can never land on a beat that has no decision.
        cursor = conn.execute(
            "UPDATE beats SET uncertain=? WHERE id=? "
            "AND review_state IN ('confirmed', 'rejected')",
            (int(bool(uncertain)), beat_id),
        )
        if cursor.rowcount == 0:
            raise UncertainNeedsDecisionError(UNCERTAIN_NEEDS_DECISION)
    elif action == "seen":
        conn.execute(
            "UPDATE beats SET review_state='reviewed' "
            "WHERE id=? AND review_state='unreviewed'",
            (beat_id,),
        )
    elif action in ("clear_decision", "unreview"):
        current = conn.execute(
            "SELECT review_state, uncertain FROM beats WHERE id=?", (beat_id,)
        ).fetchone()
        if current["uncertain"]:
            raise UncertainNeedsDecisionError(UNCERTAIN_KEEPS_DECISION)
        if action == "unreview":
            conn.execute(
                "UPDATE beats SET review_state='unreviewed', reassigned_category=NULL "
                "WHERE id=?",
                (beat_id,),
            )
        elif current["review_state"] in ("confirmed", "rejected"):
            # Only the decision goes: categories the reviewer chose stay.
            conn.execute(
                "UPDATE beats SET review_state='reviewed' WHERE id=?",
                (beat_id,),
            )
    elif action == "remove_flag":
        before = conn.execute(
            "SELECT review_state, " + ", ".join(CATEGORY_COLUMNS) + " FROM beats WHERE id=?",
            (beat_id,),
        ).fetchone()
        if before["review_state"] == "confirmed" and not any(
            before[col] for col in CATEGORY_COLUMNS if col != category
        ):
            raise ReviewRuleError(ARRHYTHMIA_NEEDS_CATEGORY)
        conn.execute(f"UPDATE beats SET {category}=0 WHERE id=?", (beat_id,))
        remaining = conn.execute(
            "SELECT " + ", ".join(CATEGORY_COLUMNS) + " FROM beats WHERE id=?",
            (beat_id,),
        ).fetchone()
        any_flagged = any(remaining[col] for col in CATEGORY_COLUMNS)
        conn.execute(
            "UPDATE beats SET any_arrhythmia=? WHERE id=?",
            (1 if any_flagged else 0, beat_id),
        )

    # Every review action counts as the file's latest saved work (the report's
    # `review_last_saved_at` reads this), not only persists and channel saves.
    conn.execute(
        "UPDATE files SET updated_at=? WHERE id=?",
        (datetime.now(timezone.utc).isoformat(), file_id),
    )
    conn.commit()
    return conn.execute("SELECT * FROM beats WHERE id=?", (beat_id,)).fetchone()


def add_bad_data_mark(
    conn: sqlite3.Connection, file_id: int, start: float, stop: float
) -> sqlite3.Row:
    """Insert a bad-data mark, auto-sorting so `start <= stop` regardless of
    which direction the technician drag-selected, dated now."""
    lo, hi = min(start, stop), max(start, stop)
    now = _now_iso()
    cursor = conn.execute(
        "INSERT INTO bad_data_marks (file_id, start, stop, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (file_id, lo, hi, now, now),
    )
    conn.commit()
    return conn.execute(
        "SELECT * FROM bad_data_marks WHERE id=?", (cursor.lastrowid,)
    ).fetchone()


def update_bad_data_mark(
    conn: sqlite3.Connection, file_id: int, mark_id: int, start: float, stop: float
) -> sqlite3.Row | None:
    """Move an existing mark to a new range (auto-sorted like an add),
    scoped to `file_id`, dating the change. Returns the updated row, or None
    if no such mark."""
    lo, hi = min(start, stop), max(start, stop)
    cursor = conn.execute(
        "UPDATE bad_data_marks SET start=?, stop=?, updated_at=? WHERE id=? AND file_id=?",
        (lo, hi, _now_iso(), mark_id, file_id),
    )
    conn.commit()
    if cursor.rowcount == 0:
        return None
    return conn.execute(
        "SELECT * FROM bad_data_marks WHERE id=?", (mark_id,)
    ).fetchone()


def _touch_file(conn: sqlite3.Connection, file_id: int) -> None:
    """Date the file's saved review now (the report's `review_last_saved_at`)."""
    conn.execute("UPDATE files SET updated_at=? WHERE id=?", (_now_iso(), file_id))


def add_arrhythmia_range(
    conn: sqlite3.Connection,
    file_id: int,
    start: float,
    stop: float,
    categories: list[str],
    uncertain: bool = False,
    note: str | None = None,
) -> sqlite3.Row:
    """Insert an arrhythmia range (`start <= stop` whichever way it was
    given), dated now. `categories` must be validated by the caller."""
    lo, hi = min(start, stop), max(start, stop)
    now = _now_iso()
    cursor = conn.execute(
        "INSERT INTO arrhythmia_ranges (file_id, start, stop, categories, uncertain, "
        "note, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (file_id, lo, hi, join_categories(categories), int(bool(uncertain)), note, now, now),
    )
    _touch_file(conn, file_id)
    conn.commit()
    return conn.execute(
        "SELECT * FROM arrhythmia_ranges WHERE id=?", (cursor.lastrowid,)
    ).fetchone()


def update_arrhythmia_range(
    conn: sqlite3.Connection,
    file_id: int,
    range_id: int,
    *,
    start: float | None = None,
    stop: float | None = None,
    categories: list[str] | None = None,
    uncertain: bool | None = None,
    note=_UNSET,
) -> sqlite3.Row | None:
    """Change an arrhythmia range of `file_id`: only the fields given (None,
    or `note` left out, keeps a field; `note=None` clears the note). The
    range stays `start <= stop`. Returns the updated row, or None if there is
    no such range."""
    row = conn.execute(
        "SELECT * FROM arrhythmia_ranges WHERE id=? AND file_id=?", (range_id, file_id)
    ).fetchone()
    if row is None:
        return None
    new_start = row["start"] if start is None else start
    new_stop = row["stop"] if stop is None else stop
    lo, hi = min(new_start, new_stop), max(new_start, new_stop)
    conn.execute(
        "UPDATE arrhythmia_ranges SET start=?, stop=?, categories=?, uncertain=?, "
        "note=?, updated_at=? WHERE id=?",
        (
            lo,
            hi,
            row["categories"] if categories is None else join_categories(categories),
            row["uncertain"] if uncertain is None else int(bool(uncertain)),
            row["note"] if note is _UNSET else note,
            _now_iso(),
            range_id,
        ),
    )
    _touch_file(conn, file_id)
    conn.commit()
    return conn.execute(
        "SELECT * FROM arrhythmia_ranges WHERE id=?", (range_id,)
    ).fetchone()


def delete_arrhythmia_range(conn: sqlite3.Connection, file_id: int, range_id: int) -> bool:
    """Delete the arrhythmia range `range_id`, scoped to `file_id`."""
    cursor = conn.execute(
        "DELETE FROM arrhythmia_ranges WHERE id=? AND file_id=?", (range_id, file_id)
    )
    if cursor.rowcount:
        _touch_file(conn, file_id)
    conn.commit()
    return cursor.rowcount > 0


def list_arrhythmia_ranges(conn: sqlite3.Connection, file_id: int) -> list[sqlite3.Row]:
    """The file's arrhythmia ranges, in time order."""
    return conn.execute(
        "SELECT * FROM arrhythmia_ranges WHERE file_id=? ORDER BY start, stop, id",
        (file_id,),
    ).fetchall()


def insert_beat(
    conn: sqlite3.Connection,
    file_id: int,
    ts: float,
    rr: float,
    r_amplitude: float,
    hr: float,
    manual_added_at: str | None = None,
) -> None:
    """Insert one manually added beat: unreviewed, with no arrhythmia flags
    (arrhythmia detection has not seen it). Raises sqlite3.IntegrityError if
    a beat already exists at exactly this `ts`."""
    conn.execute(
        "INSERT INTO beats (file_id, ts, rr, r_amplitude, hr, review_state, "
        "manual_added_at) VALUES (?, ?, ?, ?, ?, 'unreviewed', ?)",
        (file_id, ts, rr, r_amplitude, hr, manual_added_at),
    )
    mark_review_changed(conn, file_id)
    conn.commit()


def record_manual_add(
    conn: sqlite3.Connection, file_id: int, ts: float, r_amplitude: float, tolerance: float
) -> str:
    """Remember a hand-added beat so a re-detect can restore it. Returns the
    ISO (UTC) time it was recorded. Adding a beat where one had been manually
    removed cancels that removal."""
    created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    conn.execute(
        "DELETE FROM manual_beat_edits WHERE file_id=? AND kind='delete' "
        "AND ABS(ts - ?) < ?",
        (file_id, ts, tolerance),
    )
    conn.execute(
        "INSERT INTO manual_beat_edits (file_id, ts, kind, r_amplitude, created_at) "
        "VALUES (?, ?, 'add', ?, ?)",
        (file_id, ts, r_amplitude, created_at),
    )
    conn.commit()
    return created_at


def record_manual_delete(conn: sqlite3.Connection, file_id: int, ts: float) -> None:
    """Remember a hand-removed beat so a re-detect does not bring it back.
    Removing a beat that was itself hand-added just forgets that addition."""
    cursor = conn.execute(
        "DELETE FROM manual_beat_edits WHERE file_id=? AND kind='add' AND ts=?",
        (file_id, ts),
    )
    if cursor.rowcount == 0:
        conn.execute(
            "INSERT INTO manual_beat_edits (file_id, ts, kind, created_at) "
            "VALUES (?, ?, 'delete', ?)",
            (file_id, ts, datetime.now(timezone.utc).isoformat(timespec="seconds")),
        )
    conn.commit()


def list_manual_edits(conn: sqlite3.Connection, file_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM manual_beat_edits WHERE file_id=? ORDER BY id", (file_id,)
    ).fetchall()


def update_beat_rr_hr(
    conn: sqlite3.Connection, file_id: int, ts: float, rr: float, hr: float
) -> None:
    """Rewrite one beat's RR/HR after a neighbour was added or removed."""
    conn.execute(
        "UPDATE beats SET rr=?, hr=? WHERE file_id=? AND ts=?", (rr, hr, file_id, ts)
    )
    conn.commit()


def delete_beat(conn: sqlite3.Connection, file_id: int, ts: float) -> bool:
    """Delete one beat outright — for a detection false positive (a noise
    spike picked up as a beat).

    Distinct from rejecting a beat: "reject" in `update_beat_category` means
    "this beat is real, but it is not an arrhythmia" and keeps the row,
    whereas this means "this is not a beat at all", so it stops contributing
    to beat counts, rate statistics, and the exported report.
    """
    cursor = conn.execute("DELETE FROM beats WHERE file_id=? AND ts=?", (file_id, ts))
    if cursor.rowcount:
        mark_review_changed(conn, file_id)
    conn.commit()
    return cursor.rowcount > 0


def delete_file_state(conn: sqlite3.Connection, file_id: int) -> None:
    """Discard everything persisted for a file — every beat, every bad-data
    mark and arrhythmia range, and the file row itself (channel choice and
    settings snapshots).

    Backs the "start fresh" action: detection then starts from a clean slate
    rather than inheriting review decisions the technician has explicitly
    chosen to abandon.
    """
    conn.execute("DELETE FROM beats WHERE file_id=?", (file_id,))
    conn.execute("DELETE FROM manual_beat_edits WHERE file_id=?", (file_id,))
    conn.execute("DELETE FROM bad_data_marks WHERE file_id=?", (file_id,))
    conn.execute("DELETE FROM arrhythmia_ranges WHERE file_id=?", (file_id,))
    conn.execute("DELETE FROM files WHERE id=?", (file_id,))
    conn.commit()
    reclaim_space(conn)


def delete_bad_data_mark(conn: sqlite3.Connection, file_id: int, mark_id: int) -> bool:
    """Delete the bad-data mark with `mark_id`, scoped to `file_id` so one
    file's DELETE can never remove another file's mark."""
    cursor = conn.execute(
        "DELETE FROM bad_data_marks WHERE id=? AND file_id=?", (mark_id, file_id)
    )
    conn.commit()
    return cursor.rowcount > 0


def load_review_state(
    conn: sqlite3.Connection, file_id: int
) -> dict[float, tuple[str, str | None, bool]]:
    """`ts -> (review_state, reassigned_category, uncertain)` for every beat of
    the file that has been looked at or decided (anything but unreviewed).
    Unreviewed beats are absent, so they fall back to the unreviewed default
    with `uncertain` cleared: the mark only means something next to a
    decision."""
    return {
        row["ts"]: (
            row["review_state"],
            row["reassigned_category"],
            bool(row["uncertain"]),
        )
        for row in conn.execute(
            "SELECT ts, review_state, reassigned_category, uncertain FROM beats "
            "WHERE file_id=? AND review_state != 'unreviewed'",
            (file_id,),
        ).fetchall()
    }


def load_confirmed_categories(conn: sqlite3.Connection, file_id: int) -> dict[float, list[str]]:
    """`ts -> categories` for every confirmed (Arrhythmia) beat whose
    categories the reviewer did not choose by hand: the ones it was flagged
    with when it was confirmed. They are part of the decision, so a re-run of
    detection (beats or arrhythmia) keeps them instead of re-flagging the
    beat. (Reviewer-chosen categories travel in `reassigned_category`.)"""
    out: dict[float, list[str]] = {}
    for row in conn.execute(
        "SELECT ts, reassigned_category, " + ", ".join(CATEGORY_COLUMNS) + " FROM beats "
        "WHERE file_id=? AND review_state='confirmed'",
        (file_id,),
    ).fetchall():
        if parse_categories(row["reassigned_category"]):
            continue
        names = [col for col in CATEGORY_COLUMNS if row[col]]
        if names:
            out[row["ts"]] = names
    return out


# How far apart a saved beat and a newly detected one may be and still be
# the same beat, for carrying a review over (the report matching uses the
# same window). A re-detection with other settings can move a peak by a
# sample or two; a different heartbeat is ~100 ms away even in a mouse.
REVIEW_MATCH_TOLERANCE_S = 0.010


def match_beats(new_ts, old_ts, tolerance: float = REVIEW_MATCH_TOLERANCE_S) -> dict[float, float]:
    """`old ts -> new ts`: each saved beat paired with the nearest new beat
    within `tolerance`, one to one, closest pairs first (so an exact match
    always wins). Saved beats with no new beat near them are left out."""
    new = sorted(set(float(t) for t in new_ts))
    if not new:
        return {}
    pairs = []
    for t in old_ts:
        t = float(t)
        i = bisect.bisect_left(new, t)
        for j in (i - 1, i):
            if 0 <= j < len(new):
                gap = abs(new[j] - t)
                if gap <= tolerance:
                    pairs.append((gap, t, new[j]))
    pairs.sort()
    used_new: set[float] = set()
    out: dict[float, float] = {}
    for _, t, n in pairs:
        if t in out or n in used_new:
            continue
        out[t] = n
        used_new.add(n)
    return out


class CarriedReview(NamedTuple):
    """A saved review moved onto a new set of beats (see `carry_review`)."""

    # new ts -> (review_state, reassigned_category, uncertain)
    state: dict
    # new ts -> categories of a confirmed beat (see load_confirmed_categories)
    confirmed_categories: dict
    # saved beats that were looked at or decided but have no new beat
    dropped: list


def carry_review(beat_df: pd.DataFrame, review_state: dict, confirmed_categories: dict | None = None) -> CarriedReview:
    """The saved review (`review_state`, `confirmed_categories`, keyed by the
    saved beats' ts) moved onto `beat_df`'s beats: each saved beat to the
    same beat in `beat_df` (match_beats). What could not be carried is listed
    in `dropped`, so the caller can keep a version and say so."""
    pairs = match_beats(beat_df["ts"].tolist() if len(beat_df) else [], review_state.keys())
    state = {pairs[ts]: value for ts, value in review_state.items() if ts in pairs}
    categories = {
        pairs[ts]: names for ts, names in (confirmed_categories or {}).items() if ts in pairs
    }
    dropped = [ts for ts in review_state if ts not in pairs]
    return CarriedReview(state, categories, dropped)


def with_reviewer_categories(
    beat_df: pd.DataFrame,
    review_state: dict[float, tuple[str, str | None, bool]],
    confirmed_categories: dict[float, list[str]] | None = None,
) -> pd.DataFrame:
    """`beat_df` with the categories reviewers chose (`reassigned_category`
    in `review_state`) and those confirmed beats were confirmed with
    (`confirmed_categories`), both by exact ts, written over the detector's
    flags, so a re-run of detection does not undo them. A confirmed beat
    left with no category at all gets 'other_arrhythmia': an arrhythmia
    always has one. A NEW frame when anything changes; `beat_df` itself is
    never touched."""
    chosen = {
        ts: parse_categories(category)
        for ts, (_, category, _) in review_state.items()
        if category
    }
    chosen = {ts: names for ts, names in chosen.items() if names}
    for ts, names in (confirmed_categories or {}).items():
        state = review_state.get(ts)
        if names and state is not None and state[0] == "confirmed" and ts not in chosen:
            chosen[ts] = list(names)
    confirmed = {
        ts for ts, (state, _, _) in review_state.items() if state == "confirmed" and ts not in chosen
    }
    if not chosen and not confirmed:
        return beat_df
    positions = {ts: i for i, ts in enumerate(beat_df["ts"].tolist())}
    rows = [(positions[ts], names) for ts, names in chosen.items() if ts in positions]
    present = [col for col in CATEGORY_COLUMNS if col in beat_df.columns]
    if confirmed and present:
        flagged = beat_df[present].fillna(False).astype(bool).any(axis=1).tolist()
        rows += [
            (positions[ts], ["other_arrhythmia"])
            for ts in confirmed
            if ts in positions and not flagged[positions[ts]]
        ]
    if not rows:
        return beat_df
    out = beat_df.copy()
    for column in [*CATEGORY_COLUMNS, "any_arrhythmia"]:
        values = out[column].tolist() if column in out.columns else [None] * len(out)
        for i, names in rows:
            if column == "any_arrhythmia" or column in names:
                values[i] = True
            elif not pd.isna(values[i]):
                # A category the detector never evaluated stays blank.
                values[i] = False
        out[column] = values
    return out


def with_review_state(
    beat_df: pd.DataFrame,
    review_state: dict[float, tuple[str, str | None, bool]],
    confirmed_categories: dict[float, list[str]] | None = None,
) -> pd.DataFrame:
    """A NEW frame with `review_state`/`reassigned_category`/`uncertain` filled
    in from `review_state` by exact `ts` (default unreviewed/None/False), same
    matching rule as `replace_beats`. Never touches `beat_df`: it may be the
    frame other requests are reading from `beat_cache` right now.
    """
    default = ("unreviewed", None, False)
    # Saved beats are matched to these within a few ms, not only exactly.
    carried = carry_review(beat_df, review_state, confirmed_categories)
    review_state = carried.state
    beat_df = with_reviewer_categories(beat_df, review_state, carried.confirmed_categories)
    return beat_df.assign(
        review_state=beat_df["ts"].map(lambda ts: review_state.get(ts, default)[0]),
        reassigned_category=beat_df["ts"].map(
            lambda ts: review_state.get(ts, default)[1]
        ),
        uncertain=beat_df["ts"].map(
            lambda ts: review_state.get(ts, default)[2]
        ).astype(bool),
    )


def _nullable_bools(beat_df: pd.DataFrame, column: str) -> list:
    """`column` as a list of bool/None (NaN -> None), or all None when the
    frame has no such column."""
    if column not in beat_df.columns:
        return [None] * len(beat_df)
    series = beat_df[column]
    missing = series.isna().to_numpy()
    return [None if m else bool(v) for v, m in zip(series.tolist(), missing)]


def replace_beats(
    conn: sqlite3.Connection,
    file_id: int,
    beat_df,
    *,
    commit: bool = True,
    carry: bool = True,
) -> CarriedReview:
    """Delete-then-reinsert every beat for `file_id` from `beat_df`.

    Wholesale-replacing (rather than merging) keeps repeated persists
    idempotent: calling this twice for the same detection result leaves
    exactly one row per beat, not duplicates.

    The saved review is carried over (`carry`): every beat that was looked at
    or decided keeps its `review_state`/`reassigned_category`/`uncertain` on
    the same beat in `beat_df` (matched within REVIEW_MATCH_TOLERANCE_S, so a
    peak a sample away after a re-detection is still the same beat), and a
    confirmed beat keeps its categories. What found no beat is returned in
    `dropped`: the caller backs it up first and tells the technician. With
    `carry=False` (the beats are another channel's) nothing is carried and
    every reviewed beat counts as dropped.

    `commit` defaults to True (standalone-call behavior). Pass
    `commit=False` when this call is one half of a larger transaction the
    caller will commit (or roll back) itself.

    The returned `state` / `confirmed_categories` are keyed by `beat_df`'s ts:
    the caller (`persist_beats` in db_routes.py) uses them to sync the review
    back onto `beat_cache[path]` (the live frame this was handed), which never
    gets that write otherwise.
    """
    saved = load_review_state(conn, file_id)
    if carry:
        carried = carry_review(beat_df, saved, load_confirmed_categories(conn, file_id))
    else:
        carried = CarriedReview({}, {}, list(saved.keys()))
    # Categories a reviewer chose, or confirmed, win over the fresh flags.
    beat_df = with_reviewer_categories(beat_df, carried.state, carried.confirmed_categories)

    conn.execute("DELETE FROM beats WHERE file_id=?", (file_id,))

    default_review = ("unreviewed", None, False)
    review_values = [
        carried.state.get(ts, default_review) for ts in beat_df["ts"].tolist()
    ]
    write_beats(conn, file_id, beat_df, review_values)

    if commit:
        conn.commit()

    return carried


def write_beats(
    conn: sqlite3.Connection,
    file_id: int,
    beat_df,
    review_values: list[tuple[str, str | None, bool]],
) -> None:
    """Insert every row of `beat_df` as a beat of `file_id`, with
    `review_values[i]` = (review_state, reassigned_category, uncertain) for
    row i. The caller deletes what was there before and commits."""
    # One executemany over precomputed column lists, not an execute per beat:
    # at ~150k beats the per-row version held the write lock for many seconds,
    # which is what made every concurrent request time out.
    ts_values = beat_df["ts"].tolist()
    optional_columns = [_nullable_bools(beat_df, col) for col in OPTIONAL_BEAT_COLUMNS]
    if "manual_added_at" in beat_df.columns:
        added = beat_df["manual_added_at"]
        added_missing = added.isna().to_numpy()
        manual_added_at = [
            None if m else str(v) for v, m in zip(added.tolist(), added_missing)
        ]
    else:
        manual_added_at = [None] * len(ts_values)

    conn.executemany(
        "INSERT INTO beats ("
        "file_id, ts, rr, r_amplitude, hr, "
        "bradycardia_absolute, tachycardia_absolute, skipped_beat, "
        "prem_beat, abn_cluster, other_arrhythmia, any_arrhythmia, "
        "review_state, reassigned_category, manual_added_at, uncertain"
        ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        zip(
            itertools.repeat(file_id),
            ts_values,
            beat_df["RR"].tolist(),
            beat_df["R_amplitude"].tolist(),
            beat_df["HR"].tolist(),
            *optional_columns,
            (state for state, _, _ in review_values),
            (category for _, category, _ in review_values),
            manual_added_at,
            (int(uncertain) for _, _, uncertain in review_values),
        ),
    )
    mark_review_changed(conn, file_id)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def has_saved_review(conn: sqlite3.Connection, file_id: int) -> bool:
    """Whether the file has any beats, bad-data marks or arrhythmia ranges saved."""
    return any(
        conn.execute(f"SELECT 1 FROM {table} WHERE file_id=? LIMIT 1", (file_id,)).fetchone()
        for table in ("beats", "bad_data_marks", "arrhythmia_ranges")
    )


def clear_file_rows(conn: sqlite3.Connection, file_id: int) -> None:
    """Delete the file's beats, manual edits, bad-data marks and arrhythmia
    ranges, keeping its `files` row. Part of the caller's transaction."""
    conn.execute("DELETE FROM beats WHERE file_id=?", (file_id,))
    mark_review_changed(conn, file_id)
    conn.execute("DELETE FROM manual_beat_edits WHERE file_id=?", (file_id,))
    conn.execute("DELETE FROM bad_data_marks WHERE file_id=?", (file_id,))
    conn.execute("DELETE FROM arrhythmia_ranges WHERE file_id=?", (file_id,))
