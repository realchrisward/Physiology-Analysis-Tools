<script lang="ts">
  import { onMount } from 'svelte'
  import { getBackendUrl } from '../../lib/api'

  // Settings › About: what the app is, and whether its analysis backend is
  // answering. Resolved from the live backend rather than hardcoded, so what
  // is shown is always the one actually answering requests.
  let backendUrl: string | null = $state(null)
  let backendReachable: boolean | null = $state(null)

  onMount(async () => {
    const url = await getBackendUrl()
    backendUrl = url
    try {
      const response = await fetch(`${url}/health`)
      backendReachable = response.ok
    } catch {
      backendReachable = false
    }
  })
</script>

<section class="about" data-testid="about-section">
  <p class="about-title">Physiology Analysis Tools</p>
  <p class="about-text">
    ECG analysis for animal research recordings: beat detection, arrhythmia detection, human review, and Excel
    export.
  </p>

  <dl class="about-facts">
    <dt>Analysis backend</dt>
    <dd data-testid="about-backend-status">
      {#if backendReachable === null}
        checking…
      {:else if backendReachable}
        connected{backendUrl ? ` (${backendUrl})` : ''}
      {:else}
        not reachable{backendUrl ? ` (${backendUrl})` : ''}
      {/if}
    </dd>
    <dt>Licence</dt>
    <dd>GPLv3</dd>
  </dl>
</section>

<style>
  .about {
    display: flex;
    flex-direction: column;
    gap: var(--space-2);
  }

  .about-title {
    margin: 0;
    font-weight: 600;
  }

  .about-text {
    margin: 0;
    color: var(--color-text-muted);
    font-size: var(--font-size-sm);
  }

  .about-facts {
    display: grid;
    grid-template-columns: auto 1fr;
    gap: var(--space-1) var(--space-3);
    margin: var(--space-2) 0 0;
    font-size: var(--font-size-sm);
  }

  .about-facts dt {
    font-weight: 600;
    color: var(--color-text-muted);
  }

  .about-facts dd {
    margin: 0;
    word-break: break-all;
  }
</style>
