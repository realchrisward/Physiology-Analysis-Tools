<script lang="ts">
  import { graphPrefs, setTimeFormat } from '../../lib/stores/graphPrefs.svelte'
  import { TIME_FORMAT_HINT, TIME_FORMAT_LABEL, type TimeFormat } from '../../lib/timeFormat'

  // How times are shown (graph axis, beat details, messages): applied at once.
  // In Settings › Appearance and in the review's Graph & data panel.
  let { testidPrefix = '', compact = false }: { testidPrefix?: string; compact?: boolean } = $props()

  const FORMATS: TimeFormat[] = ['seconds', 'clock', 'auto']
  const uid = $props.id()
</script>

<div class="tfc" class:tfc-compact={compact} role="radiogroup" aria-label="Time format">
  {#each FORMATS as format (format)}
    <label class="tfc-option">
      <input
        type="radio"
        name={`time-format-${uid}`}
        value={format}
        checked={graphPrefs.timeFormat === format}
        data-testid={`${testidPrefix}time-format-${format}`}
        onchange={() => setTimeFormat(format)}
      />
      <span class="tfc-text">
        <span class="tfc-label">{TIME_FORMAT_LABEL[format]}</span>
        <span class="tfc-hint">{TIME_FORMAT_HINT[format]}</span>
      </span>
    </label>
  {/each}
</div>

<style>
  .tfc {
    display: flex;
    flex-direction: column;
    gap: var(--space-2);
  }

  .tfc-option {
    display: flex;
    align-items: flex-start;
    gap: var(--space-2);
    font-size: var(--font-size-sm);
    cursor: pointer;
  }

  .tfc-option input {
    margin-top: 3px;
    accent-color: var(--color-accent);
  }

  .tfc-text {
    display: flex;
    flex-direction: column;
    gap: 1px;
  }

  .tfc-label {
    color: var(--color-text);
  }

  .tfc-hint {
    font-size: 0.75rem;
    color: var(--color-text-muted);
    white-space: normal;
  }

  .tfc-compact {
    gap: var(--space-1);
  }

  .tfc-compact .tfc-option {
    font-size: 0.8rem;
  }
</style>
