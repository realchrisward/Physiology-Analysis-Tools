<script lang="ts">
  import { onMount } from 'svelte'
  import { getCleanupCandidates } from '../../lib/api/storage'
  import type { CleanupCandidate } from '../../lib/api/types'
  import { formatBytes } from '../../lib/format'
  import Icon from '../shared/Icon.svelte'

  // Home: a small notice when saved reviews could be cleaned up (recordings
  // no longer on disk, saved again on disk since, or not opened for the
  // months chosen in Settings > Recovery). It never interrupts: Review opens
  // Settings > Database, and dismissing it hides it until more appear.
  let { onReview }: { onReview: () => void } = $props()

  const DISMISSED_KEY = 'storageCleanupNoticeDismissed'

  let candidates = $state<CleanupCandidate[]>([])
  let months = $state(0)
  let dismissedAt = $state(readDismissed())

  function readDismissed(): number {
    try {
      return Number(localStorage.getItem(DISMISSED_KEY) ?? 0) || 0
    } catch {
      return 0
    }
  }

  onMount(() => {
    let stopped = false
    getCleanupCandidates()
      .then((result) => {
        if (stopped || result.status !== 'ok' || !Array.isArray(result.candidates)) return
        candidates = result.candidates
        months = result.cleanup_after_months ?? 0
        // Fewer than when it was dismissed: new ones from here on show it again.
        if (candidates.length < dismissedAt) dismiss(candidates.length)
      })
      .catch(() => {
        // An unreachable backend says so elsewhere.
      })
    return () => {
      stopped = true
    }
  })

  let count = $derived(candidates.length)
  let bytes = $derived(candidates.reduce((sum, c) => sum + c.bytes, 0))
  let visible = $derived(count > 0 && count > dismissedAt)

  let text = $derived.by(() => {
    const missing = candidates.filter((c) => c.group === 'missing').length
    const earlier = candidates.filter((c) => c.group === 'earlier').length
    const old = candidates.filter((c) => c.group === 'old').length
    const parts: string[] = []
    if (old) parts.push(`${old.toLocaleString()} not opened in ${months} months`)
    if (missing) parts.push(`${missing.toLocaleString()} no longer on disk`)
    if (earlier) parts.push(`${earlier.toLocaleString()} of recordings saved again since`)
    return `${count.toLocaleString()} saved ${count === 1 ? 'review' : 'reviews'} (${parts.join(', ')}) use about ${formatBytes(bytes)}.`
  })

  function dismiss(at: number = count) {
    dismissedAt = at
    try {
      localStorage.setItem(DISMISSED_KEY, String(at))
    } catch {
      // Hidden for this session only.
    }
  }
</script>

{#if visible}
  <div class="cleanup-notice" role="status" data-testid="storage-cleanup-notice">
    <Icon name="info" size={16} />
    <span class="text">{text}</span>
    <button type="button" class="btn btn-sm" data-testid="storage-cleanup-notice-review" onclick={onReview}>
      Review
    </button>
    <button type="button" class="icon-btn" aria-label="Dismiss" data-testid="storage-cleanup-notice-dismiss"
      onclick={() => dismiss()}>
      <Icon name="x" size={14} />
    </button>
  </div>
{/if}

<style>
  /* In a corner, over the page: it never reflows Home. */
  .cleanup-notice {
    position: fixed;
    right: var(--space-4);
    bottom: var(--space-4);
    z-index: 80;
    max-width: min(460px, calc(100% - 2 * var(--space-4)));
    display: flex;
    align-items: center;
    gap: var(--space-2);
    padding: var(--space-2) var(--space-3);
    background: var(--color-surface);
    border: 1px solid var(--color-border);
    border-radius: var(--radius-md, var(--radius-sm));
    box-shadow: var(--shadow-lg);
    font-size: var(--font-size-sm);
  }

  .text {
    flex: 1;
    min-width: 0;
  }
</style>
