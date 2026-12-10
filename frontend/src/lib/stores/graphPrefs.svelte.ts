// Graph display preferences. Frontend-only, persisted to localStorage (same
// pattern as theme.svelte.ts) — they change how the graph opens, not the
// analysis, so they don't belong in the backend's settings.

import { isTimeFormat, resolveTimeStyle, type TimeFormat, type TimeStyle } from '../timeFormat'

// How many seconds from the start of the recording the graph shows when a
// file (or channel) is loaded. The technician can zoom out from there.
export const DEFAULT_INITIAL_WINDOW_SECONDS = 5
export const MIN_INITIAL_WINDOW_SECONDS = 0.1
export const MAX_INITIAL_WINDOW_SECONDS = 3600

const STORAGE_KEY = 'pat.graph.initialWindowSeconds'

function isValidWindow(value: number): boolean {
  return Number.isFinite(value) && value >= MIN_INITIAL_WINDOW_SECONDS && value <= MAX_INITIAL_WINDOW_SECONDS
}

function loadInitial(): number {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    if (raw !== null) {
      const value = Number(raw)
      if (isValidWindow(value)) return value
    }
  } catch {
    // ignore
  }
  return DEFAULT_INITIAL_WINDOW_SECONDS
}

// How times are shown: seconds, minutes & hours, or automatic by the
// recording's length (see lib/timeFormat.ts). Seconds unless changed.
export const DEFAULT_TIME_FORMAT: TimeFormat = 'seconds'
const TIME_FORMAT_KEY = 'pat.graph.timeFormat'

function loadTimeFormat(): TimeFormat {
  try {
    const raw = localStorage.getItem(TIME_FORMAT_KEY)
    if (isTimeFormat(raw)) return raw
  } catch {
    // ignore
  }
  return DEFAULT_TIME_FORMAT
}

export const graphPrefs: { initialWindowSeconds: number; timeFormat: TimeFormat } = $state({
  initialWindowSeconds: loadInitial(),
  timeFormat: loadTimeFormat(),
})

// The length of the recording on screen, which Automatic goes by. Set by the
// graph once it knows; null while nothing is loaded.
export const graphRecording: { durationSeconds: number | null } = $state({ durationSeconds: null })

/** The style times on screen are shown in now. */
export function currentTimeStyle(): TimeStyle {
  return resolveTimeStyle(graphPrefs.timeFormat, graphRecording.durationSeconds)
}

export function setTimeFormat(format: TimeFormat): void {
  graphPrefs.timeFormat = format
  try {
    localStorage.setItem(TIME_FORMAT_KEY, format)
  } catch {
    // localStorage unavailable — the choice just won't survive a restart.
  }
}

/** Returns false (and keeps the current value) when `seconds` is out of range. */
export function setInitialWindowSeconds(seconds: number): boolean {
  if (!isValidWindow(seconds)) return false
  graphPrefs.initialWindowSeconds = seconds
  try {
    localStorage.setItem(STORAGE_KEY, String(seconds))
  } catch {
    // localStorage unavailable — the choice just won't survive a restart.
  }
  return true
}

/** Test-only: reset to the default so each test starts from a clean state. */
export function resetForTesting(): void {
  graphPrefs.initialWindowSeconds = DEFAULT_INITIAL_WINDOW_SECONDS
  graphPrefs.timeFormat = DEFAULT_TIME_FORMAT
  graphRecording.durationSeconds = null
  try {
    localStorage.removeItem(STORAGE_KEY)
    localStorage.removeItem(TIME_FORMAT_KEY)
  } catch {
    // ignore
  }
}
