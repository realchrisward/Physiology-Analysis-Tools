"""Storage cleanup and expiry (section 7 of database_recovery_system.md): what
the review database holds and how much space it takes, the recordings whose
reviews could go (no longer on disk, saved again on disk since, or not opened
for the chosen number of months), and removing them, never silently: a
`cleanup` database snapshot is taken first and each recording is archived (an
.xlsx report and a .review.zip holding its review, version history and action
log) before anything of it is deleted. An archive can be imported back.

Also compacting the database (a VACUUM that switches an older file to
incremental auto-vacuum, see db.compact)."""

import json
import logging
import os
import re
import shutil
import sqlite3
import zipfile
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from fastapi import APIRouter, Request

from backend import db, snapshots, versions
from backend.locks import path_lock
from backend.models import (
    ArchiveImportRequest,
    ArchiveImportResult,
    CleanupCandidate,
    CleanupCandidatesResult,
    CleanupFailure,
    CleanupRequest,
    CleanupResult,
    CompactResult,
    StorageKey,
    StorageUsageResult,
)

log = logging.getLogger(__name__)

router = APIRouter(tags=["storage"])

GROUP_MISSING = "missing"
GROUP_EARLIER = "earlier"
GROUP_OLD = "old"
_GROUP_ORDER = {GROUP_MISSING: 0, GROUP_EARLIER: 1, GROUP_OLD: 2}

ARCHIVE_KIND = "physiology-review-archive"
ARCHIVE_FORMAT = 1
ARCHIVE_SUFFIX = ".review.zip"

# Bytes a beat takes in the database, when there are too few to measure.
_BEAT_BYTES = 90
# Rough size of a version's or a logged action's row besides its contents.
_VERSION_ROW_BYTES = 200
_ACTION_ROW_BYTES = 120
_DAYS_PER_MONTH = 30.44
_HASH_RE = re.compile(r"^[0-9a-f]{64}$")


class StorageError(Exception):
    pass


Key = tuple[str, int, float]


# ---------------------------------------------------------------------------
# Usage
# ---------------------------------------------------------------------------


def _file_bytes(path: str) -> int:
    total = 0
    for suffix in ("", "-wal"):
        try:
            total += os.path.getsize(path + suffix)
        except OSError:
            pass
    return total


def _folder_bytes(folder: str) -> int:
    total = 0
    for root, _dirs, files in os.walk(folder):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    return total


def _pragma(conn: sqlite3.Connection, name: str) -> int:
    return int(conn.execute(f"PRAGMA {name}").fetchone()[0])


def used_bytes(conn: sqlite3.Connection) -> int:
    """The database's pages that hold data."""
    return (_pragma(conn, "page_count") - _pragma(conn, "freelist_count")) * _pragma(conn, "page_size")


def measure(conn: sqlite3.Connection) -> dict:
    """What the database holds, by part. SQLite here cannot say how big a
    table is (no dbstat), so versions and the log are summed from their
    contents and reviews are what is left."""
    page_size = _pragma(conn, "page_size")
    total = _pragma(conn, "page_count") * page_size
    free = _pragma(conn, "freelist_count") * page_size
    row = conn.execute(
        "SELECT COUNT(*), COALESCE(SUM(payload_bytes), 0) FROM review_version_payloads"
    ).fetchone()
    version_rows = conn.execute("SELECT COUNT(*) FROM review_versions").fetchone()[0]
    versions_bytes = row[1] + version_rows * _VERSION_ROW_BYTES
    row = conn.execute(
        "SELECT COUNT(*), COALESCE(SUM(COALESCE(LENGTH(before), 0) + COALESCE(LENGTH(after), 0) "
        "+ COALESCE(LENGTH(changes), 0) + LENGTH(path)), 0) FROM review_actions"
    ).fetchone()
    actions_bytes = row[1] + row[0] * _ACTION_ROW_BYTES
    reviews = max(0, total - free - versions_bytes - actions_bytes)
    return {
        "total": total,
        "free": free,
        "versions": versions_bytes,
        "actions": actions_bytes,
        "reviews": reviews,
        "auto_vacuum": _pragma(conn, "auto_vacuum") != 0,
    }


def _beat_bytes(conn: sqlite3.Connection, measured: dict) -> float:
    """What a saved beat takes in this database: measured when every review's
    count is stored (counting the beats themselves would read them all),
    else the usual figure."""
    files, counted, beats = conn.execute(
        "SELECT (SELECT COUNT(*) FROM files), COUNT(*), COALESCE(SUM(s.beats), 0) "
        "FROM file_summaries s JOIN files f ON f.id = s.file_id"
    ).fetchone()
    if counted < files or beats < 10_000:
        return _BEAT_BYTES
    return min(400.0, max(40.0, measured["reviews"] / beats))


# ---------------------------------------------------------------------------
# Cleanup candidates
# ---------------------------------------------------------------------------


def _when(text) -> datetime | None:
    if not text:
        return None
    try:
        moment = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _latest(*texts) -> str | None:
    """The latest of the ISO times given (None: none known)."""
    best = None
    for text in texts:
        moment = _when(text)
        if moment is not None and (best is None or moment > best[0]):
            best = (moment, text)
    return best[1] if best else None


def _on_disk(path: str) -> tuple[int, float] | None:
    try:
        stat = os.stat(path)
    except OSError:
        return None
    return (stat.st_size, stat.st_mtime)


def _recordings(conn: sqlite3.Connection) -> dict[Key, dict]:
    """Every recording the database keeps anything for (a review, versions or
    a log), keyed (path, size, mtime), with what it holds."""
    found: dict[Key, dict] = {}

    def entry(key: Key) -> dict:
        return found.setdefault(
            key,
            {
                "file": None,
                "versions": 0,
                "pinned": 0,
                "versions_bytes": 0,
                "newest_version_at": None,
                "actions": 0,
                "actions_bytes": 0,
                "last_action_at": None,
            },
        )

    for row in conn.execute("SELECT * FROM files"):
        entry((row["path"], row["size"], row["mtime"]))["file"] = row

    sizes = dict(conn.execute("SELECT hash, payload_bytes FROM review_version_payloads").fetchall())
    owners: dict[str, set] = {}
    hashes: dict[Key, set] = {}
    for row in conn.execute("SELECT path, size, mtime, content_hash, pinned, created_at FROM review_versions"):
        key = (row["path"], row["size"], row["mtime"])
        item = entry(key)
        item["versions"] += 1
        item["pinned"] += 1 if row["pinned"] else 0
        item["newest_version_at"] = _latest(item["newest_version_at"], row["created_at"])
        owners.setdefault(row["content_hash"], set()).add(key)
        hashes.setdefault(key, set()).add(row["content_hash"])
    for key, own in hashes.items():
        # A payload another recording shares is not freed with this one.
        found[key]["versions_bytes"] = found[key]["versions"] * _VERSION_ROW_BYTES + sum(
            sizes.get(h, 0) for h in own if owners[h] == {key}
        )

    for row in conn.execute(
        "SELECT path, size, mtime, COUNT(*) AS n, MAX(at) AS last_at, "
        "SUM(COALESCE(LENGTH(before), 0) + COALESCE(LENGTH(after), 0) + COALESCE(LENGTH(changes), 0)) AS bytes "
        "FROM review_actions GROUP BY path, size, mtime"
    ):
        item = entry((row["path"], row["size"], row["mtime"]))
        item["actions"] = row["n"]
        item["actions_bytes"] = (row["bytes"] or 0) + row["n"] * _ACTION_ROW_BYTES
        item["last_action_at"] = row["last_at"]
    return found


def candidates(conn: sqlite3.Connection, settings, now: datetime | None = None) -> list[dict]:
    """The recordings whose reviews storage cleanup suggests, grouped: no
    longer on disk, an earlier version of a recording saved again on disk
    since, and (when the setting is on) not opened for its months."""
    now = now or datetime.now(timezone.utc)
    months = settings.cleanup_after_months
    cutoff = now - timedelta(days=months * _DAYS_PER_MONTH) if months else None
    per_beat = _beat_bytes(conn, measure(conn))
    disk: dict[str, tuple[int, float] | None] = {}
    result = []
    for key, item in _recordings(conn).items():
        path, size, mtime = key
        if path not in disk:
            disk[path] = _on_disk(path)
        on_disk = disk[path]
        row = item["file"]
        last_opened = row["last_opened_at"] if row is not None else None
        last_changed = _latest(row["updated_at"] if row is not None else None, item["last_action_at"])
        last_active = _latest(last_opened, last_changed, item["newest_version_at"])
        folder_missing = False
        if on_disk is None:
            group = GROUP_MISSING
            folder_missing = not os.path.isdir(os.path.dirname(path))
        elif on_disk != (size, mtime):
            group = GROUP_EARLIER
        elif cutoff is not None and (_when(last_active) or now) < cutoff:
            group = GROUP_OLD
        else:
            continue
        counts = None
        unexported = False
        if row is not None:
            counts = db.review_counts(conn, row["id"])
            # versions.has_review_work, from the stored counts.
            has_work = bool(
                counts["touched"] or counts["bad_data_marks"] or counts["arrhythmia_ranges"]
            ) or conn.execute(
                "SELECT EXISTS(SELECT 1 FROM manual_beat_edits WHERE file_id=?)", (row["id"],)
            ).fetchone()[0]
            unexported = bool(has_work) and row["exported_revision"] != row["review_revision"]
        beats = counts["beats"] if counts is not None else 0
        result.append(
            {
                "path": path,
                "size": size,
                "mtime": mtime,
                "group": group,
                "folder_missing": folder_missing,
                "has_review": row is not None,
                "last_opened_at": last_opened,
                "last_changed_at": last_changed,
                "last_exported_at": row["last_exported_at"] if row is not None else None,
                "unexported": unexported,
                "bytes": int(beats * per_beat + item["versions_bytes"] + item["actions_bytes"]),
                "beats": beats,
                "reviewed": counts["reviewed"] if counts is not None else 0,
                "decided": counts["decided"] if counts is not None else 0,
                "uncertain": counts["uncertain"] if counts is not None else 0,
                "bad_data_marks": counts["bad_data_marks"] if counts is not None else 0,
                "arrhythmia_ranges": counts["arrhythmia_ranges"] if counts is not None else 0,
                "versions": item["versions"],
                "pinned": item["pinned"],
                "actions": item["actions"],
                "suggested": not (unexported or item["pinned"] or folder_missing),
            }
        )
    result.sort(key=lambda c: (_GROUP_ORDER[c["group"]], c["path"].lower(), c["mtime"]))
    return result


# ---------------------------------------------------------------------------
# Archiving and removing
# ---------------------------------------------------------------------------


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _stamp(moment: datetime) -> str:
    return moment.strftime("%Y%m%d-%H%M%S")


def _archive_name(path: str, mtime: float, folder: str) -> str:
    """A file name (no suffix) for the recording's archive in `folder`: its
    name and the time it was modified on disk, not taken yet."""
    stem = os.path.splitext(os.path.basename(path))[0] or "recording"
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", stem).strip(" .") or "recording"
    try:
        stem += "-" + _stamp(datetime.fromtimestamp(mtime))
    except (OverflowError, OSError, ValueError):
        pass
    name, n = stem, 1
    while os.path.exists(os.path.join(folder, name + ARCHIVE_SUFFIX)) or os.path.exists(
        os.path.join(folder, name + ".xlsx")
    ):
        n += 1
        name = f"{stem}-{n}"
    return name


def _recording_stub(conn: sqlite3.Connection, key: Key, file_row) -> SimpleNamespace:
    """What the report writer reads about an imported recording, for one that
    need not be imported (or on disk)."""
    path, size, mtime = key
    channel = file_row["channel"]
    return SimpleNamespace(
        filename=os.path.basename(path),
        size=size,
        modified_time=mtime,
        channels=[channel] if channel else [],
        channel_labels=db.get_channel_labels(conn, [path]).get(path, {}),
        time_column=None,
    )


def write_archive(conn: sqlite3.Connection, key: Key, file_row, zip_path: str, report_name: str | None) -> dict:
    """Write everything the database keeps for the recording `key` to
    `zip_path`: its review (when saved), its versions with their contents,
    its action log and its channel names. Checked once written. Returns the
    manifest."""
    path, size, mtime = key
    review = versions.load_review(conn, file_row) if file_row is not None else None
    version_rows = [dict(r) for r in conn.execute(
        "SELECT * FROM review_versions WHERE path=? AND size=? AND mtime=? ORDER BY id", key
    )]
    action_rows = [dict(r) for r in conn.execute(
        "SELECT * FROM review_actions WHERE path=? AND size=? AND mtime=? ORDER BY id", key
    )]
    payloads = {}
    for row in version_rows:
        digest = row["content_hash"]
        if digest in payloads:
            continue
        stored = conn.execute(
            "SELECT payload_format, payload FROM review_version_payloads WHERE hash=?", (digest,)
        ).fetchone()
        if stored is not None:
            payloads[digest] = (stored["payload_format"], bytes(stored["payload"]))
    file_info = None
    if file_row is not None:
        file_info = {k: file_row[k] for k in file_row.keys() if k != "id"}
    manifest = {
        "kind": ARCHIVE_KIND,
        "format": ARCHIVE_FORMAT,
        "created_at": _now_iso(),
        "app_version": snapshots.app_version(),
        "recording": {"path": path, "size": size, "mtime": mtime},
        "file": file_info,
        "channel_labels": db.get_channel_labels(conn, [path]).get(path, {}),
        "review": review is not None,
        "review_format": versions.PAYLOAD_FORMAT,
        "report": report_name,
        "versions": len(version_rows),
        "actions": len(action_rows),
        "payloads": {digest: fmt for digest, (fmt, _) in payloads.items()},
    }
    part = zip_path + ".part"
    try:
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("manifest.json", json.dumps(manifest, indent=1))
            if review is not None:
                archive.writestr("review.npz", versions.encode(review), compress_type=zipfile.ZIP_STORED)
            archive.writestr("versions.json", json.dumps(version_rows))
            for digest, (_fmt, blob) in payloads.items():
                archive.writestr(f"payloads/{digest}.npz", blob, compress_type=zipfile.ZIP_STORED)
            archive.writestr("actions.json", json.dumps(action_rows))
        with zipfile.ZipFile(part) as archive:
            bad = archive.testzip()
        if bad is not None:
            raise StorageError(f"The archive did not read back ({bad}).")
        os.replace(part, zip_path)
    except BaseException:
        try:
            os.remove(part)
        except OSError:
            pass
        raise
    return manifest


def archive_recording(request: Request, conn: sqlite3.Connection, key: Key, folder: str) -> list[str]:
    """Archive the recording `key` into `folder`: its review as an .xlsx
    report (when it has detected beats) and a .review.zip. Returns the files
    written. Raises when either cannot be written."""
    from backend.db_routes import write_report

    path, _size, mtime = key
    file_row = db.get_file_row(conn, *key)
    name = _archive_name(path, mtime, folder)
    written = []
    report_name = None
    if file_row is not None and file_row["beat_settings_json"] and file_row["arrhythmia_settings_json"]:
        result = write_report(
            request, path, _recording_stub(conn, key, file_row), conn, file_row,
            os.path.join(folder, name + ".xlsx"),
        )
        if result.status != "ok":
            raise StorageError(f"Could not write its report: {result.error}")
        written.append(result.output_path)
        report_name = os.path.basename(result.output_path)
    zip_path = os.path.join(folder, name + ARCHIVE_SUFFIX)
    write_archive(conn, key, file_row, zip_path, report_name)
    written.append(zip_path)
    return written


def remove_recording(conn: sqlite3.Connection, key: Key) -> None:
    """Delete everything the database keeps for the recording `key`: its
    review, summary, versions (and contents no other version uses), action
    log, and its channel names once nothing of that path is left. One
    transaction."""
    path = key[0]
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = db.get_file_row(conn, *key)
        if row is not None:
            db.clear_file_rows(conn, row["id"])
            conn.execute("DELETE FROM file_summaries WHERE file_id=?", (row["id"],))
            conn.execute("DELETE FROM files WHERE id=?", (row["id"],))
        conn.execute("DELETE FROM review_versions WHERE path=? AND size=? AND mtime=?", key)
        versions._collect_garbage(conn)
        conn.execute("DELETE FROM review_actions WHERE path=? AND size=? AND mtime=?", key)
        remaining = conn.execute(
            "SELECT EXISTS(SELECT 1 FROM files WHERE path=:p) "
            "OR EXISTS(SELECT 1 FROM review_versions WHERE path=:p) "
            "OR EXISTS(SELECT 1 FROM review_actions WHERE path=:p)",
            {"p": path},
        ).fetchone()[0]
        if not remaining:
            conn.execute("DELETE FROM channel_labels WHERE path=?", (path,))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def _forget(state, key: Key) -> None:
    """The in-memory state of the recording, when the review removed or
    brought back is the one it holds (the recording imported as it is)."""
    from backend.version_routes import after_restore

    path, size, mtime = key
    imported = state.imported_files.get(path)
    if imported is not None and getattr(imported, "status", None) == "ok" and (
        imported.size, imported.modified_time
    ) == (size, mtime):
        after_restore(state, path, None)


# ---------------------------------------------------------------------------
# Importing an archive
# ---------------------------------------------------------------------------


def _read_archive(zip_path: str) -> dict:
    """The archive's contents, checked. Raises StorageError."""
    if not os.path.isfile(zip_path):
        raise StorageError(f"File not found: {zip_path}")
    if not zipfile.is_zipfile(zip_path):
        raise StorageError("This is not a review archive.")
    try:
        with zipfile.ZipFile(zip_path) as archive:
            names = set(archive.namelist())
            if "manifest.json" not in names:
                raise StorageError("This is not a review archive.")
            manifest = json.loads(archive.read("manifest.json"))
            if not isinstance(manifest, dict) or manifest.get("kind") != ARCHIVE_KIND:
                raise StorageError("This is not a review archive.")
            if manifest.get("format", 0) > ARCHIVE_FORMAT:
                raise StorageError("This archive was made by a newer version of the app.")
            recording = manifest["recording"]
            key = (str(recording["path"]), int(recording["size"]), float(recording["mtime"]))
            review = None
            if manifest.get("review"):
                review = versions.decode(archive.read("review.npz"), int(manifest.get("review_format", 1)))
            version_rows = json.loads(archive.read("versions.json")) if "versions.json" in names else []
            action_rows = json.loads(archive.read("actions.json")) if "actions.json" in names else []
            payloads = {}
            for digest, fmt in (manifest.get("payloads") or {}).items():
                if not _HASH_RE.match(digest) or f"payloads/{digest}.npz" not in names:
                    continue
                payloads[digest] = (int(fmt), archive.read(f"payloads/{digest}.npz"))
    except StorageError:
        raise
    except (KeyError, TypeError, ValueError, zipfile.BadZipFile, OSError) as e:
        raise StorageError(f"The archive could not be read: {e}") from e
    if not isinstance(version_rows, list) or not isinstance(action_rows, list):
        raise StorageError("The archive could not be read.")
    return {
        "manifest": manifest,
        "key": key,
        "review": review,
        "versions": version_rows,
        "actions": action_rows,
        "payloads": payloads,
    }


def _columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [row["name"] for row in conn.execute(f"PRAGMA table_info({table})") if row["name"] != "id"]


def _insert(conn: sqlite3.Connection, table: str, columns: list[str], row: dict) -> int:
    present = [c for c in columns if c in row]
    cursor = conn.execute(
        f"INSERT INTO {table} ({', '.join(present)}) VALUES ({', '.join('?' for _ in present)})",
        [row[c] for c in present],
    )
    return cursor.lastrowid


def import_archive(conn: sqlite3.Connection, contents: dict) -> dict:
    """Bring an archive back, in one transaction: its versions and action
    log (with new ids; ones already there are not added twice), and its
    review, which becomes the recording's review when it has none saved, or
    else a version (reason `archive`). Returns what was done."""
    key = contents["key"]
    path = key[0]
    manifest = contents["manifest"]
    payloads = contents["payloads"]
    version_columns = _columns(conn, "review_versions")
    action_columns = _columns(conn, "review_actions")
    added_versions = added_actions = 0
    restored = False
    version_row = None
    try:
        conn.execute("BEGIN IMMEDIATE")
        version_ids: dict[int, int] = {}
        for row in sorted(contents["versions"], key=lambda r: r.get("id") or 0):
            digest = row.get("content_hash")
            if not isinstance(digest, str):
                continue
            stored = conn.execute("SELECT 1 FROM review_version_payloads WHERE hash=?", (digest,)).fetchone()
            if stored is None:
                if digest not in payloads:
                    continue
                fmt, blob = payloads[digest]
                conn.execute(
                    "INSERT INTO review_version_payloads (hash, payload_format, payload, payload_bytes) "
                    "VALUES (?, ?, ?, ?)",
                    (digest, fmt, blob, len(blob)),
                )
            # Its revision counted another database's changes.
            row = {**row, "path": key[0], "size": key[1], "mtime": key[2], "revision": None}
            same = conn.execute(
                "SELECT id FROM review_versions WHERE path=? AND size=? AND mtime=? AND created_at=? "
                "AND content_hash=? AND reason=?",
                (*key, row.get("created_at"), digest, row.get("reason")),
            ).fetchone()
            if same is not None:
                version_ids[row.get("id")] = same["id"]
                continue
            version_ids[row.get("id")] = _insert(conn, "review_versions", version_columns, row)
            added_versions += 1
        action_ids: dict[int, int] = {}
        for row in sorted(contents["actions"], key=lambda r: r.get("id") or 0):
            row = {
                **row,
                "path": key[0],
                "size": key[1],
                "mtime": key[2],
                "version_id": version_ids.get(row.get("version_id")),
                "ref": action_ids.get(row.get("ref")),
            }
            same = conn.execute(
                "SELECT id FROM review_actions WHERE path=? AND size=? AND mtime=? AND at=? AND action=? "
                "AND target IS ?",
                (*key, row.get("at"), row.get("action"), row.get("target")),
            ).fetchone()
            if same is not None:
                action_ids[row.get("id")] = same["id"]
                continue
            action_ids[row.get("id")] = _insert(conn, "review_actions", action_columns, row)
            added_actions += 1
        review = contents["review"]
        if review is not None:
            current = db.get_file_row(conn, *key)
            if current is None or not db.has_saved_review(conn, current["id"]):
                if current is not None:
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
                versions.write_review(conn, file_id, review)
                if meta.get("file_updated_at"):
                    conn.execute("UPDATE files SET updated_at=? WHERE id=?", (meta["file_updated_at"], file_id))
                revision = conn.execute("SELECT review_revision FROM files WHERE id=?", (file_id,)).fetchone()[0]
                versions._mark_versioned(conn, file_id, revision, commit=False)
                old = manifest.get("file") or {}
                exported = old.get("exported_revision") is not None and old.get("exported_revision") == old.get(
                    "review_revision"
                )
                conn.execute(
                    "UPDATE files SET last_opened_at=?, last_exported_at=?, exported_revision=? WHERE id=?",
                    (
                        _now_iso(),
                        old.get("last_exported_at"),
                        revision if exported else None,
                        file_id,
                    ),
                )
                restored = True
            else:
                digest = versions.content_hash(review)
                same = conn.execute(
                    "SELECT id FROM review_versions WHERE path=? AND size=? AND mtime=? AND content_hash=?",
                    (*key, digest),
                ).fetchone()
                # Not kept twice: already a version, or the review now.
                if same is None and digest != versions.content_hash(versions.load_review(conn, current)):
                    version_row = versions.insert_version(
                        conn, key, review, versions.KIND_EVENT, versions.REASON_ARCHIVE, digest=digest
                    )
                    added_versions += 1
        labels = manifest.get("channel_labels") or {}
        if isinstance(labels, dict):
            for channel, label in labels.items():
                if isinstance(channel, str) and isinstance(label, str) and label:
                    conn.execute(
                        "INSERT OR IGNORE INTO channel_labels (path, channel, label, updated_at) VALUES (?, ?, ?, ?)",
                        (path, channel, label, _now_iso()),
                    )
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return {
        "key": key,
        "restored": restored,
        "version": version_row,
        "versions": added_versions,
        "actions": added_actions,
    }


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@router.get("/settings/storage", response_model=StorageUsageResult)
def get_storage(request: Request) -> StorageUsageResult:
    db_path = request.app.state.db_path
    try:
        conn = db.connect(db_path)
        try:
            measured = measure(conn)
        finally:
            conn.close()
        folder = snapshots.archive_dir(db_path)
        return StorageUsageResult(
            status="ok",
            database_bytes=_file_bytes(db_path),
            reviews_bytes=measured["reviews"],
            versions_bytes=measured["versions"],
            actions_bytes=measured["actions"],
            free_bytes=measured["free"],
            auto_vacuum=measured["auto_vacuum"],
            snapshots_bytes=_folder_bytes(snapshots.snapshot_dir(db_path)),
            archive_bytes=_folder_bytes(folder),
            archive_dir=folder,
        )
    except (sqlite3.Error, OSError) as e:
        return StorageUsageResult(status="error", error=str(e))


@router.get("/settings/storage/cleanup-candidates", response_model=CleanupCandidatesResult)
def get_cleanup_candidates(request: Request) -> CleanupCandidatesResult:
    db_path = request.app.state.db_path
    settings = snapshots.load_settings(db_path)
    try:
        conn = db.connect(db_path)
        try:
            found = candidates(conn, settings)
        finally:
            conn.close()
    except sqlite3.Error as e:
        return CleanupCandidatesResult(status="error", error=str(e))
    return CleanupCandidatesResult(
        status="ok",
        cleanup_after_months=settings.cleanup_after_months,
        candidates=[CleanupCandidate(**c) for c in found],
    )


@router.post("/settings/storage/cleanup", response_model=CleanupResult)
def cleanup(payload: CleanupRequest, request: Request) -> CleanupResult:
    """Archive, then remove, the chosen recordings. Only ones that are still
    cleanup candidates (a recording opened since is left alone). A `cleanup`
    snapshot of the database is taken first: if it cannot be, nothing is
    removed. A recording that cannot be archived is not removed."""
    from backend.recovery import snapshot_info

    state = request.app.state
    db_path = state.db_path
    settings = snapshots.load_settings(db_path)
    try:
        conn = db.connect(db_path)
    except sqlite3.Error as e:
        return CleanupResult(status="error", error=str(e))
    try:
        current = {(c["path"], c["size"], c["mtime"]) for c in candidates(conn, settings)}
        chosen: list[Key] = []
        failed: list[CleanupFailure] = []
        for item in payload.items:
            key = (item.path, item.size, item.mtime)
            if key in chosen:
                continue
            if key in current:
                chosen.append(key)
            else:
                failed.append(CleanupFailure(path=item.path, error="Not suggested for cleanup any more (opened or changed since)."))
        if not chosen:
            return CleanupResult(status="ok", failed=failed)
        try:
            snapshot = snapshots.create_snapshot(db_path, snapshots.REASON_CLEANUP)
        except Exception as e:
            return CleanupResult(
                status="error", error=f"Could not back up the database first, so nothing was removed: {e}"
            )
        folder = os.path.join(
            snapshots.archive_dir(db_path, settings), "cleanup-" + _stamp(datetime.now())
        )
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError as e:
            return CleanupResult(
                status="error",
                snapshot=snapshot_info(snapshot),
                error=f"Could not create the archive folder, so nothing was removed: {e}",
            )
        before = used_bytes(conn)
        removed = 0
        for key in chosen:
            with path_lock(key[0]):
                try:
                    archive_recording(request, conn, key, folder)
                except Exception as e:
                    log.exception("Could not archive %s", key[0])
                    failed.append(CleanupFailure(path=key[0], error=f"Not removed: could not archive it ({e})."))
                    continue
                try:
                    remove_recording(conn, key)
                except sqlite3.Error as e:
                    failed.append(CleanupFailure(path=key[0], error=f"Archived, but could not remove it: {e}"))
                    continue
                _forget(state, key)
                removed += 1
        db.reclaim_space(conn)
        freed = max(0, before - used_bytes(conn))
        return CleanupResult(
            status="ok",
            removed=removed,
            archive_dir=folder,
            snapshot=snapshot_info(snapshot),
            failed=failed,
            freed_bytes=freed,
        )
    finally:
        conn.close()


@router.post("/settings/storage/archive/import", response_model=ArchiveImportResult)
def import_archive_route(payload: ArchiveImportRequest, request: Request) -> ArchiveImportResult:
    from backend.db_routes import version_info

    state = request.app.state
    try:
        contents = _read_archive(payload.path)
    except StorageError as e:
        return ArchiveImportResult(status="error", error=str(e))
    key = contents["key"]
    with path_lock(key[0]):
        try:
            conn = db.connect(state.db_path)
        except sqlite3.Error as e:
            return ArchiveImportResult(status="error", error=str(e))
        try:
            done = import_archive(conn, contents)
            version = version_info(conn, done["version"], state.db_path) if done["version"] is not None else None
            if done["restored"]:
                _forget(state, key)
        except (sqlite3.Error, ValueError, LookupError) as e:
            return ArchiveImportResult(status="error", error=f"Could not import the archive: {e}")
        finally:
            conn.close()
    return ArchiveImportResult(
        status="ok",
        recording=StorageKey(path=key[0], size=key[1], mtime=key[2]),
        review_restored=done["restored"],
        version=version,
        versions=done["versions"],
        actions=done["actions"],
    )


@router.post("/settings/storage/compact", response_model=CompactResult)
def compact(request: Request) -> CompactResult:
    """Rewrite the database without its free space, switching it to give
    deleted data's space back by itself from then on."""
    db_path = request.app.state.db_path
    try:
        conn = db.connect(db_path)
    except sqlite3.Error as e:
        return CompactResult(status="error", error=str(e))
    try:
        before = _pragma(conn, "page_count") * _pragma(conn, "page_size")
        try:
            free_disk = shutil.disk_usage(os.path.dirname(os.path.abspath(db_path))).free
        except OSError:
            free_disk = None
        if free_disk is not None and free_disk < before + (64 << 20):
            return CompactResult(
                status="error",
                error="There is not enough free disk space: compacting needs about as much again as the database.",
            )
        db.compact(conn)
        after = _pragma(conn, "page_count") * _pragma(conn, "page_size")
        return CompactResult(status="ok", freed_bytes=max(0, before - after))
    except sqlite3.Error as e:
        return CompactResult(status="error", error=f"Could not compact the database: {e}")
    finally:
        conn.close()
