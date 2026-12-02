// Review preferences. Frontend-only, persisted to localStorage (same pattern
// as graphPrefs.svelte.ts): they change how reviewing feels, not the analysis.

// How long a beat has to stay selected before it counts as reviewed (looked
// at, no decision yet). 0 marks it as soon as it is selected. An action on
// the beat marks it straight away whatever this is.
export const DEFAULT_SEEN_AFTER_SECONDS = 3
export const MIN_SEEN_AFTER_SECONDS = 0
export const MAX_SEEN_AFTER_SECONDS = 60

const STORAGE_KEY = 'pat.review.seenAfterSeconds'

function isValidDelay(value: number): boolean {
  return Number.isFinite(value) && value >= MIN_SEEN_AFTER_SECONDS && value <= MAX_SEEN_AFTER_SECONDS
}

function loadInitial(): number {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    if (raw !== null && raw.trim() !== '') {
      const value = Number(raw)
      if (isValidDelay(value)) return value
    }
  } catch {
    // ignore
  }
  return DEFAULT_SEEN_AFTER_SECONDS
}

export const reviewPrefs: { seenAfterSeconds: number } = $state({ seenAfterSeconds: loadInitial() })

/** Returns false (and keeps the current value) when `seconds` is out of range. */
export function setSeenAfterSeconds(seconds: number): boolean {
  if (!isValidDelay(seconds)) return false
  reviewPrefs.seenAfterSeconds = seconds
  try {
    localStorage.setItem(STORAGE_KEY, String(seconds))
  } catch {
    // localStorage unavailable: the choice just won't survive a restart.
  }
  return true
}

/** Test-only: reset to the default so each test starts from a clean state. */
export function resetForTesting(): void {
  reviewPrefs.seenAfterSeconds = DEFAULT_SEEN_AFTER_SECONDS
  try {
    localStorage.removeItem(STORAGE_KEY)
  } catch {
    // ignore
  }
}
