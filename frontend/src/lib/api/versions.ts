// Version history (Layer 2 of the recovery system, see
// database_recovery_system.md): each recording's saved versions of its
// review, saving one, restoring, comparing, pinning and naming, and
// exporting one as a report; the storage it uses.
import { afterReviewChange } from '../reviewChanges'
import { apiGet, apiPost } from './http'
import type {
  ReportResult,
  VersionDiffResult,
  VersionListResult,
  VersionRestoreResult,
  VersionResult,
  VersionUsageResult,
} from './types'

/** The recording's versions, newest first. */
export function listVersions(path: string): Promise<VersionListResult> {
  return apiGet('/files/versions', { path })
}

/** Save a version now, optionally named. */
export function saveVersion(path: string, label: string | null = null): Promise<VersionResult> {
  return apiPost('/files/versions', 'POST', { path, reason: 'manual', label })
}

/**
 * The technician is leaving the recording: a checkpoint of its review, made
 * only when it changed since its newest version (`version` null otherwise).
 */
export function checkpointOnLeave(path: string): Promise<VersionResult> {
  return apiPost('/files/versions', 'POST', { path, reason: 'leave' })
}

/** What restoring the version would change, against the review now. */
export function diffVersion(path: string, versionId: number): Promise<VersionDiffResult> {
  return apiGet(`/files/versions/${versionId}/diff`, { path })
}

/**
 * Makes the version the recording's saved review. The review now is kept as
 * a version first (`kept`), and the restored one stays in the history.
 */
export function restoreVersion(path: string, versionId: number): Promise<VersionRestoreResult> {
  return afterReviewChange(apiPost(`/files/versions/${versionId}/restore`, 'POST', { path }), path)
}

/** Pins or unpins a version (a pinned one is never removed). */
export function pinVersion(path: string, versionId: number, pinned: boolean): Promise<VersionResult> {
  return apiPost(`/files/versions/${versionId}`, 'PATCH', { path, pinned })
}

/** Names a version (null or blank removes the name). */
export function renameVersion(path: string, versionId: number, label: string | null): Promise<VersionResult> {
  return apiPost(`/files/versions/${versionId}`, 'PATCH', { path, label })
}

/** Writes the version as an .xlsx report at `outputPath`, without restoring it. */
export function exportVersion(path: string, versionId: number, outputPath: string): Promise<ReportResult> {
  return apiPost(`/files/versions/${versionId}/export`, 'POST', { path, output_path: outputPath })
}

/** How much space version history takes, against the storage budget. */
export function getVersionUsage(): Promise<VersionUsageResult> {
  return apiGet('/files/versions/usage')
}

/** Removes the oldest checkpoints until version history fits the budget. */
export function thinVersions(): Promise<VersionUsageResult> {
  return apiPost('/files/versions/thin', 'POST')
}
