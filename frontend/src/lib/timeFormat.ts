// How times in a recording are shown: plain seconds (12.5 s), or as a clock
// (m:ss / h:mm:ss), which reads better on long recordings. Only the display
// changes: everything stored, sent and exported stays in seconds.

export type TimeFormat = 'seconds' | 'clock' | 'auto'
export type TimeStyle = 'seconds' | 'clock'

// Automatic switches to the clock for recordings longer than this.
export const AUTO_CLOCK_AFTER_SECONDS = 120

export const TIME_FORMAT_LABEL: Record<TimeFormat, string> = {
  seconds: 'Seconds',
  clock: 'Minutes & hours',
  auto: 'Automatic',
}

export const TIME_FORMAT_HINT: Record<TimeFormat, string> = {
  seconds: 'Every time in seconds from the start, such as 754.25 s.',
  clock: 'Every time as minutes and seconds, or hours, such as 12:34.25 or 1:02:03.',
  auto: `Seconds for short recordings, minutes and hours for those longer than ${AUTO_CLOCK_AFTER_SECONDS / 60} minutes.`,
}

export function isTimeFormat(value: unknown): value is TimeFormat {
  return value === 'seconds' || value === 'clock' || value === 'auto'
}

/** The style a format means for a recording `durationSeconds` long (unknown: seconds). */
export function resolveTimeStyle(format: TimeFormat, durationSeconds: number | null | undefined): TimeStyle {
  if (format !== 'auto') return format
  return durationSeconds != null && Number.isFinite(durationSeconds) && durationSeconds > AUTO_CLOCK_AFTER_SECONDS
    ? 'clock'
    : 'seconds'
}

// Up to `places` decimals, trailing zeros dropped (1.5, not 1.500).
function trimmed(value: number, places: number): string {
  const rounded = Number(value.toFixed(places))
  return String(rounded === 0 ? 0 : rounded)
}

/**
 * `seconds` as text in `style`, with at most `places` decimals. Seconds read
 * "12.5 s" (`unit: false` leaves the unit off); the clock reads "0:12.5",
 * "12:34.25" or "1:02:03".
 */
export function formatTime(
  seconds: number | null | undefined,
  style: TimeStyle,
  places = 4,
  { unit = true }: { unit?: boolean } = {},
): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) return '–'
  if (style === 'seconds') return unit ? `${trimmed(seconds, places)} s` : trimmed(seconds, places)
  const sign = seconds < 0 ? '-' : ''
  // Rounded once, up front, so 59.99996 becomes 1:00 rather than 0:60.
  const factor = 10 ** places
  const total = Math.round(Math.abs(seconds) * factor) / factor
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor((total - hours * 3600) / 60)
  const secs = total - hours * 3600 - minutes * 60
  const whole = Math.floor(secs)
  const fraction = trimmed(secs - whole, places).replace(/^0/, '')
  const ss = `${String(whole).padStart(2, '0')}${fraction === '' || fraction === '0' ? '' : fraction}`
  return hours > 0
    ? `${sign}${hours}:${String(minutes).padStart(2, '0')}:${ss}`
    : `${sign}${minutes}:${ss}`
}

// Tick spacings for the time axis: decimal steps below a second, then steps
// that land on whole minutes and hours, so a clock axis reads 0:15, 0:30, 1:00.
export const TIME_AXIS_INCREMENTS: number[] = [
  0.0001, 0.0002, 0.0005, 0.001, 0.002, 0.005, 0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300,
  600, 900, 1800, 3600, 7200, 10800, 21600, 43200, 86400,
]

/** Decimals a tick label needs when ticks are `increment` seconds apart. */
export function decimalsForIncrement(increment: number): number {
  if (!(increment > 0) || increment >= 1) return 0
  return Math.min(4, Math.ceil(-Math.log10(increment) - 1e-9))
}

/** A time-axis tick label. */
export function formatAxisTime(seconds: number, increment: number, style: TimeStyle): string {
  return formatTime(seconds, style, decimalsForIncrement(increment), { unit: false })
}
