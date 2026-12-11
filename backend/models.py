from typing import Any, Literal

from pydantic import BaseModel, Field


class ImportRequest(BaseModel):
    paths: list[str]


class FileImportResult(BaseModel):
    path: str
    filename: str
    status: str
    channels: list[str] = []
    time_column: str | None = None
    size: int | None = None
    modified_time: float | None = None
    default_channel: str | None = None
    default_channel_matched_rule: bool = False
    # {channel: display name} for channels the technician renamed.
    channel_labels: dict[str, str] = {}
    error: str | None = None


class ImportResponse(BaseModel):
    results: list[FileImportResult]


CHANNEL_LABEL_MAX_LENGTH = 40


class ChannelLabelRequest(BaseModel):
    paths: list[str] = Field(min_length=1)
    channel: str
    # The new display name; null, blank or the channel's own name resets it.
    label: str | None = None


class ChannelLabelResult(BaseModel):
    status: str
    # {path: {channel: display name}} after the change, for every path it
    # applied to (an empty dict for a path whose names are all original).
    labels: dict[str, dict[str, str]] = {}
    # Paths it did not apply to: not imported, or without that channel.
    skipped: list[str] = []
    error: str | None = None


class BeatDetectRequest(BaseModel):
    path: str
    channel: str
    # The recording's own detection settings; omitted, the session's
    # defaults (Settings dialog) are used.
    settings: "BeatSettingsModel | None" = None


class Beat(BaseModel):
    ts: float
    rr: float
    r_amplitude: float
    hr: float


class BeatDetectionResult(BaseModel):
    status: str
    beats: list[Beat] = []
    count: int = 0
    mean_hr: float | None = None
    duration: float | None = None
    elapsed_seconds: float = 0.0
    file_size_bytes: int | None = None
    error: str | None = None


class BeatSettingsModel(BaseModel):
    min_RR: int
    ecg_invert: bool
    auto_detect_invert: bool
    ecg_filter: bool
    ecg_filt_order: int
    ecg_filt_cutoff: int
    abs_thresh: float | None
    perc_thresh: int | None


BeatDetectRequest.model_rebuild()


class ArrhythmiaSettingsModel(BaseModel):
    bradycardia_absolute_hr: int
    tachycardia_absolute_hr: int
    skipped_beat_multiple_rr: float
    premature_beat_multiple_rr: float
    beat_window: float
    beat_window_bias: float
    beat_length: int
    kde_bandwidth: float
    min_rr: float
    max_rr: float
    eps_auto: bool
    eps_percentile: int
    eps: float
    min_samples: int


class ArrhythmiaDetectRequest(BaseModel):
    path: str
    channel: str
    method: str
    # As for BeatDetectRequest.settings.
    settings: ArrhythmiaSettingsModel | None = None


class ArrhythmiaBeat(BaseModel):
    ts: float
    bradycardia_absolute: bool | None = None
    tachycardia_absolute: bool | None = None
    skipped_beat: bool | None = None
    prem_beat: bool | None = None
    abn_cluster: bool | None = None
    any_arrhythmia: bool
    other_arrhythmia: bool


class ArrhythmiaDetectionResult(BaseModel):
    status: str
    beats: list[ArrhythmiaBeat] = []
    count: int = 0
    any_arrhythmia_count: int = 0
    elapsed_seconds: float = 0.0
    error: str | None = None


class SettingsPayload(BaseModel):
    beat: BeatSettingsModel
    arrhythmia: ArrhythmiaSettingsModel


class SettingsResult(BaseModel):
    status: str
    settings: SettingsPayload | None = None
    error: str | None = None


class WindowBeat(BaseModel):
    ts: float
    rr: float
    r_amplitude: float
    hr: float
    manual_added_at: str | None = None
    bradycardia_absolute: bool | None = None
    tachycardia_absolute: bool | None = None
    skipped_beat: bool | None = None
    prem_beat: bool | None = None
    abn_cluster: bool | None = None
    any_arrhythmia: bool | None = None
    other_arrhythmia: bool | None = None
    review_state: str = "unreviewed"
    reassigned_category: str | None = None
    # The reviewer was unsure. Only ever True on a confirmed or rejected beat.
    uncertain: bool = False


class BeatWindowResult(BaseModel):
    status: str
    beats: list[WindowBeat] = []
    count: int = 0
    error: str | None = None


class BeatsOfInterestResult(BaseModel):
    """Just the timestamps of every currently-flagged beat, in time order —
    what the graph's beat-of-interest navigation steps through. Deliberately
    not the full beat rows: the caller needs the whole file's worth of these
    at once (unlike /beats/window, which is viewport-scoped)."""

    status: str
    ts: list[float] = []
    count: int = 0
    # The recording's typical beat-to-beat interval in seconds (dominant RR
    # mode, not clipped to any species range), so the graph can size its
    # focus view to a number of beats. None when there are too few beats.
    typical_rr: float | None = None
    # Every beat the detector (or the reviewer) flagged, INCLUDING those
    # reviewed as not an arrhythmia, with what the graph shows for each:
    # its marker's category (a rejected beat shows as normal) and review
    # state. The graph steps through these when its legend filters by
    # beat type or review status.
    flagged_ts: list[float] = []
    flagged_categories: list[str] = []
    flagged_review: list[str] = []
    # Beats of the whole recording by marker category, then review state.
    counts: dict[str, dict[str, int]] = {}
    error: str | None = None


class ChannelWindowResult(BaseModel):
    status: str
    x: list[float] = []
    y: list[float] = []
    point_count: int = 0
    downsampled: bool = False
    error: str | None = None


class PersistedBeat(BaseModel):
    ts: float
    rr: float
    r_amplitude: float
    hr: float
    manual_added_at: str | None = None
    bradycardia_absolute: bool | None = None
    tachycardia_absolute: bool | None = None
    skipped_beat: bool | None = None
    prem_beat: bool | None = None
    abn_cluster: bool | None = None
    any_arrhythmia: bool | None = None
    other_arrhythmia: bool | None = None
    review_state: str = "unreviewed"
    reassigned_category: str | None = None
    uncertain: bool = False


class BadDataMark(BaseModel):
    id: int
    start: float
    stop: float
    # When it was marked and last changed (ISO, UTC); None for marks saved
    # before that was recorded.
    created_at: str | None = None
    updated_at: str | None = None


# A range note longer than this is refused.
ARRHYTHMIA_RANGE_NOTE_MAX_LENGTH = 2000


class ArrhythmiaRange(BaseModel):
    """An arrhythmia episode the reviewer marked, from one beat (`start`) to
    another (`stop`). The beats inside keep their own labels."""

    id: int
    start: float
    stop: float
    # At least one of the reassignable categories, in the usual order.
    categories: list[str] = []
    uncertain: bool = False
    note: str | None = None
    created_at: str | None = None
    updated_at: str | None = None


class ReviewVersionInfo(BaseModel):
    """A saved version of a recording's whole review (see backend/versions.py)."""

    id: int
    created_at: str
    # event (before an action replaced the review), checkpoint (saved
    # automatically while it changed) or manual (saved on request).
    kind: str = "event"
    # event: report | restore | redetect | channel | fresh | earlier |
    # snapshot; checkpoint: checkpoint | leave | quit; manual: manual |
    # rebuilt (the review at a moment, from the action log).
    reason: str = "report"
    # The report that replaced the review (reason report).
    replaced_by: str | None = None
    # The user's name for it.
    label: str | None = None
    pinned: bool = False
    # What the review holds.
    beats: int = 0
    reviewed: int = 0
    # Confirmed (Arrhythmia) or rejected (Not arrhythmia).
    decided: int = 0
    uncertain: int = 0
    bad_data_marks: int = 0
    arrhythmia_ranges: int = 0
    channel: str | None = None
    # The report that review itself came from, if it did.
    source_report: str | None = None
    # Its stored size (shared with identical versions).
    payload_bytes: int = 0
    # Until when retention keeps it (None: pinned, or a checkpoint, which is
    # thinned by age instead).
    keep_until: str | None = None
    # The recording's newest version (always kept).
    newest: bool = False


class PreviousVersionInfo(BaseModel):
    """A review saved while the recording had another size or modification
    time (it was saved again on disk since), which the file as it is now
    does not open with on its own."""

    saved_at: str
    beats: int = 0
    reviewed: int = 0
    decided: int = 0
    bad_data_marks: int = 0
    arrhythmia_ranges: int = 0
    channel: str | None = None


class ReviewAction(BaseModel):
    """One entry of a recording's action log (see backend/actions.py)."""

    id: int
    at: str
    user: str | None = None
    # confirm | reject | reassign | set_categories | set_uncertain | seen |
    # clear_decision | unreview | remove_flag | add_beat | delete_beat |
    # add_mark | move_mark | delete_mark | add_range | edit_range |
    # delete_range | bulk | undo | redo
    action: str
    # beat:<ts> | mark:<id> | range:<id>; bulk: its reason (report, restore,
    # redetect, channel, fresh, earlier).
    target: str | None = None
    # The target before and after (a beat's review_state, categories, flags
    # and uncertain; a mark's span; a range's span, categories, uncertain and
    # note). None: it did not exist.
    before: dict | None = None
    after: dict | None = None
    # bulk: the version kept of the review it replaced.
    version_id: int | None = None
    # undo / redo: the action undone or redone.
    ref: int | None = None
    # Undone (Redo brings it back).
    undone: bool = False


class FileStateResult(BaseModel):
    status: str
    found: bool = False
    channel: str | None = None
    beats: list[PersistedBeat] = []
    bad_data_marks: list[BadDataMark] = []
    arrhythmia_ranges: list[ArrhythmiaRange] = []
    beat_settings: BeatSettingsModel | None = None
    arrhythmia_settings: ArrhythmiaSettingsModel | None = None
    # The report the saved review was taken from, if it was ("Replace my
    # review with this report"), and when (ISO, UTC).
    source_report: str | None = None
    source_report_at: str | None = None
    # The recording's version history, newest first.
    versions: list[ReviewVersionInfo] = []
    # Not found: a review saved for an earlier version of the file, if any.
    previous_version: PreviousVersionInfo | None = None
    # What Undo and Redo would do now (see backend/actions.py).
    undo: ReviewAction | None = None
    redo: ReviewAction | None = None
    error: str | None = None


class FileStateSummaryResult(BaseModel):
    """Counts of what is saved for a file, without the beats themselves."""

    status: str
    found: bool = False
    channel: str | None = None
    beats: int = 0
    reviewed: int = 0
    bad_data_marks: int = 0
    arrhythmia_ranges: int = 0
    # Confirmed (Arrhythmia) or rejected (Not arrhythmia).
    decided: int = 0
    source_report: str | None = None
    source_report_at: str | None = None
    # How many versions of the review are kept.
    versions: int = 0
    error: str | None = None


class FileSummariesRequest(BaseModel):
    paths: list[str]


class FileSummary(BaseModel):
    """What the file lists sort and filter by, for one recording: whether it is
    on disk, and the counts of its saved review (`found` false: none)."""

    path: str
    exists: bool = False
    size: int | None = None
    modified_at: float | None = None
    found: bool = False
    # The channel the saved review is on.
    channel: str | None = None
    beats: int = 0
    mean_hr: float | None = None
    # Flagged and not rejected, or confirmed.
    arrhythmia_beats: int = 0
    # Flagged and not looked at yet (review_state unreviewed).
    to_review: int = 0
    # Flagged and looked at, or with a decision.
    reviewed: int = 0
    uncertain: int = 0
    bad_data_marks: int = 0
    arrhythmia_ranges: int = 0
    last_saved_at: str | None = None
    source_report: str | None = None
    # {channel: display name} for channels the technician renamed.
    channel_labels: dict[str, str] = {}


class FileSummariesResult(BaseModel):
    status: str
    summaries: list[FileSummary] = []
    error: str | None = None


class VersionPathRequest(BaseModel):
    # The recording the version belongs to (checked against it).
    path: str


class VersionRestoreResult(BaseModel):
    status: str
    error: str | None = None
    # The version restored (it stays in the history).
    restored: ReviewVersionInfo | None = None
    # The version made of the review the restore replaced, if it had any.
    kept: ReviewVersionInfo | None = None


class VersionListResult(BaseModel):
    status: str
    versions: list[ReviewVersionInfo] = []
    error: str | None = None


class VersionCreateRequest(BaseModel):
    path: str
    # manual: Save a version (with an optional name); leave: the user moved
    # to another recording (a checkpoint, only when the review changed).
    reason: Literal["manual", "leave"] = "manual"
    label: str | None = None


class VersionCreateResult(BaseModel):
    status: str
    # None for a leave checkpoint that was not needed (nothing changed).
    version: ReviewVersionInfo | None = None
    error: str | None = None


class VersionCheckpointAllRequest(BaseModel):
    reason: Literal["quit"] = "quit"


class VersionCheckpointAllResult(BaseModel):
    status: str
    made: int = 0
    error: str | None = None


class VersionUpdateRequest(BaseModel):
    path: str
    pinned: bool | None = None
    # Sent (even null): rename; null or blank removes the name. Left out:
    # the name stays.
    label: str | None = None


class VersionResult(BaseModel):
    status: str
    version: ReviewVersionInfo | None = None
    error: str | None = None


class VersionDiff(BaseModel):
    """What restoring a version would change, against the review now."""

    beats_only_in_version: int = 0
    beats_only_now: int = 0
    decisions_differ: int = 0
    uncertain_differ: int = 0
    categories_differ: int = 0
    marks_only_in_version: int = 0
    marks_only_now: int = 0
    ranges_only_in_version: int = 0
    ranges_only_now: int = 0
    channel_differs: bool = False
    settings_differ: bool = False
    identical: bool = False


class VersionDiffResult(BaseModel):
    status: str
    diff: VersionDiff | None = None
    error: str | None = None


class VersionExportRequest(BaseModel):
    path: str
    output_path: str


class VersionUsageResult(BaseModel):
    status: str
    bytes: int = 0
    versions: int = 0
    recordings: int = 0
    # The storage budget (0: none) and whether version history is above it.
    budget_bytes: int = 0
    over_budget: bool = False
    # Thinning to the budget: how many checkpoints went.
    removed: int = 0
    error: str | None = None


class UndoStateResult(BaseModel):
    status: str
    # What Undo and Redo would do now (None: nothing).
    undo: ReviewAction | None = None
    redo: ReviewAction | None = None
    error: str | None = None


class ActionListResult(BaseModel):
    status: str
    actions: list[ReviewAction] = []
    error: str | None = None


class UndoRequest(BaseModel):
    path: str
    # Undo: the next action replaced the whole review and the user agreed to
    # restore the version kept before it (after a `needs_restore` answer).
    restore: bool = False


class UndoResult(BaseModel):
    status: str
    # ok: done; needs_restore: the action replaced the whole review, and is
    # undone by restoring `version` (the review before it); error.
    error: str | None = None
    # The action undone or redone.
    action: ReviewAction | None = None
    version: ReviewVersionInfo | None = None
    # What the screen updates: the beats now at the times it changed (a
    # time missing: the beat is gone), and the marks and ranges when they
    # changed.
    beats: list[PersistedBeat] = []
    removed_beats: list[float] = []
    bad_data_marks: list[BadDataMark] | None = None
    arrhythmia_ranges: list[ArrhythmiaRange] | None = None
    # Undo / Redo now.
    undo: ReviewAction | None = None
    redo: ReviewAction | None = None


class VersionAtRequest(BaseModel):
    path: str
    # The moment (ISO), or the log entry to go back to just before; and the
    # name for the version made of the review then.
    time: str | None = None
    before_action: int | None = None
    label: str | None = None


class ChannelPersistRequest(BaseModel):
    path: str
    channel: str


class ChannelPersistResult(BaseModel):
    status: str
    channel: str | None = None
    error: str | None = None


class PersistBeatsRequest(BaseModel):
    path: str
    channel: str


class PersistBeatsResult(BaseModel):
    status: str
    count: int = 0
    # Beats that were looked at or decided before and kept their review on
    # the new beats, and those that found no beat (kept as a version first,
    # see `version`).
    review_carried: int = 0
    review_dropped: int = 0
    # The saved review was another channel's (now kept as a version, not
    # carried).
    previous_channel: str | None = None
    # The version made of the review before this save, when something of it
    # could not be carried over.
    version: ReviewVersionInfo | None = None
    error: str | None = None


class BadDataAddRequest(BaseModel):
    path: str
    start: float
    stop: float


class BadDataAddResult(BaseModel):
    status: str
    mark: BadDataMark | None = None
    error: str | None = None


class BadDataUpdateRequest(BaseModel):
    path: str
    id: int
    start: float
    stop: float


class BadDataUpdateResult(BaseModel):
    status: str
    mark: BadDataMark | None = None
    error: str | None = None


class BadDataDeleteRequest(BaseModel):
    path: str
    id: int


class BadDataDeleteResult(BaseModel):
    status: str
    error: str | None = None


class ArrhythmiaRangeAddRequest(BaseModel):
    path: str
    start: float
    stop: float
    categories: list[str]
    uncertain: bool = False
    note: str | None = None


class ArrhythmiaRangeUpdateRequest(BaseModel):
    """Only the fields sent change; `note: null` clears the note."""

    path: str
    id: int
    start: float | None = None
    stop: float | None = None
    categories: list[str] | None = None
    uncertain: bool | None = None
    note: str | None = None


class ArrhythmiaRangeResult(BaseModel):
    status: str
    range: ArrhythmiaRange | None = None
    error: str | None = None


class ArrhythmiaRangeDeleteRequest(BaseModel):
    path: str
    id: int


class ArrhythmiaRangeDeleteResult(BaseModel):
    status: str
    error: str | None = None


class BeatDeleteRequest(BaseModel):
    path: str
    ts: float


class BeatDeleteResult(BaseModel):
    status: str
    error: str | None = None


class BeatSnapRequest(BaseModel):
    path: str
    channel: str
    ts: float
    # How far off the click may plausibly be, in seconds (a few screen pixels
    # at the current zoom). Optional; the backend has a default.
    slack: float | None = Field(default=None, gt=0, allow_inf_nan=False)


class BeatSnapResult(BaseModel):
    status: str
    ts: float | None = None
    error: str | None = None


class BeatAddRequest(BaseModel):
    path: str
    channel: str
    ts: float


class BeatAddResult(BaseModel):
    status: str
    beat: WindowBeat | None = None
    error: str | None = None


class DiscardStateRequest(BaseModel):
    path: str


class DiscardStateResult(BaseModel):
    status: str
    # The version made of the discarded review, if it had anything.
    version: ReviewVersionInfo | None = None
    error: str | None = None


class AdoptPreviousRequest(BaseModel):
    path: str


class AdoptPreviousResult(BaseModel):
    status: str
    error: str | None = None


class SnapshotInfo(BaseModel):
    """A database snapshot (see backend/snapshots.py)."""

    # The file name: what identifies it, with `location` and `host`.
    name: str
    # local: the app's own snapshot folder; second: the second location.
    location: str = "local"
    # The computer that made it (second location: whose subfolder it is in).
    host: str | None = None
    created_at: str | None = None
    # daily | upgrade | reset | before-restore | cleanup | manual
    reason: str
    app_version: str | None = None
    schema_version: int | None = None
    recordings: int | None = None
    beats: int | None = None
    # The database's size, and the snapshot file's (compressed).
    db_bytes: int | None = None
    zip_bytes: int = 0
    # ok: checked when made; unchecked: kept as found (the database was
    # damaged).
    integrity: str = "ok"
    detail: str | None = None
    # Whether this app can restore it (not damaged, not from a newer app).
    restorable: bool = True


class DatabaseResetResult(BaseModel):
    status: str
    error: str | None = None
    # The snapshot the deleted database was kept as.
    snapshot: SnapshotInfo | None = None


class RecoverySettingsModel(BaseModel):
    daily_enabled: bool = True
    # Daily snapshots kept, and older weeks kept one each.
    daily_keep: int = 7
    weekly_keep: int = 4
    # How long the other snapshots (upgrade, reset, ...) are kept.
    event_days: int = 90
    # A folder finished snapshots are copied to as well.
    second_location: str | None = None
    # Version history (see snapshots.RecoverySettings).
    checkpoint_minutes: int = 10
    checkpoint_all_hours: int = 24
    checkpoint_daily_days: int = 30
    checkpoint_weekly_days: int = 182
    version_event_days: int = 90
    version_budget_mb: int = 2048
    # Storage cleanup: suggest recordings not opened for this many months
    # (0: never); where they are archived (None: the default folder).
    cleanup_after_months: int = 0
    archive_folder: str | None = None


class RecoverySettingsResult(BaseModel):
    status: str
    settings: RecoverySettingsModel | None = None
    # The archive folder in use (the default when none is chosen).
    archive_dir: str | None = None
    error: str | None = None


class SecondLocationStatus(BaseModel):
    path: str
    # This computer's subfolder in it.
    folder: str | None = None
    available: bool = False
    error: str | None = None
    synced_at: str | None = None


class SnapshotListResult(BaseModel):
    status: str
    directory: str | None = None
    # Local ones first, then the second location's; each newest first.
    snapshots: list[SnapshotInfo] = []
    second_location: SecondLocationStatus | None = None
    # The last scheduled snapshot that failed, and when.
    last_error: str | None = None
    last_error_at: str | None = None
    error: str | None = None


class SnapshotCreateResult(BaseModel):
    status: str
    snapshot: SnapshotInfo | None = None
    error: str | None = None


class SnapshotRef(BaseModel):
    # Left out (restore only): the newest snapshot that passed its check.
    name: str | None = None
    location: str = "local"
    host: str | None = None


class SnapshotRestoreResult(BaseModel):
    status: str
    restored: SnapshotInfo | None = None
    # The snapshot the replaced database was kept as.
    kept: SnapshotInfo | None = None
    error: str | None = None


class SnapshotRecording(BaseModel):
    """One recording's review saved in a snapshot."""

    file_id: int
    path: str
    channel: str | None = None
    saved_at: str | None = None
    source_report: str | None = None
    beats: int = 0
    reviewed: int = 0
    decided: int = 0
    bad_data_marks: int = 0
    arrhythmia_ranges: int = 0
    on_disk: bool = False
    # On disk, but saved again (other size or time) since the snapshot.
    changed_on_disk: bool = False


class SnapshotRecordingsResult(BaseModel):
    status: str
    snapshot: SnapshotInfo | None = None
    recordings: list[SnapshotRecording] = []
    error: str | None = None


class SnapshotRecoverRequest(SnapshotRef):
    file_id: int


class SnapshotRecoverResult(BaseModel):
    status: str
    path: str | None = None
    version: ReviewVersionInfo | None = None
    error: str | None = None


class DatabaseIntegrityResult(BaseModel):
    status: str
    # checking | ok | failed
    integrity: str = "checking"
    detail: str | None = None
    checked_at: str | None = None
    # Failed: the snapshot restoring would use.
    newest_good: SnapshotInfo | None = None
    error: str | None = None


class DatabaseInfoResult(BaseModel):
    status: str
    path: str | None = None
    directory: str | None = None
    size_bytes: int | None = None
    file_count: int | None = None
    beat_count: int | None = None
    error: str | None = None


class CategoryUpdateRequest(BaseModel):
    path: str
    ts: float
    # confirm | reject | reassign | remove_flag | set_uncertain | seen
    # (unreviewed -> reviewed) | clear_decision (back to reviewed) | unreview
    action: str
    category: str | None = None
    # The "not sure" mark. With confirm/reject/reassign it is saved together
    # with the decision (None keeps the beat's current value); set_uncertain
    # requires it and only works on an already confirmed/rejected beat.
    uncertain: bool | None = None
    # set_categories: the beat's categories, exactly (an arrhythmia beat
    # needs at least one). confirm: categories to set with the decision.
    categories: list[str] | None = None


class CategoryUpdateResult(BaseModel):
    status: str
    ts: float | None = None
    review_state: str | None = None
    reassigned_category: str | None = None
    # The beat's mark after the action.
    uncertain: bool | None = None
    # The beat's categories after the action (the flags that are set).
    categories: list[str] | None = None
    error: str | None = None


class ReportRequest(BaseModel):
    path: str
    # The full destination file path (directory + filename), chosen by the
    # technician via a native Save As dialog — not just a directory with a
    # server-picked filename, so they can rename the export freely.
    output_path: str


class ReportResult(BaseModel):
    status: str
    output_path: str | None = None
    error: str | None = None


class FlagListParseRequest(BaseModel):
    path: str


class FlagListRow(BaseModel):
    # A recording's file name without extension, always a string (leading
    # zeros preserved).
    animal_id: str
    ts: float
    # "fp" | "fn" | "flag" ("flag" = the list didn't say which).
    kind: str
    prediction: float | None = None
    ground_truth: int | None = None


class FlagListParseResult(BaseModel):
    status: str
    error: str | None = None
    filename: str | None = None
    rows: list[FlagListRow] = []
    total_rows: int = 0
    # Rows dropped for a blank animal ID or an unreadable timestamp.
    skipped_rows: int = 0


class FlagListMatchRequest(BaseModel):
    animal_ids: list[str]
    folders: list[str]


class FlagListMatch(BaseModel):
    animal_id: str
    paths: list[str]


class FlagListMatchResult(BaseModel):
    status: str
    error: str | None = None
    matches: list[FlagListMatch] = []
    missing: list[str] = []
    missing_folders: list[str] = []
    scanned_files: int = 0
    # Sub-folders that could not be read (permissions, broken links), so
    # recordings inside them can't have been found.
    skipped_dirs: int = 0
    # The scan stopped at its file/time limit before covering every folder.
    truncated: bool = False


class EvictRequest(BaseModel):
    paths: list[str]


class EvictResult(BaseModel):
    status: str
    evicted: int = 0
    error: str | None = None


# ---- Report labels: an xlsx report (e.g. from the original PySide app, or
# edited by hand) whose per-beat labels are shown over the open recording.
# Labels: 2 = confirmed arrhythmia, 1 = detected but not confirmed/rejected,
# 0 = not detected (normal), -1 = rejected (normal). See backend/reports.py.


class ReportLoadRequest(BaseModel):
    recording_path: str
    report_path: str


class ReportUnloadRequest(BaseModel):
    recording_path: str


class ReportSettingDifference(BaseModel):
    name: str
    report_value: str
    our_value: str


class ReportBadDataRange(BaseModel):
    start: float
    stop: float
    created_at: str | None = None
    updated_at: str | None = None


class ReportArrhythmiaRange(BaseModel):
    start: float
    stop: float
    categories: list[str] = []
    uncertain: bool = False
    note: str | None = None
    created_at: str | None = None
    updated_at: str | None = None


class ReportSummary(BaseModel):
    report_path: str
    filename: str
    sheet: str
    label_column: str
    # Per-category flag columns found (e.g. annot_prem_beat), in sheet order.
    category_columns: list[str] = []
    total_beats: int = 0
    # Keyed "2", "1", "0", "-1".
    counts: dict[str, int] = {}
    ts_start: float | None = None
    ts_end: float | None = None
    # The report's file name (minus extension) equals the recording's.
    name_matches_recording: bool = True
    # The report's settings sheet (first row), values as strings.
    settings: dict[str, str] = {}
    # Detection settings where the report differs from the current ones.
    settings_differences: list[ReportSettingDifference] = []
    bad_data_marks: list[ReportBadDataRange] = []
    arrhythmia_ranges: list[ReportArrhythmiaRange] = []
    # Rows dropped (blank/unreadable ts or label), duplicate ts, etc.
    skipped_rows: int = 0
    warnings: list[str] = []


class ReportLoadResult(BaseModel):
    status: str
    error: str | None = None
    # None when no report is loaded for the recording (GET /reports/state).
    summary: ReportSummary | None = None


class ReportUnloadResult(BaseModel):
    status: str
    error: str | None = None


class ReportBeat(BaseModel):
    ts: float
    # 2, 1, 0 or -1.
    label: int
    # Categories that flagged this beat in the report (annot_<category> != 0,
    # excluding any_arrhythmia), e.g. ["prem_beat"].
    categories: list[str] = []
    # 'exact' | 'near' (within tolerance) | 'none' (no beat of ours there)
    # | 'unknown' (our beats aren't detected yet).
    match: str
    our_ts: float | None = None
    # 'agree' | 'report_only' (report: arrhythmia, ours: normal/rejected)
    # | 'ours_only' (ours: confirmed, report: normal/rejected)
    # | 'pending' (either side detected-but-unreviewed) | 'unmatched'
    # | 'unknown' (we have no decision yet: our beats aren't detected, or carry
    # no arrhythmia flags and this beat isn't confirmed/rejected).
    agreement: str


class ReportWindowResult(BaseModel):
    status: str
    error: str | None = None
    beats: list[ReportBeat] = []


class ReportNavigationResult(BaseModel):
    status: str
    error: str | None = None
    # Ascending ts per filter: 'arrhythmia' (label 2), 'unreviewed' (1),
    # 'rejected' (-1), 'disagreements' (report_only/ours_only), 'not_detected'
    # (match none).
    targets: dict[str, list[float]] = {}
    # Report beats matched to one of our beats (exact or near).
    matched: int = 0
    total: int = 0
    # Our beats with no report beat within tolerance.
    extra_ours: int = 0
    # False until our beats exist (detection not run yet).
    has_our_beats: bool = False
    # False while our beats carry no arrhythmia flags (arrhythmia detection
    # not run, or a restored recording whose flags are empty): a beat we
    # haven't reviewed then has no decision, so its agreement is 'unknown'.
    has_our_flags: bool = False
    # How many report beats have each agreement (agree, report_only,
    # ours_only, pending, unmatched, unknown).
    agreement_counts: dict[str, int] = {}


class ReportApplyRequest(BaseModel):
    recording_path: str
    # The report the technician previewed: refused if another one has been
    # attached since.
    report_path: str
    # The channel the report's beats are saved against. (The review it
    # replaces is always kept in version history first.)
    channel: str


class ReportApplyResult(BaseModel):
    status: str
    error: str | None = None
    beats: int = 0
    reviewed: int = 0
    bad_data_marks: int = 0
    arrhythmia_ranges: int = 0
    # Report beats left out because they lie outside the recording.
    skipped_outside: int = 0
    mean_hr: float | None = None
    duration: float | None = None
    # The version kept of the review the report replaced, if it had any.
    version: ReviewVersionInfo | None = None


class ReportBeatResult(BaseModel):
    status: str
    error: str | None = None
    # The report beat nearest the given ts within tolerance, if any.
    beat: ReportBeat | None = None


class ReportCandidatesRequest(BaseModel):
    recording_path: str
    folders: list[str] = []


class ReportCandidatesResult(BaseModel):
    status: str
    error: str | None = None
    paths: list[str] = []


# ---------------------------------------------------------------------------
# Storage cleanup (backend/storage.py)
# ---------------------------------------------------------------------------


class StorageUsageResult(BaseModel):
    status: str
    # The database file with its WAL, and what in it (estimated: reviews are
    # what the rest leaves).
    database_bytes: int = 0
    reviews_bytes: int = 0
    versions_bytes: int = 0
    actions_bytes: int = 0
    # Space inside the file that deleted data left, reused before it grows.
    free_bytes: int = 0
    # Whether deleted data gives its space back by itself (incremental
    # auto-vacuum); if not, Compact does it once and switches it on.
    auto_vacuum: bool = False
    snapshots_bytes: int = 0
    archive_bytes: int = 0
    archive_dir: str | None = None
    error: str | None = None


class StorageKey(BaseModel):
    """A recording as a review is kept for it: its path, and its size and
    modification time on disk when the review was made."""

    path: str
    size: int
    mtime: float


class CleanupCandidate(StorageKey):
    # missing: the recording is no longer on disk; earlier: the recording
    # was saved again on disk since (this review is of an earlier version);
    # old: not opened within the cleanup period.
    group: str
    # missing: its folder is gone too (a drive not connected, a folder
    # moved): not suggested.
    folder_missing: bool = False
    # A review is saved (not only versions or a log).
    has_review: bool = False
    last_opened_at: str | None = None
    last_changed_at: str | None = None
    last_exported_at: str | None = None
    # The review holds work that was not written as a report since it last
    # changed.
    unexported: bool = False
    # In the database (estimated): its review, versions and log.
    bytes: int = 0
    beats: int = 0
    reviewed: int = 0
    decided: int = 0
    uncertain: int = 0
    bad_data_marks: int = 0
    arrhythmia_ranges: int = 0
    versions: int = 0
    pinned: int = 0
    actions: int = 0
    # Ticked by default (not unexported, pinned or in a missing folder).
    suggested: bool = True


class CleanupCandidatesResult(BaseModel):
    status: str
    cleanup_after_months: int = 0
    candidates: list[CleanupCandidate] = []
    error: str | None = None


class CleanupRequest(BaseModel):
    items: list[StorageKey]


class CleanupFailure(BaseModel):
    path: str
    error: str


class CleanupResult(BaseModel):
    status: str
    removed: int = 0
    # The folder this cleanup's archives went to.
    archive_dir: str | None = None
    snapshot: SnapshotInfo | None = None
    failed: list[CleanupFailure] = []
    # How much smaller the database file became.
    freed_bytes: int = 0
    error: str | None = None


class ArchiveImportRequest(BaseModel):
    # A .review.zip written by storage cleanup.
    path: str


class ArchiveImportResult(BaseModel):
    status: str
    recording: StorageKey | None = None
    # The review became the recording's review again (it had none), or was
    # added to its version history (`version`).
    review_restored: bool = False
    version: ReviewVersionInfo | None = None
    versions: int = 0
    actions: int = 0
    error: str | None = None


class CompactResult(BaseModel):
    status: str
    freed_bytes: int = 0
    error: str | None = None
