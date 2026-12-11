<script lang="ts">
  import { onMount } from 'svelte'
  import {
    createSnapshot,
    getSnapshotRecordings,
    listSnapshots,
    recoverRecording,
    restoreSnapshot,
    snapshotReasonText,
  } from '../../lib/api/recovery'
  import type { SnapshotInfo, SnapshotListResult, SnapshotRecording } from '../../lib/api/types'
  import { fileNameOf, formatBytes, formatEditTime, shortFolder } from '../../lib/format'
  import ConfirmDialog from '../shared/ConfirmDialog.svelte'
  import Icon from '../shared/Icon.svelte'

  // Settings > Database > Snapshots: the dated copies of the whole review
  // database (Layer 1 of the recovery system), backing up now, restoring one,
  // and recovering a single recording's review out of one.

  type ListState = 'loading' | 'loaded' | 'error'
  let listState: ListState = $state('loading')
  let listError: string | null = $state(null)
  let list = $state<SnapshotListResult | null>(null)
  let snapshots: SnapshotInfo[] = $derived(list?.snapshots ?? [])

  let backingUp = $state(false)
  let backupMessage: string | null = $state(null)
  let backupError: string | null = $state(null)

  // The snapshot the restore question is about, and the restore in flight.
  let confirmRestore: SnapshotInfo | null = $state(null)
  let restoring = $state(false)
  let restoreError: string | null = $state(null)

  // The snapshot whose recordings are listed (to recover one), keyed.
  let openKey: string | null = $state(null)
  let recordingsState: ListState = $state('loading')
  let recordingsError: string | null = $state(null)
  let recordings: SnapshotRecording[] = $state([])
  let search = $state('')
  let recoveringId: number | null = $state(null)
  let recoverMessage: string | null = $state(null)
  let recoverError: string | null = $state(null)

  let busy = $derived(backingUp || restoring || recoveringId !== null)

  function keyOf(item: SnapshotInfo): string {
    return `${item.location}|${item.host ?? ''}|${item.name}`
  }

  async function load() {
    const result = await listSnapshots()
    if (result.status === 'error') {
      listState = 'error'
      listError = result.error ?? 'Could not list the snapshots.'
      return
    }
    list = result
    listState = 'loaded'
  }

  onMount(load)

  async function backUpNow() {
    backingUp = true
    backupMessage = null
    backupError = null
    const result = await createSnapshot()
    backingUp = false
    if (result.status === 'error' || !result.snapshot) {
      backupError = result.error ?? 'Could not back up the database.'
      return
    }
    backupMessage = `Backed up: ${formatBytes(result.snapshot.zip_bytes)} snapshot made ${formatEditTime(result.snapshot.created_at ?? '')}.`
    await load()
  }

  async function restore(item: SnapshotInfo) {
    confirmRestore = null
    restoring = true
    restoreError = null
    const result = await restoreSnapshot({ name: item.name, location: item.location, host: item.host })
    if (result.status === 'error') {
      restoring = false
      restoreError = result.error ?? 'Could not restore the snapshot.'
      return
    }
    // Every review the window holds now describes the database that was
    // replaced: start over from the restored one, as Delete database does.
    window.location.reload()
  }

  async function toggleRecordings(item: SnapshotInfo) {
    const key = keyOf(item)
    recoverMessage = null
    recoverError = null
    if (openKey === key) {
      openKey = null
      return
    }
    openKey = key
    search = ''
    recordings = []
    recordingsState = 'loading'
    recordingsError = null
    const result = await getSnapshotRecordings(item)
    if (openKey !== key) return
    if (result.status === 'error') {
      recordingsState = 'error'
      recordingsError = result.error ?? 'Could not read the snapshot.'
      return
    }
    recordings = result.recordings ?? []
    recordingsState = 'loaded'
  }

  async function recover(item: SnapshotInfo, recording: SnapshotRecording) {
    recoveringId = recording.file_id
    recoverMessage = null
    recoverError = null
    const result = await recoverRecording(item, recording.file_id)
    recoveringId = null
    if (result.status === 'error') {
      recoverError = result.error ?? 'Could not recover the review.'
      return
    }
    recoverMessage =
      `The review of ${fileNameOf(recording.path)} from this snapshot is now one of its versions. ` +
      'Open the recording and restore it from Version history in the Graph & data panel.'
  }

  let shownRecordings = $derived.by(() => {
    const needle = search.trim().toLowerCase()
    return needle ? recordings.filter((r) => r.path.toLowerCase().includes(needle)) : recordings
  })

  function holds(item: SnapshotInfo): string {
    const parts: string[] = []
    if (item.recordings !== null) parts.push(`${item.recordings.toLocaleString()} recording${item.recordings === 1 ? '' : 's'}`)
    if (item.beats !== null) parts.push(`${item.beats.toLocaleString()} beats`)
    parts.push(formatBytes(item.zip_bytes))
    return parts.join(' · ')
  }

  function recordingHolds(r: SnapshotRecording): string {
    return [
      `${r.beats.toLocaleString()} beats`,
      `${r.decided.toLocaleString()} with a decision`,
      ...(r.bad_data_marks ? [`${r.bad_data_marks} bad-data range${r.bad_data_marks === 1 ? '' : 's'}`] : []),
      ...(r.arrhythmia_ranges ? [`${r.arrhythmia_ranges} arrhythmia period${r.arrhythmia_ranges === 1 ? '' : 's'}`] : []),
    ].join(' · ')
  }
</script>

<fieldset data-testid="database-snapshots">
  <legend>Snapshots</legend>
  <p class="note">
    A copy of the whole review database is kept every day you use the app (when something changed), before an app
    update changes it, before it is deleted, and before a snapshot is restored. Restore one to go back to it, or
    recover a single recording's review from it.
  </p>

  <div class="actions">
    <button type="button" class="btn" data-testid="backup-now-button" disabled={busy} onclick={backUpNow}>
      <Icon name="history" size={14} />
      {backingUp ? 'Backing up…' : 'Back up now'}
    </button>
    {#if list?.directory}
      <code class="folder" title="Where snapshots are kept">{list.directory}</code>
    {/if}
  </div>
  {#if backupMessage}<p class="text-success small" data-testid="backup-now-message">{backupMessage}</p>{/if}
  {#if backupError}<p class="text-danger small" data-testid="backup-now-error">{backupError}</p>{/if}
  {#if restoring}<p class="text-muted small" data-testid="snapshot-restoring">Restoring the snapshot…</p>{/if}
  {#if restoreError}<p class="text-danger small" data-testid="snapshot-restore-error">{restoreError}</p>{/if}

  {#if list?.last_error}
    <p class="banner banner-error small" data-testid="snapshot-last-error">
      The last daily snapshot failed{list.last_error_at ? ` (${formatEditTime(list.last_error_at)})` : ''}:
      {list.last_error}
    </p>
  {/if}
  {#if list?.second_location}
    <p class="small" class:text-danger={!!list.second_location.error} class:text-muted={!list.second_location.error}
      data-testid="second-location-status">
      {#if list.second_location.error}
        Copying to the second location failed: {list.second_location.error}
      {:else if list.second_location.synced_at}
        Also copied to {list.second_location.path} (last {formatEditTime(list.second_location.synced_at)}).
      {:else}
        Also copied to {list.second_location.path}.
      {/if}
    </p>
  {/if}

  {#if listState === 'loading'}
    <p class="text-muted small">Loading…</p>
  {:else if listState === 'error'}
    <p class="text-danger small">Could not list the snapshots: {listError}</p>
  {:else if snapshots.length === 0}
    <p class="text-muted small" data-testid="snapshots-empty">
      No snapshots yet. The first daily one is made shortly after the app starts.
    </p>
  {:else}
    <ul class="snapshot-list" data-testid="snapshot-list">
      {#each snapshots as item (keyOf(item))}
        <li class="snapshot" data-testid="snapshot-row">
          <div class="snapshot-main">
            <div class="snapshot-title">
              <strong>{item.created_at ? formatEditTime(item.created_at) : item.name}</strong>
              <span class="reason">{snapshotReasonText(item.reason)}</span>
              {#if item.location === 'second'}
                <span class="tag" title={`In the second location, from ${item.host ?? 'another computer'}`}>
                  Second location{item.host ? ` · ${item.host}` : ''}
                </span>
              {/if}
            </div>
            <div class="text-muted small">{holds(item)}</div>
            {#if item.integrity === 'unchecked'}
              <div class="text-warning small">
                Kept as found: the database was damaged when this was made{item.detail ? ` (${item.detail})` : ''}.
              </div>
            {/if}
            {#if !item.restorable}
              <div class="text-warning small">Made by a newer version of the app: update the app to restore it.</div>
            {/if}
          </div>
          <div class="snapshot-actions">
            <button type="button" class="btn btn-sm" disabled={busy || !item.restorable}
              aria-expanded={openKey === keyOf(item)} data-testid="snapshot-recover-toggle"
              onclick={() => toggleRecordings(item)}>
              Recover a recording
            </button>
            <button type="button" class="btn btn-sm" disabled={busy || !item.restorable}
              data-testid="snapshot-restore-button" onclick={() => (confirmRestore = item)}>
              Restore…
            </button>
          </div>

          {#if openKey === keyOf(item)}
            <div class="recordings" data-testid="snapshot-recordings">
              {#if recordingsState === 'loading'}
                <p class="text-muted small">Reading the snapshot…</p>
              {:else if recordingsState === 'error'}
                <p class="text-danger small">{recordingsError}</p>
              {:else if recordings.length === 0}
                <p class="text-muted small">This snapshot holds no reviews.</p>
              {:else}
                {#if recordings.length > 6}
                  <input class="search" type="search" placeholder="Find a recording" bind:value={search}
                    aria-label="Find a recording in the snapshot" />
                {/if}
                {#if recoverMessage}<p class="text-success small" data-testid="snapshot-recover-message">{recoverMessage}</p>{/if}
                {#if recoverError}<p class="text-danger small">{recoverError}</p>{/if}
                <ul class="recording-list">
                  {#each shownRecordings as recording (recording.file_id)}
                    <li class="recording">
                      <div class="recording-main">
                        <span class="recording-name" title={recording.path}>{fileNameOf(recording.path)}</span>
                        <span class="text-muted small">{shortFolder(recording.path)}</span>
                        <span class="small">
                          {recordingHolds(recording)}{recording.saved_at ? ` · saved ${formatEditTime(recording.saved_at)}` : ''}
                        </span>
                        {#if !recording.on_disk}
                          <span class="text-warning small">Not on disk any more.</span>
                        {:else if recording.changed_on_disk}
                          <span class="text-warning small">The file was saved again since this snapshot.</span>
                        {/if}
                      </div>
                      <button type="button" class="btn btn-sm" disabled={busy}
                        data-testid="snapshot-recover-button" onclick={() => recover(item, recording)}>
                        {recoveringId === recording.file_id ? 'Recovering…' : 'Recover'}
                      </button>
                    </li>
                  {/each}
                </ul>
              {/if}
            </div>
          {/if}
        </li>
      {/each}
    </ul>
  {/if}
</fieldset>

{#if confirmRestore}
  {@const item = confirmRestore}
  <ConfirmDialog
    title="Restore this snapshot?"
    confirmLabel="Restore snapshot"
    danger
    testid="snapshot-restore-confirm"
    onConfirm={() => restore(item)}
    onCancel={() => (confirmRestore = null)}
  >
    {#snippet body()}
      <p>
        Every recording's saved review is replaced by the snapshot from
        <strong>{item.created_at ? formatEditTime(item.created_at) : item.name}</strong>{item.recordings !== null
          ? ` (${item.recordings.toLocaleString()} recording${item.recordings === 1 ? '' : 's'})`
          : ''}.
      </p>
      <p class="text-muted">
        The database as it is now is kept first as a snapshot, so you can come back to it. The app reloads afterwards.
      </p>
    {/snippet}
  </ConfirmDialog>
{/if}

<style>
  .note {
    margin: 0 0 var(--space-3);
    font-size: var(--font-size-sm);
    color: var(--color-text-muted);
  }

  .small {
    font-size: var(--font-size-sm);
    margin: var(--space-1) 0;
  }

  .actions {
    display: flex;
    align-items: center;
    gap: var(--space-3);
    flex-wrap: wrap;
  }

  .folder {
    font-family: var(--font-mono);
    font-size: var(--font-size-xs, 0.75rem);
    color: var(--color-text-muted);
    overflow-wrap: anywhere;
  }

  .snapshot-list,
  .recording-list {
    list-style: none;
    margin: var(--space-3) 0 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: var(--space-2);
  }

  .snapshot {
    display: grid;
    grid-template-columns: 1fr auto;
    gap: var(--space-2) var(--space-3);
    padding: var(--space-2) var(--space-3);
    border: 1px solid var(--color-border);
    border-radius: var(--radius-sm);
  }

  .snapshot-title {
    display: flex;
    align-items: baseline;
    gap: var(--space-2);
    flex-wrap: wrap;
  }

  .reason {
    font-size: var(--font-size-sm);
  }

  .tag {
    font-size: var(--font-size-xs, 0.75rem);
    padding: 0 var(--space-2);
    border-radius: var(--radius-sm);
    background: var(--color-accent-soft);
    color: var(--color-accent);
  }

  .snapshot-actions {
    display: flex;
    gap: var(--space-2);
    align-items: flex-start;
  }

  .recordings {
    grid-column: 1 / -1;
    border-top: 1px solid var(--color-border);
    padding-top: var(--space-2);
  }

  .search {
    width: 100%;
    margin-bottom: var(--space-2);
  }

  .recording {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: var(--space-3);
  }

  .recording-main {
    display: flex;
    flex-direction: column;
    min-width: 0;
  }

  .recording-name {
    font-weight: 600;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
</style>
