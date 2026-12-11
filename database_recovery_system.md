# Database Recovery System

Design reference for the app's auto-recovery system: how review work is
protected against loss, how it is brought back, and how the review database
stays healthy as it grows to hundreds or thousands of recordings.

The system has three layers, each covering a different kind of loss:

| Layer | What it is | What it protects |
|---|---|---|
| 1. Database snapshots | Dated copies of the whole `state.db`, outside the live file | Everything, against a corrupted, deleted or reset database, or a bad schema upgrade |
| 2. Version history | Saved versions of one recording's review, taken before risky actions and automatically while editing | One recording's review, against replacement (report, re-detect, channel switch, start fresh) and against mistakes made over time |
| 3. Action log | A record of every review action, with its before and after value | Single actions: undo/redo, recovery to any moment, and an audit trail of who decided what and when |

Supporting work (summary counts, space reclaim, indexes, storage cleanup and
expiry) is covered in the last sections.

---

## 1. Background: how the app saves review work today

- The backend (FastAPI, `backend/`) keeps all review work in one SQLite file:
  `~/.physiology_analysis_tools/state.db` (`db.default_db_path()`), in WAL
  mode with `synchronous=NORMAL`.
- Every review action (confirm, reject, categories, uncertain mark, bad-data
  mark, arrhythmia period, added/removed beat) is committed the moment it is
  made. There is no "Save" step and no undo.
- A recording's review is keyed by `(path, size, mtime)` in the `files`
  table. Beats, bad-data marks, arrhythmia ranges and manual beat edits hang
  off `files.id`.
- **Backups** (`review_backups` plus `backup_beats`, `backup_bad_data_marks`,
  `backup_arrhythmia_ranges`, `backup_manual_beat_edits`) are full copies of a
  recording's review, made before:
  - a report replaces the review (`reports.py` `_apply_report_locked`),
  - a backup is restored (the review it swaps out),
  - a re-detection would drop reviewed beats, or a channel switch,
  - Start fresh,
  - continuing the review of an earlier version of the file.
- Each backup expires (7 days by default, 1–90 accepted; the app offers 7,
  14, 30). At most 5 are kept per recording (`MAX_BACKUPS_PER_FILE`); the
  oldest beyond that is deleted. The top bar's **Restore backup (n)** lists
  them and restores any one; restoring consumes that backup.

### Shortcomings this system fixes

1. **Restoring the oldest of 5 backups restores an empty review.**
   `restore_backup` (`db.py`) backs up the current review *before* copying the
   chosen backup in. That makes 6 backups, `create_backup` trims the oldest,
   which is the one being restored, and the copy then reads rows that are
   gone. The chosen review is lost for good. (Reproduced: 77 confirmed beats
   restored as 0 beats.)
2. **The 5-per-recording cap deletes silently**, whatever the reason or
   remaining time. Channel switches, re-detections and restores count toward
   it, so a valuable backup is pushed out by routine actions. The trim also
   counts expired backups that were never purged.
3. **Backups expire by time** although a backup may be the only copy of hours
   of review. Expired backups disappear from the list at once and are purged
   only when some report is applied.
4. **Backups live inside `state.db`.** Reset database deletes the file
   (`settings.py` `reset_database`), corruption or a lost file takes every
   backup with it, and a failed schema upgrade has nothing to fall back on.
5. **Only whole-review replacements are covered.** Mistakes made over time
   (un-reviewing a run of beats, deleting periods, wrong decisions) have no
   history and no undo.
6. **Every backup copies every beat**, reviewed or not (~13.5 MB for a
   150k-beat recording), up to 5 times per recording, in four row-per-item
   tables.

---

## 2. Principles

- **Recovery never destroys.** Restoring anything first keeps what it
  replaces. Nothing being restored is deleted by the restore itself.
- **Nothing is deleted silently.** Limits and retention thin automatic
  copies by age; anything else is removed only by the user, after a
  confirmation that says exactly what goes.
- **Copies live in more than one place.** Per-recording history lives in the
  database; database snapshots live outside it, and optionally on a second
  drive.
- **Automatic by default.** The user never has to remember to back up. Manual
  controls (save a version, pin, back up now) exist on top.
- **Cheap enough to run constantly.** Snapshots are compressed, de-duplicated
  and skipped when nothing changed, and run off the request path.
- **Readable in the user's terms.** Every copy says when it was made, why, and
  what it holds (beats, reviewed, decided, bad-data ranges, arrhythmia
  periods), and how it differs from the review now.

---

## 3. Layer 1 — Database snapshots

A dated, consistent copy of the whole review database, stored outside the
live file. The safety net under everything else.

### What it protects against

- A corrupted `state.db` (crash during a write, disk error, a bug).
- Reset database, or the data folder being deleted.
- A schema upgrade that goes wrong.
- A bug that damages many recordings at once.
- Losing the machine's disk (when a second location is set).

### How a snapshot is made

- Uses SQLite's online backup API (`sqlite3.Connection.backup`), which
  produces a consistent copy while the app keeps running and writing.
- Written to a temporary file, checked with `PRAGMA quick_check`, then
  renamed into place, so a half-written snapshot never looks like a real one.
- Stored compressed in
  `~/.physiology_analysis_tools/snapshots/state-<YYYYMMDD-HHMMSS>-<reason>.db.zip`,
  with a small manifest (time, reason, app version, schema version, recording
  and beat counts, size).
- Runs on a background thread; the app stays usable.

### When snapshots are made

| Trigger | Reason tag |
|---|---|
| Once a day: at the first launch of the day, and by a timer when the app is left open across days | `daily` |
| Before a schema upgrade (`_init_schema` finds `user_version < SCHEMA_VERSION` on a non-empty database) | `upgrade` |
| Before Reset database: the live file is **moved** into snapshots instead of deleted | `reset` |
| Before restoring a database snapshot (the database as it is now) | `before-restore` |
| Before a storage cleanup | `cleanup` |
| On request: **Back up now** in Settings | `manual` |

A daily snapshot is skipped when nothing was written since the last one.

### Retention

- The last 7 daily snapshots and the last 4 weekly ones.
- Event snapshots (`upgrade`, `reset`, `before-restore`, `cleanup`,
  `manual`) are kept for 90 days, separately from the daily/weekly ones.
- All of these are settings. The newest snapshot is never removed.

### Second location

- An optional folder (a network drive, a synced folder, an external disk).
  Each finished snapshot is copied there as well, with the same retention.
- Only finished snapshot files are copied. The live database itself must stay
  on a local disk: WAL mode does not work on network filesystems, and sync
  clients can corrupt a SQLite file that is being written.

### Integrity check at startup

- `PRAGMA quick_check` on the live database at startup.
- If it fails, the app says so and offers to restore the newest good snapshot
  (or open the snapshot list), rather than carrying on with a damaged file.

### Restoring

- **Restore the whole database:** Settings > Database > Snapshots lists every
  snapshot (date, reason, recordings, size). Restoring takes a
  `before-restore` snapshot first, then copies the snapshot into the live
  file with the backup API under an exclusive gate (no request writes
  meanwhile), clears the in-memory caches (`beat_cache`,
  `typical_rr_cache`, recording settings, as Reset database does) and
  reloads the screen.
- **Recover one recording from a snapshot:** pick a recording inside a
  snapshot; its review is read from the snapshot and added to that
  recording's version history (Layer 2) as a version with reason
  `snapshot`. The rest of the database is untouched, and the user restores it
  from Version history like any other version. The version belongs to the
  recording as it is on disk now (or as it was in the snapshot, when the file
  is gone), and a snapshot from an older schema is read as well.

### How it improves the app

- Reset database and schema upgrades become reversible.
- A damaged database is detected and recovered instead of silently failing.
- Per-recording history (Layer 2) is no longer a single point of failure.
- A copy can live off the machine without risking the live file.

---

## 4. Layer 2 — Version history per recording

Replaces today's backups. Every recording gets a timeline of saved versions
of its review, made automatically before risky actions and while the user
works, kept by age rather than by count, and restorable at any time.

### What it protects against

- A report, re-detection, channel switch, Start fresh or earlier-version
  adoption replacing the review.
- Mistakes made gradually over a session or across days ("it was right
  yesterday afternoon").
- The scenario Z → load report A → work → load report B: Z, A-with-edits and
  B are all on the timeline, and none is pushed out by the others.

### What a version holds

Everything that makes up the recording's review, in one compressed payload:

- beats (ts, RR, R amplitude, HR, category flags, review state, reviewer's
  categories, uncertain mark, manual-added time),
- bad-data marks and arrhythmia ranges (with their dates, notes and
  categories),
- manual beat edits,
- the channel, beat and arrhythmia settings, and the source report.

### Kinds of version

| Kind | Made when | Reason tags |
|---|---|---|
| **Event** | Before any action that rewrites the whole review or many beats at once | `report` (with the report's path), `restore`, `redetect`, `channel`, `fresh`, `earlier`, `snapshot`, `archive` (brought back from a storage cleanup archive) |
| **Checkpoint** | Automatically while editing: every 10 minutes of changes, when the user leaves the recording, and when the app closes | `checkpoint`, `leave`, `quit` |
| **Manual** | **Save a version** in the Version history panel, with an optional name; or the review at a moment, rebuilt from the action log (section 5) | `manual`, `rebuilt` |

A version is made only if the review changed since the last one (see change
tracking below), so idle time and repeated triggers cost nothing.

### Storage

Two tables replace `review_backups` and the four `backup_*` tables: one row
per version, and the payloads, stored once per content:

```
review_versions (
  id INTEGER PRIMARY KEY,
  path TEXT, size INTEGER, mtime REAL,     -- the recording, keyed like `files`
  created_at TEXT,
  kind TEXT,                               -- event | checkpoint | manual
  reason TEXT,                             -- report | restore | redetect | ...
  replaced_by TEXT,                        -- the report that replaced it, if any
  label TEXT,                              -- the user's name for it
  pinned INTEGER DEFAULT 0,
  revision INTEGER,                        -- files.review_revision when taken
  content_hash TEXT REFERENCES review_version_payloads(hash),
  beats INTEGER, reviewed INTEGER, decided INTEGER, uncertain INTEGER,
  bad_data_marks INTEGER, arrhythmia_ranges INTEGER,
  channel TEXT, source_report TEXT, file_updated_at TEXT
)

review_version_payloads (
  hash TEXT PRIMARY KEY,                   -- sha256 of the review's content
  payload_format INTEGER,                  -- for reading old versions later
  payload BLOB,                            -- compressed review
  payload_bytes INTEGER
)
```

- The payload is columnar (numpy `savez_compressed`: one array per beat
  column, and a JSON document for marks, ranges, edits, settings and the
  sparse per-beat values), versioned by `payload_format`, and read with
  `allow_pickle=False`. Review states and flags are int8 arrays.
- Counts are stored as columns, so the timeline is listed without opening
  any payload.
- Identical reviews share one payload (the hash leaves out when the review
  was last saved), so a version identical to another costs one row. A
  payload goes when no version uses it any more.
- Measured: a 150,000-beat review is about 4 MB as a payload; reading,
  compressing and decoding it takes about 1.5 s, and restoring it about
  1.3 s.

### Change tracking

- `files.review_revision` is a counter incremented by every write to a
  recording's review. SQLite triggers count every change to bad-data marks,
  arrhythmia ranges and manual edits, and every beat update (the review
  decisions), so no edit path can miss it. Beat inserts and deletes are
  counted by the few functions that make them (`db.mark_review_changed`):
  they come in bulk (detection, a report, a restore), and a trigger on each
  row makes SQLite journal every statement, which measured several times
  slower (a 150,000-beat rewrite went from about 1.2 s to 13 s).
- `files.versioned_revision` is the revision version history last dealt
  with. A recording changed since when the first is above the second, found
  without reading any beats. Each change is looked at once, so a recording
  that only has detected beats (no version made) costs nothing after.
- This also drives the "changed since last export" state used by storage
  cleanup (section 7).

### Taking a version

- Event versions are taken inside the same write transaction as the action
  they protect, so the version is exactly what gets replaced. They are taken
  whenever a saved review exists.
- Checkpoints are taken off the request path by a background thread
  (`versions.Checkpointer`) that looks every minute for recordings whose
  revision moved. A recording that has been changing for the checkpoint
  interval (10 minutes) gets one. The review is read in a read transaction
  (writers are not held up), compressed, and inserted in a short write
  transaction. Checkpoints are made only when the review holds review work
  (a decision, a mark, a period or a hand edit), not for detected beats
  alone, and not when its content equals the recording's newest version.
- `leave` checkpoints: the frontend asks for one when the user opens another
  recording or goes back Home (not when the same recording reloads after a
  restore or a report).
- `quit` checkpoints: Electron's `before-quit` (`desktop/main.js`) asks the
  backend for a checkpoint of every changed recording, with a 10 s limit,
  before stopping it.

### Retention (by age, not by count)

| What | Kept |
|---|---|
| Checkpoints | All from the last 24 hours; the newest per day for 30 days; the newest per week for 6 months |
| Event versions | 90 days; never removed by checkpoint thinning |
| Manual versions | Like event versions |
| Pinned versions | Until unpinned |
| A recording's newest version | Always |

- All periods are settings.
- Thinning runs at startup and after versions are added, in the background,
  outside any restore.
- A **storage budget** (a setting, 2 GB by default, 0 for none) bounds the
  total size of version history. When it is exceeded, Settings > Recovery
  says so and offers **Remove the oldest checkpoints** (unpinned, and never a
  recording's newest version); the app does not delete on its own.

### Restoring a version

1. The version's payload is read and decoded in full first.
2. In one write transaction: the current review, when there is one, is saved
   as an event version (`restore`); the recording's review is cleared and the
   version's contents written in; the revision is incremented and marked as
   dealt with (the review now is the restored version, so no checkpoint of it
   follows). The replaced review is always recorded, even when an identical
   version exists: its payload is shared, so this costs one row, and the
   timeline then shows the restore.
3. The restored version **stays** in the timeline. History is not consumed by
   restoring, so a restore can be repeated or undone.
4. The in-memory state follows, as today (`beat_cache`, `typical_rr_cache`,
   recording settings, `bump_beat_epoch`).

Because the payload is in memory before anything changes, and thinning never
runs inside a restore, the empty-restore bug cannot happen.

### Comparing versions

For any version the panel shows what differs from the review now: beats
added and removed, decisions changed (confirmed, rejected, cleared), uncertain
marks, categories, bad-data ranges and arrhythmia periods added, removed or
changed. Computed on request by decoding the payload.

### Exporting a version

**Export as .xlsx** writes a report from a version without restoring it,
using the existing report writer. A version can therefore be handed on, or
kept outside the app.

### Interaction with existing features

- **Use report (Replace my review):** the current review is always saved as
  an event version (`report`, with the report's path). The dialog's
  "Keep a backup for N days" and "Don't keep a copy" choices are replaced by a
  line saying the review is kept in Version history. "Save a copy as an .xlsx
  file" stays.
- **Re-detect, channel switch, Start fresh, continue an earlier version:**
  each takes an event version, as each takes a backup today.
- **Recording re-saved on disk (new size/mtime):** continuing the earlier
  review moves its versions with it, as `adopt_previous_version` moves
  backups today.
- **Recording missing from disk:** its versions stay visible and exportable.

### Migration

- A schema upgrade (taken after a Layer 1 `upgrade` snapshot) converts each
  existing backup into an event version with the same reason, time, report
  path and contents, then drops `review_backups` and the `backup_*` tables.
- Existing backups keep their place in the timeline; their expiry becomes the
  event-version retention.

### UI

- **Restore backup** in the review's Graph & data panel becomes **Version
  history**, a timeline:
  - grouped by day, newest first;
  - each entry: time, its name, reason ("Before report X replaced it",
    "Saved automatically while you reviewed", "Saved when you opened another
    recording", "Saved by you"), decisions, a pin mark;
  - for the selected entry: what it holds, how long it is kept, its size,
    **Restore…**, **Compare with now**, **Pin / Unpin**, **Name / Rename**,
    **Export .xlsx**;
  - **Save a version** (with an optional name) at the top.
- Toasts after event versions keep the current pattern ("Your earlier review
  was kept in Version history").
- Settings > Recovery: checkpoint interval, retention periods, storage
  budget and current usage.

### How it improves the app

- Loading reports one after another never loses any of the reviews in
  between.
- Routine actions no longer push valuable copies out.
- The user can go back to how a review was at any recent point, not only
  before a replacement.
- Restoring is always safe and repeatable.
- Copies are much smaller (one compressed payload instead of four row-copy
  tables), and identical copies are stored once.

---

## 5. Layer 3 — Action log

An append-only record of every review action, written by the route right
after the action is saved, under the recording's lock (`backend/actions.py`,
routes in `backend/action_routes.py`).

### What it protects against and enables

- **Undo / redo** of single actions: Ctrl+Z (Cmd+Z), Ctrl+Shift+Z and Ctrl+Y
  in the review workspace, and Undo / Redo buttons on the status line, per
  recording.
- **Recovery to any moment:** the first version after a time T, with the
  logged changes since T taken back, rebuilds the review as it was at T.
- **Audit trail:** for each beat or period, who changed it, when, and from
  what to what.

### Storage

```
review_actions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  path TEXT, size INTEGER, mtime REAL,     -- the recording
  at TEXT,                                 -- ISO, UTC
  user TEXT,                               -- OS user name
  app_version TEXT,
  action TEXT,                             -- confirm | reject | reassign | set_categories |
                                           -- set_uncertain | seen | clear_decision |
                                           -- unreview | remove_flag | add_beat |
                                           -- delete_beat | add_mark | move_mark |
                                           -- delete_mark | add_range | edit_range |
                                           -- delete_range | bulk | undo | redo
  target TEXT,                             -- beat:<ts> | mark:<id> | range:<id>;
                                           -- bulk: what replaced the review
  before TEXT, after TEXT,                 -- JSON: the target's state (audit)
  changes TEXT,                            -- JSON: the rows the action changed
  version_id INTEGER,                      -- bulk: the version kept before it
  ref INTEGER,                             -- undo/redo: the entry undone/redone
  undone INTEGER DEFAULT 0                 -- 0 in effect, 1 undone (redoable),
                                           -- 2 undone for good
)
```

- **What an action changed** is read, not described: the route reads the rows
  the action can touch before it runs (the beats in its span and the beat on
  either side, whose RR and HR an added or removed beat changes, and every
  bad-data mark, period and manual beat edit of the recording), runs it
  through the usual db functions, reads them again and stores the
  difference. Beats are keyed by their time, which stays the same when beats
  are saved again (their ids do not); a beat update stores only the columns
  that changed. Marks, periods and edits store whole rows. An action that
  changed nothing is not logged. On a 150,000-beat recording, reading and
  logging take about 1 ms.
- **Bulk operations** (report applied, re-detect or channel switch that could
  not carry every reviewed beat, Start fresh, restore, continuing an earlier
  review) are logged as one `bulk` entry pointing at the event version kept
  before them, in the same transaction as the operation.
- `seen` (a selected beat counted as looked at after a few seconds) is logged
  for the audit and for rebuilding, but undo passes over it.
- A log that cannot be written (database busy) does not fail the action: it
  is saved, and version history still has it.
- Rows are a few hundred bytes. When the recording is saved again on disk and
  its earlier review continued, its log moves with it, like its versions.

### Undo / redo

- Undo writes back the rows of the latest action in effect as they were
  before it, inside one write transaction, after checking that each is still
  exactly as the action left them. Anything that changed them since (beats
  detected again, an arrhythmia run, a restore) makes the undo refuse with a
  message instead of overwriting it. (This replaces the earlier plan of
  re-running the opposite action through the review rules: putting rows back
  as they were cannot break a rule they already met.)
- Redo writes the rows as the action left them, with the same check.
- Undo and redo are logged too (`undo` / `redo` entries carrying the change
  they made), so the log is a complete timeline.
- A new action after an undo ends what could be redone (not `seen`).
- Undo stops at a `bulk` entry and asks first: undoing it restores the
  version it points at (the review now is kept as a version too). The entry
  is then closed (not redoable) and undo goes on to the actions before it.
  Marks, periods and manual edits that a restore wrote again under new ids
  are found by their content.
- After an undo or redo the screen updates the beats it changed (graph,
  navigation, the selected beat's panel), the bad-data marks and the periods.

### Point-in-time recovery

In Version history, **Activity** lists every change, newest first, with
**Before this** on each; **Show the review then** takes any date and time.
The app starts from the first version taken after that moment (or the review
now), takes back every logged change made since, newest first (jumping to the
kept version at a bulk entry), and keeps the result as a version (reason
`rebuilt`, named after the moment): compare, restore or export it like any
other. Changes nobody logs (beats saved again after detection, an
arrhythmia run's flags) are not taken back; the version taken after the
moment, at most a checkpoint interval later while the review changes, keeps
that small.

### Audit view

- The Beat tab's **History** shows the selected beat's log: what was done,
  when, by whom, from what to what. A period's editor shows the period's.
- Bad-data marks' changes are in the Activity list.
- The report has an `actions` sheet with the recording's log when it has
  one (not for an exported version).

### Retention

- Kept for as long as the recording's review exists: the log is small, and as
  an audit trail it is only useful complete.
- Removed together with the recording by storage cleanup (section 7), after
  being archived.

### How it improves the app

- Mistakes are undone in one keystroke instead of being found and fixed by
  hand.
- Recovery reaches any moment, not only the moments a version was taken.
- Every decision is traceable.

---

## 6. Database health and scale

SQLite remains the right database: a single-user desktop app making many
small, immediately committed writes, with no server to install or run.
PostgreSQL becomes relevant only for one review database shared by several
users or machines; DuckDB suits large analytical scans rather than many tiny
transactional writes.

### Measured scale

From a scratch database of 40 recordings × 150,000 beats:

| Measure | Result |
|---|---|
| Size per beat | ~90 bytes (~13.5 MB per 150k-beat recording) |
| 1,000 such recordings | ~13.5 GB before versions |
| Opening one recording | Unaffected by database size (indexed by file and time) |
| Summary counts per recording (`review_counts`) | ~86 ms per 150k-beat recording: ~26 s for 300, ~90 s for 1,000 |
| Deleting half the data | File stayed 550 MB; 274 MB only after `VACUUM` |

### Improvements

Made by schema 8 (an `upgrade` snapshot is taken first, as for every
upgrade).

- **Stored summary counts.** A `file_summaries` table, one row per `files`
  row: beats, mean HR, arrhythmia beats, to review, reviewed, decided,
  touched (any review state but unreviewed), uncertain, bad-data marks and
  arrhythmia ranges, with the `review_revision` they were counted at.
  `db.review_counts` returns the stored row while that revision is the
  recording's revision now, else counts again and stores the result. This
  replaces the earlier plan of updating the counts in the same transaction as
  every review write: every write already moves the revision (section 4,
  change tracking), so a stale row is never used, and no write path has to
  maintain counts. A count is stored only if the revision did not move while
  it was counted; the write is best effort (it waits at most 200 ms for
  another write, and is skipped on any error). Home, the sidebar
  (`/files/summaries`), the earlier-version notice and storage cleanup read
  it. Measured: 20 recordings × 150,000 beats, 3.3 s to count the first
  time, about 1 ms after.
- **Space reclaim.** A new database is created with
  `PRAGMA auto_vacuum=INCREMENTAL` (set before its first table, and before
  WAL mode). An existing one is switched during the schema 8 upgrade by a
  `VACUUM`, when it is at most 512 MB and the disk has twice its size free;
  a larger one is switched from Settings > Database > Storage
  (**Compact the database**, with a confirmation, since it rewrites the file:
  the upgrade with it measured 14 s for 270 MB). `db.reclaim_space`
  (`PRAGMA incremental_vacuum`) runs after version thinning, Start fresh and
  storage cleanup.
- **Indexes:** `bad_data_marks(file_id)` and `manual_beat_edits(file_id)`
  are added (beats are indexed by `UNIQUE(file_id, ts)`, arrhythmia ranges
  already had one), with the version history and action log indexes
  `review_versions(path, size, mtime, created_at)`, `review_versions(content_hash)`
  and `review_actions(path, size, mtime, id)`. A covering index
  `review_version_payloads(hash, payload_bytes)` lets the space used by
  versions be summed without reading the payloads (`payload_bytes` comes
  after the payload in the row).
- **Enforced relationships.** `ON DELETE CASCADE` from `files` to beats,
  bad-data marks, arrhythmia ranges, manual beat edits and stored counts, and
  `PRAGMA foreign_keys=ON` on every connection (set after the upgrade).
  SQLite cannot change a foreign key in place, so the upgrade rebuilds the
  four existing tables in one transaction: rows are copied with their ids,
  the AUTOINCREMENT counters are kept, and rows of a `files` row that no
  longer exists (which nothing could reach) are left out. Triggers and
  indexes are made again on the new tables.
- **Orphaned reviews.** Reviews of earlier on-disk versions of a recording,
  and of recordings no longer on disk, are listed by storage cleanup instead
  of staying forever unnoticed.
- **Local disk only.** The live database stays in the local data folder; only
  snapshots and archives go to other locations.

### How it improves the app

- Home and the sidebar stay fast with thousands of recordings.
- Disk usage follows what is actually stored.
- Deletes are complete and consistent by construction.

---

## 7. Storage cleanup and expiry

Recordings not opened for a long time can be cleaned up, never silently, and
always archived first (`backend/storage.py`).

### Tracking

- `files.last_opened_at`: set when a recording's saved review is loaded
  (`GET /files/state`), as a best-effort write that never fails or holds up
  the request.
- `files.last_exported_at` and `files.exported_revision`: set when a report
  of the review is written (`POST /files/report`; not for a version's
  export). A recording is "exported since its last change" when
  `exported_revision == review_revision`.
- Reviews saved before schema 8 have no `last_opened_at`; for them the last
  change (`updated_at`, the newest logged action or version) counts.

### Expiry setting

Settings > Recovery > Storage cleanup: **Suggest cleaning up recordings not
opened in** Never / 6 / 12 / 24 months (`cleanup_after_months`, 0 for
never), and the archive folder.

### Cleanup candidates

Listed in Settings > Database > **Storage**, grouped. A candidate is one
recording as a review is kept for it (path, size and modification time),
with whatever the database keeps for it: its review, versions and log.

1. Recordings no longer on disk.
2. Earlier versions of a recording saved again on disk since (whose review
   was not continued).
3. Recordings not opened within the expiry period (when it is set): the
   latest of last opened, last changed and newest version is older.

Each row shows: recording, its folder, when the file was saved (groups 1
and 2), last opened, last changed, size in the database (estimated, see
below), review progress (beats, reviewed, decided, uncertain, bad-data
ranges, periods), versions and logged changes, and marks for: not written as
a report since it last changed, pinned versions, and its folder not found.

Rows are ticked by default except recordings not exported since their last
change (when they hold review work), recordings with pinned versions, and
recordings whose folder is missing too (a drive that is not connected makes
every recording on it look missing).

Sizes are estimates: the bundled SQLite has no `dbstat` table. Versions are
summed from their payload sizes (a payload another recording shares is not
counted), the log from its contents, and a review as its beats times the
database's measured bytes per beat (reviews' share of the file over all
beats, from the stored counts; about 90 bytes).

### Notice, not a modal

When candidates exist, a small notice appears in a corner of Home: "5 saved
reviews (3 not opened in 12 months, 2 no longer on disk) use about 2.1 GB —
Review", which opens Settings > Database. It does not interrupt anything.
Dismissing it hides it until there are more candidates than when it was
dismissed.

### Cleaning up

1. The user ticks recordings (All / None per group).
2. A confirmation lists exactly what will be removed and about how much space
   it frees.
3. The backend takes only recordings that are still candidates (one opened
   since is left alone and reported).
4. A Layer 1 `cleanup` snapshot is taken. If it cannot be, nothing is
   removed.
5. Each recording is **archived**, under its lock, into
   `<archive folder>/cleanup-<YYYYMMDD-HHMMSS>/` (archive folder: a setting,
   default `~/.physiology_analysis_tools/archive/`):
   - `<name>-<file time>.xlsx`: its review as a report, written by the
     report writer, when it has detected beats;
   - `<name>-<file time>.review.zip`: `manifest.json` (the recording, its
     `files` row, channel names, counts), `review.npz` (the review, in the
     version payload format), `versions.json` with `payloads/<hash>.npz`,
     and `actions.json`. The zip is read back and checked before it is put
     in place.
   A recording that cannot be archived is not removed.
6. Its review, stored counts, versions (and contents no other version uses),
   action log, and channel names (when nothing else of that path is left)
   are removed in one transaction. The in-memory state of a recording
   imported as it is follows.
7. Space is reclaimed (`incremental_vacuum`). The result says how many were
   removed, the space freed, the archive folder, and any that failed.

### Bringing an archive back

An archived recording is brought back by loading its archived report with
Use report, or with **Import an archive** (Settings > Database > Storage),
which restores everything in one transaction:

- its versions and action log, with new ids (an action's reference to a
  version or to another action follows); ones already there are not added
  twice, so importing again adds nothing;
- its review: it becomes the recording's review when the recording has none
  saved, or else is added to its Version history (reason `archive`), unless
  it equals a version or the review now;
- its channel names, where none are set.

The recording is the one archived (the same size and modification time), so
if the file was saved again since, the review shows as the review of an
earlier version, as before the cleanup.

### Compacting

Settings > Database > Storage shows the database's size and, estimated, what
it holds: reviews, version history, activity log, free space inside the file,
and the size of the snapshots and archive folders. A database not yet
switched to incremental auto-vacuum (larger than the upgrade switches
itself) offers **Compact the database**.

### How it improves the app

- The database stays a manageable size over years of use.
- Old work is never lost by accident: it is archived, confirmed, and
  covered by a snapshot.
- The user sees what takes space and decides.

---

## 8. Settings

A **Recovery** tab in Settings, next to Database:

| Setting | Default |
|---|---|
| Daily database snapshots | On |
| Daily / weekly snapshots kept | 7 / 4 |
| Event snapshots kept for | 90 days |
| Second snapshot location | None |
| Checkpoint while editing every | 10 minutes |
| Checkpoints kept (all / daily / weekly) | 24 hours / 30 days / 6 months |
| Event and manual versions kept for | 90 days |
| Version history storage budget | 2 GB (0: none), with current usage shown |
| Suggest cleaning up recordings not opened in | Never (6, 12 or 24 months) |
| Archive folder | `~/.physiology_analysis_tools/archive/` |

The Database tab gains **Back up now**, the snapshot list, and Storage
(usage, cleanup, Import an archive, Compact).

---

## 9. API overview

New and changed endpoints, following the existing routers.

**Database snapshots** (`settings` router)

| Method | Path | Purpose |
|---|---|---|
| GET | `/settings/database/snapshots` | List snapshots (and the second location's) |
| POST | `/settings/database/snapshots` | Back up now |
| POST | `/settings/database/snapshots/restore` | Restore the whole database |
| GET | `/settings/database/snapshots/recordings` | The recordings inside a snapshot |
| POST | `/settings/database/snapshots/recover` | Add one recording's review from a snapshot to its version history |
| GET | `/settings/database/integrity` | The startup integrity check |
| GET / PUT | `/settings/recovery` | Snapshot and version history settings |
| DELETE | `/settings/database` | Reset database: a `reset` snapshot first |

**Version history** (`/files` router, `backend/version_routes.py`; replaces
`/files/state/restore-backup`)

| Method | Path | Purpose |
|---|---|---|
| GET | `/files/versions?path=` | The recording's timeline (counts only) |
| POST | `/files/versions` | Save a version (manual, with a name), or a `leave` checkpoint |
| POST | `/files/versions/checkpoint-all` | A `quit` checkpoint of every changed recording |
| GET | `/files/versions/{id}/diff?path=` | What differs from the review now |
| POST | `/files/versions/{id}/restore` | Restore a version |
| PATCH | `/files/versions/{id}` | Pin, unpin, rename |
| POST | `/files/versions/{id}/export` | Write the version as an .xlsx report |
| GET | `/files/versions/usage` | Space used, against the budget |
| POST | `/files/versions/thin` | Remove the oldest checkpoints down to the budget |
| POST | `/files/versions/at` | Keep the review at a moment (or just before a logged change) as a version (Layer 3) |

Every route that takes a version id also takes the recording's path and
refuses a version of another recording. `FileStateResult` returns the
timeline, its summary the number of versions, and the persist, Start fresh,
report apply and snapshot recover results the version they kept.

**Action log** (`/files` router)

| Method | Path | Purpose |
|---|---|---|
| POST | `/files/undo` | Undo the recording's latest action (`needs_restore` for a bulk one; `restore: true` restores its version) |
| POST | `/files/redo` | Redo |
| GET | `/files/actions/state?path=` | What Undo and Redo would do now (also in `GET /files/state`) |
| GET | `/files/actions?path=&target=` or `&beat=` | History of a beat, mark or period, or of the recording |

**Storage cleanup** (`settings` router)

| Method | Path | Purpose |
|---|---|---|
| GET | `/settings/storage` | Usage by part (reviews, versions, actions, free space, snapshots, archive) |
| GET | `/settings/storage/cleanup-candidates` | Candidates, grouped |
| POST | `/settings/storage/cleanup` | Snapshot, then archive and remove the chosen recordings |
| POST | `/settings/storage/archive/import` | Bring an archive back |
| POST | `/settings/storage/compact` | Rewrite the database without its free space (switching it to incremental auto-vacuum) |

`GET /settings/recovery` and `PUT /settings/recovery` also carry
`cleanup_after_months` and `archive_folder`, and return the archive folder in
use. `POST /files/report` records the export, `GET /files/state` the
opening.

---

## 10. Loss scenarios and how each is recovered

| Scenario | Recovered by |
|---|---|
| Load report A, then report B: the original review Z is wanted back | Version history: Z is an event version (`report`, A) |
| Many reports or re-detections in a row | Version history: event versions are kept by age, not pushed out by count |
| Restoring an old copy | Version history: the restored version stays; the review it replaced is saved first |
| Wrong decisions made over an afternoon | Version history checkpoints, or point-in-time recovery |
| One wrong click | Undo |
| "Who rejected this beat, and when?" | Action log |
| Reset database pressed by mistake | Database snapshot (`reset`) |
| `state.db` corrupted | Startup integrity check, then the newest good snapshot |
| Schema upgrade fails | Database snapshot (`upgrade`) |
| Disk lost | Snapshots in the second location |
| Old recordings removed by cleanup, needed again | Import the archive (or Use report with the archived report), or the `cleanup` snapshot |
| App closed or crashed mid-session | Every action is already committed; the `quit` checkpoint marks the point |
