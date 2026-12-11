// Types mirroring backend/models.py exactly (field names, optionality).
// `| null` corresponds to Pydantic's `| None`.

// Synthesized by apiGet/apiPost (see http.ts) on network failure or a non-2xx
// HTTP response. Most backend response types already include `status`/`error`
// fields, so that shape overlaps harmlessly with a successful response's own
// error state. But a handful of response types don't carry `status`/`error`
// at all (or aren't an object), so their return type must be unioned with
// this explicitly to force callers to narrow before accessing success fields.
export interface ApiError {
  status: 'error'
  error: string
}

export interface FileImportResult {
  path: string
  filename: string
  status: string
  channels: string[]
  time_column: string | null
  size: number | null
  modified_time: number | null
  default_channel: string | null
  default_channel_matched_rule: boolean
  // { channel: display name } for channels the technician renamed.
  channel_labels: Record<string, string>
  error: string | null
}

export interface ImportResponse {
  results: FileImportResult[]
}

export interface Beat {
  ts: number
  rr: number
  r_amplitude: number
  hr: number
}

export interface BeatDetectionResult {
  status: string
  beats: Beat[]
  count: number
  mean_hr: number | null
  duration: number | null
  elapsed_seconds: number
  file_size_bytes: number | null
  error: string | null
}

export interface BeatSettingsModel {
  min_RR: number
  ecg_invert: boolean
  auto_detect_invert: boolean
  ecg_filter: boolean
  ecg_filt_order: number
  ecg_filt_cutoff: number
  abs_thresh: number | null
  perc_thresh: number | null
}

export interface ArrhythmiaSettingsModel {
  bradycardia_absolute_hr: number
  tachycardia_absolute_hr: number
  skipped_beat_multiple_rr: number
  premature_beat_multiple_rr: number
  beat_window: number
  beat_window_bias: number
  beat_length: number
  kde_bandwidth: number
  min_rr: number
  max_rr: number
  eps_auto: boolean
  eps_percentile: number
  eps: number
  min_samples: number
}

export interface SettingsPayload {
  beat: BeatSettingsModel
  arrhythmia: ArrhythmiaSettingsModel
}

export interface SettingsResult {
  status: string
  settings: SettingsPayload | null
  error: string | null
}

export interface DatabaseResetResult {
  status: string
  error: string | null
  // The snapshot the deleted database was kept as.
  snapshot?: SnapshotInfo | null
}

// A database snapshot (backend/snapshots.py): a dated copy of the whole
// review database, kept outside it.
export type SnapshotReason = 'daily' | 'upgrade' | 'reset' | 'before-restore' | 'cleanup' | 'manual'

export interface SnapshotInfo {
  // The file name; with `location` and `host`, what identifies it.
  name: string
  // local: the app's own snapshot folder; second: the second location.
  location: 'local' | 'second'
  host: string | null
  created_at: string | null
  reason: SnapshotReason | string
  app_version: string | null
  schema_version: number | null
  recordings: number | null
  beats: number | null
  db_bytes: number | null
  zip_bytes: number
  // ok: checked when made; unchecked: kept as found (the database was damaged).
  integrity: 'ok' | 'unchecked' | string
  detail: string | null
  restorable: boolean
}

export interface RecoverySettings {
  daily_enabled: boolean
  daily_keep: number
  weekly_keep: number
  event_days: number
  second_location: string | null
  // Version history: a checkpoint every this many minutes while a review
  // changes; checkpoints kept all for `checkpoint_all_hours`, one a day for
  // `checkpoint_daily_days`, one a week for `checkpoint_weekly_days`; other
  // versions kept `version_event_days`; a storage budget in MB (0: none).
  checkpoint_minutes: number
  checkpoint_all_hours: number
  checkpoint_daily_days: number
  checkpoint_weekly_days: number
  version_event_days: number
  version_budget_mb: number
  // Storage cleanup: suggest recordings not opened for this many months (0:
  // never); the folder they are archived to (null: the default one).
  cleanup_after_months: number
  archive_folder: string | null
}

export interface RecoverySettingsResult {
  status: string
  settings?: RecoverySettings | null
  // The archive folder in use (the default when none is chosen).
  archive_dir?: string | null
  error: string | null
}

// Storage cleanup (backend/storage.py).
export interface StorageUsageResult {
  status: string
  // The database file and, in it (estimated), reviews, version history, the
  // action log and free space; whether deleted data gives its space back by
  // itself (otherwise Compact does it once).
  database_bytes: number
  reviews_bytes: number
  versions_bytes: number
  actions_bytes: number
  free_bytes: number
  auto_vacuum: boolean
  snapshots_bytes: number
  archive_bytes: number
  archive_dir: string | null
  error: string | null
}

// A recording as a review is kept for it: path, and size and modification
// time on disk when the review was made.
export interface StorageKey {
  path: string
  size: number
  mtime: number
}

// missing: no longer on disk; earlier: the recording was saved again on disk
// since; old: not opened within the cleanup period.
export type CleanupGroup = 'missing' | 'earlier' | 'old'

export interface CleanupCandidate extends StorageKey {
  group: CleanupGroup
  folder_missing: boolean
  has_review: boolean
  last_opened_at: string | null
  last_changed_at: string | null
  last_exported_at: string | null
  unexported: boolean
  bytes: number
  beats: number
  reviewed: number
  decided: number
  uncertain: number
  bad_data_marks: number
  arrhythmia_ranges: number
  versions: number
  pinned: number
  actions: number
  // Ticked by default.
  suggested: boolean
}

export interface CleanupCandidatesResult {
  status: string
  cleanup_after_months: number
  candidates: CleanupCandidate[]
  error: string | null
}

export interface CleanupResult {
  status: string
  removed: number
  archive_dir: string | null
  snapshot: SnapshotInfo | null
  failed: { path: string; error: string }[]
  freed_bytes: number
  error: string | null
}

export interface ArchiveImportResult {
  status: string
  recording: StorageKey | null
  review_restored: boolean
  version: ReviewVersionInfo | null
  versions: number
  actions: number
  error: string | null
}

export interface CompactResult {
  status: string
  freed_bytes: number
  error: string | null
}

export interface SecondLocationStatus {
  path: string
  folder: string | null
  available: boolean
  error: string | null
  synced_at: string | null
}

export interface SnapshotListResult {
  status: string
  directory?: string | null
  // Local ones first, then the second location's; each newest first.
  snapshots?: SnapshotInfo[]
  second_location?: SecondLocationStatus | null
  // The last scheduled snapshot that failed, and when.
  last_error?: string | null
  last_error_at?: string | null
  error: string | null
}

export interface SnapshotCreateResult {
  status: string
  snapshot?: SnapshotInfo | null
  error: string | null
}

export interface SnapshotRef {
  // Left out (restore only): the newest snapshot that passed its check.
  name?: string | null
  location?: 'local' | 'second'
  host?: string | null
}

export interface SnapshotRestoreResult {
  status: string
  restored?: SnapshotInfo | null
  kept?: SnapshotInfo | null
  error: string | null
}

export interface SnapshotRecording {
  file_id: number
  path: string
  channel: string | null
  saved_at: string | null
  source_report: string | null
  beats: number
  reviewed: number
  decided: number
  bad_data_marks: number
  arrhythmia_ranges: number
  on_disk: boolean
  // On disk, but saved again since the snapshot.
  changed_on_disk: boolean
}

export interface SnapshotRecordingsResult {
  status: string
  snapshot?: SnapshotInfo | null
  recordings?: SnapshotRecording[]
  error: string | null
}

export interface SnapshotRecoverResult {
  status: string
  path?: string | null
  // The version of the recording it became.
  version?: ReviewVersionInfo | null
  error: string | null
}

export interface DatabaseIntegrityResult {
  status: string
  integrity?: 'checking' | 'ok' | 'failed'
  detail?: string | null
  checked_at?: string | null
  // Failed: the snapshot restoring would use.
  newest_good?: SnapshotInfo | null
  error: string | null
}

export interface DatabaseInfoResult {
  status: string
  path: string | null
  directory: string | null
  size_bytes: number | null
  file_count: number | null
  beat_count: number | null
  error: string | null
}

export interface ArrhythmiaBeat {
  ts: number
  bradycardia_absolute: boolean | null
  tachycardia_absolute: boolean | null
  skipped_beat: boolean | null
  prem_beat: boolean | null
  abn_cluster: boolean | null
  any_arrhythmia: boolean
  other_arrhythmia: boolean
}

export interface ArrhythmiaDetectionResult {
  status: string
  beats: ArrhythmiaBeat[]
  count: number
  any_arrhythmia_count: number
  elapsed_seconds: number
  error: string | null
}

export interface ChannelWindowResult {
  status: string
  x: number[]
  y: number[]
  point_count: number
  downsampled: boolean
  error: string | null
}

export interface WindowBeat {
  ts: number
  rr: number
  r_amplitude: number
  hr: number
  bradycardia_absolute: boolean | null
  tachycardia_absolute: boolean | null
  skipped_beat: boolean | null
  prem_beat: boolean | null
  abn_cluster: boolean | null
  any_arrhythmia: boolean | null
  other_arrhythmia: boolean | null
  review_state: string
  reassigned_category: string | null
  // ISO time the technician added this beat by hand; absent for detected beats.
  manual_added_at?: string | null
  // The reviewer ticked "uncertain / not sure" together with their decision;
  // absent (or false) when they didn't.
  uncertain?: boolean
}

export interface BeatWindowResult {
  status: string
  beats: WindowBeat[]
  count: number
  error: string | null
}

export interface BeatDeleteResult {
  status: string
  error: string | null
}

export interface DiscardStateResult {
  status: string
  // The version kept of the discarded review, if it had anything.
  version?: ReviewVersionInfo | null
  error: string | null
}

// A review saved while the recording had another size or modification time
// (it was saved again on disk since).
export interface PreviousVersionInfo {
  saved_at: string
  beats: number
  reviewed: number
  decided: number
  bad_data_marks: number
  arrhythmia_ranges?: number
  channel: string | null
}

export interface AdoptPreviousResult {
  status: string
  error?: string | null
}

export interface BeatsOfInterestResult {
  status: string
  ts: number[]
  count: number
  // Typical beat-to-beat interval in seconds (dominant RR mode), or null when
  // there are too few beats to tell. Sizes the focus view around a beat.
  typical_rr?: number | null
  // Every flagged beat INCLUDING those reviewed as not an arrhythmia, in time
  // order, with its marker category (a rejected beat shows as normal) and
  // review state: what the graph steps through when its legend filters.
  flagged_ts?: number[]
  flagged_categories?: string[]
  flagged_review?: string[]
  // Beats of the whole recording by marker category, then review state.
  counts?: Record<string, Record<string, number>>
  error: string | null
}

export interface PersistedBeat {
  ts: number
  rr: number
  r_amplitude: number
  hr: number
  manual_added_at?: string | null
  bradycardia_absolute: boolean | null
  tachycardia_absolute: boolean | null
  skipped_beat: boolean | null
  prem_beat: boolean | null
  abn_cluster: boolean | null
  any_arrhythmia: boolean | null
  other_arrhythmia: boolean | null
  review_state: string
  reassigned_category: string | null
  uncertain?: boolean
}

export interface BadDataMark {
  id: number
  start: number
  stop: number
  // When it was marked and last changed (ISO, UTC); absent for marks saved
  // before that was recorded.
  created_at?: string | null
  updated_at?: string | null
}

// An arrhythmia episode the reviewer marked, from one beat (`start`) to
// another (`stop`). The beats inside keep their own labels: a range notes the
// rhythm over that time (a run, bigeminy, a bradycardia episode...).
export interface ArrhythmiaRange {
  id: number
  start: number
  stop: number
  // At least one reassignable category.
  categories: string[]
  uncertain: boolean
  note: string | null
  created_at?: string | null
  updated_at?: string | null
}

export interface ArrhythmiaRangeResult {
  status: string
  range?: ArrhythmiaRange | null
  error?: string | null
}

export interface ArrhythmiaRangeDeleteResult {
  status: string
  error?: string | null
}

// Why a version was made. Events (kept before something replaced the
// review): 'report' (a report replaced it), 'restore' (a version was restored
// over it), 'redetect' (beats were detected again and some reviewed beats
// were not found), 'channel' (another channel's review replaced it), 'fresh'
// (Start fresh), 'earlier' (the review of an earlier version of the file was
// continued instead), 'snapshot' (recovered from a database snapshot),
// 'archive' (brought back from a storage cleanup archive).
// Checkpoints (saved automatically while it changed): 'checkpoint', 'leave'
// (another recording was opened), 'quit' (the app was closed). Saved on
// request: 'manual' (Save a version), 'rebuilt' (the review as it was at a
// moment, rebuilt from the action log).
export type ReviewVersionReason =
  | 'report'
  | 'restore'
  | 'redetect'
  | 'channel'
  | 'fresh'
  | 'earlier'
  | 'snapshot'
  | 'archive'
  | 'checkpoint'
  | 'leave'
  | 'quit'
  | 'manual'
  | 'rebuilt'

// A saved version of a recording's whole review (its version history).
export interface ReviewVersionInfo {
  id: number
  created_at: string
  kind: 'event' | 'checkpoint' | 'manual'
  reason: ReviewVersionReason
  // The report that replaced the review (reason 'report').
  replaced_by: string | null
  // The user's name for it.
  label: string | null
  // Never removed by retention.
  pinned: boolean
  // What the review holds.
  beats: number
  reviewed: number
  // Arrhythmia or Not arrhythmia decisions.
  decided: number
  uncertain: number
  bad_data_marks: number
  arrhythmia_ranges: number
  channel: string | null
  // The report that review itself came from, if it did.
  source_report: string | null
  // Its stored size in bytes (shared with identical versions).
  payload_bytes: number
  // Until when it is kept (ISO, UTC); null: pinned, or a checkpoint, which
  // is thinned by age instead.
  keep_until: string | null
  // The recording's newest version (always kept).
  newest: boolean
}

// What restoring a version would change, against the review now.
export interface VersionDiff {
  beats_only_in_version: number
  beats_only_now: number
  decisions_differ: number
  uncertain_differ: number
  categories_differ: number
  marks_only_in_version: number
  marks_only_now: number
  ranges_only_in_version: number
  ranges_only_now: number
  channel_differs: boolean
  settings_differ: boolean
  identical: boolean
}

export interface VersionListResult {
  status: string
  versions?: ReviewVersionInfo[]
  error: string | null
}

// One entry of a recording's action log (Layer 3 of the recovery system).
export type ReviewActionKind =
  | 'confirm'
  | 'reject'
  | 'reassign'
  | 'set_categories'
  | 'set_uncertain'
  | 'seen'
  | 'clear_decision'
  | 'unreview'
  | 'remove_flag'
  | 'add_beat'
  | 'delete_beat'
  | 'add_mark'
  | 'move_mark'
  | 'delete_mark'
  | 'add_range'
  | 'edit_range'
  | 'delete_range'
  | 'bulk'
  | 'undo'
  | 'redo'

// A target's state as the log shows it: a beat's review, a mark's span or
// a range's span and notes (null: it did not exist).
export interface ReviewActionState {
  review_state?: string
  categories?: string[]
  flags?: string[]
  uncertain?: boolean
  start?: number
  stop?: number
  note?: string | null
}

export interface ReviewAction {
  id: number
  at: string
  user: string | null
  action: ReviewActionKind
  // beat:<ts> | mark:<id> | range:<id>; bulk: what replaced the review
  // (report, restore, redetect, channel, fresh, earlier).
  target: string | null
  before: ReviewActionState | null
  after: ReviewActionState | null
  // bulk: the version kept of the review it replaced.
  version_id: number | null
  // undo / redo: the action undone or redone.
  ref: number | null
  undone: boolean
}

export interface UndoStateResult {
  status: string
  undo?: ReviewAction | null
  redo?: ReviewAction | null
  error: string | null
}

export interface ActionListResult {
  status: string
  actions?: ReviewAction[]
  error: string | null
}

// 'ok': done; 'needs_restore': the action replaced the whole review, and is
// undone by restoring `version`; 'error'.
export interface UndoResult {
  status: 'ok' | 'needs_restore' | 'error'
  error: string | null
  action?: ReviewAction | null
  version?: ReviewVersionInfo | null
  // The beats now at the times it changed; the times whose beat is gone.
  beats?: PersistedBeat[]
  removed_beats?: number[]
  // When they changed: the marks and ranges now.
  bad_data_marks?: BadDataMark[] | null
  arrhythmia_ranges?: ArrhythmiaRange[] | null
  undo?: ReviewAction | null
  redo?: ReviewAction | null
}

export interface VersionResult {
  status: string
  // VersionCreateResult: null for a leave checkpoint that was not needed.
  version?: ReviewVersionInfo | null
  error: string | null
}

export interface VersionDiffResult {
  status: string
  diff?: VersionDiff | null
  error: string | null
}

export interface VersionRestoreResult {
  status: string
  error: string | null
  // The version restored (it stays in the history).
  restored?: ReviewVersionInfo | null
  // The version made of the review the restore replaced, if it had any.
  kept?: ReviewVersionInfo | null
}

export interface VersionUsageResult {
  status: string
  bytes: number
  versions: number
  recordings: number
  // The storage budget in bytes (0: none), and whether history is above it.
  budget_bytes: number
  over_budget: boolean
  // Thinning to the budget: how many checkpoints went.
  removed: number
  error: string | null
}

export interface FileStateResult {
  status: string
  found: boolean
  channel: string | null
  beats: PersistedBeat[]
  bad_data_marks: BadDataMark[]
  arrhythmia_ranges?: ArrhythmiaRange[]
  beat_settings: BeatSettingsModel | null
  arrhythmia_settings: ArrhythmiaSettingsModel | null
  // The report the saved review was taken from, and when (ISO, UTC).
  source_report?: string | null
  source_report_at?: string | null
  // The recording's version history, newest first.
  versions?: ReviewVersionInfo[]
  // Not found: a review of an earlier version of the file, if any.
  previous_version?: PreviousVersionInfo | null
  // What Undo and Redo would do now.
  undo?: ReviewAction | null
  redo?: ReviewAction | null
  error: string | null
}

// Counts of what is saved for a file, without the beats themselves.
export interface FileStateSummaryResult {
  status: string
  found: boolean
  channel: string | null
  beats: number
  reviewed: number
  bad_data_marks: number
  arrhythmia_ranges?: number
  // Arrhythmia or Not arrhythmia decisions.
  decided: number
  source_report: string | null
  source_report_at: string | null
  // How many versions of it are kept.
  versions: number
  error: string | null
}

// What the file lists sort and filter by, for one recording (POST
// /files/summaries): whether it is on disk, and its saved review's counts
// (`found` false: nothing saved for the file as it is on disk now).
export interface FileSummary {
  path: string
  exists: boolean
  size: number | null
  modified_at: number | null
  found: boolean
  channel: string | null
  beats: number
  mean_hr: number | null
  // Flagged and not rejected, or confirmed.
  arrhythmia_beats: number
  // Flagged and not looked at yet.
  to_review: number
  // Flagged and looked at, or with a decision.
  reviewed: number
  uncertain: number
  bad_data_marks: number
  arrhythmia_ranges?: number
  last_saved_at: string | null
  source_report: string | null
  channel_labels: Record<string, string>
}

export interface FileSummariesResult {
  status: string
  summaries?: FileSummary[]
  error?: string | null
}

export interface ChannelPersistResult {
  status: string
  channel: string | null
  error: string | null
}

export interface ChannelLabelResult {
  status: string
  // { path: { channel: display name } } after the change, per path it applied to.
  labels: Record<string, Record<string, string>>
  // Paths it did not apply to (not imported, or without that channel).
  skipped: string[]
  error: string | null
}

export interface PersistBeatsResult {
  status: string
  count: number
  // Reviewed beats that kept their review on the saved beats, and those that
  // found no beat (kept as a version first: `version`).
  review_carried?: number
  review_dropped?: number
  // The saved review was another channel's (kept as a version, not carried).
  previous_channel?: string | null
  version?: ReviewVersionInfo | null
  error: string | null
}

export interface BadDataAddResult {
  status: string
  mark: BadDataMark | null
  error: string | null
}

export interface BadDataUpdateResult {
  status: string
  mark: BadDataMark | null
  error: string | null
}

export interface BeatSnapResult {
  status: string
  ts: number | null
  error: string | null
}

export interface BeatAddResult {
  status: string
  beat: WindowBeat | null
  error: string | null
}

export interface BadDataDeleteResult {
  status: string
  error: string | null
}

export interface CategoryUpdateResult {
  status: string
  ts: number | null
  review_state: string | null
  reassigned_category: string | null
  // The beat's "uncertain" mark after this call; null when the call failed.
  uncertain: boolean | null
  // The beat's categories after this call (absent from older backends).
  categories?: string[] | null
  error: string | null
}

export interface ReportResult {
  status: string
  output_path: string | null
  error: string | null
}

// FP/FN lists: a model's false positives / negatives, one row per flagged
// beat, keyed by animal ID (= a recording's file name without extension)
// and the beat's timestamp in seconds. See backend/flag_lists.py.
//   'fp'   - the model called it an arrhythmia, the annotators did not.
//   'fn'   - the annotators called it an arrhythmia, the model did not.
//   'flag' - the list didn't say which (no ground_truth/prediction/kind column).
export type FlagKind = 'fp' | 'fn' | 'flag'

export interface FlagListRow {
  animal_id: string
  ts: number
  kind: FlagKind
  prediction: number | null
  ground_truth: number | null
}

export interface FlagListParseResult {
  status: 'ok' | 'error'
  error?: string | null
  filename?: string
  rows?: FlagListRow[]
  total_rows?: number
  // Rows dropped because their animal ID or timestamp was blank/unreadable.
  skipped_rows?: number
}

export interface FlagListMatch {
  animal_id: string
  // Every recording whose file name (minus extension) equals the animal ID,
  // case-insensitively, .adicht first. Usually exactly one.
  paths: string[]
}

export interface FlagListMatchResult {
  status: 'ok' | 'error'
  error?: string | null
  matches?: FlagListMatch[]
  // Requested animal IDs with no matching recording in any folder.
  missing?: string[]
  // Requested folders that don't exist / aren't readable.
  missing_folders?: string[]
  scanned_files?: number
  // Sub-folders that could not be read, so recordings in them can't have been found.
  skipped_dirs?: number
  // The scan stopped at its file/time limit before covering every folder.
  truncated?: boolean
}

export interface EvictResult {
  status: string
  evicted?: number
  error?: string | null
}

// Report labels: an xlsx report whose per-beat labels are shown over the open
// recording (see backend/reports.py). 2 = confirmed arrhythmia, 1 = detected
// but not confirmed/rejected, 0 = not detected (normal), -1 = rejected.
export type ReportLabel = 2 | 1 | 0 | -1
export type ReportMatch = 'exact' | 'near' | 'none' | 'unknown'
export type ReportAgreement = 'agree' | 'report_only' | 'ours_only' | 'pending' | 'unmatched' | 'unknown'
export type ReportFilter = 'arrhythmia' | 'unreviewed' | 'rejected' | 'disagreements' | 'not_detected'

export interface ReportSettingDifference {
  name: string
  report_value: string
  our_value: string
}

export interface ReportSummary {
  report_path: string
  filename: string
  sheet: string
  label_column: string
  category_columns: string[]
  total_beats: number
  counts: Record<string, number>
  ts_start: number | null
  ts_end: number | null
  name_matches_recording: boolean
  settings: Record<string, string>
  settings_differences: ReportSettingDifference[]
  bad_data_marks: { start: number; stop: number }[]
  arrhythmia_ranges?: { start: number; stop: number; categories: string[] }[]
  skipped_rows: number
  warnings: string[]
}

export interface ReportLoadResult {
  status: 'ok' | 'error'
  error?: string | null
  summary?: ReportSummary | null
}

export interface ReportBeat {
  ts: number
  label: ReportLabel
  categories: string[]
  match: ReportMatch
  our_ts: number | null
  agreement: ReportAgreement
}

export interface ReportWindowResult {
  status: 'ok' | 'error'
  error?: string | null
  beats?: ReportBeat[]
}

export interface ReportNavigationResult {
  status: 'ok' | 'error'
  error?: string | null
  targets?: Partial<Record<ReportFilter, number[]>>
  matched?: number
  total?: number
  extra_ours?: number
  has_our_beats?: boolean
  has_our_flags?: boolean
  agreement_counts?: Partial<Record<ReportAgreement, number>>
}

export interface ReportApplyResult {
  status: 'ok' | 'error'
  error?: string | null
  beats?: number
  reviewed?: number
  bad_data_marks?: number
  arrhythmia_ranges?: number
  // Report beats left out because they lie outside the recording.
  skipped_outside?: number
  mean_hr?: number | null
  duration?: number | null
  // The version kept of the review the report replaced, if it had anything.
  version?: ReviewVersionInfo | null
}

export interface ReportBeatResult {
  status: 'ok' | 'error'
  error?: string | null
  beat?: ReportBeat | null
}

export interface ReportCandidatesResult {
  status: 'ok' | 'error'
  error?: string | null
  paths?: string[]
}
