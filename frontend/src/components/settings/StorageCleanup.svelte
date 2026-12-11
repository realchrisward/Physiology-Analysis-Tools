<script lang="ts">
  import { onMount } from 'svelte'
  import { cleanUp, compactDatabase, getCleanupCandidates, getStorageUsage, importArchive } from '../../lib/api/storage'
  import type {
    CleanupCandidate,
    CleanupCandidatesResult,
    CleanupGroup,
    CleanupResult,
    StorageUsageResult,
  } from '../../lib/api/types'
  import { fileNameOf, formatBytes, formatEditTime, shortFolder } from '../../lib/format'
  import ConfirmDialog from '../shared/ConfirmDialog.svelte'
  import Icon from '../shared/Icon.svelte'

  // Settings > Database > Storage: what the review database holds, the
  // recordings whose saved reviews could go (no longer on disk, saved again
  // on disk since, not opened for the months chosen in Settings > Recovery),
  // and cleaning them up: nothing goes silently, a snapshot is taken first and
  // each recording is archived (an .xlsx report and a .review.zip) before it
  // is removed. An archive can be imported back.

  type LoadState = 'loading' | 'loaded' | 'error'
  let usage = $state<StorageUsageResult | null>(null)
  let listState: LoadState = $state('loading')
  let listError: string | null = $state(null)
  let found = $state<CleanupCandidatesResult | null>(null)
  let candidates: CleanupCandidate[] = $derived(found?.candidates ?? [])
  // Ticked recordings, by keyOf.
  let ticked = $state<Record<string, boolean>>({})

  let confirming = $state(false)
  let cleaning = $state(false)
  let cleanResult = $state<CleanupResult | null>(null)
  let cleanError: string | null = $state(null)

  let importing = $state(false)
  let importMessage: string | null = $state(null)
  let importError: string | null = $state(null)

  let confirmCompact = $state(false)
  let compacting = $state(false)
  let compactMessage: string | null = $state(null)
  let compactError: string | null = $state(null)

  let busy = $derived(cleaning || importing || compacting)

  function keyOf(item: { path: string; size: number; mtime: number }): string {
    return `${item.path}\n${item.size}\n${item.mtime}`
  }

  async function loadUsage() {
    const result = await getStorageUsage()
    if (result.status === 'ok') usage = result
  }

  async function loadCandidates() {
    const result = await getCleanupCandidates()
    if (result.status !== 'ok') {
      listState = 'error'
      listError = result.error ?? 'Could not list what could be cleaned up.'
      return
    }
    found = { ...result, candidates: result.candidates ?? [] }
    ticked = Object.fromEntries((result.candidates ?? []).map((c) => [keyOf(c), c.suggested]))
    listState = 'loaded'
  }

  onMount(() => {
    void loadUsage()
    void loadCandidates()
  })

  const GROUPS: CleanupGroup[] = ['missing', 'earlier', 'old']

  function groupTitle(group: CleanupGroup): string {
    switch (group) {
      case 'missing':
        return 'Recordings no longer on disk'
      case 'earlier':
        return 'Earlier versions of recordings saved again since'
      default:
        return `Not opened in ${found?.cleanup_after_months ?? 0} months`
    }
  }

  function groupNote(group: CleanupGroup): string {
    switch (group) {
      case 'missing':
        return 'The recording file was moved, renamed or deleted. If it is on a drive that is not connected now, it only looks missing.'
      case 'earlier':
        return 'The recording was changed on disk after this review was made, and its review was not continued.'
      default:
        return 'Not opened for a long time.'
    }
  }

  let grouped = $derived(
    GROUPS.map((group) => ({ group, items: candidates.filter((c) => c.group === group) })).filter(
      (g) => g.items.length > 0,
    ),
  )
  let chosen = $derived(candidates.filter((c) => ticked[keyOf(c)]))
  let chosenBytes = $derived(chosen.reduce((sum, c) => sum + c.bytes, 0))

  function setGroup(group: CleanupGroup, value: boolean) {
    const next = { ...ticked }
    for (const c of candidates) if (c.group === group) next[keyOf(c)] = value
    ticked = next
  }

  function plural(n: number, word: string, many = `${word}s`): string {
    return `${n.toLocaleString()} ${n === 1 ? word : many}`
  }

  function progress(c: CleanupCandidate): string {
    if (!c.has_review) return 'No saved review'
    return [
      plural(c.beats, 'beat'),
      `${c.reviewed.toLocaleString()} reviewed`,
      `${c.decided.toLocaleString()} with a decision`,
      ...(c.uncertain ? [`${c.uncertain.toLocaleString()} uncertain`] : []),
      ...(c.bad_data_marks ? [plural(c.bad_data_marks, 'bad-data range')] : []),
      ...(c.arrhythmia_ranges ? [plural(c.arrhythmia_ranges, 'arrhythmia period')] : []),
    ].join(' · ')
  }

  function history(c: CleanupCandidate): string {
    const parts = [plural(c.versions, 'version')]
    if (c.actions) parts.push(plural(c.actions, 'logged change'))
    return parts.join(' · ')
  }

  function when(c: CleanupCandidate): string {
    const parts: string[] = []
    if (c.group === 'earlier' || c.group === 'missing') {
      parts.push(`file of ${formatEditTime(new Date(c.mtime * 1000).toISOString())}`)
    }
    parts.push(c.last_opened_at ? `opened ${formatEditTime(c.last_opened_at)}` : 'never opened since this was recorded')
    if (c.last_changed_at) parts.push(`changed ${formatEditTime(c.last_changed_at)}`)
    return parts.join(' · ')
  }

  async function runCleanup() {
    confirming = false
    cleaning = true
    cleanResult = null
    cleanError = null
    try {
      const result = await cleanUp(chosen.map((c) => ({ path: c.path, size: c.size, mtime: c.mtime })))
      if (result.status !== 'ok') {
        cleanError = result.error ?? 'Could not clean up.'
        return
      }
      cleanResult = result
    } finally {
      cleaning = false
    }
    await Promise.all([loadUsage(), loadCandidates()])
  }

  async function chooseArchive() {
    const picked = await window.api?.pickArchive?.(usage?.archive_dir ?? undefined)
    if (!picked) return
    importing = true
    importMessage = null
    importError = null
    try {
      const result = await importArchive(picked)
      if (result.status !== 'ok' || !result.recording) {
        importError = result.error ?? 'Could not import the archive.'
        return
      }
      const name = fileNameOf(result.recording.path)
      const extra: string[] = []
      if (result.versions) extra.push(plural(result.versions, 'version'))
      if (result.actions) extra.push(plural(result.actions, 'logged change'))
      const brought = extra.length ? ` Brought back ${extra.join(' and ')}.` : ''
      if (result.review_restored) {
        importMessage = `The review of ${name} is back.${brought}`
      } else if (result.version) {
        importMessage =
          `${name} has a review now, so the archived one was added to its Version history, ` +
          `where you can restore it.${brought}`
      } else if (extra.length) {
        importMessage = `${name}:${brought}`
      } else {
        importMessage = `Everything in this archive of ${name} is already in the database.`
      }
    } finally {
      importing = false
    }
    await Promise.all([loadUsage(), loadCandidates()])
  }

  async function runCompact() {
    confirmCompact = false
    compacting = true
    compactMessage = null
    compactError = null
    try {
      const result = await compactDatabase()
      if (result.status !== 'ok') {
        compactError = result.error ?? 'Could not compact the database.'
        return
      }
      compactMessage = `Compacted: ${formatBytes(result.freed_bytes)} given back to the disk.`
    } finally {
      compacting = false
    }
    await loadUsage()
  }
</script>

<fieldset data-testid="storage-cleanup">
  <legend>Storage</legend>

  {#if usage}
    <dl class="usage" data-testid="storage-usage">
      <dt>Database</dt>
      <dd>{formatBytes(usage.database_bytes)}</dd>
      <dt>Reviews</dt>
      <dd>about {formatBytes(usage.reviews_bytes)}</dd>
      <dt>Version history</dt>
      <dd>{formatBytes(usage.versions_bytes)}</dd>
      <dt>Activity log</dt>
      <dd>{formatBytes(usage.actions_bytes)}</dd>
      <dt>Free space inside</dt>
      <dd>{formatBytes(usage.free_bytes)}</dd>
      <dt>Snapshots</dt>
      <dd>{formatBytes(usage.snapshots_bytes)}</dd>
      <dt>Archive</dt>
      <dd>{formatBytes(usage.archive_bytes)}</dd>
    </dl>
    {#if !usage.auto_vacuum}
      <p class="note">
        This database keeps the space of deleted data for reuse instead of giving it back to the disk. Compacting it
        once rewrites it without that space and switches it to give space back by itself from then on.
      </p>
      <button type="button" class="btn btn-sm" disabled={busy} data-testid="storage-compact"
        onclick={() => (confirmCompact = true)}>
        {compacting ? 'Compacting…' : 'Compact the database'}
      </button>
    {/if}
    {#if compactMessage}<p class="text-success small">{compactMessage}</p>{/if}
    {#if compactError}<p class="text-danger small">{compactError}</p>{/if}
  {/if}

  <h4 class="heading">Clean up</h4>
  <p class="note">
    Saved reviews that are probably not needed here any more. Cleaning up first takes a snapshot of the database,
    then archives each recording you tick (its review as an .xlsx report, plus a .review.zip with its review, version
    history and activity log){usage?.archive_dir ? ' to ' : ''}{#if usage?.archive_dir}<code class="folder"
        >{usage.archive_dir}</code
      >{/if}, and only then removes it from the database. Import the .review.zip to bring it back.
  </p>
  {#if found && !found.cleanup_after_months}
    <p class="note">Suggesting recordings not opened for a while is off: turn it on in Settings › Recovery.</p>
  {/if}

  {#if listState === 'loading'}
    <p class="text-muted small">Looking…</p>
  {:else if listState === 'error'}
    <p class="text-danger small">{listError}</p>
  {:else if candidates.length === 0}
    <p class="text-muted small" data-testid="storage-cleanup-empty">Nothing to clean up.</p>
  {:else}
    {#each grouped as { group, items } (group)}
      <section class="group" data-testid={`storage-group-${group}`}>
        <div class="group-head">
          <strong>{groupTitle(group)}</strong>
          <span class="text-muted small">{plural(items.length, 'recording')}</span>
          <span class="spacer"></span>
          <button type="button" class="link" disabled={busy} onclick={() => setGroup(group, true)}>All</button>
          <button type="button" class="link" disabled={busy} onclick={() => setGroup(group, false)}>None</button>
        </div>
        <p class="note">{groupNote(group)}</p>
        <ul class="list">
          {#each items as item (keyOf(item))}
            <li class="row" data-testid="storage-candidate">
              <input type="checkbox" bind:checked={ticked[keyOf(item)]} disabled={busy}
                aria-label={`Clean up ${fileNameOf(item.path)}`} />
              <div class="main">
                <div class="title">
                  <span class="name" title={item.path}>{fileNameOf(item.path)}</span>
                  <span class="text-muted small">{shortFolder(item.path)}</span>
                  <span class="size">{formatBytes(item.bytes)}</span>
                </div>
                <div class="small">{progress(item)} · {history(item)}</div>
                <div class="text-muted small">{when(item)}</div>
                {#if item.unexported}
                  <div class="text-warning small">
                    Not written as a report since it last changed{item.last_exported_at
                      ? ` (last report ${formatEditTime(item.last_exported_at)})`
                      : ''}.
                  </div>
                {/if}
                {#if item.pinned}
                  <div class="text-warning small">Has {plural(item.pinned, 'pinned version')}.</div>
                {/if}
                {#if item.folder_missing}
                  <div class="text-warning small">Its folder is not found either: a drive may not be connected.</div>
                {/if}
              </div>
            </li>
          {/each}
        </ul>
      </section>
    {/each}

    <div class="actions">
      <button type="button" class="btn btn-danger" disabled={busy || chosen.length === 0}
        data-testid="storage-cleanup-button" onclick={() => (confirming = true)}>
        <Icon name="trash" size={14} />
        {cleaning
          ? 'Cleaning up…'
          : `Clean up ${plural(chosen.length, 'recording')}${chosen.length ? ` (about ${formatBytes(chosenBytes)})` : ''}…`}
      </button>
    </div>
  {/if}

  {#if cleanError}<p class="text-danger small" data-testid="storage-cleanup-error">{cleanError}</p>{/if}
  {#if cleanResult}
    <div class="small" data-testid="storage-cleanup-result">
      {#if cleanResult.removed}
        <p class="text-success small">
          Cleaned up {plural(cleanResult.removed, 'recording')}: {formatBytes(cleanResult.freed_bytes)} freed. Archived
          to <code class="folder">{cleanResult.archive_dir}</code>.
        </p>
      {/if}
      {#each cleanResult.failed as failure (failure.path)}
        <p class="text-danger small">{fileNameOf(failure.path)}: {failure.error}</p>
      {/each}
    </div>
  {/if}

  <div class="actions">
    {#if window.api?.pickArchive}
      <button type="button" class="btn" disabled={busy} data-testid="storage-import-archive" onclick={chooseArchive}>
        <Icon name="upload" size={14} />
        {importing ? 'Importing…' : 'Import an archive…'}
      </button>
    {/if}
  </div>
  {#if importMessage}<p class="text-success small" data-testid="storage-import-message">{importMessage}</p>{/if}
  {#if importError}<p class="text-danger small">{importError}</p>{/if}
</fieldset>

{#if confirming}
  {@const items = chosen}
  <ConfirmDialog
    title={`Clean up ${plural(items.length, 'recording')}?`}
    confirmLabel="Archive and remove"
    danger
    testid="storage-cleanup-confirm"
    onConfirm={runCleanup}
    onCancel={() => (confirming = false)}
  >
    {#snippet body()}
      <p>
        These saved reviews, with their version history and activity log, are removed from the database, freeing about
        <strong>{formatBytes(chosenBytes)}</strong>:
      </p>
      <ul class="confirm-list">
        {#each items as item (keyOf(item))}
          <li>
            {fileNameOf(item.path)}
            <span class="text-muted">— {item.has_review ? progress(item) : 'no saved review'}, {history(item)}</span>
            {#if item.unexported}<span class="text-warning"> (not written as a report since it changed)</span>{/if}
          </li>
        {/each}
      </ul>
      <p class="text-muted">
        A snapshot of the database is taken first, and each recording is archived as an .xlsx report and a .review.zip
        before it is removed. Your recording files are not touched.
      </p>
    {/snippet}
  </ConfirmDialog>
{/if}

{#if confirmCompact && usage}
  <ConfirmDialog
    title="Compact the database?"
    confirmLabel="Compact"
    testid="storage-compact-confirm"
    onConfirm={runCompact}
    onCancel={() => (confirmCompact = false)}
  >
    {#snippet body()}
      <p>
        The database ({formatBytes(usage?.database_bytes ?? 0)}) is rewritten without its free space. It takes about 10
        seconds per GB and needs as much free disk space again; saving review work waits until it is done.
      </p>
    {/snippet}
  </ConfirmDialog>
{/if}

<style>
  .note {
    margin: var(--space-1) 0 var(--space-2);
    font-size: var(--font-size-sm);
    color: var(--color-text-muted);
  }

  .small {
    font-size: var(--font-size-sm);
    margin: var(--space-1) 0;
  }

  .heading {
    margin: var(--space-4) 0 0;
    font-size: var(--font-size-sm);
  }

  .usage {
    display: grid;
    grid-template-columns: auto 1fr;
    gap: var(--space-1) var(--space-3);
    margin: 0 0 var(--space-2);
    font-size: var(--font-size-sm);
  }

  .usage dt {
    color: var(--color-text-muted);
  }

  .usage dd {
    margin: 0;
  }

  .folder {
    font-family: var(--font-mono);
    font-size: var(--font-size-xs, 0.75rem);
    overflow-wrap: anywhere;
  }

  .group {
    margin-top: var(--space-3);
  }

  .group-head {
    display: flex;
    align-items: baseline;
    gap: var(--space-2);
  }

  .spacer {
    flex: 1;
  }

  .link {
    background: none;
    border: none;
    padding: 0;
    color: var(--color-accent);
    cursor: pointer;
    font-size: var(--font-size-sm);
  }

  .link:disabled {
    color: var(--color-text-muted);
    cursor: default;
  }

  .list {
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: var(--space-2);
  }

  .row {
    display: flex;
    align-items: flex-start;
    gap: var(--space-2);
    padding: var(--space-2) var(--space-3);
    border: 1px solid var(--color-border);
    border-radius: var(--radius-sm);
  }

  .row input {
    margin-top: 0.2em;
  }

  .main {
    flex: 1;
    min-width: 0;
  }

  .title {
    display: flex;
    align-items: baseline;
    gap: var(--space-2);
    min-width: 0;
  }

  .name {
    font-weight: 600;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .size {
    margin-left: auto;
    font-size: var(--font-size-sm);
    white-space: nowrap;
  }

  .actions {
    display: flex;
    gap: var(--space-2);
    margin-top: var(--space-3);
  }

  .confirm-list {
    max-height: 14rem;
    overflow: auto;
    margin: var(--space-2) 0;
    padding-left: var(--space-4);
    font-size: var(--font-size-sm);
  }
</style>
