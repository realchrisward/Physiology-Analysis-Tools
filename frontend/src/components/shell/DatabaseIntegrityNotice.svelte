<script lang="ts">
  import { onMount } from 'svelte'
  import { getDatabaseIntegrity, restoreSnapshot } from '../../lib/api/recovery'
  import type { DatabaseIntegrityResult } from '../../lib/api/types'
  import { formatEditTime } from '../../lib/format'
  import ConfirmDialog from '../shared/ConfirmDialog.svelte'
  import Icon from '../shared/Icon.svelte'

  // The review database is checked when the app starts (backend/recovery.py).
  // Only a failed check shows anything: what happened, and restoring the
  // newest good snapshot or choosing one in Settings > Database.
  let { onOpenSettings }: { onOpenSettings: () => void } = $props()

  const POLL_MS = 3000
  // The check reads the whole database; a very large one takes a while.
  const GIVE_UP_MS = 30 * 60 * 1000

  let result = $state<DatabaseIntegrityResult | null>(null)
  let dismissed = $state(false)
  let confirming = $state(false)
  let restoring = $state(false)
  let restoreError: string | null = $state(null)

  let failed = $derived(result?.integrity === 'failed')
  let newest = $derived(result?.newest_good ?? null)

  onMount(() => {
    const started = Date.now()
    let timer: ReturnType<typeof setTimeout> | undefined
    let stopped = false
    async function poll() {
      const next = await getDatabaseIntegrity()
      if (stopped) return
      if (next.status === 'ok') result = next
      // An unreachable backend says so elsewhere; keep asking until it answers.
      if ((next.status !== 'ok' || next.integrity === 'checking') && Date.now() - started < GIVE_UP_MS) {
        timer = setTimeout(poll, POLL_MS)
      }
    }
    void poll()
    return () => {
      stopped = true
      clearTimeout(timer)
    }
  })

  async function restoreNewest() {
    confirming = false
    restoring = true
    restoreError = null
    const response = await restoreSnapshot(
      newest ? { name: newest.name, location: newest.location, host: newest.host } : {},
    )
    if (response.status === 'error') {
      restoring = false
      restoreError = response.error ?? 'Could not restore the snapshot.'
      return
    }
    window.location.reload()
  }
</script>

{#if failed && !dismissed}
  <div class="integrity-notice banner banner-error" role="alert" data-testid="database-integrity-notice">
    <Icon name="alert-triangle" size={18} />
    <div class="text">
      <strong>The review database is damaged.</strong>
      Saved reviews may not open or save correctly{result?.detail ? ` (${result.detail})` : ''}.
      {#if newest}
        The newest good snapshot is from {newest.created_at ? formatEditTime(newest.created_at) : newest.name}.
      {:else}
        There is no snapshot to restore it from.
      {/if}
      {#if restoreError}<div>{restoreError}</div>{/if}
    </div>
    <div class="buttons">
      {#if newest}
        <button type="button" class="btn btn-sm btn-primary" disabled={restoring}
          data-testid="integrity-restore-newest" onclick={() => (confirming = true)}>
          {restoring ? 'Restoring…' : 'Restore it'}
        </button>
      {/if}
      <button type="button" class="btn btn-sm" disabled={restoring} data-testid="integrity-open-snapshots"
        onclick={onOpenSettings}>
        Choose a snapshot
      </button>
      <button type="button" class="icon-btn" disabled={restoring} aria-label="Dismiss"
        data-testid="integrity-dismiss" onclick={() => (dismissed = true)}>
        <Icon name="x" size={16} />
      </button>
    </div>
  </div>
{/if}

{#if confirming && newest}
  <ConfirmDialog
    title="Restore the newest good snapshot?"
    confirmLabel="Restore snapshot"
    testid="integrity-restore-confirm"
    onConfirm={restoreNewest}
    onCancel={() => (confirming = false)}
  >
    {#snippet body()}
      <p>
        The damaged database is replaced by the snapshot from
        <strong>{newest.created_at ? formatEditTime(newest.created_at) : newest.name}</strong>. Review work saved
        after it is not in it.
      </p>
      <p class="text-muted">
        The damaged database is kept as a snapshot too, as it was found. The app reloads afterwards.
      </p>
    {/snippet}
  </ConfirmDialog>
{/if}

<style>
  /* Over the page, under the top bar, so it never reflows the review. */
  .integrity-notice {
    position: fixed;
    top: calc(var(--topbar-height) + var(--space-2));
    left: 50%;
    transform: translateX(-50%);
    width: min(760px, calc(100% - 2 * var(--space-4)));
    z-index: 90;
    display: flex;
    align-items: flex-start;
    gap: var(--space-3);
    background: color-mix(in srgb, var(--color-danger) 12%, var(--color-surface));
    border: 1px solid var(--color-danger);
    box-shadow: var(--shadow-lg);
  }

  .text {
    flex: 1;
    min-width: 0;
  }

  .buttons {
    display: flex;
    align-items: center;
    gap: var(--space-2);
  }
</style>
