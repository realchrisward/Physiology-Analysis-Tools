// Database snapshots (Layer 1 of the recovery system, see
// database_recovery_system.md): the recovery settings, the snapshot list,
// backing up now, restoring the whole database, recovering one recording's
// review from a snapshot, and the startup integrity check.
import { apiGet, apiPost } from './http'
import type {
  DatabaseIntegrityResult,
  RecoverySettings,
  RecoverySettingsResult,
  SnapshotCreateResult,
  SnapshotInfo,
  SnapshotListResult,
  SnapshotRecordingsResult,
  SnapshotRecoverResult,
  SnapshotRef,
  SnapshotRestoreResult,
} from './types'

export function getRecoverySettings(): Promise<RecoverySettingsResult> {
  return apiGet('/settings/recovery')
}

export function putRecoverySettings(settings: RecoverySettings): Promise<RecoverySettingsResult> {
  return apiPost('/settings/recovery', 'PUT', settings)
}

export function listSnapshots(): Promise<SnapshotListResult> {
  return apiGet('/settings/database/snapshots')
}

// Back up now.
export function createSnapshot(): Promise<SnapshotCreateResult> {
  return apiPost('/settings/database/snapshots', 'POST')
}

// Makes the snapshot the live database (the one now is kept first as a
// before-restore snapshot). With no snapshot given: the newest good one.
export function restoreSnapshot(ref: SnapshotRef = {}): Promise<SnapshotRestoreResult> {
  return apiPost('/settings/database/snapshots/restore', 'POST', ref)
}

export function getSnapshotRecordings(snapshot: SnapshotInfo): Promise<SnapshotRecordingsResult> {
  const query: Record<string, string> = { name: snapshot.name, location: snapshot.location }
  if (snapshot.host) query.host = snapshot.host
  return apiGet('/settings/database/snapshots/recordings', query)
}

// Copies one recording's review out of the snapshot as a version of that
// recording (its Version history in the review then restores it).
export function recoverRecording(snapshot: SnapshotInfo, fileId: number): Promise<SnapshotRecoverResult> {
  return apiPost('/settings/database/snapshots/recover', 'POST', {
    name: snapshot.name,
    location: snapshot.location,
    host: snapshot.host,
    file_id: fileId,
  })
}

export function getDatabaseIntegrity(): Promise<DatabaseIntegrityResult> {
  return apiGet('/settings/database/integrity')
}

// Why a snapshot was made, in a few words.
export function snapshotReasonText(reason: string): string {
  switch (reason) {
    case 'daily':
      return 'Daily'
    case 'upgrade':
      return 'Before an app update changed the database'
    case 'reset':
      return 'Before the database was deleted'
    case 'before-restore':
      return 'Before a snapshot was restored'
    case 'cleanup':
      return 'Before a storage clean-up'
    case 'manual':
      return 'Backed up by you'
    default:
      return reason
  }
}
