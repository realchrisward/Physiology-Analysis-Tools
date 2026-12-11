<script lang="ts">
  import { listTargetActions } from '../../lib/api/actions'
  import type { ReviewAction } from '../../lib/api/types'
  import { actionName, describeState } from '../../lib/actionText'
  import { formatEditTime } from '../../lib/format'
  import { onReviewChanged } from '../../lib/reviewChanges'

  // The history of one beat or one period of arrhythmia, from the action log:
  // who changed it, when, and from what to what. Folded until opened; read
  // when opened and again whenever the recording's review changes meanwhile.
  let {
    path,
    target,
    formatTs,
  }: {
    path: string
    target: { beat: number } | { range: number }
    // Times as the graph shows them (a period's span).
    formatTs?: (ts: number) => string
  } = $props()

  let open: boolean = $state(false)
  let entries: ReviewAction[] | null = $state(null)
  let error: string | null = $state(null)
  let request = 0

  async function load() {
    const id = ++request
    const result = await listTargetActions(path, target)
    if (id !== request) return
    if (result.status !== 'ok' || result.error) {
      error = result.error ?? 'Could not read the history.'
      return
    }
    error = null
    entries = result.actions ?? []
  }

  $effect(() => {
    if (!open) return
    void load()
    const current = path
    return onReviewChanged((paths) => {
      if (paths.includes(current)) void load()
    })
  })

  function targetText(): string | null {
    return 'beat' in target ? `beat:${target.beat}` : `range:${target.range}`
  }
</script>

<details class="action-history" data-testid="action-history" bind:open>
  <summary>History</summary>
  {#if error}
    <p class="history-error" role="alert">{error}</p>
  {:else if entries === null}
    <p class="text-muted history-empty">Loading…</p>
  {:else if entries.length === 0}
    <p class="text-muted history-empty">No changes logged yet.</p>
  {:else}
    <ol class="history-list">
      {#each entries as entry (entry.id)}
        <li class:undone={entry.undone} data-testid="action-history-entry">
          <div class="history-head">
            <span class="history-name">{actionName(entry)}{entry.undone ? ' (undone)' : ''}</span>
            <time class="text-muted" datetime={entry.at}>{formatEditTime(entry.at)}</time>
          </div>
          <div class="history-change text-muted">
            {describeState(targetText(), entry.before, formatTs)} → {describeState(targetText(), entry.after, formatTs)}
            {#if entry.user}<span> · {entry.user}</span>{/if}
          </div>
        </li>
      {/each}
    </ol>
  {/if}
</details>

<style>
  .action-history {
    font-size: var(--font-size-sm);
  }

  .action-history summary {
    cursor: pointer;
    font-weight: 600;
  }

  .history-empty,
  .history-error {
    margin: var(--space-1) 0 0;
  }

  .history-error {
    color: var(--color-danger);
  }

  .history-list {
    display: flex;
    flex-direction: column;
    gap: var(--space-1);
    max-height: 220px;
    margin: var(--space-1) 0 0;
    padding: 0;
    overflow-y: auto;
    list-style: none;
  }

  .history-head {
    display: flex;
    justify-content: space-between;
    gap: var(--space-2);
  }

  .history-name {
    font-weight: 500;
  }

  .undone .history-name,
  .undone .history-change {
    text-decoration: line-through;
    opacity: 0.7;
  }
</style>
