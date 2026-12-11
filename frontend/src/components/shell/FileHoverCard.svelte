<script lang="ts">
  import { onMount } from 'svelte'
  import { formatBytes, formatHeartRate, formatRelativeTime } from '../../lib/format'
  import { channelLabel, fileRegistry } from '../../lib/stores/fileRegistry.svelte'
  import { fileSummaries, loadSummaries } from '../../lib/stores/fileSummaries.svelte'
  import { formatEta } from '../../lib/stores/importQueue.svelte'
  import { recentFiles } from '../../lib/stores/recentFiles.svelte'
  import SidebarStatusDot from './SidebarStatusDot.svelte'

  // A file's details at a glance, beside the sidebar while the pointer rests
  // on its row: where it is, how far detection got, and where its saved
  // review stands. Never takes the pointer (it only shows), so moving on to
  // the next row is never in its way.
  let {
    path,
    top,
    left,
    note = null,
  }: {
    path: string
    // Where to show it: the row's top, and just right of the sidebar.
    top: number
    left: number
    // A line about where the row sits (an FP/FN review's recording).
    note?: string | null
  } = $props()

  const WIDTH_PX = 300

  let row = $derived(fileRegistry.find((r) => r.path === path))
  let summary = $derived(fileSummaries[path])
  let openedAt = $derived(recentFiles.find((f) => f.path === path)?.openedAt ?? null)
  let folder = $derived(path.replace(/[\\/][^\\/]*$/, '') || path)
  let type = $derived(/\.[^.\\/]+$/.exec(path)?.[0].toLowerCase() ?? '')
  let now = Date.now()

  // The saved review's counts come from the backend: asked for once, then
  // kept current as the review changes (see fileSummaries.svelte.ts).
  onMount(() => {
    void loadSummaries([path])
  })

  let beats = $derived(row?.status === 'detected' ? row.beatCount : (summary?.beats ?? null))
  let meanHr = $derived(row?.status === 'detected' ? row.meanHr : (summary?.mean_hr ?? null))
  let channels = $derived(row ? row.channels.map((ch) => channelLabel(row, ch)) : [])
  let flagged = $derived(summary ? summary.to_review + summary.reviewed : 0)
  let progress = $derived(flagged > 0 && summary ? Math.round((summary.reviewed / flagged) * 100) : null)
  let savedAt = $derived.by(() => {
    const at = summary?.last_saved_at ? Date.parse(summary.last_saved_at) : NaN
    return Number.isFinite(at) ? at : null
  })

  function statusText(): string {
    if (!row) return ''
    switch (row.status) {
      case 'ready':
        return 'Imported, beats not detected yet'
      case 'queued':
        return 'Waiting for beat detection'
      case 'detecting':
        return `Detecting beats… ${formatEta(row.size)}`
      case 'detected':
        return 'Beats detected'
      case 'detection-error':
        return `Detection failed: ${row.error ?? 'unknown error'}`
      default:
        return `Could not import: ${row.error ?? 'unknown error'}`
    }
  }

  function plural(n: number, word: string): string {
    return `${n.toLocaleString()} ${word}${n === 1 ? '' : 's'}`
  }

  // Kept inside the window: moved up when it would run off the bottom.
  let cardEl: HTMLDivElement | undefined = $state()
  let shownTop = $state(0)
  $effect(() => {
    // Measured again whenever what it holds changes height.
    void summary
    void row?.status
    const height = cardEl?.offsetHeight ?? 0
    shownTop = Math.max(8, Math.min(top, window.innerHeight - 8 - height))
  })
</script>

{#if row}
  <div
    class="file-card"
    role="tooltip"
    data-testid="file-hover-card"
    style:top={`${shownTop}px`}
    style:left={`${left}px`}
    style:width={`${WIDTH_PX}px`}
    bind:this={cardEl}
  >
    <div class="card-head">
      <SidebarStatusDot status={row.status} />
      <span class="card-name">{row.filename}</span>
    </div>
    <div class="card-folder" data-testid="file-hover-folder">{folder}</div>
    {#if note}<div class="card-note">{note}</div>{/if}

    <dl class="card-facts">
      <dt>Status</dt>
      <dd class:text-danger={row.status === 'error' || row.status === 'detection-error'} data-testid="file-hover-status">
        {statusText()}
      </dd>
      {#if beats !== null}
        <dt>Beats</dt>
        <dd data-testid="file-hover-beats">
          {beats.toLocaleString()}{#if meanHr !== null}&nbsp;· {formatHeartRate(meanHr)} bpm{/if}
        </dd>
      {/if}
      {#if channels.length > 0}
        <dt>{channels.length === 1 ? 'Channel' : `Channels (${channels.length})`}</dt>
        <dd class="clip" title={channels.join(', ')}>{channels.join(', ')}</dd>
      {/if}
      {#if row.size !== null || type}
        <dt>File</dt>
        <dd>{[row.size !== null ? formatBytes(row.size) : null, type].filter(Boolean).join(' · ')}</dd>
      {/if}
      {#if openedAt !== null}
        <dt>Opened</dt>
        <dd>{formatRelativeTime(openedAt, now)}</dd>
      {/if}
    </dl>

    <div class="card-section">
      <div class="card-section-title">Saved review</div>
      {#if !summary}
        <p class="card-muted">Loading…</p>
      {:else if !summary.exists}
        <p class="card-warn">The file is no longer where it was imported from.</p>
      {:else if !summary.found}
        <p class="card-muted" data-testid="file-hover-no-review">Nothing saved yet.</p>
      {:else}
        {#if flagged > 0 && progress !== null}
          <div class="card-progress" data-testid="file-hover-progress">
            <div class="card-progress-bar" aria-hidden="true">
              <span style:width={`${progress}%`}></span>
            </div>
            <span>{summary.reviewed.toLocaleString()} of {plural(flagged, 'flagged beat')} reviewed</span>
          </div>
        {/if}
        <dl class="card-facts">
          {#if summary.channel}
            <dt>Reviewed on</dt>
            <dd>{channelLabel({ channelLabels: summary.channel_labels }, summary.channel)}</dd>
          {/if}
          <dt>Arrhythmia</dt>
          <dd data-testid="file-hover-arrhythmia">
            {plural(summary.arrhythmia_beats, 'beat')}{#if summary.to_review > 0}&nbsp;· {summary.to_review.toLocaleString()}
              to review{/if}
          </dd>
          {#if summary.uncertain > 0}
            <dt>Unsure</dt>
            <dd>{plural(summary.uncertain, 'beat')}</dd>
          {/if}
          {#if (summary.arrhythmia_ranges ?? 0) > 0}
            <dt>Periods</dt>
            <dd>{plural(summary.arrhythmia_ranges ?? 0, 'arrhythmia period')}</dd>
          {/if}
          {#if summary.bad_data_marks > 0}
            <dt>Bad data</dt>
            <dd>{plural(summary.bad_data_marks, 'range')}</dd>
          {/if}
          {#if summary.source_report}
            <dt>From report</dt>
            <dd class="clip" title={summary.source_report}>{summary.source_report.split(/[\\/]/).pop()}</dd>
          {/if}
          {#if savedAt !== null}
            <dt>Last saved</dt>
            <dd>{formatRelativeTime(savedAt, now)}</dd>
          {/if}
        </dl>
      {/if}
    </div>
  </div>
{/if}

<style>
  .file-card {
    position: fixed;
    z-index: 70;
    display: flex;
    flex-direction: column;
    gap: var(--space-2);
    max-width: calc(100vw - 16px);
    padding: var(--space-3);
    border: 1px solid var(--color-border);
    border-radius: var(--radius-md);
    background: var(--color-surface-raised);
    box-shadow: var(--shadow-md);
    color: var(--color-text);
    font-size: var(--font-size-sm);
    pointer-events: none;
  }

  .card-head {
    display: flex;
    align-items: center;
    gap: var(--space-2);
    min-width: 0;
  }

  .card-name {
    min-width: 0;
    overflow-wrap: anywhere;
    font-weight: 600;
  }

  .card-folder {
    margin-top: -4px;
    color: var(--color-text-muted);
    font-family: var(--font-mono);
    font-size: 0.7rem;
    overflow-wrap: anywhere;
  }

  .card-note {
    color: var(--color-text-muted);
    font-size: 0.75rem;
  }

  .card-facts {
    display: grid;
    grid-template-columns: auto minmax(0, 1fr);
    gap: 2px var(--space-3);
    margin: 0;
  }

  .card-facts dt {
    color: var(--color-text-muted);
  }

  .card-facts dd {
    margin: 0;
    min-width: 0;
    font-variant-numeric: tabular-nums;
  }

  .clip {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .card-section {
    display: flex;
    flex-direction: column;
    gap: var(--space-1);
    padding-top: var(--space-2);
    border-top: 1px solid var(--color-border);
  }

  .card-section-title {
    color: var(--color-text-muted);
    font-size: 0.7rem;
    font-weight: 600;
    letter-spacing: 0.04em;
    text-transform: uppercase;
  }

  .card-muted,
  .card-warn {
    margin: 0;
  }

  .card-muted {
    color: var(--color-text-muted);
  }

  .card-warn {
    color: var(--color-warning);
  }

  .card-progress {
    display: flex;
    flex-direction: column;
    gap: 2px;
    font-size: 0.75rem;
  }

  .card-progress-bar {
    height: 6px;
    border-radius: 999px;
    background: var(--color-border);
    overflow: hidden;
  }

  .card-progress-bar span {
    display: block;
    height: 100%;
    background: var(--color-success, #15803d);
  }
</style>
