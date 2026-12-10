// Detection settings per recording, next to the session's defaults.
//
// Settings › Detection defaults holds what every detection uses. The review's
// Graph & data panel can give one recording settings of its own: those are
// kept here for the session and sent with that recording's detect requests
// (the backend uses and records them, see backend/recording_settings.py).
// A recording nobody customised follows the defaults, including later changes
// to them.

import { getSettings } from '../api/settings'
import type { ArrhythmiaSettingsModel, BeatSettingsModel, SettingsPayload } from '../api/types'

export type SettingsKind = 'beat' | 'arrhythmia'

// The session's defaults as last read (null until loaded, or if that failed).
export const detectionDefaults: { value: SettingsPayload | null; error: string | null } = $state({
  value: null,
  error: null,
})

let defaultsRequest: Promise<SettingsPayload | null> | null = null

/** Loads the defaults once (again with `force`); resolves to them, or null. */
export function loadDetectionDefaults(force = false): Promise<SettingsPayload | null> {
  if (defaultsRequest && !force) return defaultsRequest
  const request = getSettings()
    .then((result) => {
      if ('error' in result) {
        detectionDefaults.error = result.error ?? 'Could not load the detection settings'
        return detectionDefaults.value
      }
      setDetectionDefaults(result)
      return result
    })
    .catch(() => {
      detectionDefaults.error = 'Could not load the detection settings'
      return detectionDefaults.value
    })
  defaultsRequest = request
  // A failed load is tried again next time rather than remembered.
  void request.then((value) => {
    if (value === null && defaultsRequest === request) defaultsRequest = null
  })
  return request
}

/** The defaults changed (Settings saved, or "Use as default"). */
export function setDetectionDefaults(value: SettingsPayload): void {
  detectionDefaults.value = { beat: { ...value.beat }, arrhythmia: { ...value.arrhythmia } }
  detectionDefaults.error = null
  defaultsRequest = Promise.resolve(detectionDefaults.value)
  // Recordings that follow the defaults follow them here too.
  for (const entry of Object.values(recordingSettings)) {
    if (!entry.beatCustom) entry.beat = { ...value.beat }
    if (!entry.arrhythmiaCustom) entry.arrhythmia = { ...value.arrhythmia }
  }
}

export interface RecordingSettingsEntry {
  beat: BeatSettingsModel
  arrhythmia: ArrhythmiaSettingsModel
  // Whether the recording has settings of its own (otherwise `beat` /
  // `arrhythmia` are just a copy of the defaults, kept for the form).
  beatCustom: boolean
  arrhythmiaCustom: boolean
}

export const recordingSettings: Record<string, RecordingSettingsEntry> = $state({})

/** Keys whose values differ between `a` and `b`. */
export function differingKeys<T extends object>(a: T, b: T): (keyof T)[] {
  return (Object.keys(a) as (keyof T)[]).filter((key) => a[key] !== b[key])
}

/**
 * A saved snapshot laid over the defaults, field by field: one saved by an
 * older version may lack a field added since (or hold one since removed).
 */
function overDefaults<T extends object>(defaults: T, saved: Partial<T> | null | undefined): T | null {
  if (!saved) return null
  const merged = { ...defaults }
  for (const key of Object.keys(defaults) as (keyof T)[]) {
    if (saved[key] !== undefined) merged[key] = saved[key] as T[keyof T]
  }
  return merged
}

/**
 * Creates the recording's entry if it has none: from the settings its saved
 * review was detected with when those differ from the defaults, else from
 * the defaults. An existing entry (edited this session) is left alone.
 */
export function ensureRecordingSettings(
  path: string,
  defaults: SettingsPayload,
  saved?: { beat?: BeatSettingsModel | null; arrhythmia?: ArrhythmiaSettingsModel | null },
): RecordingSettingsEntry {
  const existing = recordingSettings[path]
  if (existing) return existing
  const savedBeat = overDefaults(defaults.beat, saved?.beat)
  const savedArrhythmia = overDefaults(defaults.arrhythmia, saved?.arrhythmia)
  const beatCustom = savedBeat !== null && differingKeys(savedBeat, defaults.beat).length > 0
  const arrhythmiaCustom =
    savedArrhythmia !== null && differingKeys(savedArrhythmia, defaults.arrhythmia).length > 0
  recordingSettings[path] = {
    beat: { ...(beatCustom && savedBeat ? savedBeat : defaults.beat) },
    arrhythmia: { ...(arrhythmiaCustom && savedArrhythmia ? savedArrhythmia : defaults.arrhythmia) },
    beatCustom,
    arrhythmiaCustom,
  }
  return recordingSettings[path]
}

/** How many of the recording's `kind` settings differ from the defaults. */
export function differCount(path: string, kind: SettingsKind): number {
  const entry = recordingSettings[path]
  const defaults = detectionDefaults.value
  if (!entry || !defaults) return 0
  if (!(kind === 'beat' ? entry.beatCustom : entry.arrhythmiaCustom)) return 0
  return kind === 'beat'
    ? differingKeys(entry.beat, defaults.beat).length
    : differingKeys(entry.arrhythmia, defaults.arrhythmia).length
}

/** The recording's own beat settings to send, or undefined to use the defaults. */
export function beatOverride(path: string): BeatSettingsModel | undefined {
  const entry = recordingSettings[path]
  return entry && differCount(path, 'beat') > 0 ? { ...entry.beat } : undefined
}

/** The recording's own arrhythmia settings to send, or undefined. */
export function arrhythmiaOverride(path: string): ArrhythmiaSettingsModel | undefined {
  const entry = recordingSettings[path]
  return entry && differCount(path, 'arrhythmia') > 0 ? { ...entry.arrhythmia } : undefined
}

/** A field of the recording's `kind` settings was edited. */
export function markCustom(path: string, kind: SettingsKind): void {
  const entry = recordingSettings[path]
  if (!entry) return
  if (kind === 'beat') entry.beatCustom = true
  else entry.arrhythmiaCustom = true
}

/** The recording follows the defaults again for `kind`. */
export function resetToDefaults(path: string, kind: SettingsKind): void {
  const entry = recordingSettings[path]
  const defaults = detectionDefaults.value
  if (!entry || !defaults) return
  if (kind === 'beat') {
    entry.beat = { ...defaults.beat }
    entry.beatCustom = false
  } else {
    entry.arrhythmia = { ...defaults.arrhythmia }
    entry.arrhythmiaCustom = false
  }
}

/** The recording left the session. */
export function forgetRecordingSettings(paths: string[]): void {
  for (const path of paths) delete recordingSettings[path]
}

/** Test-only. */
export function resetForTesting(): void {
  for (const path of Object.keys(recordingSettings)) delete recordingSettings[path]
  detectionDefaults.value = null
  detectionDefaults.error = null
  defaultsRequest = null
}
