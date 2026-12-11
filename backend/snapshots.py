"""Database snapshots: Layer 1 of the recovery system (see
database_recovery_system.md).

A snapshot is a consistent copy of the whole review database, taken with
SQLite's online backup API while the app keeps running, checked with
`PRAGMA quick_check`, and stored compressed outside the live file:

    <data folder>/snapshots/state-<YYYYMMDD-HHMMSS>-<reason>.db.zip

Each zip holds `state.db` and a `manifest.json` (when, why, app and schema
version, what it holds, its checksum). Snapshots are written to a temporary
name and renamed into place, so a half-written one never looks real.

Snapshots are taken once a day (skipped when nothing changed), before a schema
upgrade, before Reset database, before restoring a snapshot, and on request.
Retention keeps the newest daily ones, one per week before that, and the
others for a number of days; the newest snapshot is never removed. Finished
snapshots can also be copied to a second folder (a network drive, a synced
folder): only finished files go there, never the live database.

This module imports `backend.db`; `db` imports this one only inside
`_init_schema`, so there is no import cycle.
"""

from __future__ import annotations

import hashlib
import importlib.metadata
import json
import logging
import os
import re
import shutil
import socket
import sqlite3
import threading
import uuid
import zipfile
from contextlib import nullcontext
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone

from backend import db

log = logging.getLogger(__name__)

SNAPSHOT_FORMAT = 1
DIR_NAME = "snapshots"
SETTINGS_FILE = "recovery_settings.json"
STATE_FILE = "state.json"
DB_MEMBER = "state.db"
WAL_MEMBER = "state.db-wal"
MANIFEST_MEMBER = "manifest.json"
# The second location gets one subfolder per computer, so two computers
# sharing a folder never thin out each other's snapshots.
SECOND_FOLDER_PREFIX = "Physiology Analysis Tools snapshots - "

REASON_DAILY = "daily"
REASON_UPGRADE = "upgrade"
REASON_RESET = "reset"
REASON_BEFORE_RESTORE = "before-restore"
REASON_CLEANUP = "cleanup"
REASON_MANUAL = "manual"
REASONS = (
    REASON_DAILY,
    REASON_UPGRADE,
    REASON_RESET,
    REASON_BEFORE_RESTORE,
    REASON_CLEANUP,
    REASON_MANUAL,
)

_NAME_RE = re.compile(r"^state-\d{8}-\d{6}-[a-z]+(?:-[a-z]+)*(?:-\d+)?\.db\.zip$")
_HOST_RE = re.compile(r"^[\w.-]+$")

# How long a connection waits on a writer (see db.BUSY_TIMEOUT_SECONDS).
_BUSY_TIMEOUT = db.BUSY_TIMEOUT_SECONDS
# A daily snapshot that failed is tried again after this long.
_DAILY_RETRY = timedelta(hours=3)

# One snapshot, retention pass, sync or restore preparation at a time.
_lock = threading.RLock()


class SnapshotError(Exception):
    """A snapshot could not be made, read or restored (the message says why,
    for the user)."""


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------


@dataclass
class RecoverySettings:
    """Database snapshots (Layer 1) and version history (Layer 2) settings."""

    daily_enabled: bool = True
    daily_keep: int = 7
    weekly_keep: int = 4
    event_days: int = 90
    # A folder finished snapshots are copied to as well (None: none).
    second_location: str | None = None
    # Version history: a checkpoint after this many minutes of changes.
    checkpoint_minutes: int = 10
    # Checkpoints: all kept this many hours, then the newest per day for
    # this many days, then the newest per week for this many days.
    checkpoint_all_hours: int = 24
    checkpoint_daily_days: int = 30
    checkpoint_weekly_days: int = 182
    # Event and manual versions kept this many days.
    version_event_days: int = 90
    # Above this size (MB) the app offers to thin checkpoints (0: no limit).
    version_budget_mb: int = 2048
    # Storage cleanup (backend/storage.py): suggest removing recordings not
    # opened for this many months (0: never), archived first to this folder
    # (None: the "archive" folder next to the database).
    cleanup_after_months: int = 0
    archive_folder: str | None = None


LIMITS = {
    "daily_keep": (1, 60),
    "weekly_keep": (0, 52),
    "event_days": (1, 3650),
    "checkpoint_minutes": (1, 240),
    "checkpoint_all_hours": (1, 720),
    "checkpoint_daily_days": (1, 365),
    "checkpoint_weekly_days": (1, 3650),
    "version_event_days": (1, 3650),
    "version_budget_mb": (0, 1_000_000),
    "cleanup_after_months": (0, 120),
}


def data_dir(db_path: str) -> str:
    return os.path.dirname(os.path.abspath(db_path))


def snapshot_dir(db_path: str) -> str:
    return os.path.join(data_dir(db_path), DIR_NAME)


def archive_dir(db_path: str, settings: "RecoverySettings | None" = None) -> str:
    """Where storage cleanup archives recordings: the chosen folder, or the
    "archive" folder next to the database."""
    settings = settings or load_settings(db_path)
    return settings.archive_folder or os.path.join(data_dir(db_path), "archive")


def _clamp(name: str, value, default: int) -> int:
    low, high = LIMITS[name]
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return min(max(number, low), high)


def normalize_settings(raw: dict) -> RecoverySettings:
    """Settings from `raw`, unknown keys ignored and numbers kept in range."""
    defaults = RecoverySettings()
    second = raw.get("second_location")
    archive = raw.get("archive_folder")
    numbers = {
        name: _clamp(name, raw.get(name), getattr(defaults, name)) for name in LIMITS
    }
    return RecoverySettings(
        daily_enabled=bool(raw.get("daily_enabled", defaults.daily_enabled)),
        second_location=second.strip() if isinstance(second, str) and second.strip() else None,
        archive_folder=archive.strip() if isinstance(archive, str) and archive.strip() else None,
        **numbers,
    )


def load_settings(db_path: str) -> RecoverySettings:
    """The saved recovery settings, kept next to the database (not inside it,
    so restoring a snapshot never changes them). Defaults when unset or
    unreadable."""
    try:
        with open(os.path.join(data_dir(db_path), SETTINGS_FILE), encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError):
        return RecoverySettings()
    return normalize_settings(raw if isinstance(raw, dict) else {})


def save_settings(db_path: str, settings: RecoverySettings) -> None:
    _write_json(os.path.join(data_dir(db_path), SETTINGS_FILE), asdict(settings))


def _write_json(path: str, data) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{uuid.uuid4().hex}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)


# ---------------------------------------------------------------------------
# Status kept between runs (last daily check, last error, second location)
# ---------------------------------------------------------------------------


def read_state(db_path: str) -> dict:
    try:
        with open(os.path.join(snapshot_dir(db_path), STATE_FILE), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _update_state(db_path: str, **changes) -> None:
    with _lock:
        state = read_state(db_path)
        state.update(changes)
        try:
            _write_json(os.path.join(snapshot_dir(db_path), STATE_FILE), state)
        except OSError:
            log.exception("Could not save the snapshot status")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------------------
# Making a snapshot
# ---------------------------------------------------------------------------


def app_version() -> str:
    try:
        return importlib.metadata.version("physiology_analysis_tools")
    except importlib.metadata.PackageNotFoundError:
        return "unknown"


def host_name() -> str:
    name = re.sub(r"[^\w.-]", "_", socket.gethostname() or "")
    return name or "computer"


def _remove(path: str) -> None:
    try:
        os.remove(path)
    except FileNotFoundError:
        pass
    except OSError:
        log.warning("Could not remove %s", path)


def _clean_temp_files(directory: str) -> None:
    """Remove temporary files left by a snapshot that never finished (the app
    was closed mid-way). Call holding `_lock`, so none is in progress."""
    try:
        entries = list(os.scandir(directory))
    except OSError:
        return
    for entry in entries:
        if entry.name.startswith(".tmp-") and entry.is_file():
            _remove(entry.path)


def cleanup_at_startup(db_path: str) -> None:
    """Remove every temporary file and work folder in the snapshot folder:
    nothing is in progress before the app has started."""
    directory = snapshot_dir(db_path)
    with _lock:
        _clean_temp_files(directory)
        try:
            entries = list(os.scandir(directory))
        except OSError:
            return
        for entry in entries:
            if entry.name.startswith(".work-") and entry.is_dir():
                shutil.rmtree(entry.path, ignore_errors=True)


def _sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _quick_check(conn: sqlite3.Connection) -> tuple[bool, str | None]:
    try:
        rows = [row[0] for row in conn.execute("PRAGMA quick_check").fetchall()]
    except sqlite3.DatabaseError as e:
        return False, str(e)
    if rows == ["ok"]:
        return True, None
    return False, "; ".join(str(row) for row in rows[:5])


def _counts(conn: sqlite3.Connection) -> dict:
    """Recordings and beats in a database (None where it has no such table)."""
    out = {"recordings": None, "beats": None}
    for key, sql in (
        ("recordings", "SELECT COUNT(DISTINCT path) FROM files"),
        ("beats", "SELECT COUNT(*) FROM beats"),
    ):
        try:
            out[key] = conn.execute(sql).fetchone()[0]
        except sqlite3.DatabaseError:
            pass
    return out


def _copy_database(db_path: str, target: str) -> dict:
    """A consistent copy of `db_path` at `target` (one file, no WAL),
    checked, with what it holds and its checksum."""
    src = sqlite3.connect(db_path, timeout=_BUSY_TIMEOUT)
    try:
        dst = sqlite3.connect(target)
        try:
            src.backup(dst)
            dst.execute("PRAGMA journal_mode=DELETE")
            ok, detail = _quick_check(dst)
            info = {
                "integrity": "ok" if ok else "failed",
                "detail": detail,
                "schema_version": dst.execute("PRAGMA user_version").fetchone()[0],
                **(_counts(dst) if ok else {"recordings": None, "beats": None}),
            }
        finally:
            dst.close()
    finally:
        src.close()
    info["db_bytes"] = os.path.getsize(target)
    info["sha256"] = _sha256(target) if info["integrity"] == "ok" else None
    return info


def _unique_name(directory: str, reason: str) -> str:
    base = f"state-{datetime.now():%Y%m%d-%H%M%S}-{reason}"
    name = f"{base}.db.zip"
    n = 2
    while os.path.exists(os.path.join(directory, name)):
        name = f"{base}-{n}.db.zip"
        n += 1
    return name


def _write_zip(directory: str, reason: str, manifest: dict, members: list[tuple[str, str]]) -> str:
    """Write the snapshot zip under a temporary name, then rename it into
    place. Returns its file name."""
    tmp = os.path.join(directory, f".tmp-{uuid.uuid4().hex}.zip")
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True) as zf:
            zf.writestr(MANIFEST_MEMBER, json.dumps(manifest, indent=2))
            for source, member in members:
                zf.write(source, member)
        name = _unique_name(directory, reason)
        os.replace(tmp, os.path.join(directory, name))
        return name
    finally:
        _remove(tmp)


def _manifest(reason: str, info: dict) -> dict:
    return {
        "format": SNAPSHOT_FORMAT,
        "created_at": _now_iso(),
        "reason": reason,
        "host": host_name(),
        "app_version": app_version(),
        "schema_version": info.get("schema_version"),
        "recordings": info.get("recordings"),
        "beats": info.get("beats"),
        "db_bytes": info.get("db_bytes"),
        "integrity": info.get("integrity", "unchecked"),
        "detail": info.get("detail"),
        "sha256": info.get("sha256"),
    }


def _write_raw(db_path: str, directory: str, reason: str, why: str) -> dict:
    """Keep the database files exactly as they are on disk (no consistent copy
    could be made: the database is damaged). Marked unchecked."""
    members = [(db_path, DB_MEMBER)]
    if os.path.exists(f"{db_path}-wal"):
        members.append((f"{db_path}-wal", WAL_MEMBER))
    info = {
        "integrity": "unchecked",
        "detail": f"Kept as found on disk: {why}",
        "db_bytes": sum(os.path.getsize(path) for path, _ in members),
    }
    name = _write_zip(directory, reason, _manifest(reason, info), members)
    return _info_for(os.path.join(directory, name), "local", None)


def create_snapshot(
    db_path: str,
    reason: str,
    *,
    raw_fallback: bool = False,
    skip_if_unchanged: bool = False,
) -> dict | None:
    """Make a snapshot of the database at `db_path` and return its info.

    A copy that fails its integrity check is not kept (so damaged copies never
    replace good ones) unless `raw_fallback`, which keeps the files as found
    instead, marked unchecked: for actions about to replace or delete the
    database, where something is better than nothing.

    `skip_if_unchanged`: return None, keeping nothing, when the database is
    identical to the newest snapshot."""
    if reason not in REASONS:
        raise ValueError(f"Unknown snapshot reason: {reason}")
    if not os.path.exists(db_path):
        raise SnapshotError("There is no database to back up yet.")
    directory = snapshot_dir(db_path)
    with _lock:
        os.makedirs(directory, exist_ok=True)
        _clean_temp_files(directory)
        tmp_db = os.path.join(directory, f".tmp-{uuid.uuid4().hex}.db")
        try:
            try:
                info = _copy_database(db_path, tmp_db)
            except (sqlite3.DatabaseError, OSError) as e:
                if not raw_fallback:
                    raise SnapshotError(f"Could not copy the database: {e}") from e
                _remove(tmp_db)
                return _write_raw(db_path, directory, reason, str(e))
            if info["integrity"] != "ok":
                if not raw_fallback:
                    raise SnapshotError(
                        "The database failed its integrity check "
                        f"({info['detail']}), so this snapshot was not kept. "
                        "Your earlier snapshots are unchanged."
                    )
                _remove(tmp_db)
                return _write_raw(db_path, directory, reason, info["detail"] or "integrity check failed")
            if skip_if_unchanged:
                newest = next(iter(list_snapshots(directory, "local")), None)
                if newest is not None and newest.get("sha256") == info["sha256"]:
                    return None
            name = _write_zip(directory, reason, _manifest(reason, info), [(tmp_db, DB_MEMBER)])
        finally:
            _remove(tmp_db)
    return _info_for(os.path.join(directory, name), "local", None)


# ---------------------------------------------------------------------------
# Listing
# ---------------------------------------------------------------------------


def _read_manifest(path: str) -> dict | None:
    try:
        with zipfile.ZipFile(path) as zf:
            data = json.loads(zf.read(MANIFEST_MEMBER))
    except (OSError, KeyError, ValueError, zipfile.BadZipFile):
        return None
    return data if isinstance(data, dict) else None


def _info_for(path: str, location: str, host: str | None) -> dict | None:
    manifest = _read_manifest(path)
    if manifest is None:
        return None
    schema = manifest.get("schema_version")
    integrity = manifest.get("integrity") or "unchecked"
    return {
        "name": os.path.basename(path),
        "path": path,
        "location": location,
        "host": host if host is not None else manifest.get("host"),
        "created_at": manifest.get("created_at"),
        "reason": manifest.get("reason") or "manual",
        "app_version": manifest.get("app_version"),
        "schema_version": schema,
        "recordings": manifest.get("recordings"),
        "beats": manifest.get("beats"),
        "db_bytes": manifest.get("db_bytes"),
        "zip_bytes": os.path.getsize(path),
        "integrity": integrity,
        "detail": manifest.get("detail"),
        "sha256": manifest.get("sha256"),
        "restorable": integrity in ("ok", "unchecked")
        and (schema is None or schema <= db.SCHEMA_VERSION),
    }


def _sort_key(item: dict):
    return item.get("created_at") or ""


def list_snapshots(directory: str, location: str, host: str | None = None) -> list[dict]:
    """The readable snapshots in `directory`, newest first."""
    try:
        entries = [e for e in os.scandir(directory) if e.is_file() and _NAME_RE.match(e.name)]
    except OSError:
        return []
    items = [_info_for(e.path, location, host) for e in entries]
    return sorted((i for i in items if i is not None), key=_sort_key, reverse=True)


def second_folder(settings: RecoverySettings) -> str | None:
    if not settings.second_location:
        return None
    return os.path.join(settings.second_location, SECOND_FOLDER_PREFIX + host_name())


def list_second_location(settings: RecoverySettings) -> list[dict]:
    """Snapshots in the second location, this computer's and any other's
    (to restore on a new computer), newest first."""
    if not settings.second_location:
        return []
    try:
        folders = [
            e
            for e in os.scandir(settings.second_location)
            if e.is_dir() and e.name.startswith(SECOND_FOLDER_PREFIX)
        ]
    except OSError:
        return []
    items = []
    for folder in folders:
        items.extend(list_snapshots(folder.path, "second", folder.name[len(SECOND_FOLDER_PREFIX) :]))
    return sorted(items, key=_sort_key, reverse=True)


def find_snapshot(db_path: str, name: str, location: str = "local", host: str | None = None) -> dict:
    """The snapshot called `name` (validated: never a path outside the
    snapshot folders)."""
    if not _NAME_RE.match(name or ""):
        raise SnapshotError("That is not a snapshot.")
    if location == "local":
        path = os.path.join(snapshot_dir(db_path), name)
    elif location == "second":
        settings = load_settings(db_path)
        if not settings.second_location or not host or not _HOST_RE.match(host):
            raise SnapshotError("That snapshot is not in the second location.")
        path = os.path.join(settings.second_location, SECOND_FOLDER_PREFIX + host, name)
    else:
        raise SnapshotError("Unknown snapshot location.")
    info = _info_for(path, location, host) if os.path.isfile(path) else None
    if info is None:
        raise SnapshotError("The snapshot is gone or cannot be read.")
    return info


def newest_good(db_path: str) -> dict | None:
    """The newest snapshot that passed its integrity check and this app can
    restore: a local one, else one in the second location."""
    for items in (
        list_snapshots(snapshot_dir(db_path), "local"),
        list_second_location(load_settings(db_path)),
    ):
        for item in items:
            if item["integrity"] == "ok" and item["restorable"]:
                return item
    return None


# ---------------------------------------------------------------------------
# Retention and the second location
# ---------------------------------------------------------------------------


def _parse_time(text) -> datetime | None:
    try:
        moment = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def to_remove(items: list[dict], settings: RecoverySettings, now: datetime | None = None) -> list[dict]:
    """The snapshots retention drops from `items`: daily ones beyond the newest
    `daily_keep` and one per week for `weekly_keep` older weeks; other ones
    older than `event_days`. The newest snapshot, and any whose date cannot be
    read, are always kept."""
    now = now or datetime.now(timezone.utc)
    ordered = sorted(items, key=_sort_key, reverse=True)
    if not ordered:
        return []
    keep = {ordered[0]["name"]}
    dailies = [i for i in ordered if i["reason"] == REASON_DAILY]
    weeks: set = set()
    for item in dailies[: settings.daily_keep]:
        keep.add(item["name"])
        moment = _parse_time(item["created_at"])
        if moment is not None:
            weeks.add(moment.astimezone().isocalendar()[:2])
    added = 0
    for item in dailies[settings.daily_keep :]:
        moment = _parse_time(item["created_at"])
        if moment is None:
            keep.add(item["name"])
            continue
        week = moment.astimezone().isocalendar()[:2]
        if week in weeks or added >= settings.weekly_keep:
            continue
        weeks.add(week)
        keep.add(item["name"])
        added += 1
    cutoff = now - timedelta(days=settings.event_days)
    for item in ordered:
        if item["reason"] == REASON_DAILY:
            continue
        moment = _parse_time(item["created_at"])
        if moment is None or moment >= cutoff:
            keep.add(item["name"])
    return [i for i in ordered if i["name"] not in keep]


def apply_retention(db_path: str, settings: RecoverySettings | None = None) -> int:
    """Remove the local snapshots retention drops. Returns how many went."""
    settings = settings or load_settings(db_path)
    with _lock:
        gone = to_remove(list_snapshots(snapshot_dir(db_path), "local"), settings)
        for item in gone:
            _remove(item["path"])
    return len(gone)


def sync_second_location(db_path: str, settings: RecoverySettings | None = None) -> None:
    """Copy local snapshots the second location lacks there (those its own
    retention would keep), and apply retention there. Records the outcome
    in the status; an unavailable folder is an error to show, not a failure."""
    settings = settings or load_settings(db_path)
    target = second_folder(settings)
    if target is None:
        return
    with _lock:
        try:
            if not os.path.isdir(settings.second_location):
                raise OSError(f"The folder is not available: {settings.second_location}")
            os.makedirs(target, exist_ok=True)
            remote = list_snapshots(target, "second", host_name())
            remote_names = {i["name"] for i in remote}
            local_only = [
                i for i in list_snapshots(snapshot_dir(db_path), "local") if i["name"] not in remote_names
            ]
            dropped = {i["name"] for i in to_remove(remote + local_only, settings)}
            for item in local_only:
                if item["name"] in dropped:
                    continue
                tmp = os.path.join(target, f".tmp-{uuid.uuid4().hex}")
                try:
                    shutil.copyfile(item["path"], tmp)
                    os.replace(tmp, os.path.join(target, item["name"]))
                finally:
                    _remove(tmp)
            for item in remote:
                if item["name"] in dropped:
                    _remove(item["path"])
        except OSError as e:
            _update_state(db_path, second_error=str(e), second_error_at=_now_iso())
            return
    _update_state(db_path, second_error=None, second_synced_at=_now_iso())


# ---------------------------------------------------------------------------
# Daily snapshots and the scheduler
# ---------------------------------------------------------------------------


def daily_due(db_path: str, settings: RecoverySettings, today: date | None = None) -> bool:
    if not settings.daily_enabled or not os.path.exists(db_path):
        return False
    today = today or date.today()
    state = read_state(db_path)
    if state.get("daily_checked_on") == today.isoformat():
        return False
    failed_at = _parse_time(state.get("daily_failed_at"))
    return failed_at is None or datetime.now(timezone.utc) - failed_at >= _DAILY_RETRY


def run_scheduled(db_path: str) -> None:
    """One scheduler pass: the day's snapshot when it is due (none when the
    database is unchanged since the newest snapshot), retention, and the
    second location."""
    settings = load_settings(db_path)
    if daily_due(db_path, settings):
        today = date.today().isoformat()
        try:
            create_snapshot(db_path, REASON_DAILY, skip_if_unchanged=True)
            _update_state(db_path, daily_checked_on=today, daily_failed_at=None, last_error=None)
        except (SnapshotError, OSError, sqlite3.DatabaseError) as e:
            log.warning("Daily database snapshot failed: %s", e)
            _update_state(
                db_path, daily_failed_at=_now_iso(), last_error=str(e), last_error_at=_now_iso()
            )
    try:
        apply_retention(db_path, settings)
    except OSError:
        log.exception("Snapshot retention failed")
    sync_second_location(db_path, settings)


class Scheduler:
    """Runs `run_scheduled` shortly after the app starts and then every
    `interval` seconds, so a day's snapshot is also made when the app is left
    open across days."""

    def __init__(self, db_path: str, interval: float = 1800, first_delay: float = 60):
        self.db_path = db_path
        self.interval = interval
        self.first_delay = first_delay
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="snapshot-scheduler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def _run(self) -> None:
        if self._stop.wait(self.first_delay):
            return
        while True:
            try:
                run_scheduled(self.db_path)
            except Exception:
                log.exception("Snapshot scheduler pass failed")
            if self._stop.wait(self.interval):
                return


# ---------------------------------------------------------------------------
# Integrity
# ---------------------------------------------------------------------------


def check_integrity(db_path: str) -> dict:
    """`PRAGMA quick_check` on the live database: {status: ok|failed, detail,
    checked_at}. A file that is not a database at all fails too."""
    checked_at = _now_iso()
    if not os.path.exists(db_path):
        return {"status": "ok", "detail": None, "checked_at": checked_at}
    try:
        conn = sqlite3.connect(db_path, timeout=_BUSY_TIMEOUT)
    except sqlite3.DatabaseError as e:
        return {"status": "failed", "detail": str(e), "checked_at": checked_at}
    try:
        ok, detail = _quick_check(conn)
    finally:
        conn.close()
    return {"status": "ok" if ok else "failed", "detail": detail, "checked_at": checked_at}


# ---------------------------------------------------------------------------
# Restoring
# ---------------------------------------------------------------------------


def _extract(snapshot: dict, work: str) -> str:
    """Unpack `snapshot` into `work`, check it, and bring it to this app's
    schema. Returns the database's path."""
    os.makedirs(work, exist_ok=True)
    try:
        with zipfile.ZipFile(snapshot["path"]) as zf:
            names = set(zf.namelist())
            if DB_MEMBER not in names:
                raise SnapshotError("The snapshot holds no database.")
            zf.extract(DB_MEMBER, work)
            if WAL_MEMBER in names:
                zf.extract(WAL_MEMBER, work)
    except (OSError, zipfile.BadZipFile) as e:
        raise SnapshotError(f"Could not unpack the snapshot: {e}") from e
    path = os.path.join(work, DB_MEMBER)
    try:
        conn = sqlite3.connect(path)
        try:
            # Folds a kept WAL in, leaving one self-contained file.
            conn.execute("PRAGMA journal_mode=DELETE")
            ok, detail = _quick_check(conn)
            version = conn.execute("PRAGMA user_version").fetchone()[0]
        finally:
            conn.close()
    except sqlite3.DatabaseError as e:
        raise SnapshotError(f"The snapshot's database cannot be read: {e}") from e
    if not ok:
        raise SnapshotError(f"The snapshot's database is damaged ({detail}).")
    if version > db.SCHEMA_VERSION:
        raise SnapshotError(
            "The snapshot was made by a newer version of the app; update the app to restore it."
        )
    db.connect(path, upgrade_snapshot=False).close()
    return path


def _swap_in(db_path: str, source: str) -> None:
    """Make the live database a copy of `source`, through the backup API (the
    file stays in WAL mode and other connections see the new contents). A
    live file too damaged for that is replaced on disk instead."""
    try:
        src = sqlite3.connect(source)
        try:
            dst = sqlite3.connect(db_path, timeout=_BUSY_TIMEOUT)
            try:
                src.backup(dst)
            finally:
                dst.close()
        finally:
            src.close()
        return
    except sqlite3.DatabaseError as e:
        log.warning("Copying into the live database failed (%s); replacing the file", e)
    try:
        for suffix in ("-wal", "-shm"):
            if os.path.exists(db_path + suffix):
                os.remove(db_path + suffix)
        os.replace(source, db_path)
    except OSError as e:
        raise SnapshotError(
            f"The database file is in use and could not be replaced ({e}). Restart the app and try again."
        ) from e


def restore(db_path: str, snapshot: dict, *, gate=None, after_swap=None) -> dict | None:
    """Make `snapshot` the live database. The database as it is now is kept
    first as a `before-restore` snapshot (returned), as found on disk if it is
    too damaged to copy. `gate` is a context manager held while the live file
    is swapped (the app's per-recording locks); `after_swap` runs inside it
    (dropping in-memory state that described the old database)."""
    work = os.path.join(snapshot_dir(db_path), f".work-restore-{uuid.uuid4().hex}")
    try:
        with _lock:
            extracted = _extract(snapshot, work)
            kept = (
                create_snapshot(db_path, REASON_BEFORE_RESTORE, raw_fallback=True)
                if os.path.exists(db_path)
                else None
            )
        with gate() if gate is not None else nullcontext():
            _swap_in(db_path, extracted)
            if after_swap is not None:
                after_swap()
        return kept
    finally:
        shutil.rmtree(work, ignore_errors=True)


# ---------------------------------------------------------------------------
# Recovering one recording
# ---------------------------------------------------------------------------

_open_lock = threading.Lock()


def open_snapshot(db_path: str, snapshot: dict) -> str:
    """The snapshot's database unpacked (and brought to this app's schema) for
    reading. The last one opened stays unpacked, so browsing its recordings
    and recovering one does not unpack it again."""
    root = os.path.join(snapshot_dir(db_path), ".work-open")
    key = hashlib.sha256(f"{snapshot['path']}|{snapshot['zip_bytes']}".encode()).hexdigest()[:16]
    target = os.path.join(root, key)
    path = os.path.join(target, DB_MEMBER)
    with _open_lock:
        if os.path.exists(os.path.join(target, ".ready")):
            return path
        shutil.rmtree(root, ignore_errors=True)
        _extract(snapshot, target)
        open(os.path.join(target, ".ready"), "w").close()
    return path


def snapshot_recordings(path: str) -> list[dict]:
    """Every recording review saved in the unpacked snapshot at `path`, with
    what it holds, by path then newest first."""
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        beats = {
            row["file_id"]: row
            for row in conn.execute(
                "SELECT file_id, COUNT(*) AS beats, "
                "COALESCE(SUM(review_state != 'unreviewed'), 0) AS reviewed, "
                "COALESCE(SUM(review_state IN ('confirmed', 'rejected')), 0) AS decided "
                "FROM beats GROUP BY file_id"
            )
        }
        marks = dict(conn.execute("SELECT file_id, COUNT(*) FROM bad_data_marks GROUP BY file_id").fetchall())
        ranges = dict(conn.execute("SELECT file_id, COUNT(*) FROM arrhythmia_ranges GROUP BY file_id").fetchall())
        out = []
        for row in conn.execute("SELECT * FROM files ORDER BY path, updated_at DESC"):
            counts = beats.get(row["id"])
            try:
                stat = os.stat(row["path"])
            except OSError:
                stat = None
            out.append(
                {
                    "file_id": row["id"],
                    "path": row["path"],
                    "channel": row["channel"],
                    "saved_at": row["updated_at"],
                    "source_report": row["source_report"],
                    "beats": counts["beats"] if counts else 0,
                    "reviewed": counts["reviewed"] if counts else 0,
                    "decided": counts["decided"] if counts else 0,
                    "bad_data_marks": marks.get(row["id"], 0),
                    "arrhythmia_ranges": ranges.get(row["id"], 0),
                    "on_disk": stat is not None,
                    "changed_on_disk": stat is not None
                    and (stat.st_size != row["size"] or stat.st_mtime != row["mtime"]),
                }
            )
        return out
    finally:
        conn.close()


def recover_recording(db_path: str, snapshot_db: str, file_id: int) -> tuple[dict, dict]:
    """Copy one recording's review out of the unpacked snapshot at
    `snapshot_db` into the live database as a version of that recording
    (reason `snapshot`): Version history in the review then restores it.
    Nothing else changes.

    The version belongs to the recording as it is on disk now (so it is
    offered when the recording is opened), or as it was in the snapshot when
    it is no longer on disk. Returns (the snapshot's files row, as a dict;
    the version's details, see versions.details)."""
    from backend import versions

    settings = load_settings(db_path)
    conn = db.connect(db_path)
    try:
        conn.execute("ATTACH DATABASE ? AS snap", (snapshot_db,))
        try:
            row = conn.execute("SELECT * FROM snap.files WHERE id=?", (file_id,)).fetchone()
            if row is None:
                raise SnapshotError("That recording is not in the snapshot.")
            try:
                stat = os.stat(row["path"])
                key = (row["path"], stat.st_size, stat.st_mtime)
            except OSError:
                key = (row["path"], row["size"], row["mtime"])
            conn.execute("BEGIN IMMEDIATE")
            try:
                version = versions.create_version(
                    conn, row, versions.KIND_EVENT, versions.REASON_SNAPSHOT, source="snap", key=key
                )
                conn.commit()
            except BaseException:
                conn.rollback()
                raise
            return dict(row), versions.details(conn, version, settings)
        finally:
            conn.execute("DETACH DATABASE snap")
    finally:
        conn.close()
