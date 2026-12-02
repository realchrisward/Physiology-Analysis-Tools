/**
 * A measured value rounded to at most `places` decimals, without trailing
 * zeros ("12.3457", "75", "0.1"). A missing value (none before the first beat,
 * for example) is shown as "–".
 */
export function formatDecimal(value: number | null | undefined, places = 4): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '–'
  const rounded = Number(value.toFixed(places))
  return String(rounded === 0 ? 0 : rounded)
}

/**
 * "24 Sep 2026, 14:32" in the viewer's locale and time zone, for an ISO
 * timestamp from the backend. An unreadable value is shown as it came rather
 * than as "Invalid Date".
 */
export function formatEditTime(iso: string): string {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return iso
  return date.toLocaleString(undefined, {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}

/** How long until `iso` ("5 days left", "less than a day left", "expired"). */
export function formatTimeLeft(iso: string, now: number = Date.now()): string {
  const ms = new Date(iso).getTime() - now
  if (!Number.isFinite(ms)) return ''
  if (ms <= 0) return 'expired'
  const days = Math.floor(ms / 86400000)
  if (days === 0) return 'less than a day left'
  return `${days} ${days === 1 ? 'day' : 'days'} left`
}

function startOfDay(ms: number): number {
  const date = new Date(ms)
  date.setHours(0, 0, 0, 0)
  return date.getTime()
}

function plural(count: number, unit: string): string {
  return `${count} ${unit}${count === 1 ? '' : 's'} ago`
}

/**
 * "just now", "5 minutes ago", "3 hours ago", "yesterday at 14:32",
 * "3 days ago", or a plain date once it is a week or more old. Days are
 * calendar days, so 23:50 last night is "yesterday" at 00:10 rather than
 * "0 hours ago".
 */
export function formatRelativeTime(ts: number, now: number = Date.now()): string {
  const diffMs = now - ts
  if (!Number.isFinite(ts) || diffMs < 0) return 'just now'

  const minutes = Math.floor(diffMs / 60000)
  if (minutes < 1) return 'just now'
  if (minutes < 60) return plural(minutes, 'minute')

  const dayDiff = Math.round((startOfDay(now) - startOfDay(ts)) / 86400000)
  if (dayDiff === 0) return plural(Math.floor(minutes / 60), 'hour')

  const date = new Date(ts)
  if (dayDiff === 1) {
    const time = date.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' })
    return `yesterday at ${time}`
  }
  if (dayDiff < 7) return plural(dayDiff, 'day')
  return date.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' })
}

/** "24 Sep 2026" for an ISO timestamp; an unreadable value is shown as it came. */
export function formatDate(iso: string): string {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return iso
  return date.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' })
}

export type RecencyGroup = 'Today' | 'Yesterday' | 'Earlier this week' | 'Older'

/** Which "Today / Yesterday / Earlier this week / Older" heading a time falls under (calendar days). */
export function recencyGroup(ts: number, now: number = Date.now()): RecencyGroup {
  const dayDiff = Math.round((startOfDay(now) - startOfDay(ts)) / 86400000)
  if (dayDiff <= 0) return 'Today'
  if (dayDiff === 1) return 'Yesterday'
  if (dayDiff < 7) return 'Earlier this week'
  return 'Older'
}

/** The file name at the end of a path ("C:\data\a.adicht" → "a.adicht"). */
export function fileNameOf(path: string): string {
  return path.split(/[\\/]/).pop() || path
}

/**
 * The folder a file is in, shortened to its last two parts for a list row
 * ("C:\Users\me\Data\ECG_Traces\a.adicht" → "…\Data\ECG_Traces"). The full
 * path belongs in the row's tooltip.
 */
export function shortFolder(path: string): string {
  const separator = path.includes('\\') ? '\\' : '/'
  const parts = path.split(/[\\/]/)
  parts.pop()
  const folders = parts.filter(Boolean)
  if (folders.length === 0) return ''
  if (folders.length <= 2) return parts.join(separator)
  return `…${separator}${folders.slice(-2).join(separator)}`
}

/** A heart rate to at most two decimals ("471.47"), not "471.4702384650006". */
export function formatHeartRate(hr: number): string {
  return String(Math.round(hr * 100) / 100)
}

/**
 * A length of time in seconds as "42.5s", "12m 05s" or "2h 05m" - seconds
 * under a minute, minutes and seconds under an hour, hours and minutes after.
 */
export function formatDuration(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) return '—'
  const rounded = Math.round(seconds * 10) / 10
  if (rounded < 60) return `${rounded}s`
  const total = Math.round(seconds)
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  if (hours > 0) return `${hours}h ${String(minutes).padStart(2, '0')}m`
  return `${minutes}m ${String(total % 60).padStart(2, '0')}s`
}

/** "1.4 MB" style human-readable file size (binary/1024-based units). */
export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return '—'
  if (bytes < 1024) return `${bytes} B`
  const units = ['KB', 'MB', 'GB', 'TB']
  let value = bytes / 1024
  let unitIndex = 0
  while (value >= 1024 && unitIndex < units.length - 1) {
    value /= 1024
    unitIndex++
  }
  return `${value.toFixed(value < 10 ? 2 : 1)} ${units[unitIndex]}`
}
