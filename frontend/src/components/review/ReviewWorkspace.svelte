<script lang="ts">
  import { onMount, tick, untrack } from 'svelte'
  import { detectBeats } from '../../lib/api/beats'
  import { detectArrhythmias, type ArrhythmiaMethod } from '../../lib/api/arrhythmia'
  import { formatDate, formatDuration, formatEditTime, formatHeartRate } from '../../lib/format'
  import { REASSIGNABLE_CATEGORIES, type DisplayCategory, type ReviewStatus } from '../../lib/categories'
  import { shouldIgnoreShortcut, undoShortcut } from '../../lib/shortcuts'
  import { getUndoState, redoAction, undoAction } from '../../lib/api/actions'
  import { actionName, describeAction } from '../../lib/actionText'
  import { onReviewChanged } from '../../lib/reviewChanges'
  import { putSettings } from '../../lib/api/settings'
  import { getBeatsOfInterest } from '../../lib/api/windowing'
  import {
    addArrhythmiaRange,
    adoptPreviousReview,
    deleteArrhythmiaRange,
    discardFileState,
    generateReport,
    getFileState,
    getFileStateSummary,
    persistBeats,
    putChannel,
    updateArrhythmiaRange,
    updateBeatCategory,
    type ArrhythmiaRangeFields,
  } from '../../lib/api/persistence'
  import { listVersions, restoreVersion } from '../../lib/api/versions'
  import { rangeCategoryText, rangesAt, sortRanges } from '../../lib/arrhythmiaRanges'
  import { formatTime, resolveTimeStyle, type TimeStyle } from '../../lib/timeFormat'
  import EcgGraph, { type BeatCounts, type FlaggedBeat } from '../graph/EcgGraph.svelte'
  import DetectionSettingsFields from '../settings/DetectionSettingsFields.svelte'
  import TimeFormatChoice from '../settings/TimeFormatChoice.svelte'
  import ShortcutsSheet from './ShortcutsSheet.svelte'
  import ArrhythmiaControls from './ArrhythmiaControls.svelte'
  import BeatCategoryPanel from './BeatCategoryPanel.svelte'
  import ArrhythmiaRangePanel from './ArrhythmiaRangePanel.svelte'
  import ReportBeatInfo from './ReportBeatInfo.svelte'
  import ReportControl from './ReportControl.svelte'
  import VersionHistory from './VersionHistory.svelte'
  import ConfirmDialog from '../shared/ConfirmDialog.svelte'
  import ReportUseDialog from './ReportUseDialog.svelte'
  import { reloadReview } from '../../lib/stores/reviewReload.svelte'
  import { reviewPrefs } from '../../lib/stores/reviewPrefs.svelte'
  import { graphView, setShowFiltered } from '../../lib/stores/graphView.svelte'
  import {
    MAX_INITIAL_WINDOW_SECONDS,
    MIN_INITIAL_WINDOW_SECONDS,
    graphPrefs,
    setInitialWindowSeconds,
  } from '../../lib/stores/graphPrefs.svelte'
  import {
    arrhythmiaOverride,
    beatOverride,
    detectionDefaults,
    differCount,
    ensureRecordingSettings,
    loadDetectionDefaults,
    markCustom,
    recordingSettings,
    resetToDefaults,
    setDetectionDefaults,
    type SettingsKind,
  } from '../../lib/stores/recordingSettings.svelte'
  import Icon from '../shared/Icon.svelte'
  import { clearArrhythmiaRuns, getArrhythmiaRuns, markArrhythmiaRan } from '../../lib/stores/arrhythmiaRuns.svelte'
  import { channelLabel, fileRegistry } from '../../lib/stores/fileRegistry.svelte'
  import ChannelRenameDialog from './ChannelRenameDialog.svelte'
  import { flagFocus, flagsForPath, reportFlagFocus } from '../../lib/stores/flagProjects.svelte'
  import {
    clearPendingUncertain,
    confirmLeave,
    hasPendingUncertain,
    isPendingUncertain,
  } from '../../lib/stores/reviewGuard.svelte'
  import {
    attachReport,
    cancelChoice,
    chooseCompare,
    detachReport,
    dismissReplaceNotice,
    dismissRestoreNotice,
    getRestoreNotice,
    setRestoreNotice,
    dismissReportSuggestion,
    getReplaceNotice,
    getReportSession,
    getReportSuggestion,
    isReportKept,
    keepReport,
    refreshReportNavigation,
    refreshReportSummary,
    replaceWithReport,
    restoreLinkedReport,
    suggestReport,
  } from '../../lib/stores/reports.svelte'
  import type {
    ArrhythmiaRange,
    ArrhythmiaSettingsModel,
    BadDataMark,
    BeatSettingsModel,
    BeatsOfInterestResult,
    CategoryUpdateResult,
    FileStateSummaryResult,
    PreviousVersionInfo,
    ReportFilter,
    ReviewAction,
    ReviewVersionInfo,
    UndoResult,
    WindowBeat,
  } from '../../lib/api/types'

  interface DetectionSummary {
    status: 'pending' | 'ok' | 'error' | null
    count: number | null
    meanHr: number | null
    duration: number | null
    error: string | null
  }

  // F5's report export lifecycle — same single-state-value discipline as
  // `DetectionSummary` above (and `ArrhythmiaControls`' own `RunState`):
  // one status field, not a separate pending/success/error boolean trio that
  // could drift out of sync.
  //   'idle'       - no export in flight, nothing to show yet.
  //   'generating' - `POST /files/report` is in flight.
  //   'ok'         - succeeded; `outputPath` holds the real path the backend
  //                  actually wrote to (never a fabricated/guessed one).
  //   'error'      - failed; `error` holds the backend's message verbatim.
  interface ReportState {
    status: 'idle' | 'generating' | 'ok' | 'error'
    outputPath: string | null
    error: string | null
  }

  let {
    path,
    channels,
    defaultChannel,
  }: {
    path: string
    channels: string[]
    defaultChannel: string
  } = $props()

  // Captured once as a plain (non-reactive) value so seeding two separate
  // `$state`s from it below only trips Svelte's state_referenced_locally
  // compiler warning once instead of twice — both intentionally do not
  // re-sync if a parent ever re-renders this component with a different
  // `defaultChannel` for the same file (the user's own channel
  // selection/detection progress must always win from this point on).
  const initialChannel = defaultChannel

  // Seeded from the prop once; see `initialChannel` above.
  let selectedChannel: string = $state(initialChannel)
  // `selectedChannel` (above) is only what the <select> shows — it updates
  // the instant the technician picks a new option. `activeChannel` is what
  // actually props/keys <EcgGraph>, and only ever advances to a channel
  // once `detectBeats` has resolved successfully *for that channel*, so the
  // graph never remounts against a channel whose `beat_cache[path]` entry
  // (keyed only by path on the backend, not by channel — see
  // `backend/beats.py`/`backend/beats_window.py`) doesn't reflect it yet.
  // Without this split, EcgGraph's onMount fetch (a cheap dataframe filter)
  // routinely wins the race against the real detectBeats computation,
  // rendering the previous channel's stale beat markers — or none at all —
  // over the new channel's waveform. Starts equal to `defaultChannel`
  // because the Import screen's auto-run already populated the cache for
  // it before Review was ever opened, so no re-detection is needed for the
  // very first channel shown.
  let activeChannel: string = $state(initialChannel)
  let detection: DetectionSummary = $state({
    status: null,
    count: null,
    meanHr: null,
    duration: null,
    error: null,
  })

  // Guards against out-of-order responses if the technician switches
  // channels again while a previous `detectBeats` call is still in flight:
  // only the response matching the most recently issued request is allowed
  // to update `detection`/advance `activeChannel`.
  let detectionRequestId = 0

  // The beat most recently selected via a click on EcgGraph's marker (see
  // `onBeatSelect` below), driving the real `BeatCategoryPanel` below.
  let selectedBeat: WindowBeat | null = $state(null)
  // True while the graph is in focus mode and shows the beat controls in its
  // own popover; the side panel then renders none, so there is only ever one
  // BeatCategoryPanel (and one set of C/R key listeners) mounted.
  let focusMode: boolean = $state(false)

  // Collapsible beat-detail side panel — collapsed, it shrinks to a slim
  // icon rail so the graph gets the full width; a technician can collapse
  // it manually while just panning/browsing the waveform. Auto-expands
  // back the moment a NEW beat is selected (see the `$effect` below) so
  // selecting a beat always shows its detail without an extra click, but a
  // technician who collapses it again while looking at the SAME beat has
  // that choice respected until they pick a different one.
  let beatPanelCollapsed: boolean = $state(false)
  let previousSelectedBeatTs: number | null = null

  // The side panel's two tabs: the selected beat, and the recording's data and
  // graph settings (channel, trace, saved review, detection, report, display).
  type PanelTab = 'beat' | 'data'
  let panelTab: PanelTab = $state('beat')

  function toggleBeatPanel(): void {
    beatPanelCollapsed = !beatPanelCollapsed
  }

  function openPanel(tab: PanelTab): void {
    panelTab = tab
    beatPanelCollapsed = false
  }

  // A newly selected beat brings its tab forward.
  $effect(() => {
    const ts = selectedBeat?.ts ?? null
    if (ts !== null && ts !== previousSelectedBeatTs) {
      beatPanelCollapsed = false
      panelTab = 'beat'
    }
    previousSelectedBeatTs = ts
  })

  // A beat marked "uncertain" but not yet confirmed or rejected holds the
  // technician on it (see lib/stores/reviewGuard.svelte.ts): the graph and the
  // toolbar below ask this before moving anywhere else. Answers `true` at once
  // when nothing is pending, so ordinary navigation keeps its timing.
  function guardBeatChange(): boolean | Promise<boolean> {
    if (!hasPendingUncertain()) return true
    return confirmLeave().then((leave) => {
      // Going back means going back to the beat's controls: bring the panel
      // back if it was collapsed, since C / R only work while it is mounted.
      if (!leave) openPanel('beat')
      return leave
    })
  }

  // The pending mark belongs to the beat on screen. Should the selection ever
  // move on by a route that is not guarded, the mark goes with it instead of
  // blocking later navigation over a beat nobody can see any more.
  $effect(() => {
    const ts = selectedBeat?.ts ?? null
    untrack(() => {
      if (ts === null || !isPendingUncertain(path, ts)) clearPendingUncertain(path)
    })
  })

  // F5 reopen hydration: the prior session's bad-data marks, if any, fetched
  // via `GET /files/state` in the `onMount` below and passed straight
  // through as EcgGraph's `initialBadDataMarks` prop (see that prop's own
  // comment in EcgGraph.svelte). Stays `[]` — EcgGraph's own default — for a
  // brand-new file (`found === false`) or if the state check itself fails.
  let initialBadDataMarks: BadDataMark[] = $state([])

  // Periods of arrhythmia (arrhythmia ranges, see lib/arrhythmiaRanges.ts):
  // from one beat to another, marked around an Arrhythmia beat by ticking
  // Period arrhythmia in its categories, from the saved review. The graph
  // draws them; the side panel edits the one selected.
  let arrhythmiaRanges: ArrhythmiaRange[] = $state([])
  let selectedRangeId: number | null = $state(null)
  // A period being picked on the graph around the selected beat at `ts`.
  let periodPick: { ts: number } | null = $state(null)
  // The beat whose picked period is being saved.
  let periodSavingTs: number | null = $state(null)
  let rangeBusy: boolean = $state(false)
  let rangeError: string | null = $state(null)
  // The last period action, with Undo.
  let rangeNotice: { text: string; undo?: () => void } | null = $state(null)
  let rangeNoticeTimer: ReturnType<typeof setTimeout> | undefined
  let selectedRange: ArrhythmiaRange | null = $derived(
    selectedRangeId === null ? null : (arrhythmiaRanges.find((r) => r.id === selectedRangeId) ?? null),
  )
  let rangeEditing = $derived(selectedRange !== null)

  // A period is only picked around the beat selected: another beat, or none,
  // ends the pick.
  $effect(() => {
    const ts = selectedBeat?.ts ?? null
    untrack(() => {
      if (periodPick && periodPick.ts !== ts) periodPick = null
    })
  })

  // Set `true` once the mount-time `getFileState` call below has settled —
  // found a record, found none, or errored, it doesn't matter which; see
  // that `onMount`'s own `finally`. Gates two things in the template below:
  // the channel `<select>` (`disabled={!hydrationChecked}`) and whether
  // `<EcgGraph>` renders at all. Without this, two real bugs follow from
  // `EcgGraph` mounting (and the `<select>` being interactive) synchronously
  // at t=0, before hydration's network round trip can possibly have
  // resolved: (1) `EcgGraph`'s `initialBadDataMarks` is a one-time seed
  // (see that prop's own comment in EcgGraph.svelte) — if the persisted
  // channel happens to equal `defaultChannel` (the common case: reopening a
  // file on the same channel you left it on), `{#key activeChannel}` never
  // sees the key value actually change, so no remount ever occurs to pick
  // up the hydrated marks, and they're silently dropped. (2) Whether or not
  // the channels match, `EcgGraph` fires a real, wasted `/channels/window`
  // (and chained `/beats/window`) fetch against `defaultChannel` on every
  // reopen where the persisted channel differs from it, with a real chance
  // of a visibly-wrong chart briefly painting before the remount catches up.
  // Holding both the graph and the `<select>` back until hydration has
  // already set `selectedChannel`/`activeChannel`/`initialBadDataMarks` to
  // their final values sidesteps both problems by construction — `EcgGraph`
  // only ever mounts once, already correctly configured — and additionally
  // makes `handleChannelChange` structurally unable to fire while a hydration
  // write is still in flight, closing a third race: without this, a
  // technician changing the channel mid-hydration and the hydration write
  // itself could both write `selectedChannel`/`activeChannel`/
  // `lastPersistedChannel` with no awareness of each other, and whichever
  // resolved last would silently win. `getFileState` is a single, normally
  // fast round trip, so this is a brief gap, not a perceptible delay — the
  // `<select>`/detection-summary UI above still renders immediately either
  // way, only the graph area waits.
  let hydrationChecked: boolean = $state(false)

  // `POST /files/beats` (F5's persistence step, pulled forward here) has to
  // succeed for a given (path, channel) pair before the backend's
  // `PATCH /files/beats/category` will accept any confirm/reject/reassign
  // for it — see BACKEND_OVERVIEW.md and `backend/db_routes.py`'s
  // `update_beat_category`, which 404s with "No persisted data for this
  // file" until a `files` row exists.
  //
  // Trigger point chosen: EAGERLY, the first time a beat is selected for a
  // given channel this session — not lazily on the first confirm/reject/
  // reassign click inside `BeatCategoryPanel`. `BeatCategoryPanel`'s own
  // contract (path/beat/onUpdated) has no hook for a parent to intercept or
  // delay its button clicks, so the only place this component can enforce
  // "never let a category action reach the API before persistBeats has
  // succeeded" is by controlling *whether `BeatCategoryPanel` is mounted at
  // all* — gating on `selectedBeat` becoming non-null (which is also
  // `BeatCategoryPanel`'s own mount condition) achieves that structurally,
  // with no need for `BeatCategoryPanel` to know this gate exists.
  //
  // Tracked as a SINGLE last-persisted channel, not a per-channel set:
  // `POST /files/beats` → the backend's `db.replace_beats()` does a
  // `DELETE FROM beats WHERE file_id=?` (scoped only to the file — there is
  // no `channel` column on the `beats` table at all) and then reinserts, for
  // ONE channel at a time. So persisting channel B after channel A wipes
  // out channel A's persisted rows; the backend can only ever have ONE
  // channel's beats persisted at once. `null` means nothing has been
  // persisted yet this session.
  let lastPersistedChannel: string | null = $state(null)
  let persistPending: boolean = $state(false)
  let persistError: string | null = $state(null)

  // Guards against out-of-order responses if a newer `persistBeats` call is
  // dispatched (e.g. the technician switches channels and selects a beat
  // there) while a previous one is still in flight — same pattern as
  // `detectionRequestId` above, and for the same underlying reason: two
  // requests dispatched in order can still complete out of order over a real
  // network. Without this, a slow channel-1 response arriving AFTER a
  // faster channel-2 response would clobber `lastPersistedChannel` back to
  // `'channel 1'`, even though the backend (which can only hold one
  // channel's persisted beats at a time — see the comment above) actually
  // has channel 2's data. Only the response matching the most recently
  // issued `persistBeats` call is allowed to update `lastPersistedChannel`/
  // `persistPending`/`persistError`.
  let persistRequestId = 0

  // `POST /files/beats` calls run strictly one after another. Two of them in
  // flight at once (the automatic arrhythmia run's persist and the persist a
  // beat selection triggers can overlap by milliseconds) both rewrite the
  // file's rows, and on a large recording the second can fail with "database
  // is locked" and leave the persist-error banner up. Each call chains onto
  // this; it never rejects, so one failed call can't stall the ones behind it.
  // `persistRequestId` above still decides whose RESPONSE counts.
  let persistQueue: Promise<unknown> = Promise.resolve()

  // Bumped on every successful arrhythmia re-run (see `ArrhythmiaControls`'s
  // `onComplete` below) and passed straight through as EcgGraph's own
  // `beatsRefreshToken` prop. EcgGraph watches it via an `$effect` (mirroring
  // the same "record the previous value, skip the first/no-op run" shape as
  // its own `containerWidth` effect) and, on any actual change, re-fetches
  // ONLY `/beats/window` for its current visible range and re-merges it
  // against the waveform data already on screen — no channel-data re-fetch,
  // no viewport reset. A plain incrementing counter (rather than a boolean
  // or a one-shot callback prop) is used so EcgGraph's effect can tell "the
  // parent is asking again" apart from "nothing changed" without needing any
  // acknowledgement back from EcgGraph.
  let beatsRefreshToken = $state(0)

  // `syncReport` is false only for the refresh a freshly opened recording does
  // for beats that were already detected: nothing about our beats changed since
  // the report was matched against them, so re-reading it would be redundant.
  function refreshGraphBeats(syncReport: boolean = true) {
    beatsRefreshToken += 1
    // Every change to OUR beats or review also changes how they compare with
    // the report loaded for this recording (matches, disagreements).
    if (syncReport) scheduleReportSync()
  }

  // ---- Report labels ------------------------------------------------------
  // An xlsx report shown read-only over the recording (see
  // lib/stores/reports.svelte.ts — not to be confused with `report` further
  // down, the "Generate Report" export of OUR review). The store owns the
  // state, keyed by recording path; this component derives what the graph and
  // the panels need from it and keeps it in step with our beats.
  const NO_TARGETS: Partial<Record<ReportFilter, number[]>> = {}
  const NO_MARKS: { start: number; stop: number }[] = []

  let reportSession = $derived(getReportSession(path))
  let reportLoaded = $derived(reportSession.status === 'ready')
  // Bumped (debounced, see `scheduleReportSync`) when the graph should re-read
  // the report's beats against our changed ones.
  let reportRefreshToken = $state(0)
  let reportBadData = $derived(reportSession.summary?.bad_data_marks ?? NO_MARKS)
  let reportTargets = $derived(
    reportSession.navigation?.status === 'ok' ? (reportSession.navigation.targets ?? NO_TARGETS) : NO_TARGETS,
  )
  let suggestedReport = $derived(getReportSuggestion(path))
  // Set while the loaded report's file name is not the recording's: it stays
  // loaded, but the technician is asked once whether it is the right one.
  let nameMismatch = $derived(
    reportSession.status === 'ready' &&
      reportSession.summary &&
      reportSession.summary.name_matches_recording === false &&
      !isReportKept(path, reportSession.summary.report_path)
      ? reportSession.summary
      : null,
  )
  // A report beat the graph navigated to that we have no beat for (so there is
  // no selection to describe it): the beat panel shows it instead. The graph
  // reports `null` when no report beat is the focus any more (its navigation
  // was reset, or a flag / beat jump took over); it can't stay set without a
  // report to describe it either.
  let reportFocusTs: number | null = $state(null)
  $effect(() => {
    if (!reportLoaded) reportFocusTs = null
  })

  function fileNameOf(filePath: string): string {
    return filePath.split(/[\\/]/).pop() ?? filePath
  }

  // A burst of changes (ten quick confirms, a re-detection followed by an
  // arrhythmia run) must cost one report refresh, not ten: trailing debounce,
  // but never later than `MAX_WAIT` after the first change of the burst.
  const REPORT_SYNC_DELAY_MS = 300
  const REPORT_SYNC_MAX_WAIT_MS = 1500
  let reportSyncTimer: ReturnType<typeof setTimeout> | null = null
  let reportSyncFirstAt = 0
  // A change that happened while the report itself was still loading.
  let reportSyncWaitingForLoad = false

  function scheduleReportSync() {
    if (destroyed) return
    const status = getReportSession(path).status
    if (status === 'loading' || status === 'choosing') {
      reportSyncWaitingForLoad = true
      // The dialog shows how well the report matches our beats: keep it true.
      if (status === 'choosing') void refreshReportNavigation(path)
      return
    }
    if (status !== 'ready') return
    const now = Date.now()
    if (reportSyncTimer === null) reportSyncFirstAt = now
    else clearTimeout(reportSyncTimer)
    const wait = Math.max(0, Math.min(REPORT_SYNC_DELAY_MS, reportSyncFirstAt + REPORT_SYNC_MAX_WAIT_MS - now))
    reportSyncTimer = setTimeout(runReportSync, wait)
  }

  function runReportSync() {
    reportSyncTimer = null
    if (destroyed || getReportSession(path).status !== 'ready') return
    reportRefreshToken += 1
    void refreshReportNavigation(path)
  }

  // The report finished loading after a change to our beats was noted: that
  // load may predate the change, so refresh once it is there. Deferred a
  // microtask like the other effect-driven refreshes in this file.
  $effect(() => {
    if (reportSession.status === 'ready' && reportSyncWaitingForLoad) {
      reportSyncWaitingForLoad = false
      queueMicrotask(scheduleReportSync)
    }
  })

  // Opening a recording: the report this recording had (still on the backend,
  // or re-loaded from its saved link), and otherwise a suggestion for one.
  async function initReportLabels() {
    if (destroyed) return
    await restoreLinkedReport(path)
    if (destroyed) return
    await suggestReport(path)
  }

  // Dropping a report file anywhere on the workspace attaches it.
  let dragging = $state(false)
  let dragDepth = 0
  let dropMessage: string | null = $state(null)
  let dropMessageTimer: ReturnType<typeof setTimeout> | null = null

  function carriesFiles(event: DragEvent): boolean {
    return Array.from(event.dataTransfer?.types ?? []).includes('Files')
  }

  function handleDragEnter(event: DragEvent) {
    if (!carriesFiles(event)) return
    event.preventDefault()
    dragDepth += 1
    dragging = true
  }

  function handleDragOver(event: DragEvent) {
    if (!carriesFiles(event)) return
    // Without this the browser refuses the drop (and, in Electron, navigates
    // to the dropped file).
    event.preventDefault()
    if (event.dataTransfer) event.dataTransfer.dropEffect = 'copy'
  }

  function handleDragLeave(event: DragEvent) {
    if (!carriesFiles(event)) return
    dragDepth = Math.max(0, dragDepth - 1)
    if (dragDepth === 0) dragging = false
  }

  function showDropMessage(message: string) {
    dropMessage = message
    if (dropMessageTimer !== null) clearTimeout(dropMessageTimer)
    dropMessageTimer = setTimeout(() => {
      dropMessageTimer = null
      if (!destroyed) dropMessage = null
    }, 8000)
  }

  function handleDrop(event: DragEvent) {
    if (!carriesFiles(event)) return
    event.preventDefault()
    dragDepth = 0
    dragging = false
    // The report dialog is up: a second report must not swap the first one
    // out from under the choice being made about it.
    if (reportDialogOpen) return

    const files = Array.from(event.dataTransfer?.files ?? [])
    if (files.length !== 1) {
      showDropMessage('Drop a single .xlsx report to load it as report labels.')
      return
    }
    const file = files[0]
    if (!/\.(xlsx|xlsm)$/i.test(file.name)) {
      showDropMessage(`${file.name} is not an .xlsx report, so it was ignored.`)
      return
    }
    let filePath = ''
    try {
      filePath = window.api?.getPathForFile?.(file) ?? ''
    } catch {
      // The bridge refused (a file that isn't on disk): same answer as no path.
    }
    if (!filePath) {
      showDropMessage(`Could not find ${file.name} on disk. Use "Load report…" to choose it instead.`)
      return
    }
    dropMessage = null
    void attachReport(path, filePath, { ask: true })
  }

  // ---- Compare with, or replace the review with, a report -----------------
  // A report the technician just loaded waits in `choosing` until they pick
  // what it is for; one already being compared with can be adopted as the
  // review from the toolbar popover ("Use as my review…"). Both go through
  // ReportUseDialog, which gathers the choice; carrying it out is here.
  let useAsReviewRequested: boolean = $state(false)
  let reportDialogOpen = $derived(
    reportSession.status === 'choosing' || (useAsReviewRequested && reportSession.status === 'ready'),
  )
  // The request only stands while that report is being compared with.
  $effect(() => {
    if (reportSession.status !== 'ready') useAsReviewRequested = false
  })

  // The report popup, opened from the status line's Report: loads a report,
  // or shows the one being compared with. Floats under that part of the line.
  const REPORT_POPUP_WIDTH_PX = 420
  let reportPopupOpen: boolean = $state(false)
  let reportPopupPos = $state({ top: 0, left: 0 })
  let reportSegEl: HTMLButtonElement | undefined = $state()
  let reportPopupEl: HTMLDivElement | undefined = $state()

  function toggleReportPopup() {
    if (reportPopupOpen) {
      reportPopupOpen = false
      return
    }
    const rect = reportSegEl?.getBoundingClientRect()
    if (rect) {
      const left = Math.min(rect.left, window.innerWidth - 8 - REPORT_POPUP_WIDTH_PX)
      reportPopupPos = { top: rect.bottom + 6, left: Math.max(8, left) }
    }
    reportPopupOpen = true
    void refreshReportSummary(path)
  }

  function closeReportPopup(refocus = false) {
    if (!reportPopupOpen) return
    reportPopupOpen = false
    if (refocus) reportSegEl?.focus()
  }

  // The dialog asking what a report is for (or replacing the review with
  // it) takes over from the popup.
  $effect(() => {
    if (reportDialogOpen) untrack(() => closeReportPopup())
  })

  // A click outside it, Escape or a resized window closes the popup.
  $effect(() => {
    if (!reportPopupOpen) return
    function onPointerDown(event: PointerEvent) {
      const target = event.target as Node | null
      if (target && (reportPopupEl?.contains(target) || reportSegEl?.contains(target))) return
      closeReportPopup()
    }
    function onKeydown(event: KeyboardEvent) {
      if (event.key !== 'Escape') return
      event.preventDefault()
      event.stopPropagation()
      closeReportPopup(true)
    }
    function onResize() {
      closeReportPopup()
    }
    window.addEventListener('pointerdown', onPointerDown, true)
    window.addEventListener('keydown', onKeydown, true)
    window.addEventListener('resize', onResize)
    return () => {
      window.removeEventListener('pointerdown', onPointerDown, true)
      window.removeEventListener('keydown', onKeydown, true)
      window.removeEventListener('resize', onResize)
    }
  })

  function handleReportCompare() {
    chooseCompare(path)
    // The dialog showed the file-name warning, and comparing anyway answers
    // it: the "Keep it?" strip must not ask a second time.
    if (getReportSession(path).summary?.name_matches_recording === false) keepReport(path)
  }

  function handleReportUseCancel() {
    if (reportSession.status === 'choosing') void cancelChoice(path)
    useAsReviewRequested = false
  }

  // Resolves to a message for the dialog, or null once the review is replaced
  // (the workspace then reloads from the saved review).
  // `exportCopy`: save the review now as an .xlsx file first (it is kept in
  // version history either way).
  async function handleReportReplace(channel: string, exportCopy: boolean): Promise<string | null> {
    if (hasPendingUncertain() && !(await guardBeatChange())) {
      return 'Nothing was replaced: choose Arrhythmia or Not arrhythmia for the open beat first.'
    }
    if (exportCopy) {
      const stem = fileNameOf(path).replace(/\.[^./\\]+$/, '')
      let outputPath: string | null | undefined
      try {
        outputPath = await window.api?.pickReportSavePath(`${stem}-review-before-replace.xlsx`)
      } catch (err) {
        return `Could not open the save dialog: ${err instanceof Error ? err.message : String(err)}`
      }
      if (!outputPath) {
        return window.api
          ? 'Export cancelled, so nothing was replaced.'
          : 'Exporting needs the desktop app. Untick the copy to go on.'
      }
      const exported = await generateReport(path, outputPath)
      if (exported.status !== 'ok' || exported.error) {
        return `Could not export your review (${exported.error ?? 'unknown error'}), so nothing was replaced.`
      }
    }

    const result = await replaceWithReport(path, channel)
    if (result.status !== 'ok' || result.error) return result.error ?? 'Could not replace the review.'

    // The sidebar row shows the beats the recording has now.
    const row = fileRegistry.find((candidate) => candidate.path === path)
    if (row) {
      row.beatCount = result.beats ?? row.beatCount
      row.meanHr = result.mean_hr ?? null
      if (row.status === 'ready' || row.status === 'detection-error') {
        row.status = 'detected'
        row.error = null
      }
    }
    // The flags are the report's now, not the output of a run made here.
    clearArrhythmiaRuns(path)
    clearPendingUncertain(path)
    useAsReviewRequested = false
    reloadReview(path)
    return null
  }

  // ---- Restoring a version ------------------------------------------------
  // The backend saves the review it replaces as a version first, and the
  // restored one stays in the history. Resolves to whether it was restored
  // (the screen then reloads).
  let restoringVersion: boolean = $state(false)
  let restoreError: string | null = $state(null)

  async function handleRestoreVersion(versionId: number): Promise<boolean> {
    if (restoringVersion) return false
    const version = reviewSource.versions.find((item) => item.id === versionId) ?? null
    // It drops the open beat along with the rest of the current review.
    if (hasPendingUncertain() && !(await guardBeatChange())) return false
    restoringVersion = true
    restoreError = null
    try {
      const result = await restoreVersion(path, versionId)
      if (result.status !== 'ok' || result.error) {
        if (!destroyed) restoreError = result.error ?? 'Could not restore the version.'
        return false
      }
      const restored = result.restored ?? version
      if (restored) setRestoreNotice(path, { restored, kept: result.kept ?? null })
      clearArrhythmiaRuns(path)
      clearPendingUncertain(path)
      reloadReview(path)
      return true
    } finally {
      if (!destroyed) restoringVersion = false
    }
  }

  // Where the saved review came from and its version history, as read when
  // the recording opened (a replace or a restore reloads the screen) and
  // whenever the history changes here. Drives the panel's Version history.
  let reviewSource: {
    sourceReport: string | null
    sourceReportAt: string | null
    // Newest first.
    versions: ReviewVersionInfo[]
  } = $state({ sourceReport: null, sourceReportAt: null, versions: [] })

  // A version the backend just made (a save that could not carry everything
  // over, a channel switch, Start fresh): listed straight away.
  function rememberVersion(info: ReviewVersionInfo | null | undefined) {
    if (!info) return
    const rest = reviewSource.versions
      .filter((item) => item.id !== info.id)
      .map((item) => (item.newest ? { ...item, newest: false } : item))
    reviewSource = { ...reviewSource, versions: [{ ...info, newest: true }, ...rest] }
  }

  async function refreshVersions() {
    const result = await listVersions(path)
    if (destroyed || result.status !== 'ok' || !result.versions) return
    reviewSource = { ...reviewSource, versions: result.versions }
  }

  // Beats detected here replace a review taken from a report: it is this
  // app's review from then on (the backend clears the link when they are saved).
  function forgetReportSource() {
    reportReviewChannel = null
    if (reviewSource.sourceReport) reviewSource = { ...reviewSource, sourceReport: null, sourceReportAt: null }
  }

  // What a save, a channel switch or Start fresh did to the review before it,
  // when that is worth saying: what was kept, and where the rest went.
  let saveNotice: {
    kind: 'channel' | 'dropped' | 'fresh'
    previousChannel: string | null
    carried: number
    dropped: number
    // The version just kept of the review before, if one was.
    version: ReviewVersionInfo | null
    // After a channel switch: a version of an earlier review of the channel
    // switched to, which the notice offers to bring back.
    earlier: ReviewVersionInfo | null
  } | null = $state(null)

  // The file was saved again on disk since its review was saved: that review
  // is offered (see the banner), not opened on its own.
  let previousVersion: PreviousVersionInfo | null = $state(null)
  let adoptingPrevious = $state(false)
  let adoptError: string | null = $state(null)

  async function handleAdoptPrevious() {
    if (adoptingPrevious) return
    if (hasPendingUncertain() && !(await guardBeatChange())) return
    adoptingPrevious = true
    adoptError = null
    try {
      const result = await adoptPreviousReview(path)
      if (destroyed) return
      if (result.status !== 'ok' || result.error) {
        adoptError = result.error ?? 'Could not open the earlier review.'
        return
      }
      clearArrhythmiaRuns(path)
      clearPendingUncertain(path)
      reloadReview(path)
    } finally {
      if (!destroyed) adoptingPrevious = false
    }
  }

  // ---- Asking before saved review work is replaced -------------------------
  // Switching channel, running beat detection again and Start fresh replace
  // the saved beats. Each asks first when there is review work at stake, says
  // what happens to it, and the backend keeps a version of anything it can't
  // carry over (reported afterwards in `saveNotice`).
  let pendingConfirm: {
    kind: 'channel' | 'redetect' | 'fresh'
    saved: FileStateSummaryResult
    toChannel?: string
  } | null = $state(null)

  async function savedReview(): Promise<FileStateSummaryResult | null> {
    const result = await getFileStateSummary(path)
    return result.status === 'ok' && result.found ? result : null
  }

  async function requestRerunDetection() {
    const saved = await savedReview()
    if (destroyed) return
    if (saved && saved.reviewed > 0) {
      pendingConfirm = { kind: 'redetect', saved }
      return
    }
    await handleRerunDetection()
  }

  async function requestStartFresh() {
    const saved = await savedReview()
    if (destroyed) return
    if (saved && (saved.beats > 0 || saved.bad_data_marks > 0 || (saved.arrhythmia_ranges ?? 0) > 0)) {
      pendingConfirm = { kind: 'fresh', saved }
      return
    }
    await handleStartFresh()
  }

  async function confirmPending() {
    const pending = pendingConfirm
    pendingConfirm = null
    if (!pending) return
    if (pending.kind === 'channel' && pending.toChannel) {
      selectedChannel = pending.toChannel
      await handleChannelChange()
    } else if (pending.kind === 'redetect') {
      await handleRerunDetection()
    } else if (pending.kind === 'fresh') {
      await handleStartFresh()
    }
  }

  function plural(n: number, one: string, many = `${one}s`): string {
    return `${n.toLocaleString()} ${n === 1 ? one : many}`
  }

  // Shown once, right after a report replaced the review: this mount (the
  // reload that followed) takes the notice out of the store, so coming back
  // to the recording later shows the ordinary "picked up" banner instead.
  // svelte-ignore state_referenced_locally
  let replaceNotice = $state(getReplaceNotice(path))
  untrack(() => dismissReplaceNotice(path))
  // Likewise right after a version was restored.
  // svelte-ignore state_referenced_locally
  let restoreNotice = $state(getRestoreNotice(path))
  untrack(() => dismissRestoreNotice(path))

  // FP/FN review: the beats a model flagged in THIS recording, if it belongs
  // to an open project — highlighted on the graph, which also opens zoomed on
  // the requested one. Plain `[]` for an ordinary recording, so the graph
  // behaves exactly as before.
  let flags = $derived(flagsForPath(path))
  // `seq` bumps on every request to move the graph (a flag clicked in the
  // sidebar or Home); the graph's own navigation only changes `ts` (see
  // `reportFlagFocus`), which it must not answer by moving again. Only ever a
  // request for a recording that HAS flags: `flagFocus` outlives a closed
  // project, and importing one of its recordings again as an ordinary file
  // must not open zoomed on the old flag (and select and persist a beat).
  let focusRequest = $derived(
    flags.length > 0 && flagFocus.path === path && flagFocus.ts !== null
      ? { ts: flagFocus.ts, seq: flagFocus.seq }
      : null,
  )

  // Every flagged beat's timestamp for the whole file — what EcgGraph's
  // beat-of-interest navigation steps through, and the count its legend
  // shows. Refreshed from the backend (rather than derived from the graph's
  // own viewport-scoped beat fetch) after anything that can change which
  // beats are flagged: detection running, an arrhythmia re-run, or a
  // confirm/reject/reassign.
  let beatsOfInterest: number[] = $state([])
  // Typical RR interval (seconds) from the same response; sizes the graph's
  // focus view around a beat of interest.
  let typicalRr: number | null = $state(null)
  // Every flagged beat (decided Not arrhythmia included) with its marker
  // category and review status, and the whole recording's beats counted by
  // both: the legend filters and counts, the review bar and the Beat tab's
  // progress go by these. Undefined until read (or from an older backend).
  let flaggedBeats: FlaggedBeat[] | undefined = $state.raw(undefined)
  let beatCounts: BeatCounts | undefined = $state.raw(undefined)
  // Reads overlap (a decision, then a "looked at" mark a moment later): only
  // the newest one's answer is shown.
  let beatsOfInterestSeq = 0
  // Guards the automatic on-load arrhythmia run so it happens once per
  // channel, not on every reactive re-run.
  let autoArrhythmiaChannel: string | null = null
  let autoArrhythmiaRunning: boolean = $state(false)
  // The channel whose saved review was taken from a report (set by hydration):
  // its flags are the report's, so the automatic run leaves them alone.
  let reportReviewChannel: string | null = null
  // Arrhythmia methods that have produced results for the ACTIVE channel,
  // shown as green "done" buttons in ArrhythmiaControls. Held in a session
  // store (not here) because this component is remounted per file, and the
  // buttons should still be green when the technician comes back to a file.
  // Cleared when the results stop being valid: a channel switch, a beat
  // re-detection (which replaces the beats and, with them, every flag), or
  // discarding the saved review. A reopened session's saved flags don't say
  // which method made them, so those start empty rather than guessing.
  let arrhythmiaDone = $derived(getArrhythmiaRuns(path, activeChannel))
  // The automatic run is a multi-step chain (check → detect → persist →
  // refresh) that can outlive the component if the technician navigates away
  // mid-run. Checked at every await boundary so an unmounted workspace stops
  // issuing requests and stops writing to state instead of running to
  // completion against a screen nobody is looking at.
  let destroyed = false
  onMount(() => () => {
    destroyed = true
    // An unsaved "uncertain" mark has nowhere left to go.
    clearPendingUncertain(path)
    // Report work is the store's (it lands in this recording's slot whenever
    // it finishes); what must stop here is this screen reacting to it.
    if (reportSyncTimer !== null) clearTimeout(reportSyncTimer)
    reportSyncTimer = null
    if (rangeNoticeTimer !== undefined) clearTimeout(rangeNoticeTimer)
    if (dropMessageTimer !== null) clearTimeout(dropMessageTimer)
    dropMessageTimer = null
  })

  // Resolves to whether the backend actually has beats for this file. An
  // error means beat detection hasn't run yet, which is NOT the same as
  // "has beats, none flagged" — only the latter is worth auto-running
  // arrhythmia detection for.
  // `flagged` counts every flagged beat, those decided Not arrhythmia too: a
  // recording whose flags were all decided away has still been through a run.
  interface BeatsOfInterestRead {
    state: 'has-beats' | 'no-beats'
    flagged: number
  }

  function flaggedBeatsFrom(result: BeatsOfInterestResult): FlaggedBeat[] | undefined {
    const ts = result.flagged_ts
    if (!ts) return undefined
    const categories = result.flagged_categories ?? []
    const review = result.flagged_review ?? []
    return ts.map((value, i) => ({
      ts: value,
      category: (categories[i] ?? 'other_arrhythmia') as DisplayCategory,
      status: (review[i] ?? 'unreviewed') as ReviewStatus,
    }))
  }

  async function refreshBeatsOfInterest(): Promise<BeatsOfInterestRead> {
    const seq = ++beatsOfInterestSeq
    const result = await getBeatsOfInterest(path)
    if (destroyed) return { state: 'no-beats', flagged: 0 }
    const ok = result.status === 'ok' && !result.error
    const read: BeatsOfInterestRead = ok
      ? { state: 'has-beats', flagged: result.flagged_ts?.length ?? result.ts?.length ?? 0 }
      : { state: 'no-beats', flagged: 0 }
    // A newer read is on its way and will show its own answer.
    if (seq !== beatsOfInterestSeq) return read
    if (!ok) {
      beatsOfInterest = []
      typicalRr = null
      flaggedBeats = undefined
      beatCounts = undefined
      return read
    }
    beatsOfInterest = result.ts ?? []
    typicalRr = result.typical_rr ?? null
    flaggedBeats = flaggedBeatsFrom(result)
    beatCounts = (result.counts as BeatCounts | undefined) ?? undefined
    return read
  }

  // Runs arrhythmia detection automatically once a channel's beats are
  // ready, so beats of interest are there to step through (N/P) as soon as
  // the file opens. Heuristic only: it's the fast,
  // rule-based method, and works on any recording. The shape-based
  // unsupervised method needs enough usable beat epochs to cluster, takes
  // longer, and stays a deliberate "Run unsupervised" click.
  async function autoRunArrhythmiaDetection(channel: string) {
    autoArrhythmiaRunning = true
    try {
      // The recording's own settings, when it has any (Graph & data panel).
      const result = await detectArrhythmias(path, channel, 'heuristic', arrhythmiaOverride(path))
      // A channel switch while this was in flight makes the result stale —
      // same channel-identity guard every other async operation here uses.
      // Checked before `destroyed` on purpose: this also holds for a
      // workspace that has since unmounted.
      if (channel !== activeChannel) return
      if (result.status !== 'ok' || result.error) return
      // The backend has these results whether or not the technician is still
      // on this file, so record that even if they navigated away mid-run.
      markArrhythmiaRan(path, channel, 'heuristic')
      if (destroyed) return
      await persistChannelData(channel)
      if (destroyed) return
      refreshGraphBeats()
      await refreshBeatsOfInterest()
    } finally {
      if (!destroyed && channel === activeChannel) autoArrhythmiaRunning = false
    }
  }

  // Drives the automatic run above. Waits for reopen-hydration to settle
  // (same gate as <EcgGraph>'s own mount) so it can't race the persisted
  // state check, and skips a channel whose beats are ALREADY flagged — a
  // reopened session has its arrhythmia results in SQLite and re-running
  // would be wasted work over data the backend already has.
  $effect(() => {
    if (!hydrationChecked) return
    const channel = activeChannel
    // A graph remounted on the same channel ("Start fresh") is a new start too.
    void graphEpoch
    if (!channel || autoArrhythmiaChannel === channel) return
    autoArrhythmiaChannel = channel

    void (async () => {
      const read = await refreshBeatsOfInterest()
      if (destroyed || channel !== activeChannel) return
      // Also skipped when this session already ran it for this file (a
      // clean recording legitimately has nothing flagged afterwards, and
      // coming back to it shouldn't repeat the run).
      if (
        read.state === 'has-beats' &&
        read.flagged === 0 &&
        channel !== reportReviewChannel &&
        !getArrhythmiaRuns(path, channel).includes('heuristic')
      ) {
        await autoRunArrhythmiaDetection(channel)
      }
    })()
  })

  // The same shared registry row Sidebar renders (see fileRegistry.svelte.ts)
  // — read directly here rather than threaded down as a prop, matching the
  // pattern already used elsewhere for shared session state. A folder
  // import's background auto-run detection (importQueue.svelte.ts) can
  // still be queued, or actively running, by the time a technician opens
  // this file from the sidebar — without watching this row, ReviewWorkspace
  // had no idea and just showed a blank detection summary and empty
  // markers until the technician happened to change channels or click
  // Re-run detection.
  let fileRow = $derived(fileRegistry.find((row) => row.path === path))
  // The channel (its own name) whose rename dialog is open, or null.
  let renamingChannel: string | null = $state(null)
  // The selected channel's display name, and whether it differs from its own.
  let selectedLabel = $derived(channelLabel(fileRow, selectedChannel))
  let renamed = $derived(selectedLabel !== selectedChannel)

  // Reflects the shared registry row's own queued/detecting/detected/error
  // status into the toolbar's detection summary — but ONLY into `detection`
  // fields, never touching `activeChannel`: the backend's beat_cache[path]
  // for the default channel is what the worker in importQueue.svelte.ts is
  // actually populating, and `activeChannel` already starts at
  // `defaultChannel` (see its own declaration above), so no channel
  // advance is needed here the way `handleChannelChange` needs one.
  //
  // Only fires again when `fileRow.status` itself actually CHANGES value —
  // a later manual channel switch or Re-run detection click updates
  // `detection` through their own paths without touching `fileRow.status`
  // at all, so this never clobbers either of those afterward.
  //
  // The run when this workspace mounts is told apart from the later ones: a
  // recording opened with its beats already detected has nothing new for the
  // report to be re-matched against (the report is loaded after this point, so
  // it sees these very beats), while detection finishing under an open
  // workspace does.
  let fileStatusSeen = false
  $effect(() => {
    const status = fileRow?.status
    const mounting = !fileStatusSeen
    fileStatusSeen = true
    if (status === 'queued' || status === 'detecting') {
      detection = { status: 'pending', count: null, meanHr: null, duration: null, error: null }
    } else if (status === 'detected' && fileRow) {
      detection = {
        status: 'ok',
        count: fileRow.beatCount,
        meanHr: fileRow.meanHr,
        duration: null,
        error: null,
      }
      // The backend's beat_cache[path] just gained real beats — EcgGraph
      // may already be mounted (and showing an empty markers window) if
      // the technician opened this file before detection finished.
      //
      // Deferred one microtask rather than called synchronously here: doing
      // it inline reliably threw Svelte's `effect_update_depth_exceeded` in
      // this exact chain (this effect → `refreshGraphBeats` bumping
      // `beatsRefreshToken` → EcgGraph's own `$effect` on that prop →
      // `refreshBeatsOnly` → `chart.setData`) — every step reads state this
      // effect doesn't, so nothing here is a genuine circular dependency,
      // but Svelte's depth guard still counted the whole synchronous chain
      // against this effect's own budget. A microtask breaks the chain into
      // two independent flushes with no user-visible delay.
      queueMicrotask(() => refreshGraphBeats(!mounting))
    } else if (status === 'detection-error' && fileRow) {
      detection = { status: 'error', count: null, meanHr: null, duration: null, error: fileRow.error }
    }
  })

  // Set when mount-time hydration found prior work for this file, so the
  // banner can say what was brought back. `null` = started fresh.
  // Bumped to remount the graph on the same channel (after "Start fresh"):
  // see handleStartFresh.
  let graphEpoch: number = $state(0)

  let discarding: boolean = $state(false)

  // Replacing while beats are being detected would race the detection
  // writing its own beats (the backend discards such a result, but the
  // technician would only see the detection fail).
  // Likewise an arrhythmia run or a save of the beats still on its way: it
  // would land on top of the replaced review.
  let replaceBlockedReason = $derived(
    detection.status === 'pending' || fileRow?.status === 'queued' || fileRow?.status === 'detecting'
      ? 'Beat detection is still running for this recording. You can replace the review once it has finished.'
      : autoArrhythmiaRunning || persistPending
        ? 'The review is still being saved. You can replace it in a moment.'
        : discarding
          ? 'The saved review is being discarded ("Start fresh"). Try again in a moment.'
          : null,
  )

  // Throws away the restored session and re-detects from scratch — the
  // escape hatch for "this saved review is wrong, start over".
  async function handleStartFresh() {
    // It drops the open beat along with the rest of the saved review.
    if (hasPendingUncertain() && !(await guardBeatChange())) return
    discarding = true
    try {
      const result = await discardFileState(path)
      if (destroyed) return
      if (result.status !== 'ok' || result.error) {
        persistError = result.error ?? 'Could not discard the saved review'
        return
      }
      rememberVersion(result.version)
      saveNotice = result.version
        ? { kind: 'fresh', previousChannel: null, carried: 0, dropped: 0, version: result.version, earlier: null }
        : null
      forgetReportSource()
      selectedBeat = null
      beatsOfInterest = []
      typicalRr = null
      flaggedBeats = undefined
      beatCounts = undefined
      lastPersistedChannel = null
      // The saved bad-data marks are gone with the rest (including any a
      // report brought in when it replaced the review).
      initialBadDataMarks = []
      // So are the periods of arrhythmia.
      arrhythmiaRanges = []
      closeRangeEditor()
      periodPick = null
      clearArrhythmiaRuns(path)
      // Let the automatic on-load run fire again for this channel now that
      // there is nothing persisted to inherit (a report's flags included).
      autoArrhythmiaChannel = null
      reportReviewChannel = null
      await handleChannelChange()
      if (destroyed) return
      // The graph seeds its bad-data marks once, on mount, and is remounted
      // only when the channel CHANGES: re-detecting the same channel left the
      // discarded marks (and beats) on screen until the file was reopened.
      // A fresh mount reads the new beats and no marks; the bump also lets
      // the automatic arrhythmia run (keyed on the same counter) fire again.
      graphEpoch += 1
    } finally {
      if (!destroyed) discarding = false
    }
  }

  // F5's report export. See `ReportState`'s own declaration above for the
  // state shape.
  let report: ReportState = $state({ status: 'idle', outputPath: null, error: null })

  // Opens Electron's native directory picker (F1's IPC bridge,
  // `window.api.pickOutputDirectory`) and, unless the technician cancels it
  // (a `null` resolution — a deliberate no-op, not an error condition), asks
  // the backend to write the report there via `POST /files/report`
  // (`generateReport`). `window.api` itself is optional (see
  // `electron.d.ts`) for the same reason `HealthStatus`/`ImportScreen`
  // already guard every `window.api` call — the web build has no Electron
  // bridge at all — so a missing bridge is treated identically to a
  // cancellation rather than thrown.
  async function handleGenerateReport() {
    // A native Save As dialog (not just a directory picker) — the
    // technician chooses BOTH the destination folder and the filename,
    // pre-filled with a sensible default derived from the source file.
    const sourceName = path.split(/[\\/]/).pop() ?? 'report'
    const defaultFileName = `${sourceName.replace(/\.[^./\\]+$/, '')}-report.xlsx`
    const outputPath = await window.api?.pickReportSavePath(defaultFileName)
    if (!outputPath) return // canceled, or no Electron bridge present

    report = { status: 'generating', outputPath: null, error: null }
    const result = await generateReport(path, outputPath)
    if (result.status === 'ok' && !result.error && result.output_path) {
      report = { status: 'ok', outputPath: result.output_path, error: null }
    } else {
      report = { status: 'error', outputPath: null, error: result.error ?? 'Failed to generate report' }
    }
  }

  // F5 reopen hydration: checks whether this file already has a persisted
  // review in progress, once, when the workspace first mounts (see
  // `HealthStatus.svelte` for this codebase's existing
  // `onMount(async () => {...})` idiom for one-time-on-mount async work).
  //
  // A found record means Task 1's backend restore (`df02d2c`) has already
  // rebuilt `beat_cache[path]` for `channel` — so this deliberately skips
  // the `detectBeats`-then-advance dance `handleChannelChange` uses for a
  // fresh channel switch (see its own comment) and sets `selectedChannel`/
  // `activeChannel` directly: re-running detection here would be redundant
  // work against data the backend already has ready.
  //
  // `lastPersistedChannel` is also seeded to the persisted channel — it
  // already reflects the backend's persisted `beats` rows for this
  // (path, channel) pair (that's exactly what made it "found"), so the
  // first beat selection on this channel this session shouldn't re-fire a
  // wasted `POST /files/beats` via `ensureChannelPersisted`.
  //
  // `found === false` (a brand-new file) or any failure of the state check
  // itself (network error, non-2xx — `getFileState`/`apiGet` never throws,
  // converting either into `{status: 'error', ...}`, whose `found` is
  // simply absent/falsy here) both fall through unchanged: `selectedChannel`/
  // `activeChannel` stay at `defaultChannel`, `initialBadDataMarks` stays
  // `[]`, and `lastPersistedChannel` stays `null` — exactly today's
  // pre-F5 behavior. A state-check failure must never be worse than
  // starting fresh.
  onMount(async () => {
    try {
      const result = await getFileState(path)
      if (result.status === 'ok') {
        undoState = { undo: result.undo ?? null, redo: result.redo ?? null }
        undoStale = false
      }
      if (result.found && result.channel) {
        selectedChannel = result.channel
        activeChannel = result.channel
        initialBadDataMarks = result.bad_data_marks ?? []
        arrhythmiaRanges = sortRanges(result.arrhythmia_ranges ?? [])
        lastPersistedChannel = result.channel
        const beats = result.beats ?? []
        // The saved review was detected with these: when they differ from the
        // defaults they become the recording's own, so running detection again
        // repeats them (Graph & data shows and resets them).
        if (result.beat_settings || result.arrhythmia_settings) {
          savedSettings = { beat: result.beat_settings, arrhythmia: result.arrhythmia_settings }
          settingsSeed = seedRecordingSettings()
        }
        reviewSource = {
          sourceReport: result.source_report ?? null,
          sourceReportAt: result.source_report_at ?? null,
          versions: result.versions ?? [],
        }
        // A review taken from a report carries the report's arrhythmia flags:
        // the automatic heuristic run must not overwrite them with ours.
        if (result.source_report) reportReviewChannel = result.channel
        // The sidebar row was filled in by detection at import; what the
        // recording has is the saved review.
        if (fileRow && fileRow.status === 'detected' && beats.length > 0 && fileRow.beatCount !== beats.length) {
          fileRow.beatCount = beats.length
          fileRow.meanHr = beats.reduce((sum, beat) => sum + beat.hr, 0) / beats.length
        }
      } else if (result.status === 'ok') {
        // Nothing saved for the file as it is now. Versions may still be
        // kept (Start fresh), and a review of an earlier version of the file
        // is offered rather than lost from sight.
        reviewSource = {
          sourceReport: null,
          sourceReportAt: null,
          versions: result.versions ?? [],
        }
        previousVersion = result.previous_version ?? null
        if (result.found) {
          // Marks and ranges saved before any of the recording's beats were
          // (the saved review has no channel yet) are still the review's.
          initialBadDataMarks = result.bad_data_marks ?? []
          arrhythmiaRanges = sortRanges(result.arrhythmia_ranges ?? [])
        }
      }
    } finally {
      // Every exit path — found, not-found, or an error/rejection getFileState
      // itself never actually produces (see its own "never throws" comment)
      // but this stays defensive about regardless — lands here. See
      // `hydrationChecked`'s own declaration above for what this unblocks.
      hydrationChecked = true
      // The report is looked for only now: matching it against our beats
      // needs the backend to have restored them, which the state check above did.
      void initReportLabels()
    }
  })

  // Whenever `activeChannel` actually advances (see its declaration above),
  // any selection/persist state from the previous channel is stale and must
  // be cleared — `selected-beat-panel` is a SIBLING of the `{#key
  // activeChannel}`-keyed <EcgGraph>, not nested inside it, so switching
  // channels does not otherwise remount/reset it. Without this, switching
  // channels via the <select> (with no new beat click yet) would leave
  // `BeatCategoryPanel` mounted showing the previous channel's beat as if it
  // belonged to the new one. `lastPersistedChannel` is deliberately NOT
  // reset here — it tracks backend truth (which channel, if any, is
  // actually persisted), independent of what's currently selected in the UI.
  $effect(() => {
    activeChannel
    selectedBeat = null
    reportFocusTs = null
    persistPending = false
    persistError = null
  })

  // Shared by both `ensureChannelPersisted` (below — skips the call
  // entirely if `channel` was already the last-persisted one) and
  // `handleArrhythmiaComplete` (below — deliberately calls this
  // unconditionally, bypassing that skip, since a successful arrhythmia
  // rerun changes `beat_cache[path]` even for a channel that was already
  // persisted earlier this session). Both call sites share the SAME
  // `persistRequestId` counter, so a stale response from either one can't
  // clobber a newer persist's result regardless of which call site issued
  // it — mirroring the pre-existing out-of-order-response guard this
  // function's body already implemented before being pulled out here.
  async function persistChannelData(channel: string) {
    const requestId = ++persistRequestId
    persistPending = true
    persistError = null
    const run = persistQueue.then(() => persistBeats(path, channel))
    persistQueue = run.catch(() => undefined)
    const result = await run
    if (requestId !== persistRequestId) return // superseded by a newer persist call

    persistPending = false

    if (result.status === 'ok' && !result.error) {
      lastPersistedChannel = channel
      rememberVersion(result.version)
      if (result.previous_channel) {
        // Switching back to a channel reviewed before: its review is in a
        // version, offered here rather than left to be found.
        const earlier =
          reviewSource.versions.find(
            (item) => item.channel === channel && item.id !== result.version?.id && item.decided + item.bad_data_marks > 0,
          ) ?? null
        if (result.version || earlier) {
          saveNotice = {
            kind: 'channel',
            previousChannel: result.previous_channel,
            carried: 0,
            dropped: result.review_dropped ?? 0,
            version: result.version ?? null,
            earlier,
          }
        }
      } else if ((result.review_dropped ?? 0) > 0) {
        saveNotice = {
          kind: 'dropped',
          previousChannel: null,
          carried: result.review_carried ?? 0,
          dropped: result.review_dropped ?? 0,
          version: result.version ?? null,
          earlier: null,
        }
      }
    } else {
      persistError = result.error ?? 'Failed to prepare review data'
    }
  }

  async function ensureChannelPersisted(channel: string) {
    if (lastPersistedChannel === channel) return
    await persistChannelData(channel)
  }

  function handleBeatSelect(beat: WindowBeat) {
    // Choosing another beat ends "keep this one unreviewed" (see below).
    if (beat.ts !== keepUnreviewedTs) keepUnreviewedTs = null
    // The side panel goes back to the beat: a period being edited closes.
    closeRangeEditor()
    selectedBeat = beat
    reportFocusTs = null
    selectionPersisted = lastPersistedChannel !== activeChannel ? ensureChannelPersisted(activeChannel) : Promise.resolve()
  }

  // ---- Periods of arrhythmia -------------------------------------------------

  // Times as the graph shows them (Settings › Appearance › Time format).
  let timeStyle: TimeStyle = $derived(resolveTimeStyle(graphPrefs.timeFormat, detection.duration))

  function closeRangeEditor() {
    selectedRangeId = null
    rangeError = null
  }

  function showRangeNotice(text: string, undo?: () => void) {
    rangeNotice = { text, undo }
    if (rangeNoticeTimer !== undefined) clearTimeout(rangeNoticeTimer)
    rangeNoticeTimer = setTimeout(() => {
      rangeNoticeTimer = undefined
      if (!destroyed) rangeNotice = null
    }, 8000)
  }

  function handleRangeSelect(id: number | null) {
    rangeError = null
    if (id === null) {
      closeRangeEditor()
      return
    }
    periodPick = null
    selectedRangeId = id
    openPanel('beat')
  }

  function openRange(range: ArrhythmiaRange) {
    handleRangeSelect(range.id)
    graph?.showRange(range.start, range.stop)
  }

  function replaceRange(updated: ArrhythmiaRange) {
    arrhythmiaRanges = sortRanges(arrhythmiaRanges.map((r) => (r.id === updated.id ? updated : r)))
  }

  // Ticking Period arrhythmia on the selected beat: the graph asks for the
  // period around it (`savePickedPeriod` once picked).
  function startPeriodPick() {
    const beat = selectedBeat
    if (!beat) return
    closeRangeEditor()
    periodPick = { ts: beat.ts }
  }

  function cancelPeriodPick() {
    periodPick = null
  }

  // The period picked around the beat, saved at once with the beat's
  // categories (Edit opens it to change them, mark it Unsure or add a note).
  async function savePickedPeriod(span: { start: number; stop: number }) {
    const pick = periodPick
    periodPick = null
    if (!pick) return
    const beat = selectedBeat?.ts === pick.ts ? selectedBeat : null
    const flagged = beat ? REASSIGNABLE_CATEGORIES.filter((cat) => beat[cat] === true) : []
    periodSavingTs = pick.ts
    try {
      const result = await addArrhythmiaRange(path, span.start, span.stop, {
        categories: flagged.length > 0 ? flagged : ['other_arrhythmia'],
        uncertain: false,
        note: null,
      })
      if (destroyed) return
      if (result.status !== 'ok' || !result.range || result.error) {
        showRangeNotice(`Could not save the period: ${result.error ?? 'unknown error'}`)
        return
      }
      const saved = result.range
      arrhythmiaRanges = sortRanges([...arrhythmiaRanges, saved])
      showRangeNotice(
        `Period arrhythmia saved: ${formatTime(saved.start, timeStyle, 2)} – ${formatTime(saved.stop, timeStyle, 2)}`,
        () => void deleteRanges([saved.id]),
      )
    } finally {
      if (!destroyed) periodSavingTs = null
    }
  }

  async function saveRange(fields: ArrhythmiaRangeFields) {
    const range = selectedRange
    if (rangeBusy || !range) return
    rangeBusy = true
    rangeError = null
    try {
      const result = await updateArrhythmiaRange(path, range.id, fields)
      if (destroyed) return
      if (result.status !== 'ok' || !result.range || result.error) {
        rangeError = result.error ?? 'Could not save the period'
        return
      }
      replaceRange(result.range)
      showRangeNotice('Period arrhythmia saved')
    } finally {
      if (!destroyed) rangeBusy = false
    }
  }

  // An edge of the selected period was dragged onto another beat.
  async function resizeRange(id: number, start: number, stop: number) {
    rangeError = null
    const result = await updateArrhythmiaRange(path, id, { start, stop })
    if (destroyed) return
    if (result.status !== 'ok' || !result.range || result.error) {
      rangeError = result.error ?? 'Could not move the period'
      return
    }
    replaceRange(result.range)
  }

  // Deletes periods (the one open, or those a beat lies in when Period
  // arrhythmia is unticked), with Undo.
  async function deleteRanges(ids: number[]) {
    const ranges = arrhythmiaRanges.filter((r) => ids.includes(r.id))
    if (ranges.length === 0 || rangeBusy) return
    rangeBusy = true
    rangeError = null
    try {
      const gone: ArrhythmiaRange[] = []
      let failure: string | null = null
      for (const range of ranges) {
        const result = await deleteArrhythmiaRange(path, range.id)
        if (destroyed) return
        if (result.status !== 'ok' || result.error) {
          failure = result.error ?? 'Could not delete the period'
          break
        }
        gone.push(range)
      }
      if (gone.length > 0) {
        const goneIds = new Set(gone.map((r) => r.id))
        arrhythmiaRanges = arrhythmiaRanges.filter((r) => !goneIds.has(r.id))
        if (selectedRangeId !== null && goneIds.has(selectedRangeId)) closeRangeEditor()
      }
      const undo = gone.length > 0 ? () => void restoreRanges(gone) : undefined
      if (failure) {
        if (rangeEditing) rangeError = failure
        else showRangeNotice(failure, undo)
      } else {
        showRangeNotice(gone.length === 1 ? 'Period arrhythmia deleted' : `${gone.length} periods deleted`, undo)
      }
    } finally {
      if (!destroyed) rangeBusy = false
    }
  }

  // Undo of a deletion: the same periods again (dated now, as new ones).
  async function restoreRanges(ranges: ArrhythmiaRange[]) {
    rangeNotice = null
    const back: ArrhythmiaRange[] = []
    let failure: string | null = null
    for (const range of ranges) {
      const result = await addArrhythmiaRange(path, range.start, range.stop, {
        categories: range.categories,
        uncertain: range.uncertain,
        note: range.note,
      })
      if (destroyed) return
      if (result.status !== 'ok' || !result.range || result.error) {
        failure = result.error ?? 'unknown error'
        break
      }
      back.push(result.range)
    }
    if (back.length > 0) arrhythmiaRanges = sortRanges([...arrhythmiaRanges, ...back])
    showRangeNotice(
      failure
        ? `Could not bring the period back: ${failure}`
        : back.length === 1
          ? 'Period arrhythmia restored'
          : `${back.length} periods restored`,
    )
  }

  // How many beats a period holds, from the saved beats of the whole file
  // (`flaggedBeats` only has the flagged ones): asked of the graph, which
  // holds what is on screen; null when that does not cover it.
  function rangeBeats(span: { start: number; stop: number }): number | null {
    return graph?.beatsIn(span.start, span.stop) ?? null
  }

  // ---- Marking beats reviewed ---------------------------------------------
  // A beat counts as reviewed (looked at, no decision yet) once it has been
  // looked at: selected for the delay set in Settings (3 s by default) without
  // moving on, or acted on (a flag removed, Unsure ticked; a decision marks it
  // anyway). Clicking quickly through beats leaves them unreviewed.

  // Settles once the selected beat's channel is saved: the review actions
  // need the beats in the database.
  let selectionPersisted: Promise<unknown> = Promise.resolve()

  // The beat the technician has just marked unreviewed: looking at it longer
  // must not undo that. Cleared when another beat is selected.
  let keepUnreviewedTs: number | null = $state(null)

  function isUnreviewed(beat: WindowBeat | null): boolean {
    return !!beat && (!beat.review_state || beat.review_state === 'unreviewed')
  }

  // The selected beat's ts while it is waiting to count as looked at. A
  // number, so the timer below restarts only when the beat itself changes
  // (not when the same beat's details are refreshed or it is clicked again).
  let seenCandidate: number | null = $derived.by(() => {
    const beat: WindowBeat | null = selectedBeat
    return beat && isUnreviewed(beat) && beat.ts !== keepUnreviewedTs ? beat.ts : null
  })

  $effect(() => {
    const ts = seenCandidate
    if (ts === null) return
    const channel = untrack(() => activeChannel)
    // Changing the delay in Settings while a beat is selected restarts its wait.
    const delayMs = reviewPrefs.seenAfterSeconds * 1000
    const timer = setTimeout(() => void markSeenWhenSaved(ts, channel), delayMs)
    return () => clearTimeout(timer)
  })

  function markSeenWhenSaved(ts: number, channel: string): Promise<void> {
    return selectionPersisted.then(() => markSeen(ts, channel))
  }

  // An action on the selected beat that leaves it unreviewed (removing a
  // flag, ticking Unsure before deciding) still means it was looked at.
  function handleBeatTouched() {
    if (selectedBeat && isUnreviewed(selectedBeat)) void markSeenWhenSaved(selectedBeat.ts, activeChannel)
  }

  // Marks the beat reviewed, if it is still the selected one and still
  // unreviewed. A decision made meanwhile wins: the answer only lands while
  // that is still so.
  async function markSeen(ts: number, channel: string) {
    if (destroyed || channel !== activeChannel || lastPersistedChannel !== channel) return
    if (selectedBeat?.ts !== ts || (selectedBeat.review_state && selectedBeat.review_state !== 'unreviewed')) return
    const result = await updateBeatCategory(path, ts, 'seen')
    if (destroyed || result.status !== 'ok' || result.error) return
    if (selectedBeat?.ts === ts && (!selectedBeat.review_state || selectedBeat.review_state === 'unreviewed')) {
      selectedBeat = { ...selectedBeat, review_state: result.review_state ?? 'reviewed' }
    }
    // Only the marker fills in: the comparison with a loaded report is about
    // decisions, which did not change.
    if (channel === activeChannel) {
      refreshGraphBeats(false)
      // The legend's counts and the review bar's statuses did change.
      void refreshBeatsOfInterest()
    }
  }

  // A deleted beat is gone from beat_cache and SQLite alike, so the
  // selection it backed is stale and the graph/navigation both need to
  // re-read rather than patch around it.
  function handleBeatDeleted() {
    clearPendingUncertain(path)
    selectedBeat = null
    refreshGraphBeats()
    void refreshBeatsOfInterest()
  }

  function handleCategoryUpdated(result: CategoryUpdateResult) {
    // BeatCategoryPanel already reflects the new review_state/
    // reassigned_category in its own local state (see that component) —
    // nothing further to do here for that. But a successful confirm/reject/
    // reassign also means the backend's `beat_cache[path]` is now in sync
    // (Task 1, `df02d2c`'s reopen/mutation sync) — so refresh EcgGraph's
    // beat markers via the same `beatsRefreshToken` mechanism
    // ArrhythmiaControls' `onComplete` already uses (reusing that one path
    // rather than building a second beats-refresh mechanism). This closes
    // F4's Important finding #2: previously the graph's marker for this
    // beat stayed stuck at its pre-review state until a full channel
    // switch remounted EcgGraph. A failed/unchanged result must not
    // trigger a refetch against data that hasn't actually changed.
    //
    // Deliberately does NOT also call `persistChannelData` (unlike
    // `handleArrhythmiaComplete` below): `PATCH /files/beats/category`
    // already writes this one beat's review state directly to SQLite
    // (`db.update_beat_category`), so a wholesale `POST /files/beats`
    // re-persist here would be redundant — Part 1's replace_beats fix
    // makes it *safe* to call again, not *useful* to call again on this
    // path.
    if (result.status === 'ok' && !result.error) {
      if (selectedBeat && result.ts === selectedBeat.ts) {
        const wasUnreviewed = isUnreviewed(selectedBeat)
        if (result.review_state === 'unreviewed') {
          // Unreviewed before and after: an action that doesn't decide (a
          // flag removed) — the beat was looked at. Reviewed before: the
          // technician marked it unreviewed, and it stays so while selected.
          if (wasUnreviewed) void markSeenWhenSaved(result.ts, activeChannel)
          else keepUnreviewedTs = result.ts
        }
      }
      // The beat panel is mounted afresh when it moves between the side panel
      // and the focus overlay, and starts from the beat it is handed — which is
      // the one fetched when it was selected. Keep that current with what was
      // just saved (decision and uncertain mark).
      if (selectedBeat && result.ts === selectedBeat.ts) {
        // The categories too, when the answer has them, so the panel shows
        // them again after moving between the side panel and the overlay.
        const saved = result.categories
        selectedBeat = {
          ...selectedBeat,
          review_state: result.review_state ?? selectedBeat.review_state,
          reassigned_category: result.reassigned_category,
          uncertain: result.uncertain ?? selectedBeat.uncertain,
          ...(saved
            ? {
                ...Object.fromEntries(REASSIGNABLE_CATEGORIES.map((cat) => [cat, saved.includes(cat)])),
                any_arrhythmia: saved.length > 0,
              }
            : {}),
        }
      }
      refreshGraphBeats()
      // A rejected beat drops out of the beat-of-interest navigation, and
      // confirming, reassigning or taking a decision off can change the set
      // too. Re-read rather than trying to patch the list locally.
      void refreshBeatsOfInterest()
    }
  }

  // Passed as `ArrhythmiaControls`' `onComplete` prop — DISTINCT from
  // `handleCategoryUpdated` above. A successful arrhythmia rerun (`POST
  // /arrhythmia/detect`) only updates the in-memory `beat_cache[path]` on
  // the backend; unlike a category action, nothing else writes that result
  // to SQLite. Without this, a rerun after some beats were already
  // reviewed would leave the *displayed* graph correct (via
  // `refreshGraphBeats` below) while the *persisted* (and therefore
  // reported/exported) data silently went stale — reproducible via: select
  // a beat (persists channel) → confirm/reject it → rerun arrhythmia →
  // generate report → the .xlsx reflects the pre-rerun detection.
  //
  // Calls `persistChannelData` directly (not `ensureChannelPersisted`):
  // this channel may already be `lastPersistedChannel` from an earlier beat
  // selection, but the underlying `beat_cache[path]` just changed, so the
  // persist must happen again regardless — `ensureChannelPersisted`'s
  // skip-if-already-persisted guard exists for a different reason (avoiding
  // a redundant persist on a second beat *selection* for the same,
  // unchanged, channel) and would wrongly suppress this one. This is safe
  // to call repeatedly now (Part 1's `replace_beats` fix in `backend/db.py`
  // preserves any beat's prior `review_state`/`reassigned_category` across
  // a re-persist), so it does not undo any confirm/reject/reassign already
  // applied on this channel.
  async function handleArrhythmiaComplete(method: ArrhythmiaMethod) {
    markArrhythmiaRan(path, activeChannel, method)
    refreshGraphBeats()
    await refreshBeatsOfInterest()
    await persistChannelData(activeChannel)
  }

  // The <select>'s own change. Switching channel drops the open beat, so a
  // pending "uncertain" mark has to be dealt with first; if the technician
  // stays, the select goes back to the channel still on screen.
  async function handleChannelSelectChange() {
    const target = selectedChannel
    if (hasPendingUncertain() && !(await guardBeatChange())) {
      selectedChannel = activeChannel
      return
    }
    // Each channel has its own review: one with reviewed beats on another
    // channel than this is replaced (kept in version history), so ask first. The
    // select shows the channel on screen until the answer.
    const saved = await savedReview()
    if (destroyed) return
    if (saved && saved.channel && saved.channel !== target && saved.reviewed > 0) {
      selectedChannel = activeChannel
      pendingConfirm = { kind: 'channel', saved, toChannel: target }
      return
    }
    await handleChannelChange()
  }

  async function handleChannelChange() {
    const channel = selectedChannel
    const requestId = ++detectionRequestId

    detection = { status: 'pending', count: null, meanHr: null, duration: null, error: null }

    // The settings the saved review was detected with may still be on their way.
    if (settingsSeed) await settingsSeed
    const result = await detectBeats(path, channel, beatOverride(path))
    if (requestId !== detectionRequestId) return // superseded by a newer channel switch

    if (result.status === 'ok' && !result.error) {
      detection = {
        status: 'ok',
        count: result.count,
        meanHr: result.mean_hr,
        duration: result.duration,
        error: null,
      }
      // Only now — with `beat_cache[path]` on the backend guaranteed to
      // reflect this channel's detection — advance the channel EcgGraph is
      // keyed/mounted against.
      activeChannel = channel
      clearArrhythmiaRuns(path)
      // Freshly detected beats carry no report flags, on any channel.
      forgetReportSource()
      // A different channel is a different set of beats for the report to match.
      scheduleReportSync()
      // Remember this channel choice for next time this file is reopened
      // (F5's `GET /files/state` hydration above reads it back). Deliberately
      // fire-and-forget: `putChannel`/`apiPost` never throws (see http.ts),
      // and even if it failed, that must never roll back the channel switch
      // that has already succeeded above — it's a nice-to-have next to
      // detection actually working, not a blocking precondition.
      void putChannel(path, channel)
    } else {
      detection = {
        status: 'error',
        count: null,
        meanHr: null,
        duration: null,
        error: result.error,
      }
      // `activeChannel` deliberately does not advance: the graph keeps
      // showing the last-known-good channel's data rather than switching to
      // one detection just failed for.
    }
  }

  // Re-runs beat detection for the currently active channel on demand —
  // e.g. after changing Settings' beat-detection parameters, or just to
  // confirm a result — distinct from `handleChannelChange` above, which
  // only fires on an actual <select> change. Always targets `activeChannel`
  // itself, whatever the <select> currently shows.
  //
  // Mirrors `handleArrhythmiaComplete`'s pattern above: a fresh detection
  // only updates the backend's in-memory `beat_cache[path]`, so the
  // graph's markers (`refreshGraphBeats`) and any already-persisted review
  // state (`persistChannelData`) both need an explicit refresh afterward.
  // And since `activeChannel` isn't actually changing VALUE here, the
  // `$effect` above that normally clears `selectedBeat` on a channel
  // switch won't fire for this — done by hand instead, since a beat
  // selected against the OLD detection result may not even exist in the
  // new one.
  async function handleRerunDetection() {
    // The open beat may not survive the new detection.
    if (hasPendingUncertain() && !(await guardBeatChange())) return
    const channel = activeChannel
    const requestId = ++detectionRequestId

    detection = { status: 'pending', count: null, meanHr: null, duration: null, error: null }

    if (settingsSeed) await settingsSeed
    const result = await detectBeats(path, channel, beatOverride(path))
    if (requestId !== detectionRequestId) return // superseded by a channel switch started meanwhile

    if (result.status === 'ok' && !result.error) {
      detection = {
        status: 'ok',
        count: result.count,
        meanHr: result.mean_hr,
        duration: result.duration,
        error: null,
      }
      selectedBeat = null
      persistPending = false
      persistError = null
      clearArrhythmiaRuns(path)
      forgetReportSource()
      refreshGraphBeats()
      await persistChannelData(channel)
      if (destroyed || channel !== activeChannel) return
      // New beats have no arrhythmia flags yet, and the beats of interest
      // still pointed at the old ones: find them again, as when the file
      // opened (the heuristic run, if nothing is flagged). Decisions and the
      // categories of Arrhythmia beats were carried over by the save.
      const read = await refreshBeatsOfInterest()
      if (destroyed || channel !== activeChannel) return
      if (read.state === 'has-beats' && read.flagged === 0) await autoRunArrhythmiaDetection(channel)
    } else {
      detection = {
        status: 'error',
        count: null,
        meanHr: null,
        duration: null,
        error: result.error,
      }
    }
  }

  // ---- Status line --------------------------------------------------------
  // The recording at a glance (channel, beats, heart rate, flagged beats,
  // report, saved review) on one line above the graph. Each part opens the
  // Graph & data tab at the section that changes it.
  type DataSection = 'recording' | 'saved' | 'detection' | 'arrhythmia' | 'ranges' | 'report' | 'display'
  let dataPanelEl: HTMLDivElement | undefined = $state()
  // The section just opened from the status line, briefly highlighted.
  let flashSection: DataSection | null = $state(null)
  let flashTimer: ReturnType<typeof setTimeout> | null = null

  function openDataSection(section: DataSection) {
    openPanel('data')
    void tick().then(() => {
      if (destroyed) return
      const el = dataPanelEl?.querySelector<HTMLElement>(`[data-section="${section}"]`)
      el?.scrollIntoView?.({ block: 'nearest', behavior: 'smooth' })
      flashSection = section
      if (flashTimer !== null) clearTimeout(flashTimer)
      flashTimer = setTimeout(() => {
        flashTimer = null
        if (!destroyed) flashSection = null
      }, 1200)
    })
  }

  let beatsStatus = $derived(
    detection.status === 'pending'
      ? fileRow?.status === 'queued'
        ? 'Detection queued…'
        : 'Detecting beats…'
      : detection.status === 'ok'
        ? plural(detection.count ?? 0, 'beat')
        : detection.status === 'error'
          ? 'Detection failed'
          : 'No beats yet',
  )

  let flaggedStatus = $derived(
    autoArrhythmiaRunning ? 'Finding flagged beats…' : `${beatsOfInterest.length.toLocaleString()} flagged`,
  )

  // The recording's beats, and those looked at or decided, from the counts.
  let beatTotals: { total: number; reviewed: number } | null = $derived.by(() => {
    if (!beatCounts) return null
    let total = 0
    let reviewed = 0
    for (const row of Object.values(beatCounts)) {
      for (const [status, count] of Object.entries(row ?? {})) {
        total += count ?? 0
        if (status !== 'unreviewed') reviewed += count ?? 0
      }
    }
    return { total, reviewed }
  })

  let savedOnScreen = $derived(lastPersistedChannel !== null && lastPersistedChannel === activeChannel)

  let savedStatus: { text: string; tone: 'ok' | 'muted' | 'warn' } = $derived(
    persistPending
      ? { text: 'Saving…', tone: 'muted' }
      : persistError
        ? { text: 'Not saved', tone: 'warn' }
        : savedOnScreen
          ? { text: beatTotals ? `Saved · ${beatTotals.reviewed.toLocaleString()} reviewed` : 'Saved', tone: 'ok' }
          : { text: 'Nothing saved yet', tone: 'muted' },
  )

  // The Beat tab's progress through the flagged beats.
  let reviewProgress: { total: number; decided: number; looked: number } | null = $derived.by(() => {
    if (!flaggedBeats || flaggedBeats.length === 0) return null
    let decided = 0
    let looked = 0
    for (const beat of flaggedBeats) {
      if (beat.status === 'confirmed' || beat.status === 'rejected') decided += 1
      else if (beat.status === 'reviewed') looked += 1
    }
    return { total: flaggedBeats.length, decided, looked }
  })

  function percent(part: number, whole: number): string {
    return `${whole > 0 ? (100 * part) / whole : 0}%`
  }

  // The graph, for the Beat tab's "Start reviewing" (its Next).
  let graph: ReturnType<typeof EcgGraph> | undefined = $state()

  function startReviewing() {
    graph?.goToNextBeatOfInterest()
  }

  // ---- Undo / Redo (the action log, see lib/api/actions.ts) -------------------
  // Every review action is logged by the backend; Undo takes the latest back
  // (the automatic "looked at" mark is passed over), Redo brings it again. An
  // action that replaced the whole review (a report, a restore, Start fresh,
  // detection that dropped reviewed beats) is undone by restoring the version
  // kept before it, which is asked first.
  let undoState: { undo: ReviewAction | null; redo: ReviewAction | null } = $state({ undo: null, redo: null })
  let undoBusy: boolean = $state(false)
  let undoNotice: { text: string; error: boolean } | null = $state(null)
  let undoNoticeTimer: ReturnType<typeof setTimeout> | undefined
  let bulkUndo: { action: ReviewAction; version: ReviewVersionInfo } | null = $state(null)
  // Bumped when an undo or redo changed the selected beat or period: their
  // panels start again from what is saved now.
  let undoEpoch: number = $state(0)
  // Read with the saved review when the recording opens, and from every undo
  // or redo. Any other saved change makes it out of date (`undoStale`) until
  // it is read again, which happens when the buttons are pointed at or
  // focused: no request after every review action.
  let undoStale: boolean = $state(false)
  let reviewChanges = 0
  let undoStateRequest = 0

  $effect(() => {
    const current = path
    return onReviewChanged((paths) => {
      if (!paths.includes(current)) return
      reviewChanges += 1
      undoStale = true
    })
  })

  async function refreshUndoState() {
    const request = ++undoStateRequest
    const changes = reviewChanges
    const result = await getUndoState(path)
    if (destroyed || request !== undoStateRequest || result.status !== 'ok') return
    undoState = { undo: result.undo ?? null, redo: result.redo ?? null }
    // A change saved meanwhile may not be in what was read.
    if (changes === reviewChanges) undoStale = false
  }

  function refreshUndoIfStale() {
    if (undoStale) void refreshUndoState()
  }

  function showUndoNotice(text: string, error = false) {
    undoNotice = { text, error }
    if (undoNoticeTimer !== undefined) clearTimeout(undoNoticeTimer)
    undoNoticeTimer = setTimeout(() => {
      undoNoticeTimer = undefined
      if (!destroyed) undoNotice = null
    }, error ? 10000 : 5000)
  }

  function beatTime(ts: number): string {
    return formatTime(ts, timeStyle)
  }

  // A change was saved since the state was read: it can most likely be undone.
  let canUndo = $derived(!!undoState.undo || undoStale)
  let canRedo = $derived(!!undoState.redo)

  function undoTitle(redo: boolean): string {
    const keys = redo ? 'Ctrl+Shift+Z' : 'Ctrl+Z'
    if (undoStale) return `${redo ? 'Redo' : 'Undo'} (${keys})`
    const entry = redo ? undoState.redo : undoState.undo
    if (!entry) return `Nothing to ${redo ? 'redo' : 'undo'} (${keys})`
    return `${redo ? 'Redo' : 'Undo'}: ${describeAction(entry, beatTime)} (${keys})`
  }

  async function performUndo(redo: boolean) {
    if (undoBusy) return
    if (!undoStale && !(redo ? undoState.redo : undoState.undo)) {
      showUndoNotice(`Nothing to ${redo ? 'redo' : 'undo'}`)
      return
    }
    // The open beat's pending Unsure mark is not saved yet: settle it first.
    if (hasPendingUncertain() && !(await guardBeatChange())) return
    undoBusy = true
    try {
      const result = await (redo ? redoAction(path) : undoAction(path))
      if (destroyed) return
      if (result.status === 'needs_restore' && result.action && result.version) {
        bulkUndo = { action: result.action, version: result.version }
        return
      }
      if (result.status !== 'ok' || result.error) {
        showUndoNotice(result.error ?? `Could not ${redo ? 'redo' : 'undo'}.`, true)
        void refreshUndoState()
        return
      }
      undoState = { undo: result.undo ?? null, redo: result.redo ?? null }
      undoStale = false
      applyUndoResult(result)
      if (result.action) showUndoNotice(`${redo ? 'Redone' : 'Undone'}: ${describeAction(result.action, beatTime)}`)
    } finally {
      if (!destroyed) undoBusy = false
    }
  }

  // The screen follows what an undo or redo changed: the beats on the graph
  // and in the navigation, the selected beat's panel, the bad-data marks and
  // the periods of arrhythmia.
  function applyUndoResult(result: UndoResult) {
    const beats = result.beats ?? []
    const removed = result.removed_beats ?? []
    if (beats.length > 0 || removed.length > 0) {
      refreshGraphBeats()
      void refreshBeatsOfInterest()
    }
    if (selectedBeat) {
      const ts = selectedBeat.ts
      const now = beats.find((beat) => beat.ts === ts)
      if (removed.includes(ts)) {
        clearPendingUncertain(path)
        selectedBeat = null
      } else if (now) {
        selectedBeat = { ...selectedBeat, ...now }
        // Back to unreviewed by Undo: looking at it a while longer must not
        // mark it looked-at again.
        if (!now.review_state || now.review_state === 'unreviewed') keepUnreviewedTs = ts
        undoEpoch += 1
      }
    }
    if (result.bad_data_marks) {
      initialBadDataMarks = result.bad_data_marks
      graph?.setBadDataMarks(result.bad_data_marks)
    }
    if (result.arrhythmia_ranges) {
      arrhythmiaRanges = sortRanges(result.arrhythmia_ranges)
      if (selectedRangeId !== null) {
        if (arrhythmiaRanges.some((range) => range.id === selectedRangeId)) undoEpoch += 1
        else closeRangeEditor()
      }
    }
  }

  // Undo of an action that replaced the whole review, agreed to: the version
  // kept before it is restored (the review now is kept too) and the screen
  // reloads. Undo then goes on to the actions before it.
  async function confirmBulkUndo() {
    const pending = bulkUndo
    bulkUndo = null
    if (!pending || undoBusy) return
    undoBusy = true
    try {
      const result = await undoAction(path, true)
      if (destroyed) return
      if (result.status !== 'ok' || result.error) {
        showUndoNotice(result.error ?? 'Could not undo.', true)
        void refreshUndoState()
        return
      }
      if (result.version) setRestoreNotice(path, { restored: result.version, kept: null })
      clearArrhythmiaRuns(path)
      clearPendingUncertain(path)
      reloadReview(path)
    } finally {
      if (!destroyed) undoBusy = false
    }
  }

  // ---- Keyboard shortcuts sheet ---------------------------------------------
  let shortcutsOpen: boolean = $state(false)

  onMount(() => {
    function handleKeydown(event: KeyboardEvent) {
      const step = undoShortcut(event)
      if (step) {
        event.preventDefault()
        void performUndo(step === 'redo')
        return
      }
      if (event.key !== '?' || shouldIgnoreShortcut(event)) return
      event.preventDefault()
      shortcutsOpen = true
    }
    document.addEventListener('keydown', handleKeydown)
    return () => {
      document.removeEventListener('keydown', handleKeydown)
      if (flashTimer !== null) clearTimeout(flashTimer)
      flashTimer = null
      if (undoNoticeTimer !== undefined) clearTimeout(undoNoticeTimer)
    }
  })

  // ---- Detection settings for this recording --------------------------------
  // Seeded from the settings its saved review was detected with (hydration
  // above), else from the defaults, the first time they are needed.
  let savedSettings: { beat?: BeatSettingsModel | null; arrhythmia?: ArrhythmiaSettingsModel | null } | undefined
  // In flight from hydration: detection waits for it, so a quick re-run still
  // uses the recording's own settings.
  let settingsSeed: Promise<void> | null = null

  async function seedRecordingSettings(): Promise<void> {
    if (recordingSettings[path]) return
    const defaults = await loadDetectionDefaults()
    if (destroyed || !defaults || recordingSettings[path]) return
    ensureRecordingSettings(path, defaults, savedSettings)
  }

  function onSettingsToggle(event: Event) {
    if ((event.currentTarget as HTMLDetailsElement).open) void seedRecordingSettings()
  }

  // "Use as default": the recording's settings of one kind become the
  // defaults (the other kind's defaults stay), and the recording follows the
  // defaults again.
  let savingDefaults: SettingsKind | null = $state(null)
  let defaultsError: { kind: SettingsKind; message: string } | null = $state(null)

  async function useAsDefault(kind: SettingsKind) {
    const entry = recordingSettings[path]
    const defaults = detectionDefaults.value
    if (!entry || !defaults || savingDefaults !== null) return
    const payload =
      kind === 'beat'
        ? { beat: { ...entry.beat }, arrhythmia: { ...defaults.arrhythmia } }
        : { beat: { ...defaults.beat }, arrhythmia: { ...entry.arrhythmia } }
    savingDefaults = kind
    defaultsError = null
    try {
      const result = await putSettings(payload)
      if (result.status === 'error') {
        if (!destroyed) defaultsError = { kind, message: result.error ?? 'Could not save the defaults' }
        return
      }
      // The defaults changed whether or not this screen is still open.
      setDetectionDefaults(result.settings ?? payload)
      resetToDefaults(path, kind)
    } finally {
      if (!destroyed) savingDefaults = null
    }
  }

  // ---- Display --------------------------------------------------------------
  let initialWindowError: string | null = $state(null)

  function applyInitialWindow(input: HTMLInputElement) {
    initialWindowError = setInitialWindowSeconds(Number(input.value))
      ? null
      : `Enter a value between ${MIN_INITIAL_WINDOW_SECONDS} and ${MAX_INITIAL_WINDOW_SECONDS} seconds.`
  }

  const METHOD_NAMES: Record<string, string> = { heuristic: 'Heuristic', unsupervised: 'Unsupervised' }

  let arrhythmiaSummary = $derived.by(() => {
    if (autoArrhythmiaRunning) return 'finding beats of interest…'
    const flagged = beatsOfInterest.length === 0 ? 'none flagged' : `${beatsOfInterest.length.toLocaleString()} flagged`
    if (arrhythmiaDone.length === 0) return flagged
    return `${arrhythmiaDone.map((method) => METHOD_NAMES[method] ?? method).join(' + ')} · ${flagged}`
  })

  let reportSummary = $derived.by(() => {
    const name = reportSession.reportPath ? fileNameOf(reportSession.reportPath) : ''
    switch (reportSession.status) {
      case 'loading':
        return 'reading…'
      case 'choosing':
        return `${name}: choose how to use it`
      case 'ready':
        return `comparing ${name}`
      case 'error':
        return 'could not be loaded'
      case 'missing':
        return `${name} not found`
      default:
        return 'none'
    }
  })
</script>

<!-- Dropping a report file anywhere on the workspace loads it as report labels.
     Drag events only — nothing here reacts to the mouse, so the graph's own
     pan/zoom/mark gestures are untouched — and only drags that carry files. -->
<!-- svelte-ignore a11y_no_static_element_interactions -->
<div
  class="review-workspace"
  data-testid="review-workspace"
  ondragenter={handleDragEnter}
  ondragover={handleDragOver}
  ondragleave={handleDragLeave}
  ondrop={handleDrop}
>
  <!-- The recording at a glance, on one line. Each part opens the Graph &
       data tab at the section that changes it; the report export sits at
       the end. -->
  <div class="status-line" data-testid="review-status-line">
    <div class="status-segments">
      <button
        type="button"
        class="status-seg"
        data-testid="status-channel"
        title={`Channel ${renamed ? `${selectedLabel} (${selectedChannel})` : selectedLabel}: change it in Graph & data`}
        onclick={() => openDataSection('recording')}
      >
        <Icon name="activity" size={14} />
        <span class="status-seg-text">{selectedLabel}</span>
      </button>
      <button
        type="button"
        class="status-seg"
        class:status-seg-warn={detection.status === 'error'}
        data-testid="status-beats"
        title="Beat detection: run it again or change its settings in Graph & data"
        onclick={() => openDataSection('detection')}
      >
        {#if detection.status === 'pending'}<span class="spinner spinner-sm" aria-hidden="true"></span>{/if}
        <span class="status-seg-text">{beatsStatus}</span>
      </button>
      {#if detection.status === 'ok' && detection.meanHr !== null}
        <button
          type="button"
          class="status-seg"
          data-testid="status-hr"
          title="Mean heart rate (the average of each beat's rate)"
          onclick={() => openDataSection('detection')}
        >
          <span class="status-seg-text">{formatHeartRate(detection.meanHr)} bpm</span>
        </button>
      {/if}
      <button
        type="button"
        class="status-seg"
        data-testid="status-flagged"
        title="Flagged beats (Not arrhythmia decisions left out): run arrhythmia detection in Graph & data"
        onclick={() => openDataSection('arrhythmia')}
      >
        {#if autoArrhythmiaRunning}<span class="spinner spinner-sm" aria-hidden="true"></span>{/if}
        <span class="status-seg-text">{flaggedStatus}</span>
      </button>
      <button
        type="button"
        class="status-seg"
        class:status-seg-open={reportPopupOpen}
        data-testid="status-report"
        title={reportSession.status === 'ready'
          ? 'The report you are comparing with: its details'
          : 'Load a report to compare with your review'}
        aria-haspopup="dialog"
        aria-expanded={reportPopupOpen}
        bind:this={reportSegEl}
        onclick={toggleReportPopup}
      >
        <span class="status-seg-label">Report</span>
        <span class="status-seg-text">{reportSummary}</span>
      </button>
      <button
        type="button"
        class="status-seg"
        class:status-seg-ok={savedStatus.tone === 'ok'}
        class:status-seg-warn={savedStatus.tone === 'warn'}
        data-testid="status-saved"
        title="The review saved for this recording, its version history and Start fresh"
        onclick={() => openDataSection('saved')}
      >
        {#if savedStatus.tone === 'ok'}<Icon name="check-circle" size={13} />{/if}
        <span class="status-seg-text">{savedStatus.text}</span>
      </button>
    </div>
    <div class="status-actions">
      {#if undoNotice}
        <span
          class="report-status undo-notice"
          class:text-danger={undoNotice.error}
          class:text-muted={!undoNotice.error}
          role="status"
          data-testid="undo-notice"
          title={undoNotice.text}>{undoNotice.text}</span
        >
      {/if}
      <div
        class="undo-group"
        role="group"
        aria-label="Undo and redo"
        onpointerenter={refreshUndoIfStale}
        onfocusin={refreshUndoIfStale}
      >
        <button
          type="button"
          class="icon-btn"
          data-testid="undo-button"
          title={undoTitle(false)}
          aria-label="Undo"
          disabled={!canUndo || undoBusy}
          onclick={() => void performUndo(false)}
        >
          <Icon name="undo" size={18} />
        </button>
        <button
          type="button"
          class="icon-btn"
          data-testid="redo-button"
          title={undoTitle(true)}
          aria-label="Redo"
          disabled={!canRedo || undoBusy}
          onclick={() => void performUndo(true)}
        >
          <Icon name="redo" size={18} />
        </button>
      </div>
      {#if report.status === 'generating'}
        <span class="report-status text-muted" data-testid="report-generating">
          <span class="spinner spinner-sm" aria-hidden="true"></span> Generating report…
        </span>
      {:else if report.status === 'ok'}
        <span class="report-status text-success" data-testid="report-success" title={report.outputPath ?? ''}
          >Report saved to {report.outputPath}</span
        >
      {:else if report.status === 'error'}
        <span class="report-status text-danger" data-testid="report-error" title={report.error ?? ''}
          >Report generation failed: {report.error}</span
        >
      {/if}
      <button
        type="button"
        class="icon-btn"
        data-testid="shortcuts-button"
        title="Keyboard shortcuts (?)"
        aria-label="Keyboard shortcuts"
        onclick={() => (shortcutsOpen = true)}
      >
        <Icon name="keyboard" size={18} />
      </button>
      <button
        type="button"
        class="btn btn-sm btn-primary"
        data-testid="generate-report-button"
        title="Save your review of this recording as an .xlsx report"
        disabled={report.status === 'generating'}
        onclick={handleGenerateReport}
      >
        Generate report
      </button>
    </div>
  </div>

  {#if reportPopupOpen}
    <div
      class="report-popup"
      role="dialog"
      aria-label="Report"
      data-testid="report-popup"
      style:top={`${reportPopupPos.top}px`}
      style:left={`${reportPopupPos.left}px`}
      style:width={`${REPORT_POPUP_WIDTH_PX}px`}
      style:max-height={`calc(100vh - ${reportPopupPos.top + 16}px)`}
      bind:this={reportPopupEl}
    >
      <div class="report-popup-head">
        <h3 class="report-popup-title">Report</h3>
        <button
          type="button"
          class="icon-btn"
          data-testid="report-popup-close"
          aria-label="Close"
          title="Close (Esc)"
          onclick={() => closeReportPopup(true)}
        >
          <Icon name="x" size={14} />
        </button>
      </div>
      {#if reportSession.status === 'idle'}
        <p class="report-popup-note">
          Load an .xlsx report with per-beat labels to compare with your review, or to use as your review. You can
          also drop an .xlsx file anywhere on this screen.
        </p>
        {#if suggestedReport}
          {@const candidate = suggestedReport}
          <div class="report-popup-found" data-testid="report-popup-suggestion">
            <Icon name="file-text" size={14} />
            <span>Found for this recording: <strong title={candidate}>{fileNameOf(candidate)}</strong></span>
            <button
              type="button"
              class="btn btn-sm"
              data-testid="report-popup-suggestion-load"
              onclick={() => void attachReport(path, candidate, { ask: true })}
            >
              Load
            </button>
          </div>
        {/if}
      {/if}
      <ReportControl
        {path}
        expanded
        onUseAsReview={() => {
          closeReportPopup()
          useAsReviewRequested = true
        }}
      />
      {#if reportSession.status === 'idle'}
        <p class="report-popup-note">
          To save your own review as a report, use <em>Generate report</em> (top right).
        </p>
      {/if}
    </div>
  {/if}

  {#if nameMismatch}
    <div class="banner report-strip report-strip-warn" data-testid="report-name-mismatch" role="status">
      <Icon name="alert-triangle" size={14} />
      <span>
        This report is named {nameMismatch.filename} but the open recording is {fileRow?.filename ?? fileNameOf(path)}. Keep
        it?
      </span>
      <button type="button" class="btn btn-sm" data-testid="report-keep-button" onclick={() => keepReport(path)}>
        Keep
      </button>
      <button
        type="button"
        class="btn btn-sm"
        data-testid="report-mismatch-remove-button"
        onclick={() => void detachReport(path)}
      >
        Remove
      </button>
    </div>
  {/if}

  {#if suggestedReport}
    {@const candidate = suggestedReport}
    <div class="banner report-strip report-strip-info" data-testid="report-suggestion" role="status">
      <Icon name="file-text" size={14} />
      <span>
        Found a report for this recording:
        <strong title={candidate}>{fileNameOf(candidate)}</strong>
      </span>
      <button
        type="button"
        class="btn btn-sm"
        data-testid="report-suggestion-load-button"
        onclick={() => void attachReport(path, candidate, { ask: true })}
      >
        Load
      </button>
      <button
        type="button"
        class="btn btn-sm"
        data-testid="report-suggestion-dismiss-button"
        aria-label="Dismiss suggestion"
        onclick={() => dismissReportSuggestion(path)}
      >
        <Icon name="x" size={12} />
      </button>
    </div>
  {/if}

  {#if dropMessage}
    <!-- In focus mode the graph covers the whole window (and this strip with
         it), so the message floats above it instead. -->
    <div
      class="banner report-strip report-strip-warn"
      class:report-strip-floating={focusMode}
      data-testid="report-drop-message"
      role="status"
    >
      <Icon name="alert-circle" size={14} />
      <span>{dropMessage}</span>
      <button
        type="button"
        class="btn btn-sm"
        aria-label="Dismiss"
        onclick={() => (dropMessage = null)}
      >
        <Icon name="x" size={12} />
      </button>
    </div>
  {/if}

  {#if previousVersion}
    <!-- The recording was saved again on disk after its review: offered, not
         dropped from sight. -->
    <div class="restore-banner previous-version-banner" data-testid="previous-version-banner" role="status">
      <Icon name="clock" size={14} />
      <span>
        This recording was saved again on disk after your review of
        <strong>{formatEditTime(previousVersion.saved_at)}</strong>
        ({previousVersion.beats.toLocaleString()} beats, {previousVersion.reviewed.toLocaleString()} reviewed,
        {previousVersion.bad_data_marks} bad-data {previousVersion.bad_data_marks === 1 ? 'range' : 'ranges'}{#if previousVersion.arrhythmia_ranges},
          {plural(previousVersion.arrhythmia_ranges, 'arrhythmia period')}{/if}{#if previousVersion.channel},
          on {channelLabel(fileRow, previousVersion.channel)}{/if}), so it opened without it. Continue that review if
        the recording's data did not change (for example, it was only re-saved).
      </span>
      <button
        type="button"
        class="btn btn-sm btn-primary"
        data-testid="adopt-previous-button"
        disabled={adoptingPrevious}
        onclick={() => void handleAdoptPrevious()}
      >
        {adoptingPrevious ? 'Opening…' : 'Continue that review'}
      </button>
      <button
        type="button"
        class="btn btn-sm"
        data-testid="dismiss-previous-version"
        title="Keep the new review; the earlier one stays saved for the earlier version of the file"
        disabled={adoptingPrevious}
        onclick={() => (previousVersion = null)}
      >
        Start a new review
      </button>
      {#if adoptError}<span class="text-danger" data-testid="adopt-previous-error">{adoptError}</span>{/if}
    </div>
  {/if}

  {#if saveNotice}
    <div class="restore-banner" data-testid="save-notice-banner" role="status">
      <Icon name="alert-circle" size={14} />
      <span>
        {#if saveNotice.kind === 'channel'}
          You're now reviewing <strong>{channelLabel(fileRow, activeChannel)}</strong>, which has its own review.
          {#if saveNotice.version}
            Your review on <strong>{channelLabel(fileRow, saveNotice.previousChannel ?? '')}</strong>
            ({saveNotice.dropped.toLocaleString()} reviewed {saveNotice.dropped === 1 ? 'beat' : 'beats'}) is kept in
            <em>Version history</em> (Graph &amp; data panel): switch back and restore it to continue it.
          {/if}
          {#if saveNotice.earlier}
            Your earlier review of this channel from
            <strong>{formatEditTime(saveNotice.earlier.created_at)}</strong>
            ({saveNotice.earlier.decided.toLocaleString()} with a decision) is in Version history.
          {/if}
        {:else if saveNotice.kind === 'dropped'}
          Beats were detected again. {saveNotice.carried.toLocaleString()} reviewed
          {saveNotice.carried === 1 ? 'beat kept its' : 'beats kept their'} review, but
          {saveNotice.dropped.toLocaleString()} {saveNotice.dropped === 1 ? 'was' : 'were'} not found among the new
          beats. Your review from before is kept in <em>Version history</em> (Graph &amp; data panel).
        {:else}
          Started fresh. Your earlier review is kept in <em>Version history</em> (Graph &amp; data panel), which
          brings it back.
        {/if}
      </span>
      {#if saveNotice.kind === 'channel' && saveNotice.earlier}
        {@const earlier = saveNotice.earlier}
        <button
          type="button"
          class="btn btn-sm btn-primary"
          data-testid="restore-channel-version-button"
          title="Bring back your earlier review of this channel (the new one is kept in version history)"
          disabled={restoringVersion}
          onclick={() => void handleRestoreVersion(earlier.id)}
        >
          {restoringVersion ? 'Restoring…' : `Restore my review of ${channelLabel(fileRow, activeChannel)}`}
        </button>
      {/if}
      <button
        type="button"
        class="btn btn-sm"
        data-testid="dismiss-save-notice"
        aria-label="Dismiss"
        onclick={() => (saveNotice = null)}
      >
        <Icon name="x" size={12} />
      </button>
    </div>
  {/if}

  {#if pendingConfirm}
    {@const saved = pendingConfirm.saved}
    {#if pendingConfirm.kind === 'channel'}
      <ConfirmDialog
        title={`Switch to ${channelLabel(fileRow, pendingConfirm.toChannel ?? '')}?`}
        confirmLabel="Switch channel"
        testid="confirm-channel-switch"
        onConfirm={() => void confirmPending()}
        onCancel={() => (pendingConfirm = null)}
      >
        {#snippet body()}
          <p>
            Each channel has its own review. Your review on <strong>{channelLabel(fileRow, saved.channel ?? '')}</strong>
            ({saved.reviewed.toLocaleString()} reviewed beats, {saved.decided.toLocaleString()} with a decision) will be
            kept in version history.
          </p>
          <p>
            To go on with it later, switch back and restore it from <em>Version history</em> in the Graph &amp; data
            panel. Bad-data marks stay with the recording.
          </p>
        {/snippet}
      </ConfirmDialog>
    {:else if pendingConfirm.kind === 'redetect'}
      <ConfirmDialog
        title="Run beat detection again?"
        confirmLabel="Run detection"
        testid="confirm-redetect"
        onConfirm={() => void confirmPending()}
        onCancel={() => (pendingConfirm = null)}
      >
        {#snippet body()}
          <p>
            Beats are detected again with {beatOverride(path)
              ? `this recording's own settings (${differCount(path, 'beat')} differ from the defaults)`
              : 'the default settings'}. Your review of
            {saved.reviewed.toLocaleString()} {saved.reviewed === 1 ? 'beat moves' : 'beats moves'} to the same beats in
            the new detection (a beat may move by up to 10 ms); Arrhythmia beats keep their categories.
          </p>
          <p>
            If a reviewed beat is not found again, your review from before is kept in version history and you'll be told.
            Beats you added or deleted by hand and bad-data marks are kept.
          </p>
          {#if reviewSource.sourceReport}
            <p>
              Your review came from report <strong>{fileNameOf(reviewSource.sourceReport)}</strong>: afterwards, beats
              without a decision get this app's arrhythmia flags instead of the report's.
            </p>
          {/if}
        {/snippet}
      </ConfirmDialog>
    {:else}
      <ConfirmDialog
        title="Start fresh?"
        confirmLabel="Start fresh"
        danger
        testid="confirm-start-fresh"
        onConfirm={() => void confirmPending()}
        onCancel={() => (pendingConfirm = null)}
      >
        {#snippet body()}
          <p>
            This removes the saved review of this recording ({saved.beats.toLocaleString()} beats,
            {saved.reviewed.toLocaleString()} reviewed, {saved.bad_data_marks} bad-data
            {saved.bad_data_marks === 1 ? 'range' : 'ranges'}{#if saved.arrhythmia_ranges},
              {plural(saved.arrhythmia_ranges, 'arrhythmia period')}{/if}) and detects beats again from scratch.
          </p>
          <p>It is kept in version history: <em>Version history</em> in the Graph &amp; data panel brings it back.</p>
        {/snippet}
      </ConfirmDialog>
    {/if}
  {/if}

  {#if bulkUndo}
    {@const pending = bulkUndo}
    <ConfirmDialog
      title={`Undo “${actionName(pending.action)}”?`}
      confirmLabel="Restore the review before it"
      testid="confirm-bulk-undo"
      onConfirm={() => void confirmBulkUndo()}
      onCancel={() => (bulkUndo = null)}
    >
      {#snippet body()}
        <p>
          That replaced the whole review. Undoing it restores the review as it was just before, kept in version history
          on {formatEditTime(pending.version.created_at)}.
        </p>
        <p>The review as it is now is kept in version history too.</p>
      {/snippet}
    </ConfirmDialog>
  {/if}

  {#if replaceNotice}
    <!-- Right after a report replaced the review: what came in, and whether
         (and until when) the review before it is kept. -->
    <div class="restore-banner" data-testid="review-replaced-banner" role="status">
      <Icon name="check-circle" size={14} />
      <span>
        Your review now comes from <strong>{replaceNotice.reportName}</strong>:
        {plural(replaceNotice.beats, 'beat')}, {replaceNotice.reviewed.toLocaleString()} reviewed,
        {plural(replaceNotice.badDataMarks, 'bad-data range')}{#if replaceNotice.arrhythmiaRanges},
          {plural(replaceNotice.arrhythmiaRanges, 'arrhythmia period')}{/if}.
        {#if replaceNotice.skippedOutside > 0}
          {plural(replaceNotice.skippedOutside, 'report beat')} outside the recording were left out.
        {/if}
        {#if replaceNotice.version}
          Your earlier review is kept in <em>Version history</em> (Graph &amp; data panel); restore it any time.
        {/if}
      </span>
      {#if replaceNotice.version && reviewSource.versions.some((item) => item.id === replaceNotice?.version?.id)}
        {@const kept = replaceNotice.version}
        <button
          type="button"
          class="btn btn-sm"
          data-testid="undo-replace-button"
          title="Put your earlier review back now (the report's review is kept in version history)"
          disabled={restoringVersion}
          onclick={() => void handleRestoreVersion(kept.id)}
        >
          {restoringVersion ? 'Restoring…' : 'Undo: restore my earlier review'}
        </button>
      {/if}
      {#if restoreError}<span class="text-danger" data-testid="restore-error">{restoreError}</span>{/if}
      <button
        type="button"
        class="btn btn-sm"
        data-testid="dismiss-replaced-banner"
        aria-label="Dismiss"
        onclick={() => (replaceNotice = null)}
      >
        <Icon name="x" size={12} />
      </button>
    </div>
  {:else if restoreNotice}
    <!-- Right after a version was restored: what came back, and where the
         review it replaced went. -->
    <div class="restore-banner" data-testid="version-restored-banner" role="status">
      <Icon name="check-circle" size={14} />
      <span>
        Version restored: your review from <strong>{formatEditTime(restoreNotice.restored.created_at)}</strong> is back
        ({plural(restoreNotice.restored.beats, 'beat')}, {restoreNotice.restored.reviewed.toLocaleString()} reviewed,
        {plural(restoreNotice.restored.bad_data_marks, 'bad-data range')}{#if restoreNotice.restored.arrhythmia_ranges},
          {plural(restoreNotice.restored.arrhythmia_ranges, 'arrhythmia period')}{/if}).
        {#if restoreNotice.kept}
          The review it replaced is kept in <em>Version history</em>.
        {/if}
      </span>
      <button
        type="button"
        class="btn btn-sm"
        data-testid="dismiss-restored-version-banner"
        aria-label="Dismiss"
        onclick={() => (restoreNotice = null)}
      >
        <Icon name="x" size={12} />
      </button>
    </div>
  {/if}

  <div class="review-main" class:beat-panel-collapsed={beatPanelCollapsed}>
    <div class="graph-area">
      <!-- Gated on `hydrationChecked` — see its own declaration above. Nothing
           renders here at all until the mount-time `getFileState` hydration
           has settled, so the one and only mount of EcgGraph below is always
           already configured with the final, correct `activeChannel`/
           `initialBadDataMarks` — no transient fetch against `defaultChannel`,
           and no reliance on a later remount to pick up hydrated marks.

           Keyed on `activeChannel`, NOT `selectedChannel` — see the
           `activeChannel` declaration above for why the two are split.
           EcgGraph remounts (rather than updating its `channel` prop in
           place) whenever the active channel changes after this — EcgGraph's
           own fetch/uPlot-construction logic runs once, in onMount, so a
           remount is the simplest way to get it to re-init for a new
           channel's data. -->
      {#if !hydrationChecked}
        <div class="graph-loading" data-testid="graph-loading">
          <span class="spinner" aria-hidden="true"></span>
          Loading…
        </div>
      {/if}
      {#if hydrationChecked}
        {#key `${activeChannel}\n${graphEpoch}`}
          <EcgGraph
            bind:this={graph}
            {path}
            channel={activeChannel}
            onBeatSelect={handleBeatSelect}
            onBeatClear={() => (selectedBeat = null)}
            {beatsRefreshToken}
            {initialBadDataMarks}
            selectedBeatTs={selectedBeat?.ts ?? null}
            {beatsOfInterest}
            {flaggedBeats}
            {beatCounts}
            {typicalRr}
            {focusOverlay}
            onFocusModeChange={(on) => (focusMode = on)}
            flaggedTimes={flags}
            {focusRequest}
            onFlagNavigate={(ts) => reportFlagFocus(path, ts)}
            {reportLoaded}
            {reportRefreshToken}
            {reportTargets}
            {reportBadData}
            onReportNavigate={(ts: number | null) => (reportFocusTs = ts)}
            onBeatAdded={() => scheduleReportSync()}
            beforeBeatChange={guardBeatChange}
            {arrhythmiaRanges}
            {selectedRangeId}
            periodPickTs={periodPick?.ts ?? null}
            onPeriodPicked={(span) => void savePickedPeriod(span)}
            onPeriodPickCancel={cancelPeriodPick}
            onRangeSelect={handleRangeSelect}
            onRangeResize={(id, start, stop) => void resizeRange(id, start, stop)}
            onRangeDelete={(id) => void deleteRanges([id])}
          />
        {/key}
      {/if}
    </div>

    {#snippet rangeEditor()}
      {#if selectedRange}
        {@const range = selectedRange}
        {#key `${range.id}\n${undoEpoch}`}
          <ArrhythmiaRangePanel
            {path}
            {range}
            beats={rangeBeats(range)}
            {timeStyle}
            busy={rangeBusy}
            error={rangeError}
            onSave={(fields) => void saveRange(fields)}
            onDelete={() => void deleteRanges([range.id])}
            onClose={closeRangeEditor}
            onShow={() => graph?.showRange(range.start, range.stop)}
          />
        {/key}
      {/if}
    {/snippet}

    {#snippet rangeNoticeBar()}
      {#if rangeNotice}
        <div class="range-notice" role="status" data-testid="range-notice">
          <span>{rangeNotice.text}</span>
          {#if rangeNotice.undo}
            <button type="button" class="btn btn-sm" data-testid="range-undo-button" onclick={rangeNotice.undo}>Undo</button>
          {/if}
          <button type="button" class="icon-btn" aria-label="Dismiss" onclick={() => (rangeNotice = null)}>
            <Icon name="x" size={12} />
          </button>
        </div>
      {/if}
    {/snippet}

    <!-- The selected beat: what a loaded report says of it, and its review
         (with the periods of arrhythmia it lies in). -->
    {#snippet beatDetails(beat: WindowBeat)}
      {#if reportLoaded}
        <ReportBeatInfo {path} ts={beat.ts} refreshToken={reportRefreshToken} />
      {/if}
      <BeatCategoryPanel
        {path}
        {beat}
        onUpdated={handleCategoryUpdated}
        onTouched={handleBeatTouched}
        onDeleted={handleBeatDeleted}
        periods={rangesAt(arrhythmiaRanges, beat.ts)}
        periodPicking={periodPick?.ts === beat.ts}
        periodSaving={periodSavingTs === beat.ts}
        periodBusy={periodSavingTs !== null || rangeBusy}
        onPeriodStart={startPeriodPick}
        onPeriodCancel={cancelPeriodPick}
        onPeriodRemove={(ids) => void deleteRanges(ids)}
        onPeriodOpen={openRange}
      />
    {/snippet}

    {#snippet focusOverlay()}
      {@render rangeNoticeBar()}
      {#if rangeEditing}
        {@render rangeEditor()}
      {:else if selectedBeat && !persistPending && !(persistError && lastPersistedChannel !== activeChannel)}
        {#key `${selectedBeat.ts}\n${undoEpoch}`}
          {@render beatDetails(selectedBeat)}
        {/key}
      {:else}
        <p class="text-muted">Preparing review data…</p>
      {/if}
    {/snippet}

    <aside class="beat-panel" class:collapsed={beatPanelCollapsed} data-testid="selected-beat-panel">
      <div class="beat-panel-header">
        <button
          type="button"
          class="icon-btn"
          data-testid="beat-panel-toggle"
          onclick={toggleBeatPanel}
          aria-pressed={beatPanelCollapsed}
          aria-label={beatPanelCollapsed ? 'Expand the side panel' : 'Collapse the side panel'}
          title={beatPanelCollapsed ? 'Expand the side panel' : 'Collapse the side panel'}
        >
          <Icon name={beatPanelCollapsed ? 'chevron-left' : 'chevron-right'} size={16} />
        </button>
        {#if !beatPanelCollapsed}
          <div class="panel-tabs" role="tablist" aria-label="Side panel">
            <button
              type="button"
              class="panel-tab"
              class:active={panelTab === 'beat'}
              role="tab"
              id="review-panel-tab-beat"
              aria-selected={panelTab === 'beat'}
              aria-controls="review-panel-beat"
              data-testid="panel-tab-beat"
              onclick={() => (panelTab = 'beat')}
            >
              {rangeEditing ? 'Period' : 'Beat'}
            </button>
            <button
              type="button"
              class="panel-tab"
              class:active={panelTab === 'data'}
              role="tab"
              id="review-panel-tab-data"
              aria-selected={panelTab === 'data'}
              aria-controls="review-panel-data"
              data-testid="panel-tab-data"
              onclick={() => (panelTab = 'data')}
            >
              Graph &amp; data
            </button>
          </div>
        {/if}
      </div>

      {#if beatPanelCollapsed}
        <!-- The rail: one button per tab, opening the panel at it. -->
        <div class="panel-rail">
          <button
            type="button"
            class="icon-btn"
            data-testid="panel-rail-beat"
            title="Beat"
            aria-label="Open the side panel at the beat"
            onclick={() => openPanel('beat')}
          >
            <Icon name="activity" size={16} />
          </button>
          <button
            type="button"
            class="icon-btn"
            data-testid="panel-rail-data"
            title="Graph & data"
            aria-label="Open the side panel at graph and data"
            onclick={() => openPanel('data')}
          >
            <Icon name="sliders" size={16} />
          </button>
        </div>
      {:else}
        <div
          class="beat-panel-content"
          id="review-panel-beat"
          role="tabpanel"
          aria-labelledby="review-panel-tab-beat"
          hidden={panelTab !== 'beat'}
        >
          {#if !focusMode}
            {@render rangeNoticeBar()}
          {/if}
          {#if rangeEditing && focusMode}
            <p class="text-muted" data-testid="range-panel-in-focus">The period is shown on the graph in focus mode.</p>
          {:else if rangeEditing}
            {@render rangeEditor()}
          {:else if selectedBeat === null}
            <div class="beat-empty" data-testid="selected-beat-summary">
              <p class="beat-empty-title">No beat selected</p>
              {#if reviewProgress}
                <div class="review-progress" data-testid="review-progress">
                  <div
                    class="review-progress-bar"
                    role="progressbar"
                    aria-label="Flagged beats decided"
                    aria-valuemin={0}
                    aria-valuemax={reviewProgress.total}
                    aria-valuenow={reviewProgress.decided}
                  >
                    <span class="review-progress-decided" style:width={percent(reviewProgress.decided, reviewProgress.total)}
                    ></span>
                    <span class="review-progress-looked" style:width={percent(reviewProgress.looked, reviewProgress.total)}
                    ></span>
                  </div>
                  <p class="review-progress-text">
                    {reviewProgress.decided.toLocaleString()} of {plural(reviewProgress.total, 'flagged beat')} decided{#if reviewProgress.looked > 0}
                      &nbsp;· {reviewProgress.looked.toLocaleString()} looked at{/if}
                  </p>
                </div>
              {/if}
              {#if beatsOfInterest.length > 0}
                <button
                  type="button"
                  class="btn btn-primary start-reviewing"
                  data-testid="start-reviewing-button"
                  onclick={startReviewing}
                >
                  {reviewProgress && reviewProgress.decided + reviewProgress.looked > 0
                    ? 'Continue reviewing'
                    : 'Start reviewing'} ({beatsOfInterest.length.toLocaleString()})
                </button>
                <p class="placeholder-hint">
                  Goes to the next flagged beat, like <kbd>N</kbd>. Or click any marker on the graph.
                </p>
              {:else}
                <p class="placeholder-hint">Click a marker on the graph to review that beat.</p>
              {/if}
            </div>
            {#if reportLoaded && reportFocusTs !== null}
              <!-- The graph stepped to a report beat none of ours sits on, so
                   there is no selection: say what the report has there. -->
              <div class="report-focus">
                <ReportBeatInfo {path} ts={reportFocusTs} refreshToken={reportRefreshToken} />
              </div>
            {/if}
          {:else if persistPending}
            <p class="text-muted" data-testid="persist-pending">Preparing review data for {channelLabel(fileRow, activeChannel)}…</p>
          {:else if persistError && lastPersistedChannel !== activeChannel}
            <div class="banner banner-error" data-testid="persist-error">
              <p>Could not prepare review data: {persistError}</p>
              <button
                type="button"
                class="btn btn-sm"
                data-testid="persist-retry-button"
                onclick={() => ensureChannelPersisted(activeChannel)}
              >
                Retry
              </button>
            </div>
          {:else if focusMode}
            <p class="text-muted" data-testid="beat-panel-in-focus">Beat details are shown on the graph in focus mode.</p>
          {:else}
            {#key `${selectedBeat.ts}\n${undoEpoch}`}
              {@render beatDetails(selectedBeat)}
            {/key}
          {/if}
        </div>
      {/if}

      <!-- Graph & data: always mounted (hidden while the Beat tab or the rail
           shows), so its controls keep their state and stay reachable. -->
      <div
        class="beat-panel-content data-panel"
        id="review-panel-data"
        role="tabpanel"
        aria-labelledby="review-panel-tab-data"
        data-testid="graph-data-panel"
        hidden={beatPanelCollapsed || panelTab !== 'data'}
        bind:this={dataPanelEl}
      >
        <section class="panel-section" class:flash={flashSection === 'recording'} data-section="recording">
          <h3 class="panel-section-title">Recording</h3>
          <div class="panel-field">
            <span class="panel-field-label">Channel</span>
            <!-- The select and its rename button are one joined control. A
                 native <select> shows one plain line, so for a renamed channel
                 its own text is hidden and a two-line face (name over the grey
                 original) is laid over it; the real select underneath still
                 takes every click and key. -->
            <div class="channel-control">
              <div class="channel-select-wrap">
                <select
                  class="channel-select"
                  class:has-face={renamed}
                  data-testid="channel-select"
                  aria-label="Channel"
                  bind:value={selectedChannel}
                  onchange={handleChannelSelectChange}
                  disabled={!hydrationChecked}
                >
                  {#each channels as channel}
                    {@const label = channelLabel(fileRow, channel)}
                    <option value={channel}>{label === channel ? channel : `${label} (${channel})`}</option>
                  {/each}
                </select>
                {#if renamed}
                  <span class="channel-select-face" aria-hidden="true" data-testid="channel-select-face">
                    <span class="channel-face-name">{selectedLabel}</span>
                    <span class="channel-face-original">({selectedChannel})</span>
                  </span>
                {/if}
              </div>
              <button
                type="button"
                class="channel-rename"
                data-testid="channel-rename-button"
                title="Rename channel"
                aria-label="Rename channel"
                onclick={() => (renamingChannel = selectedChannel)}
              >
                <Icon name="pencil" size={14} />
              </button>
            </div>
          </div>
          {#if renamingChannel}
            <ChannelRenameDialog {path} channel={renamingChannel} onClose={() => (renamingChannel = null)} />
          {/if}
          <div class="panel-field">
            <span class="panel-field-label" id="review-trace-label">Trace</span>
            <div class="segmented" role="radiogroup" aria-labelledby="review-trace-label">
              <label class="segmented-option" class:active={!graphView.showFiltered}>
                <input
                  type="radio"
                  name="review-trace"
                  data-testid="trace-raw"
                  checked={!graphView.showFiltered}
                  onchange={() => setShowFiltered(false)}
                />
                Raw
              </label>
              <label class="segmented-option" class:active={graphView.showFiltered}>
                <input
                  type="radio"
                  name="review-trace"
                  data-testid="trace-filtered"
                  checked={graphView.showFiltered}
                  onchange={() => setShowFiltered(true)}
                />
                Filtered
              </label>
            </div>
            <p class="panel-note">Filtered is the signal beat detection works on.</p>
          </div>
        </section>

        <section class="panel-section" class:flash={flashSection === 'saved'} data-section="saved">
          <h3 class="panel-section-title">Saved review</h3>
          <p class="panel-stat" data-testid="saved-review-status">
            {#if persistPending}
              Saving…
            {:else if persistError}
              <span class="text-danger">Not saved: {persistError}</span>
              <button
                type="button"
                class="btn btn-sm saved-retry"
                data-testid="saved-review-retry"
                onclick={() => void persistChannelData(activeChannel)}
              >
                Try again
              </button>
            {:else if savedOnScreen}
              Saved on this computer{#if beatTotals}: {plural(beatTotals.total, 'beat')},
                {beatTotals.reviewed.toLocaleString()} reviewed{/if}.
            {:else}
              Nothing saved yet. The review is saved once you select a beat.
            {/if}
          </p>
          {#if reviewSource.sourceReport}
            <p class="panel-note">
              Taken from report <strong title={reviewSource.sourceReport}>{fileNameOf(reviewSource.sourceReport)}</strong
              >{#if reviewSource.sourceReportAt}&nbsp;on {formatDate(reviewSource.sourceReportAt)}{/if}.
            </p>
          {/if}
          <VersionHistory
            {path}
            inline
            sourceReport={reviewSource.sourceReport}
            sourceReportAt={reviewSource.sourceReportAt}
            versions={reviewSource.versions}
            restoring={restoringVersion}
            error={restoreError}
            channelName={(channel) => channelLabel(fileRow, channel)}
            onRestore={handleRestoreVersion}
            onRefresh={refreshVersions}
          />
          {#if lastPersistedChannel !== null}
            <div class="panel-actions">
              <button
                type="button"
                class="btn btn-sm"
                data-testid="start-fresh-button"
                title="Discard the saved review for this file and detect again from scratch (it is kept in version history)"
                disabled={discarding || restoringVersion}
                onclick={() => void requestStartFresh()}
              >
                {discarding ? 'Starting fresh…' : 'Start fresh'}
              </button>
            </div>
          {/if}
        </section>

        <section class="panel-section" class:flash={flashSection === 'detection'} data-section="detection">
          <h3 class="panel-section-title">Beat detection</h3>
          {#if detection.status === 'pending'}
            <div class="detection-summary text-muted" data-testid="detection-summary">
              <span class="spinner" aria-hidden="true"></span>
              {#if fileRow?.status === 'queued'}
                beat detection is queued…
              {:else}
                detecting beats for {channelLabel(fileRow, selectedChannel)}…
              {/if}
            </div>
          {:else if detection.status === 'ok'}
            {@const detail = [
              detection.meanHr !== null ? `mean HR ${formatHeartRate(detection.meanHr)} bpm` : null,
              detection.duration !== null ? `duration ${formatDuration(detection.duration)}` : null,
            ]
              .filter(Boolean)
              .join(' · ')}
            <div
              class="detection-summary detection-stats"
              data-testid="detection-summary"
              title="Mean HR is the average of each beat's rate (60 ÷ its RR interval in seconds). Duration is the time from the first to the last detected beat."
            >
              <span class="detection-stat-primary">{detection.count} beats detected</span>
              {#if detail}<span class="detection-stat-detail text-muted">{detail}</span>{/if}
            </div>
          {:else if detection.status === 'error'}
            <div class="detection-summary text-danger" data-testid="detection-summary">
              detection failed: {detection.error}
            </div>
          {/if}
          <div class="panel-actions">
            <button
              type="button"
              class="btn btn-sm"
              data-testid="rerun-detection-button"
              disabled={!hydrationChecked || detection.status === 'pending'}
              onclick={() => void requestRerunDetection()}
            >
              <Icon name="refresh-cw" size={14} /> Re-run detection
            </button>
          </div>
          {@render settingsDetails('beat')}
        </section>

        <!-- `disabled={!hydrationChecked}`: `activeChannel` still holds
             `defaultChannel` until the mount-time hydration resolves, so a run
             started before that would go to the wrong channel on reopen. -->
        <section class="panel-section" class:flash={flashSection === 'arrhythmia'} data-section="arrhythmia">
          <h3 class="panel-section-title">Arrhythmia detection</h3>
          <p class="panel-stat" data-testid="arrhythmia-summary">{arrhythmiaSummary}</p>
          <ArrhythmiaControls
            {path}
            channel={activeChannel}
            onComplete={handleArrhythmiaComplete}
            disabled={!hydrationChecked || autoArrhythmiaRunning}
            done={arrhythmiaDone}
            showLabel={false}
          />
          {#if autoArrhythmiaRunning}
            <span class="text-muted panel-stat" data-testid="auto-arrhythmia-running">
              <span class="spinner spinner-sm" aria-hidden="true"></span> Finding beats of interest…
            </span>
          {/if}
          {@render settingsDetails('arrhythmia')}
        </section>

        <section class="panel-section" class:flash={flashSection === 'ranges'} data-section="ranges">
          <h3 class="panel-section-title">Period arrhythmia</h3>
          {#if arrhythmiaRanges.length === 0}
            <p class="panel-note" data-testid="arrhythmia-ranges-empty">
              None marked. To mark a period (a run of premature beats, bigeminy, a pause...), mark a beat in it
              <em>Arrhythmia</em>, tick <em>Period arrhythmia</em> in its categories, then select the period on the
              graph.
            </p>
          {:else}
            <ul class="range-list" data-testid="arrhythmia-ranges-list">
              {#each arrhythmiaRanges as range (range.id)}
                <li>
                  <button
                    type="button"
                    class="range-list-item"
                    class:selected={range.id === selectedRangeId}
                    data-testid="arrhythmia-range-item"
                    onclick={() => openRange(range)}
                  >
                    <span class="range-list-time">
                      {formatTime(range.start, timeStyle, 2)} – {formatTime(range.stop, timeStyle, 2)}
                    </span>
                    <span class="range-list-text">
                      {rangeCategoryText(range.categories)}{range.uncertain ? ' · Unsure' : ''}{range.note
                        ? ` · ${range.note}`
                        : ''}
                    </span>
                  </button>
                </li>
              {/each}
            </ul>
          {/if}
        </section>

        <section class="panel-section" class:flash={flashSection === 'report'} data-section="report">
          <h3 class="panel-section-title">Report</h3>
          <p class="panel-note">
            Load an .xlsx report to compare with your review, or to use as it. <em>Generate report</em> (top right)
            saves your review as one.
          </p>
          <ReportControl {path} inline onUseAsReview={() => (useAsReviewRequested = true)} />
        </section>

        <section class="panel-section" class:flash={flashSection === 'display'} data-section="display">
          <h3 class="panel-section-title">Display</h3>
          <div class="panel-field">
            <span class="panel-field-label">Time format</span>
            <TimeFormatChoice testidPrefix="panel-" compact />
          </div>
          <label class="panel-field">
            <span class="panel-field-label">Opening view (seconds)</span>
            <input
              type="number"
              class="panel-number"
              data-testid="panel-initial-window-input"
              step="0.5"
              min={MIN_INITIAL_WINDOW_SECONDS}
              max={MAX_INITIAL_WINDOW_SECONDS}
              value={graphPrefs.initialWindowSeconds}
              onchange={(event) => applyInitialWindow(event.currentTarget)}
            />
          </label>
          {#if initialWindowError}<p class="text-danger panel-note">{initialWindowError}</p>{/if}
          <p class="panel-note">How much of the recording the graph shows when a file or channel opens.</p>
        </section>
      </div>
    </aside>

    {#snippet settingsDetails(kind: SettingsKind)}
      {@const differ = differCount(path, kind)}
      <details class="settings-details" data-testid={`${kind}-settings-details`} ontoggle={onSettingsToggle}>
        <summary>
          <span>Settings for this recording</span>
          {#if differ > 0}
            <span class="differ-badge" data-testid={`${kind}-settings-differ`} title="Settings that differ from the defaults"
              >{differ} changed</span
            >
          {/if}
        </summary>
        <div class="settings-details-body">
          {#if recordingSettings[path]}
            <p class="panel-note">
              {kind === 'beat'
                ? 'Used when beats are detected again for this recording.'
                : 'Used by the arrhythmia runs for this recording.'}
              Other recordings use Settings › Detection defaults.
            </p>
            {#if kind === 'beat'}
              <DetectionSettingsFields
                bind:beat={recordingSettings[path].beat}
                show="beat"
                testidPrefix="recording-"
                compact
                onedit={() => markCustom(path, 'beat')}
              />
            {:else}
              <DetectionSettingsFields
                bind:arrhythmia={recordingSettings[path].arrhythmia}
                show="arrhythmia"
                testidPrefix="recording-"
                compact
                onedit={() => markCustom(path, 'arrhythmia')}
              />
            {/if}
            <div class="panel-actions">
              <button
                type="button"
                class="btn btn-sm"
                data-testid={`${kind}-settings-reset`}
                disabled={differ === 0}
                onclick={() => resetToDefaults(path, kind)}
              >
                Reset to defaults
              </button>
              <button
                type="button"
                class="btn btn-sm"
                data-testid={`${kind}-settings-use-as-default`}
                title="Make these the defaults every recording is detected with"
                disabled={differ === 0 || savingDefaults !== null}
                onclick={() => void useAsDefault(kind)}
              >
                {savingDefaults === kind ? 'Saving…' : 'Use as default'}
              </button>
            </div>
            {#if defaultsError?.kind === kind}<p class="text-danger panel-note">{defaultsError.message}</p>{/if}
          {:else if detectionDefaults.error}
            <p class="text-danger panel-note">{detectionDefaults.error}</p>
          {:else}
            <p class="text-muted panel-note">Loading…</p>
          {/if}
        </div>
      </details>
    {/snippet}
  </div>

  {#if dragging && !reportDialogOpen}
    <div class="drop-overlay" class:drop-overlay-fixed={focusMode} data-testid="report-drop-overlay">
      <Icon name="upload" size={28} />
      <span>Drop an .xlsx report to compare with or use as this review</span>
    </div>
  {/if}

  {#if reportDialogOpen}
    <!-- Keyed on the report: a different one always starts the dialog over. -->
    {#key reportSession.summary?.report_path}
      <ReportUseDialog
        {path}
        {activeChannel}
        {channels}
        initialStep={reportSession.status === 'choosing' ? 'choose' : 'replace'}
        blockedReason={replaceBlockedReason}
        onCompare={handleReportCompare}
        onCancel={handleReportUseCancel}
        onReplace={handleReportReplace}
      />
    {/key}
  {/if}

  {#if shortcutsOpen}
    <ShortcutsSheet onClose={() => (shortcutsOpen = false)} />
  {/if}
</div>

<style>
  .review-workspace {
    position: relative;
    display: flex;
    flex-direction: column;
    gap: var(--space-3);
    padding: var(--space-4);
    height: 100%;
    box-sizing: border-box;
  }

  /* Slim notices under the toolbar: report name check, suggestion, bad drop. */
  .report-strip {
    display: flex;
    align-items: center;
    gap: var(--space-2);
    padding: var(--space-1) var(--space-3);
    border: 1px solid var(--color-border);
    color: var(--color-text);
  }

  .report-strip span {
    flex: 1;
    min-width: 0;
  }

  .report-strip-warn {
    border-color: var(--color-warning);
    background: color-mix(in srgb, var(--color-warning) 12%, var(--color-surface));
  }

  .report-strip-info {
    border-color: var(--color-accent);
    background: var(--color-accent-soft);
  }

  /* The graph's focus mode is fixed, full-window and z-index 60: anything of
     ours that has to be seen while it is on goes above that. */
  .report-strip-floating {
    position: fixed;
    top: var(--space-4);
    left: 50%;
    transform: translateX(-50%);
    z-index: 70;
    width: min(560px, calc(100vw - 2 * var(--space-4)));
    box-sizing: border-box;
    box-shadow: var(--shadow-md);
  }

  .report-focus {
    margin-top: var(--space-3);
  }

  /* Covers the workspace while files are dragged over it. Never takes pointer
     events itself, so the drop lands on whatever is underneath. */
  .drop-overlay {
    position: absolute;
    inset: var(--space-2);
    z-index: 70;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: var(--space-2);
    border: 2px dashed var(--color-accent);
    border-radius: var(--radius-lg);
    background: color-mix(in srgb, var(--color-surface) 85%, transparent);
    color: var(--color-accent);
    font-size: var(--font-size-lg);
    font-weight: 600;
    pointer-events: none;
  }

  /* In focus mode the graph is fixed over the whole window, so the overlay
     covers the window too (still without taking pointer events). */
  .drop-overlay-fixed {
    position: fixed;
  }

  .placeholder-hint {
    margin-top: var(--space-2);
    font-size: var(--font-size-sm);
    line-height: 1.5;
  }

  .placeholder-hint kbd {
    padding: 0 4px;
    border: 1px solid currentColor;
    border-radius: 3px;
    font-family: inherit;
    font-size: 0.7rem;
  }

  .restore-banner {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: var(--space-2);
    padding: var(--space-2) var(--space-3);
    border: 1px solid var(--color-success, #15803d);
    border-radius: var(--radius-sm, 4px);
    background: var(--color-accent-soft, #eef1f5);
    font-size: var(--font-size-sm);
  }

  .restore-banner span {
    flex: 1;
  }

  /* One line above the graph: the recording at a glance, then the actions. */
  .status-line {
    display: flex;
    align-items: center;
    gap: var(--space-3);
    min-height: 38px;
    padding: var(--space-1) var(--space-2) var(--space-1) var(--space-1);
    background: var(--color-surface);
    border: 1px solid var(--color-border);
    border-radius: var(--radius-md);
    font-size: var(--font-size-sm);
  }

  .status-segments {
    flex: 1;
    display: flex;
    align-items: center;
    min-width: 0;
    overflow: hidden;
  }

  .status-seg.status-seg-open {
    background: var(--color-surface-hover);
  }

  .report-popup {
    position: fixed;
    z-index: 50;
    display: flex;
    flex-direction: column;
    gap: var(--space-3);
    max-width: calc(100vw - 16px);
    overflow-y: auto;
    padding: var(--space-3) var(--space-4) var(--space-4);
    border: 1px solid var(--color-border);
    border-radius: var(--radius-md);
    background: var(--color-surface-raised);
    box-shadow: var(--shadow-lg);
  }

  .report-popup-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
  }

  .report-popup-title {
    margin: 0;
    font-size: var(--font-size-md, 1rem);
  }

  .report-popup-note {
    margin: 0;
    color: var(--color-text-muted);
    font-size: var(--font-size-sm);
  }

  .report-popup-found {
    display: flex;
    align-items: center;
    gap: var(--space-2);
    padding: var(--space-2);
    border: 1px solid var(--color-border);
    border-radius: var(--radius-sm);
    font-size: var(--font-size-sm);
  }

  .report-popup-found span {
    flex: 1;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .status-seg {
    display: inline-flex;
    align-items: center;
    gap: var(--space-1);
    min-width: 0;
    flex-shrink: 1;
    padding: var(--space-1) var(--space-3);
    border: none;
    border-radius: var(--radius-sm);
    background: transparent;
    color: var(--color-text);
    white-space: nowrap;
    transition: background var(--transition-fast);
  }

  /* A thin rule between two parts. */
  .status-seg + .status-seg {
    position: relative;
  }

  .status-seg + .status-seg::before {
    content: '';
    position: absolute;
    left: 0;
    top: 25%;
    bottom: 25%;
    width: 1px;
    background: var(--color-border);
  }

  .status-seg:hover {
    background: var(--color-surface-hover);
  }

  .status-seg :global(svg) {
    flex-shrink: 0;
    color: var(--color-text-muted);
  }

  .status-seg-label {
    flex-shrink: 0;
    font-size: 0.7rem;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: var(--color-text-muted);
  }

  .status-seg-text {
    overflow: hidden;
    text-overflow: ellipsis;
  }

  .status-seg-ok,
  .status-seg-ok :global(svg) {
    color: var(--color-success);
  }

  .status-seg-warn {
    color: var(--color-danger);
  }

  .status-actions {
    flex-shrink: 0;
    display: flex;
    align-items: center;
    gap: var(--space-2);
    min-width: 0;
  }

  .status-actions .report-status {
    max-width: 320px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .undo-group {
    display: flex;
    align-items: center;
    gap: 2px;
  }

  .undo-group .icon-btn:disabled {
    opacity: 0.4;
    cursor: default;
  }

  .channel-select-wrap {
    position: relative;
    display: flex;
  }

  .channel-control {
    display: flex;
    align-items: stretch;
  }

  .channel-select-wrap {
    flex: 1;
    min-width: 0;
  }

  .channel-select {
    width: 100%;
    min-width: 0;
    border-top-right-radius: 0;
    border-bottom-right-radius: 0;
  }

  .channel-rename {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    padding: 0 var(--space-2);
    border: 1px solid var(--color-border);
    border-left: none;
    border-radius: 0 var(--radius-sm) var(--radius-sm) 0;
    background: var(--color-surface);
    color: var(--color-text-muted);
    transition: background var(--transition-fast), color var(--transition-fast);
  }

  .channel-rename:hover {
    background: var(--color-surface-hover);
    color: var(--color-text);
  }

  /* Lift the focused half above its neighbour so its focus ring is not
     clipped by the shared border. */
  .channel-select:focus-visible,
  .channel-rename:focus-visible {
    position: relative;
    z-index: 1;
  }

  /* The face must stay above the select even when the focus rule above lifts
     the select (its white background would otherwise hide the face while the
     list is open or the select keeps focus). Clicks pass through to it. */
  .channel-select-face {
    z-index: 2;
  }

  /* Renamed channel: room for two lines, and the select's own (single-line)
     text hidden behind the face. The open list keeps normal text colour. */
  .channel-select.has-face {
    height: 44px;
    color: transparent;
  }

  .channel-select.has-face option {
    color: var(--color-text);
  }

  .channel-select-face {
    position: absolute;
    /* Inset past the border and padding on the left, clear of the arrow on the right. */
    inset: 1px 28px 1px calc(var(--space-3) + 1px);
    display: flex;
    flex-direction: column;
    justify-content: center;
    line-height: 1.2;
    pointer-events: none;
    overflow: hidden;
  }

  .channel-select:disabled + .channel-select-face {
    opacity: 0.6;
  }

  .channel-face-name,
  .channel-face-original {
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  .channel-face-name {
    font-size: var(--font-size-sm);
    color: var(--color-text);
  }

  .channel-face-original {
    font-size: 0.75rem;
    color: var(--color-text-muted);
  }

  .detection-summary {
    font-size: var(--font-size-sm);
    white-space: normal;
  }

  .detection-stats {
    display: flex;
    flex-direction: column;
    line-height: 1.25;
  }

  .detection-stat-primary {
    font-weight: 600;
    color: var(--color-text);
  }

  .detection-stat-detail {
    font-size: 0.75rem;
  }

  .report-status {
    font-size: var(--font-size-sm);
  }

  .review-main {
    flex: 1;
    display: grid;
    grid-template-columns: minmax(0, 1fr) 300px;
    gap: var(--space-3);
    min-height: 0;
    transition: grid-template-columns var(--transition-fast, 150ms ease);
  }

  .review-main.beat-panel-collapsed {
    grid-template-columns: minmax(0, 1fr) 48px;
  }

  .graph-area {
    background: var(--color-surface);
    border: 1px solid var(--color-border);
    border-radius: var(--radius-md);
    padding: var(--space-3);
    min-width: 0;
    overflow: auto;
  }

  .graph-loading {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: var(--space-2);
    height: 380px;
    color: var(--color-text-muted);
    font-size: var(--font-size-sm);
  }

  .spinner {
    display: inline-block;
    width: 14px;
    height: 14px;
    border: 2px solid var(--color-border);
    border-top-color: var(--color-accent);
    border-radius: 50%;
    animation: spin 0.7s linear infinite;
    flex-shrink: 0;
  }

  @keyframes spin {
    to {
      transform: rotate(360deg);
    }
  }

  .beat-panel {
    display: flex;
    flex-direction: column;
    background: var(--color-surface);
    border: 1px solid var(--color-border);
    border-radius: var(--radius-md);
    overflow: hidden;
    min-width: 0;
  }

  .beat-panel-header {
    flex-shrink: 0;
    display: flex;
    align-items: center;
    gap: var(--space-2);
    padding: var(--space-1) var(--space-2);
    border-bottom: 1px solid var(--color-border);
  }

  .beat-panel.collapsed .beat-panel-header {
    justify-content: center;
  }

  .panel-tabs {
    flex: 1;
    display: flex;
    gap: var(--space-1);
    min-width: 0;
  }

  .panel-tab {
    flex: 1;
    padding: var(--space-2) var(--space-2);
    border: none;
    border-bottom: 2px solid transparent;
    background: transparent;
    color: var(--color-text-muted);
    font-size: var(--font-size-sm);
    font-weight: 600;
    white-space: nowrap;
    transition: color var(--transition-fast), border-color var(--transition-fast);
  }

  .panel-tab:hover {
    color: var(--color-text);
  }

  .panel-tab.active {
    color: var(--color-accent);
    border-bottom-color: var(--color-accent);
  }

  .panel-rail {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: var(--space-1);
    padding: var(--space-2) 0;
  }

  .beat-panel-content {
    flex: 1;
    padding: var(--space-4);
    overflow-y: auto;
  }

  /* Author `display` rules would beat the browser's own [hidden] rule. */
  .beat-panel-content[hidden] {
    display: none;
  }

  .data-panel {
    display: flex;
    flex-direction: column;
    gap: var(--space-2);
    padding: var(--space-3);
  }

  .panel-section {
    display: flex;
    flex-direction: column;
    align-items: stretch;
    gap: var(--space-2);
    padding: var(--space-3);
    border: 1px solid var(--color-border);
    border-radius: var(--radius-md);
    transition: border-color 300ms ease, box-shadow 300ms ease;
  }

  /* Opened from the status line: shown for a moment. */
  .panel-section.flash {
    border-color: var(--color-accent);
    box-shadow: 0 0 0 3px var(--color-accent-soft);
  }

  .panel-section-title {
    font-size: 0.75rem;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: var(--color-text-muted);
  }

  .panel-field {
    display: flex;
    flex-direction: column;
    gap: var(--space-1);
  }

  .panel-field-label {
    font-size: 0.8rem;
    color: var(--color-text-muted);
  }

  .panel-stat {
    font-size: var(--font-size-sm);
    line-height: 1.4;
    white-space: normal;
  }

  .range-notice {
    display: flex;
    align-items: center;
    gap: var(--space-2);
    margin-bottom: var(--space-2);
    padding: var(--space-1) var(--space-2);
    border: 1px solid var(--color-range-stroke, #4f46e5);
    border-radius: var(--radius-sm, 4px);
    background: var(--color-range-fill, rgba(79, 70, 229, 0.1));
    font-size: var(--font-size-sm);
  }

  .range-notice span {
    flex: 1;
  }

  .range-list {
    display: flex;
    flex-direction: column;
    gap: 2px;
    margin: 0;
    padding: 0;
    list-style: none;
  }

  .range-list-item {
    display: flex;
    flex-direction: column;
    width: 100%;
    padding: var(--space-1) var(--space-2);
    border: 1px solid transparent;
    border-left: 3px solid var(--color-range-stroke, #4f46e5);
    border-radius: var(--radius-sm, 4px);
    background: none;
    color: inherit;
    font: inherit;
    text-align: left;
    cursor: pointer;
  }

  .range-list-item:hover,
  .range-list-item.selected {
    background: var(--color-range-fill, rgba(79, 70, 229, 0.1));
  }

  .range-list-item.selected {
    border-color: var(--color-range-stroke, #4f46e5);
  }

  .range-list-time {
    font-size: var(--font-size-sm);
    font-variant-numeric: tabular-nums;
  }

  .range-list-text {
    overflow: hidden;
    color: var(--color-text-muted);
    font-size: 0.75rem;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .panel-note {
    font-size: 0.75rem;
    line-height: 1.4;
    color: var(--color-text-muted);
    white-space: normal;
  }

  .saved-retry {
    margin-left: var(--space-2);
  }

  .panel-actions {
    display: flex;
    flex-wrap: wrap;
    gap: var(--space-2);
  }

  .panel-number {
    width: 8em;
  }

  /* Raw / Filtered: two joined toggle buttons. */
  .segmented {
    display: inline-flex;
    align-self: flex-start;
    border: 1px solid var(--color-border);
    border-radius: var(--radius-sm);
    overflow: hidden;
  }

  .segmented-option {
    display: inline-flex;
    align-items: center;
    padding: var(--space-1) var(--space-3);
    font-size: var(--font-size-sm);
    cursor: pointer;
    user-select: none;
  }

  .segmented-option + .segmented-option {
    border-left: 1px solid var(--color-border);
  }

  .segmented-option.active {
    background: var(--color-accent-soft);
    color: var(--color-accent);
    font-weight: 600;
  }

  .segmented-option input {
    position: absolute;
    opacity: 0;
    pointer-events: none;
  }

  .segmented-option:focus-within {
    outline: 2px solid var(--color-accent);
    outline-offset: -2px;
  }

  .settings-details {
    border-top: 1px solid var(--color-border);
    padding-top: var(--space-2);
  }

  .settings-details summary {
    display: flex;
    align-items: center;
    gap: var(--space-2);
    font-size: var(--font-size-sm);
    cursor: pointer;
    list-style: none;
  }

  .settings-details summary::-webkit-details-marker {
    display: none;
  }

  .settings-details summary::before {
    content: '▸';
    color: var(--color-text-muted);
    font-size: 0.7rem;
    transition: transform var(--transition-fast);
  }

  .settings-details[open] summary::before {
    transform: rotate(90deg);
  }

  .differ-badge {
    margin-left: auto;
    padding: 0 var(--space-2);
    border-radius: 999px;
    background: var(--color-accent-soft);
    color: var(--color-accent);
    font-size: 0.7rem;
    font-weight: 600;
  }

  .settings-details-body {
    display: flex;
    flex-direction: column;
    gap: var(--space-2);
    margin-top: var(--space-2);
  }

  /* The Beat tab with no beat selected: progress, and the way in. */
  .beat-empty {
    display: flex;
    flex-direction: column;
    align-items: stretch;
    gap: var(--space-3);
    font-size: var(--font-size-sm);
  }

  .beat-empty-title {
    color: var(--color-text-muted);
  }

  .review-progress {
    display: flex;
    flex-direction: column;
    gap: var(--space-1);
  }

  .review-progress-bar {
    display: flex;
    height: 6px;
    border-radius: 999px;
    background: var(--color-surface-hover);
    overflow: hidden;
  }

  .review-progress-decided {
    background: var(--color-success);
  }

  .review-progress-looked {
    background: var(--color-accent);
    opacity: 0.55;
  }

  .review-progress-text {
    font-size: 0.75rem;
    color: var(--color-text-muted);
    white-space: normal;
  }

  .start-reviewing {
    align-self: flex-start;
  }

  .spinner-sm {
    width: 11px;
    height: 11px;
  }

  @media (max-width: 1024px) {
    .review-main {
      grid-template-columns: 1fr;
    }
  }
</style>
