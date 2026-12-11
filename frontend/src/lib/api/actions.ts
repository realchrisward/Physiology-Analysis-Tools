// The action log (Layer 3 of the recovery system, see
// database_recovery_system.md): undo and redo of review actions, what they
// would do now, the history of a recording or of one beat, mark or range,
// and the review as it was at a moment, kept as a version.
import { afterReviewChange } from '../reviewChanges'
import { apiGet, apiPost } from './http'
import type { ActionListResult, UndoResult, UndoStateResult, VersionResult } from './types'

/** What Undo and Redo would do now for the recording. */
export function getUndoState(path: string): Promise<UndoStateResult> {
  return apiGet('/files/actions/state', { path })
}

/**
 * Undo the recording's latest review action. An action that replaced the
 * whole review answers `needs_restore` with the version to restore instead.
 */
export function undoAction(path: string, restore = false): Promise<UndoResult> {
  // restore: the action replaced the whole review, and restoring the version
  // kept before it was agreed to (after a `needs_restore` answer).
  return afterReviewChange(apiPost('/files/undo', 'POST', { path, restore }), path)
}

export function redoAction(path: string): Promise<UndoResult> {
  return afterReviewChange(apiPost('/files/redo', 'POST', { path }), path)
}

/** The recording's log, newest first. */
export function listActions(path: string, limit = 200): Promise<ActionListResult> {
  return apiGet('/files/actions', { path, limit })
}

/** One beat's, mark's or range's history, newest first. */
export function listTargetActions(
  path: string,
  target: { beat: number } | { mark: number } | { range: number },
): Promise<ActionListResult> {
  if ('beat' in target) return apiGet('/files/actions', { path, beat: target.beat })
  const name = 'mark' in target ? `mark:${target.mark}` : `range:${target.range}`
  return apiGet('/files/actions', { path, target: name })
}

/**
 * The review as it was at a moment, kept as a version named `label`: at
 * `time` (ISO), or just before the log entry `beforeAction`.
 */
export function saveVersionAt(
  path: string,
  moment: { time: string } | { beforeAction: number },
  label: string | null,
): Promise<VersionResult> {
  const body = 'time' in moment ? { path, time: moment.time, label } : { path, before_action: moment.beforeAction, label }
  return apiPost('/files/versions/at', 'POST', body)
}
