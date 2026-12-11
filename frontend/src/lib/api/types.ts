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
  // The backup made of the discarded review, if it had anything.
  backup?: ReviewBackupInfo | null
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

// A saved review copied aside before a report replaced it; restorable until
// `expires_at` (ISO, UTC).
// A copy of a review kept aside (before a report replaced it, or when an
// earlier backup was restored over it), restorable until `expires_at`.
export interface ReviewBackupInfo {
  // Which backup (to restore one other than the newest).
  id: number
  created_at: string
  expires_at: string
  // How many days it is kept for.
  days: number
  // The report that replaced the review this backup holds; null when it was
  // made by restoring an earlier backup (`made_by_restore`).
  replaced_by: string | null
  made_by_restore: boolean
  // Why it was made: 'report' (a report replaced the review), 'restore' (an
  // earlier backup was restored over it), 'redetect' (beats were detected
  // again and some reviewed beats were not found), 'channel' (another
  // channel's review replaced it), 'fresh' (Start fresh) or 'earlier' (the
  // review of an earlier version of the file was continued instead).
  reason: 'report' | 'restore' | 'redetect' | 'channel' | 'fresh' | 'earlier'
  // What the backed-up review holds.
  beats: number
  reviewed: number
  // Arrhythmia or Not arrhythmia decisions.
  decided: number
  bad_data_marks: number
  arrhythmia_ranges?: number
  channel: string | null
  // The report that review itself came from, if it did.
  source_report: string | null
  // Older backups of the same recording kept besides this one.
  older_backups: number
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
  backup?: ReviewBackupInfo | null
  // Every kept backup, newest first.
  backups?: ReviewBackupInfo[]
  // Not found: a review of an earlier version of the file, if any.
  previous_version?: PreviousVersionInfo | null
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
  backup: ReviewBackupInfo | null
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

export interface RestoreBackupResult {
  status: string
  error: string | null
  // The backup made of the review the restore replaced (restoring is a swap).
  kept?: ReviewBackupInfo | null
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
  // found no beat (backed up first: `backup`).
  review_carried?: number
  review_dropped?: number
  // The saved review was another channel's (backed up, not carried).
  previous_channel?: string | null
  backup?: ReviewBackupInfo | null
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

// What to do with the saved review before a report replaces it.
export type ReportBackupChoice = 'keep' | 'none'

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
  backup?: ReviewBackupInfo | null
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
