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


class ReviewBackupInfo(BaseModel):
    """A saved review copied aside before a report replaced it (see
    db.create_backup); restorable until `expires_at`."""

    # Which backup (to restore one other than the newest).
    id: int = 0
    created_at: str
    expires_at: str
    # How many days it is kept for (from created_at to expires_at).
    days: int = 7
    # The report that replaced the review this backup holds; None when the
    # backup was made by restoring an earlier one (`made_by_restore`).
    replaced_by: str | None = None
    made_by_restore: bool = False
    # Why it was made: 'report' (a report replaced the review), 'restore' (an
    # earlier backup was restored over it), 'redetect' (beats were detected
    # again and some reviewed beats were not found), 'channel' (another
    # channel's beats replaced it), 'fresh' (Start fresh) or 'earlier' (the
    # review of an earlier version of the file was continued instead).
    reason: str = "report"
    # What the backed-up review holds.
    beats: int = 0
    reviewed: int = 0
    # Confirmed (Arrhythmia) or rejected (Not arrhythmia).
    decided: int = 0
    bad_data_marks: int = 0
    arrhythmia_ranges: int = 0
    channel: str | None = None
    # The report that review itself came from, if it did.
    source_report: str | None = None
    # Older unexpired backups of the same recording kept besides this one.
    older_backups: int = 0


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
    # The newest unexpired backup of an earlier review, if any, and all of
    # them (newest first).
    backup: ReviewBackupInfo | None = None
    backups: list[ReviewBackupInfo] = []
    # Not found: a review saved for an earlier version of the file, if any.
    previous_version: PreviousVersionInfo | None = None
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
    backup: ReviewBackupInfo | None = None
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


class RestoreBackupRequest(BaseModel):
    path: str
    # The backup to restore; the newest when left out.
    backup_id: int | None = None
    # How long the review being swapped out is kept as a backup, in days.
    days: int = 7


class RestoreBackupResult(BaseModel):
    status: str
    error: str | None = None
    # The backup made of the review the restore replaced, if it had any.
    kept: ReviewBackupInfo | None = None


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
    # the new beats, and those that found no beat (backed up first, see
    # `backup`).
    review_carried: int = 0
    review_dropped: int = 0
    # The saved review was another channel's (now backed up, not carried).
    previous_channel: str | None = None
    # The backup made of the review before this save, when something of it
    # could not be carried over.
    backup: ReviewBackupInfo | None = None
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
    # The backup made of the discarded review, if it had anything.
    backup: ReviewBackupInfo | None = None
    error: str | None = None


class AdoptPreviousRequest(BaseModel):
    path: str


class AdoptPreviousResult(BaseModel):
    status: str
    error: str | None = None


class DatabaseResetResult(BaseModel):
    status: str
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
    # The channel the report's beats are saved against.
    channel: str
    # 'keep': copy the current saved review aside first, restorable for
    # `backup_days` days (1 to 90; the app offers 7, 14 or 30); 'none':
    # replace it outright.
    backup: Literal["keep", "none"] = "keep"
    backup_days: int = 7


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
    backup: ReviewBackupInfo | None = None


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
