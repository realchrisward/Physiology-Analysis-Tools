import { apiPost } from './http'
import type { BeatDetectionResult, BeatSettingsModel } from './types'

// `settings`: the recording's own detection settings; left out, the
// session's defaults are used.
export function detectBeats(path: string, channel: string, settings?: BeatSettingsModel): Promise<BeatDetectionResult> {
  return apiPost('/beats/detect', 'POST', settings ? { path, channel, settings } : { path, channel })
}
