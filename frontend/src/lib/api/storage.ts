// Storage cleanup (section 7 of database_recovery_system.md): what the review
// database holds, the recordings whose reviews could be cleaned up, archiving
// and removing them, importing an archive back, and compacting the database.
import { apiGet, apiPost } from './http'
import type {
  ArchiveImportResult,
  CleanupCandidatesResult,
  CleanupResult,
  CompactResult,
  StorageKey,
  StorageUsageResult,
} from './types'

export function getStorageUsage(): Promise<StorageUsageResult> {
  return apiGet('/settings/storage')
}

export function getCleanupCandidates(): Promise<CleanupCandidatesResult> {
  return apiGet('/settings/storage/cleanup-candidates')
}

// A database snapshot first, then each recording archived (.xlsx report and
// .review.zip) and removed.
export function cleanUp(items: StorageKey[]): Promise<CleanupResult> {
  return apiPost('/settings/storage/cleanup', 'POST', { items })
}

export function importArchive(path: string): Promise<ArchiveImportResult> {
  return apiPost('/settings/storage/archive/import', 'POST', { path })
}

export function compactDatabase(): Promise<CompactResult> {
  return apiPost('/settings/storage/compact', 'POST')
}
