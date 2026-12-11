// Arrhythmia ranges: episodes the reviewer marks from one beat to another (a
// run of premature beats, bigeminy, a bradycardia episode, a stretch of
// dropped beats...). A range notes the rhythm over that time, like a rhythm
// annotation in an annotated ECG database; the beats inside keep their own
// labels, since not every beat of an episode is abnormal (bigeminy alternates
// normal and premature beats).

import type { ArrhythmiaRange } from './api/types'
import { CATEGORY_LABELS, REASSIGNABLE_CATEGORIES, type ReassignableCategory } from './categories'

// The backend refuses a longer note (ARRHYTHMIA_RANGE_NOTE_MAX_LENGTH).
export const RANGE_NOTE_MAX_LENGTH = 2000

function isCategory(name: string): name is ReassignableCategory {
  return (REASSIGNABLE_CATEGORIES as readonly string[]).includes(name)
}

/** The known categories among `names`, in the usual order. */
export function orderedCategories(names: Iterable<string>): ReassignableCategory[] {
  const chosen = new Set(names)
  return REASSIGNABLE_CATEGORIES.filter((name) => chosen.has(name))
}

/** "Premature beat, Skipped beat": a range's categories as text. */
export function rangeCategoryText(names: readonly string[]): string {
  const known = orderedCategories(names)
  return known.length > 0 ? known.map((name) => CATEGORY_LABELS[name]).join(', ') : 'No category'
}

/** Ranges in time order (start, then stop, then id). */
export function sortRanges(ranges: readonly ArrhythmiaRange[]): ArrhythmiaRange[] {
  return [...ranges].sort((a, b) => a.start - b.start || a.stop - b.stop || a.id - b.id)
}

/** The ranges `ts` lies in (start and stop included). */
export function rangesAt(ranges: readonly ArrhythmiaRange[], ts: number): ArrhythmiaRange[] {
  return ranges.filter((range) => ts >= range.start && ts <= range.stop)
}

/** Whether `updated` is a later change than `created` (more than a second after). */
export function changedAfter(created: string | null | undefined, updated: string | null | undefined): boolean {
  if (!updated) return false
  if (!created) return true
  const a = new Date(created).getTime()
  const b = new Date(updated).getTime()
  return Number.isFinite(a) && Number.isFinite(b) ? b - a > 1000 : created !== updated
}

/**
 * The stretch from the first to the last of the beats (`ts`, ascending) that
 * lie in [lo - slack, hi + slack], with how many beats that is; null when
 * fewer than two do. `slack` lets a drag that stops a hair short of a beat
 * still take it.
 */
export function snapSpanToBeats(
  ts: readonly number[],
  a: number,
  b: number,
  slack: number,
): { start: number; stop: number; beats: number } | null {
  const lo = Math.min(a, b) - slack
  const hi = Math.max(a, b) + slack
  let first = -1
  let last = -1
  for (let i = 0; i < ts.length; i++) {
    if (ts[i] < lo) continue
    if (ts[i] > hi) break
    if (first < 0) first = i
    last = i
  }
  if (first < 0 || last <= first) return null
  return { start: ts[first], stop: ts[last], beats: last - first + 1 }
}

/** How many of the beats (`ts`, ascending) lie in [start, stop]. */
export function countBeatsIn(ts: readonly number[], start: number, stop: number): number {
  let count = 0
  for (const value of ts) {
    if (value > stop) break
    if (value >= start) count += 1
  }
  return count
}

/**
 * What the detector flagged between `start` and `stop` (beats it flagged and
 * nobody overruled), as categories to suggest for a new range there.
 */
export function suggestedRangeCategories(
  flagged: readonly { ts: number; category: string; status: string }[],
  start: number,
  stop: number,
): ReassignableCategory[] {
  const found = new Set<string>()
  for (const beat of flagged) {
    if (beat.ts < start || beat.ts > stop || beat.status === 'rejected') continue
    if (isCategory(beat.category)) found.add(beat.category)
  }
  return orderedCategories(found)
}
