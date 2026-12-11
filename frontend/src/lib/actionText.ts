// How the action log's entries read on screen (Undo / Redo titles, the
// "Undone: …" notice, a beat's or period's history, the Activity list).
import type { ReviewAction, ReviewActionState } from './api/types'
import { CATEGORY_LABELS, type ReassignableCategory } from './categories'

const ACTION_TEXT: Record<string, string> = {
  confirm: 'Arrhythmia',
  reject: 'Not arrhythmia',
  reassign: 'Category changed',
  set_categories: 'Categories changed',
  set_uncertain: 'Unsure mark changed',
  seen: 'Looked at',
  clear_decision: 'Decision cleared',
  unreview: 'Marked unreviewed',
  remove_flag: 'Flag removed',
  add_beat: 'Beat added',
  delete_beat: 'Beat removed',
  add_mark: 'Bad data marked',
  move_mark: 'Bad-data mark changed',
  delete_mark: 'Bad-data mark removed',
  add_range: 'Period arrhythmia added',
  edit_range: 'Period arrhythmia changed',
  delete_range: 'Period arrhythmia deleted',
  undo: 'Undone',
  redo: 'Redone',
}

// A bulk entry's target: what replaced the whole review.
const BULK_TEXT: Record<string, string> = {
  report: 'Review replaced by a report',
  restore: 'Version restored',
  redetect: 'Beats detected again',
  channel: 'Channel switched',
  fresh: 'Started fresh',
  earlier: 'Earlier review continued',
}

/** The beat time a `beat:<ts>` target names (null for another target). */
export function targetBeatTs(target: string | null): number | null {
  if (!target?.startsWith('beat:')) return null
  const ts = Number(target.slice(5))
  return Number.isFinite(ts) ? ts : null
}

/** What the entry did, in a few words ("Arrhythmia", "Bad data marked"). */
export function actionName(entry: Pick<ReviewAction, 'action' | 'target'>): string {
  if (entry.action === 'bulk') return BULK_TEXT[entry.target ?? ''] ?? 'Review replaced'
  return ACTION_TEXT[entry.action] ?? entry.action
}

/** The entry with what it was done to ("Arrhythmia: beat at 12.345 s"). */
export function describeAction(
  entry: Pick<ReviewAction, 'action' | 'target'>,
  formatTs: (ts: number) => string = (ts) => `${ts.toFixed(3)} s`,
): string {
  const name = actionName(entry)
  if (entry.action === 'bulk') return name
  const ts = targetBeatTs(entry.target)
  if (ts !== null) return `${name}: beat at ${formatTs(ts)}`
  return name
}

function categoryList(names: string[] | undefined): string {
  return (names ?? []).map((name) => CATEGORY_LABELS[name as ReassignableCategory] ?? name).join(', ')
}

const REVIEW_TEXT: Record<string, string> = {
  unreviewed: 'Unreviewed',
  reviewed: 'Looked at',
  confirmed: 'Arrhythmia',
  rejected: 'Not arrhythmia',
}

/** A target's state as one short line (a beat's review, a span). */
export function describeState(
  target: string | null,
  state: ReviewActionState | null,
  formatTs: (ts: number) => string = (ts) => `${ts.toFixed(3)} s`,
): string {
  if (state === null) return 'none'
  if (target?.startsWith('beat:')) {
    let text = REVIEW_TEXT[state.review_state ?? ''] ?? state.review_state ?? ''
    const categories = categoryList(state.categories)
    if (categories) text += ` (${categories})`
    if (state.uncertain) text += ', unsure'
    return text
  }
  let text = state.start != null && state.stop != null ? `${formatTs(state.start)} – ${formatTs(state.stop)}` : ''
  if (target?.startsWith('range:')) {
    const categories = categoryList(state.categories)
    if (categories) text += `: ${categories}`
    if (state.uncertain) text += ', unsure'
    if (state.note) text += ` – “${state.note}”`
  }
  return text
}
