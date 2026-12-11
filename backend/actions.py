"""The action log (Layer 3 of the recovery system, see
database_recovery_system.md): every review action on a recording, with what
it changed, for undo / redo, rebuilding the review at any moment, and an
audit trail of who decided what and when.

How an action is recorded: the routes read the rows it can touch before it
runs (`Capture`), run it through the ordinary db functions, then read them
again; the difference is the action's `changes` (beats keyed by their time,
which stays the same when beats are saved again, the other tables by id).
Undo writes the rows back as they were, redo as they became, each only if
those rows are still exactly as the action left them: whatever changed them
since (beats detected again, an arrhythmia run saved) makes the undo refuse
rather than overwrite it. Undo and redo are logged too, as `undo` / `redo`
entries carrying the change they made, so the log is a complete timeline of
the review.

Actions that replace the whole review (a report, a restore, re-detection,
a channel switch, Start fresh, continuing an earlier review) are logged as
one `bulk` entry pointing at the version kept of the review before them:
undo stops there and offers to restore that version.

`seen` (a selected beat marked looked-at by itself) is logged for the audit
and for rebuilding, but undo passes over it: it is not something the user
did on purpose, and undoing it would get in the way of undoing what they did.
"""

from __future__ import annotations

import getpass
import json
import math
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import numpy as np

from backend import categories, db, versions

ACTION_BULK = "bulk"
ACTION_UNDO = "undo"
ACTION_REDO = "redo"
ACTION_SEEN = "seen"
# Never undone or redone themselves (undo passes over them).
_NOT_UNDOABLE = (ACTION_SEEN, ACTION_UNDO, ACTION_REDO)

_BEAT_TABLE = "beats"
# Tables whose rows are keyed by id (small: every row of the file is read).
_ID_TABLES = ("bad_data_marks", "arrhythmia_ranges", "manual_beat_edits")
# Columns left out of a beat's logged row: its id changes whenever beats are
# saved again, and the file is the recording itself.
_BEAT_SKIP = ("id", "file_id")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _user() -> str | None:
    try:
        return getpass.getuser()
    except Exception:
        return None


def _app_version() -> str:
    from backend import snapshots

    return snapshots.app_version()


def _key_of(file_row) -> tuple[str, int, float]:
    return (file_row["path"], file_row["size"], file_row["mtime"])


def beat_target(ts: float) -> str:
    return f"beat:{float(ts)!r}"


def mark_target(mark_id: int) -> str:
    return f"mark:{int(mark_id)}"


def range_target(range_id: int) -> str:
    return f"range:{int(range_id)}"


def _same(a, b) -> bool:
    """Equal as stored values (NaN equals NaN)."""
    if isinstance(a, float) and isinstance(b, float) and math.isnan(a) and math.isnan(b):
        return True
    return a == b


# ---------------------------------------------------------------------------
# Capturing what an action changes
# ---------------------------------------------------------------------------


class Capture:
    """The rows an action can change, read before it runs; `changes()` reads
    them again after and returns the difference.

    `beats`: the span of beat times the action works on (`(ts, ts)` for one
    beat), widened to the beat before and the beat after it, whose RR and HR
    an added or removed beat changes (not with `neighbours=False`). None: no
    beats. Bad-data marks, arrhythmia ranges and manual edits are read whole
    (they are few)."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        file_id: int,
        beats: tuple[float, float] | None = None,
        *,
        neighbours: bool = True,
    ):
        self.conn = conn
        self.file_id = file_id
        self.span = None
        if beats is not None:
            lo, hi = min(beats), max(beats)
            if not neighbours:
                self.span = (lo, hi)
                self.before = self._read()
                return
            prev = conn.execute(
                "SELECT MAX(ts) FROM beats WHERE file_id=? AND ts < ?", (file_id, lo)
            ).fetchone()[0]
            nxt = conn.execute(
                "SELECT MIN(ts) FROM beats WHERE file_id=? AND ts > ?", (file_id, hi)
            ).fetchone()[0]
            self.span = (prev if prev is not None else lo, nxt if nxt is not None else hi)
        self.before = self._read()

    def _read(self) -> dict:
        out: dict = {}
        if self.span is not None:
            rows = self.conn.execute(
                "SELECT * FROM beats WHERE file_id=? AND ts BETWEEN ? AND ? ORDER BY ts",
                (self.file_id, *self.span),
            ).fetchall()
            out[_BEAT_TABLE] = {
                row["ts"]: {k: row[k] for k in row.keys() if k not in _BEAT_SKIP} for row in rows
            }
        for table in _ID_TABLES:
            rows = self.conn.execute(f"SELECT * FROM {table} WHERE file_id=? ORDER BY id", (self.file_id,)).fetchall()
            out[table] = {row["id"]: {k: row[k] for k in row.keys() if k != "file_id"} for row in rows}
        return out

    def changes(self) -> list[dict]:
        after = self._read()
        out: list[dict] = []
        for table, old_rows in self.before.items():
            new_rows = after.get(table, {})
            for key in sorted(set(old_rows) | set(new_rows)):
                old, new = old_rows.get(key), new_rows.get(key)
                if old is None or new is None:
                    out.append({"t": table, "k": key, "old": old, "new": new})
                    continue
                differ = [col for col in new if not _same(old.get(col), new[col])]
                if not differ:
                    continue
                if table == _BEAT_TABLE:
                    # Only what changed: undo then leaves the beat's other
                    # columns to whatever set them since.
                    out.append(
                        {
                            "t": table,
                            "k": key,
                            "old": {col: old.get(col) for col in differ},
                            "new": {col: new[col] for col in differ},
                        }
                    )
                else:
                    # Whole rows: rebuilding a review finds them by content.
                    out.append({"t": table, "k": key, "old": old, "new": new})
        return out

    def row_before(self, table: str, key):
        return self.before.get(table, {}).get(key)


# ---------------------------------------------------------------------------
# What the audit shows of a target
# ---------------------------------------------------------------------------


def _as_dict(row) -> dict | None:
    if row is None or isinstance(row, dict):
        return row
    return {key: row[key] for key in row.keys()}


def beat_state(row) -> dict | None:
    """A beat's review, as the audit shows it (None: no beat)."""
    row = _as_dict(row)
    if row is None:
        return None
    chosen = row.get("reassigned_category")
    return {
        "review_state": row.get("review_state"),
        "categories": [c for c in (chosen or "").split(",") if c],
        "flags": [c for c in categories.REASSIGNABLE_CATEGORIES if row.get(c)],
        "uncertain": bool(row.get("uncertain")),
    }


def mark_state(row) -> dict | None:
    row = _as_dict(row)
    if row is None:
        return None
    return {"start": row.get("start"), "stop": row.get("stop")}


def range_state(row) -> dict | None:
    row = _as_dict(row)
    if row is None:
        return None
    return {
        "start": row.get("start"),
        "stop": row.get("stop"),
        "categories": [c for c in (row.get("categories") or "").split(",") if c],
        "uncertain": bool(row.get("uncertain")),
        "note": row.get("note"),
    }


# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------


def _insert(
    conn: sqlite3.Connection,
    key,
    action: str,
    target: str | None,
    before,
    after,
    changes,
    *,
    version_id: int | None = None,
    ref: int | None = None,
) -> int:
    path, size, mtime = key
    cursor = conn.execute(
        "INSERT INTO review_actions (path, size, mtime, at, user, app_version, action, target, "
        "before, after, changes, version_id, ref) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            path,
            size,
            mtime,
            _now_iso(),
            _user(),
            _app_version(),
            action,
            target,
            None if before is None else json.dumps(before),
            None if after is None else json.dumps(after),
            None if changes is None else json.dumps(changes),
            version_id,
            ref,
        ),
    )
    return cursor.lastrowid


def _drop_redo(conn: sqlite3.Connection, key) -> None:
    conn.execute(
        "UPDATE review_actions SET undone=2 WHERE path=? AND size=? AND mtime=? AND undone=1", key
    )


def record(
    conn: sqlite3.Connection,
    file_row,
    action: str,
    target: str,
    capture: Capture,
    before=None,
    after=None,
) -> int | None:
    """Log an action that has just been saved, with what it changed (read
    from `capture`). Nothing is logged when it changed nothing. A new action
    ends what could be redone (not `seen`, which the user did not choose).
    Commits. Returns the entry's id.

    The action itself is saved already: a log that cannot be written (the
    database busy past its timeout) does not fail it, the action just cannot
    be undone from the log (version history still has it)."""
    try:
        changes = capture.changes()
        if not changes:
            return None
        key = _key_of(file_row)
        if action not in _NOT_UNDOABLE:
            _drop_redo(conn, key)
        entry = _insert(conn, key, action, target, before, after, changes)
        conn.commit()
        return entry
    except sqlite3.Error:
        if conn.in_transaction:
            conn.rollback()
        return None


def record_bulk(conn: sqlite3.Connection, key, reason: str, version_row=None, *, commit: bool = True) -> int:
    """Log an action that replaced the whole review (`reason`: report,
    restore, redetect, channel, fresh, earlier), with the version kept of the
    review before it, if one was. Undo stops here. Part of the caller's
    transaction unless `commit`."""
    _drop_redo(conn, key)
    entry = _insert(
        conn,
        key,
        ACTION_BULK,
        reason,
        None,
        None,
        None,
        version_id=version_row["id"] if version_row is not None else None,
    )
    if commit:
        conn.commit()
    return entry


def undo_bulk(conn: sqlite3.Connection, key, entry_id: int, kept_row=None) -> int:
    """The action `entry_id` that replaced the whole review was undone by
    restoring the version it points at: it is closed (not redoable: the
    review it made is the version `kept_row` now, in Version history), and
    an `undo` entry records the switch. Undo then goes on to the actions
    before it. Part of the caller's transaction."""
    conn.execute("UPDATE review_actions SET undone=2 WHERE id=?", (entry_id,))
    reason = conn.execute("SELECT target FROM review_actions WHERE id=?", (entry_id,)).fetchone()[0]
    return _insert(
        conn,
        key,
        ACTION_UNDO,
        reason,
        None,
        None,
        None,
        version_id=kept_row["id"] if kept_row is not None else None,
        ref=entry_id,
    )


def next_undo(conn: sqlite3.Connection, key) -> sqlite3.Row | None:
    """The entry Undo would undo now."""
    return _next_undo(conn, key)


def move_actions(conn: sqlite3.Connection, path: str, old: tuple[int, float], new: tuple[int, float]) -> None:
    """The recording was saved again on disk and its review moved with it:
    its log follows. Part of the caller's transaction."""
    conn.execute(
        "UPDATE review_actions SET size=?, mtime=? WHERE path=? AND size=? AND mtime=?",
        (new[0], new[1], path, old[0], old[1]),
    )


# ---------------------------------------------------------------------------
# Reading the log
# ---------------------------------------------------------------------------


def _entry(row) -> dict:
    return {
        "id": row["id"],
        "at": row["at"],
        "user": row["user"],
        "action": row["action"],
        "target": row["target"],
        "before": json.loads(row["before"]) if row["before"] else None,
        "after": json.loads(row["after"]) if row["after"] else None,
        "version_id": row["version_id"],
        "ref": row["ref"],
        "undone": bool(row["undone"]),
    }


def entry_of(row) -> dict:
    """A log row as the app shows it."""
    return _entry(row)


def list_actions(conn: sqlite3.Connection, key, target: str | None = None, limit: int = 200) -> list[dict]:
    """The recording's log, newest first (only `target`'s, when given). An
    undo or redo of the target's action counts as the target's too."""
    if target is None:
        rows = conn.execute(
            "SELECT * FROM review_actions WHERE path=? AND size=? AND mtime=? ORDER BY id DESC LIMIT ?",
            (*key, limit),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM review_actions WHERE path=? AND size=? AND mtime=? AND target=? "
            "ORDER BY id DESC LIMIT ?",
            (*key, target, limit),
        ).fetchall()
    return [_entry(row) for row in rows]


def all_actions(conn: sqlite3.Connection, key) -> list[sqlite3.Row]:
    """Every entry of the recording, oldest first (the report's sheet). None
    in a database without a log (a version being exported)."""
    try:
        return conn.execute(
            "SELECT * FROM review_actions WHERE path=? AND size=? AND mtime=? ORDER BY id", key
        ).fetchall()
    except sqlite3.OperationalError:
        return []


def describe(target: str | None, state: dict | None) -> str:
    """A target's state as one line of text (the report's sheet)."""
    if state is None:
        return ""
    kind = (target or "").split(":", 1)[0]
    if kind == "beat":
        text = state.get("review_state") or ""
        if state.get("categories"):
            text += ": " + ", ".join(state["categories"])
        if state.get("uncertain"):
            text += " (unsure)"
        return text
    span = f"{state.get('start', 0):.3f}-{state.get('stop', 0):.3f} s"
    if kind == "range":
        if state.get("categories"):
            span += ": " + ", ".join(state["categories"])
        if state.get("uncertain"):
            span += " (unsure)"
        if state.get("note"):
            span += f" - {state['note']}"
    return span


def _next_undo(conn: sqlite3.Connection, key) -> sqlite3.Row | None:
    placeholders = ", ".join("?" for _ in _NOT_UNDOABLE)
    return conn.execute(
        f"SELECT * FROM review_actions WHERE path=? AND size=? AND mtime=? AND undone=0 "
        f"AND action NOT IN ({placeholders}) ORDER BY id DESC LIMIT 1",
        (*key, *_NOT_UNDOABLE),
    ).fetchone()


def _next_redo(conn: sqlite3.Connection, key) -> sqlite3.Row | None:
    # Undone newest first, so the one undone last is the oldest still undone.
    return conn.execute(
        "SELECT * FROM review_actions WHERE path=? AND size=? AND mtime=? AND undone=1 "
        "ORDER BY id LIMIT 1",
        key,
    ).fetchone()


def undo_state(conn: sqlite3.Connection, key) -> dict:
    """What Undo and Redo would do now."""
    undo, redo = _next_undo(conn, key), _next_redo(conn, key)
    return {
        "undo": _entry(undo) if undo is not None else None,
        "redo": _entry(redo) if redo is not None else None,
    }


# ---------------------------------------------------------------------------
# Undo and redo
# ---------------------------------------------------------------------------


class UndoError(Exception):
    pass


def _beat_row(conn, file_id, ts):
    row = conn.execute("SELECT * FROM beats WHERE file_id=? AND ts=?", (file_id, ts)).fetchone()
    return None if row is None else {k: row[k] for k in row.keys() if k not in _BEAT_SKIP}


def _id_row(conn, table, file_id, row_id):
    row = conn.execute(f"SELECT * FROM {table} WHERE file_id=? AND id=?", (file_id, row_id)).fetchone()
    return None if row is None else {k: row[k] for k in row.keys() if k != "file_id"}


def _find_row(conn, table: str, file_id: int, row_id, expected: dict) -> int | None:
    """The id of the file's row in `table` that is as `expected` says: the
    logged row itself, or, when a restore wrote the rows again under new
    ids, the one with the same content."""
    fields = [c for c in expected if c not in ("id", "file_id")]
    current = _id_row(conn, table, file_id, row_id)
    if current is not None and all(_same(current.get(c), expected[c]) for c in fields):
        return row_id
    for row in conn.execute(f"SELECT * FROM {table} WHERE file_id=? ORDER BY id", (file_id,)).fetchall():
        if all(_same(row[c], expected[c]) for c in fields):
            return row["id"]
    return None


def _matches(current: dict | None, expected: dict | None) -> bool:
    if expected is None:
        return current is None
    if current is None:
        return False
    return all(_same(current.get(col), value) for col, value in expected.items())


def _apply(conn: sqlite3.Connection, file_id: int, changes: list[dict], *, forward: bool) -> None:
    """Take every changed row from one side of `changes` to the other
    (`forward`: old -> new, redo; else new -> old, undo), checking first that
    each is still as that side says. Raises UndoError when one is not. Part
    of the caller's transaction."""
    ordered = changes if forward else list(reversed(changes))
    for change in ordered:
        frm, to = (change["old"], change["new"]) if forward else (change["new"], change["old"])
        table, key = change["t"], change["k"]
        if table == _BEAT_TABLE:
            current = _beat_row(conn, file_id, key)
            # An update's sides hold only the columns it changed.
            if frm is not None and to is not None:
                if not _matches(current, frm):
                    raise UndoError("that beat was changed again since (by detection, an arrhythmia run or a restore)")
                cols = list(to)
                conn.execute(
                    f"UPDATE beats SET {', '.join(f'{c}=?' for c in cols)} WHERE file_id=? AND ts=?",
                    (*[to[c] for c in cols], file_id, key),
                )
            elif to is None:
                if not _matches(current, frm):
                    raise UndoError("that beat was changed again since")
                conn.execute("DELETE FROM beats WHERE file_id=? AND ts=?", (file_id, key))
                db.mark_review_changed(conn, file_id)
            else:
                if current is not None:
                    raise UndoError("there is a beat at that time again")
                cols = [c for c in to if c not in _BEAT_SKIP]
                conn.execute(
                    f"INSERT INTO beats (file_id, {', '.join(cols)}) VALUES (?, {', '.join('?' for _ in cols)})",
                    (file_id, *[to[c] for c in cols]),
                )
                db.mark_review_changed(conn, file_id)
            continue
        if frm is None:
            # Bring the row back, under its own id unless another row has it.
            taken = _id_row(conn, table, file_id, key) is not None or conn.execute(
                f"SELECT 1 FROM {table} WHERE id=?", (key,)
            ).fetchone()
            if _find_row(conn, table, file_id, key, to) is not None:
                raise UndoError("what it changed was changed again since")
            cols = [c for c in to if c != "file_id" and not (taken and c == "id")]
            conn.execute(
                f"INSERT INTO {table} (file_id, {', '.join(cols)}) VALUES (?, {', '.join('?' for _ in cols)})",
                (file_id, *[to[c] for c in cols]),
            )
            continue
        row_id = _find_row(conn, table, file_id, key, frm)
        if row_id is None:
            raise UndoError("what it changed was changed again since")
        if to is None:
            conn.execute(f"DELETE FROM {table} WHERE file_id=? AND id=?", (file_id, row_id))
        else:
            cols = [c for c in to if c not in ("id", "file_id")]
            conn.execute(
                f"UPDATE {table} SET {', '.join(f'{c}=?' for c in cols)} WHERE file_id=? AND id=?",
                (*[to[c] for c in cols], file_id, row_id),
            )


def _inverse(changes: list[dict]) -> list[dict]:
    return [{**c, "old": c["new"], "new": c["old"]} for c in reversed(changes)]


@dataclass
class Outcome:
    """What an undo or redo did."""

    entry: dict  # the action undone or redone
    changes: list[dict]  # as applied (old -> new)
    file_id: int


def undo(conn: sqlite3.Connection, file_row) -> Outcome | dict:
    """Undo the recording's latest action still in effect. Returns the
    Outcome, or, when that action replaced the whole review (`bulk`), the
    entry itself without changing anything: it is undone by restoring the
    version it points at. Raises LookupError when there is nothing to undo,
    UndoError when the rows it changed have changed since."""
    key = _key_of(file_row)
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = _next_undo(conn, key)
        if row is None:
            raise LookupError("There is nothing to undo.")
        if row["action"] == ACTION_BULK:
            conn.rollback()
            return _entry(row)
        if file_row["id"] is None:
            raise UndoError("nothing is saved for this recording now")
        changes = json.loads(row["changes"])
        _apply(conn, file_row["id"], changes, forward=False)
        conn.execute("UPDATE review_actions SET undone=1 WHERE id=?", (row["id"],))
        applied = _inverse(changes)
        _insert(conn, key, ACTION_UNDO, row["target"], _loads(row["after"]), _loads(row["before"]), applied, ref=row["id"])
        conn.commit()
        return Outcome(entry=_entry(row), changes=applied, file_id=file_row["id"])
    except BaseException:
        if conn.in_transaction:
            conn.rollback()
        raise


def redo(conn: sqlite3.Connection, file_row) -> Outcome:
    """Redo the action undone last. Raises LookupError when there is nothing
    to redo, UndoError when the rows it changes have changed since."""
    key = _key_of(file_row)
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = _next_redo(conn, key)
        if row is None:
            raise LookupError("There is nothing to redo.")
        if file_row["id"] is None:
            raise UndoError("nothing is saved for this recording now")
        changes = json.loads(row["changes"])
        _apply(conn, file_row["id"], changes, forward=True)
        conn.execute("UPDATE review_actions SET undone=0 WHERE id=?", (row["id"],))
        _insert(conn, key, ACTION_REDO, row["target"], _loads(row["before"]), _loads(row["after"]), changes, ref=row["id"])
        conn.commit()
        return Outcome(entry=_entry(row), changes=changes, file_id=file_row["id"])
    except BaseException:
        if conn.in_transaction:
            conn.rollback()
        raise


def _loads(text):
    return json.loads(text) if text else None


def changed_beat_times(changes: list[dict]) -> list[float]:
    return sorted({c["k"] for c in changes if c["t"] == _BEAT_TABLE})


def changed_tables(changes: list[dict]) -> set[str]:
    return {c["t"] for c in changes}


# ---------------------------------------------------------------------------
# Rebuilding the review at a moment
# ---------------------------------------------------------------------------


def _parse(text) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _empty_review() -> versions.Review:
    return versions._review_from_rows({}, [], [], [], [])


def _set_beat_values(review: versions.Review, i: int, values: dict) -> None:
    b = review.beats
    for col, value in values.items():
        if col in ("ts", "rr", "r_amplitude", "hr"):
            b[col][i] = np.nan if value is None else float(value)
        elif col == "review_state":
            b["state"][i] = versions._STATE_CODE.get(value, 0)
        elif col == "uncertain":
            b["uncertain"][i] = 1 if value else 0
        elif col in versions._FLAG_COLUMNS:
            b[col][i] = -1 if value is None else (1 if value else 0)
        elif col == "reassigned_category":
            if value:
                review.categories[i] = value
            else:
                review.categories.pop(i, None)
        elif col == "manual_added_at":
            if value:
                review.manual_added[i] = value
            else:
                review.manual_added.pop(i, None)


def _shift(mapping: dict, at: int, by: int) -> dict:
    return {(j + by if j >= at else j): v for j, v in mapping.items()}


def _beat_to(review: versions.Review, ts: float, values: dict | None, full: bool) -> None:
    """Bring the beat at `ts` to `values` in `review` (None: no beat there;
    `full`: `values` is a whole row, so the beat is added if missing). A
    beat already so, or one an update cannot find, is left as it is: a
    checkpoint read moments before its time may hold the action already."""
    b = review.beats
    ts_arr = b["ts"]
    i = int(np.searchsorted(ts_arr, ts))
    present = i < len(ts_arr) and ts_arr[i] == ts
    if values is None:
        if present:
            for name in list(b):
                b[name] = np.delete(b[name], i)
            review.categories = _shift({j: v for j, v in review.categories.items() if j != i}, i + 1, -1)
            review.manual_added = _shift({j: v for j, v in review.manual_added.items() if j != i}, i + 1, -1)
        return
    if not present:
        if not full:
            return
        for name in list(b):
            fill = np.nan if b[name].dtype.kind == "f" else 0
            b[name] = np.insert(b[name], i, fill)
        review.categories = _shift(review.categories, i, 1)
        review.manual_added = _shift(review.manual_added, i, 1)
        for name in versions._FLAG_COLUMNS:
            b[name][i] = -1
    _set_beat_values(review, i, values)


_MATCH_FIELDS = {
    "bad_data_marks": versions._MARK_FIELDS,
    "arrhythmia_ranges": versions._RANGE_FIELDS,
    "manual_beat_edits": versions._EDIT_FIELDS,
}
_LISTS = {"bad_data_marks": "marks", "arrhythmia_ranges": "ranges", "manual_beat_edits": "edits"}


def _item(table: str, row: dict) -> dict:
    item = {field: row.get(field) for field in _MATCH_FIELDS[table]}
    if table == "arrhythmia_ranges":
        item["uncertain"] = int(item["uncertain"] or 0)
    return item


def _row_to(review: versions.Review, table: str, current: dict | None, target: dict | None) -> None:
    items = getattr(review, _LISTS[table])
    if current is not None:
        wanted = _item(table, current)
        for index, item in enumerate(items):
            if all(_same(item.get(f), wanted[f]) for f in wanted):
                del items[index]
                break
    if target is not None:
        item = _item(table, target)
        if not any(all(_same(existing.get(f), item[f]) for f in item) for existing in items):
            items.append(item)


def _revert(review: versions.Review, changes: list[dict]) -> None:
    """Take `review` from after `changes` to before them."""
    for change in reversed(changes):
        if change["t"] == _BEAT_TABLE:
            old, new = change["old"], change["new"]
            full = old is not None and new is None
            _beat_to(review, change["k"], old, full)
        else:
            _row_to(review, change["t"], change["new"], change["old"])


class RebuildError(Exception):
    pass


def moment_before(conn: sqlite3.Connection, key, entry_id: int) -> str:
    """The moment just before log entry `entry_id` of the recording (ISO)."""
    row = conn.execute(
        "SELECT at FROM review_actions WHERE id=? AND path=? AND size=? AND mtime=?", (entry_id, *key)
    ).fetchone()
    moment = _parse(row["at"]) if row is not None else None
    if moment is None:
        raise RebuildError("That change is no longer in the log.")
    return (moment - timedelta(microseconds=1)).isoformat()


def review_at(conn: sqlite3.Connection, key, when: str) -> versions.Review:
    """The recording's review as it was at `when` (ISO): the first version
    taken after that moment (or the review now), with every logged change
    made since `when` taken back, newest first. Passing an action that
    replaced the whole review continues from the version kept of the review
    before it.

    Changes nobody logs (beats saved again after detection or an arrhythmia
    run) are not taken back; the version taken after `when`, which is at most
    a checkpoint interval later while the review changes, keeps that small."""
    moment = _parse(when)
    if moment is None:
        raise RebuildError("Choose a date and time.")
    after = [
        row
        for row in reversed(versions.list_versions(conn, *key))
        if (_parse(row["created_at"]) or moment) > moment
    ]
    if after:
        start = after[0]
        review = versions.read_review(conn, start)
        until = _parse(start["created_at"])
    else:
        file_row = db.get_file_row(conn, *key)
        review = versions.load_review(conn, file_row) if file_row is not None else _empty_review()
        until = None
    # Newest first, read as it goes: the walk stops at the moment.
    entries = conn.execute(
        "SELECT * FROM review_actions WHERE path=? AND size=? AND mtime=? ORDER BY id DESC", key
    )
    for entry in entries:
        at = _parse(entry["at"])
        if at is None or at <= moment:
            break
        if until is not None and at > until:
            continue
        # A whole review replaced (or such a replacement undone): before it,
        # the review was the version kept of it then.
        if entry["changes"] is None and entry["action"] in (ACTION_BULK, ACTION_UNDO):
            if entry["version_id"] is None:
                review = _empty_review()
                continue
            kept = versions.get_version(conn, entry["version_id"])
            if kept is None:
                raise RebuildError(
                    "The review was replaced after that moment, and the version kept of it then is no longer kept."
                )
            review = versions.read_review(conn, kept)
            continue
        if entry["changes"]:
            _revert(review, json.loads(entry["changes"]))
    return review
