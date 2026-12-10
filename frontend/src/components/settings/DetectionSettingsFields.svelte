<script lang="ts">
  import type { ArrhythmiaSettingsModel, BeatSettingsModel } from '../../lib/api/types'

  // The beat and arrhythmia detection fields, shared by Settings › Detection
  // defaults and the review's per-recording settings (Graph & data panel).
  // The objects are edited in place; `onedit` says which group a change was in.
  let {
    beat = $bindable(),
    arrhythmia = $bindable(),
    show = 'both',
    testidPrefix = '',
    compact = false,
    onedit,
  }: {
    beat?: BeatSettingsModel
    arrhythmia?: ArrhythmiaSettingsModel
    show?: 'beat' | 'arrhythmia' | 'both'
    // Put before every field's testid, so two copies on screen stay apart.
    testidPrefix?: string
    // The side panel: no frames around the groups, tighter spacing.
    compact?: boolean
    onedit?: (kind: 'beat' | 'arrhythmia') => void
  } = $props()

  const id = (name: string) => `${testidPrefix}${name}`
</script>

<div class="dsf" class:dsf-compact={compact}>
  {#if beat && show !== 'arrhythmia'}
    <fieldset oninput={() => onedit?.('beat')} onchange={() => onedit?.('beat')}>
      <legend>Beat detection</legend>

      <label class="field">
        Minimum RR interval (ms)
        <input data-testid={id('beat-min-rr-input')} type="number" bind:value={beat.min_RR} />
      </label>

      <label class="field field-inline">
        <input data-testid={id('beat-ecg-invert-input')} type="checkbox" bind:checked={beat.ecg_invert} />
        Invert ECG
      </label>

      <label class="field field-inline">
        <input
          data-testid={id('beat-auto-detect-invert-input')}
          type="checkbox"
          bind:checked={beat.auto_detect_invert}
        />
        Auto-detect inversion
      </label>

      <label class="field field-inline">
        <input data-testid={id('beat-ecg-filter-input')} type="checkbox" bind:checked={beat.ecg_filter} />
        Filter ECG
      </label>

      <label class="field">
        Filter order
        <input data-testid={id('beat-ecg-filt-order-input')} type="number" bind:value={beat.ecg_filt_order} />
      </label>

      <label class="field">
        Filter cutoff (Hz)
        <input data-testid={id('beat-ecg-filt-cutoff-input')} type="number" bind:value={beat.ecg_filt_cutoff} />
      </label>

      <label class="field">
        Absolute threshold
        <input data-testid={id('beat-abs-thresh-input')} type="number" bind:value={beat.abs_thresh} />
      </label>

      <label class="field">
        Percentile threshold
        <input data-testid={id('beat-perc-thresh-input')} type="number" bind:value={beat.perc_thresh} />
      </label>
    </fieldset>
  {/if}

  {#if arrhythmia && show !== 'beat'}
    <fieldset oninput={() => onedit?.('arrhythmia')} onchange={() => onedit?.('arrhythmia')}>
      <legend>Arrhythmia detection</legend>

      <label class="field">
        Bradycardia absolute HR
        <input
          data-testid={id('arrhythmia-bradycardia-absolute-hr-input')}
          type="number"
          bind:value={arrhythmia.bradycardia_absolute_hr}
        />
      </label>

      <label class="field">
        Tachycardia absolute HR
        <input
          data-testid={id('arrhythmia-tachycardia-absolute-hr-input')}
          type="number"
          bind:value={arrhythmia.tachycardia_absolute_hr}
        />
      </label>

      <label class="field">
        Skipped beat multiple of RR
        <input
          data-testid={id('arrhythmia-skipped-beat-multiple-rr-input')}
          type="number"
          bind:value={arrhythmia.skipped_beat_multiple_rr}
        />
      </label>

      <label class="field">
        Premature beat multiple of RR
        <input
          data-testid={id('arrhythmia-premature-beat-multiple-rr-input')}
          type="number"
          bind:value={arrhythmia.premature_beat_multiple_rr}
        />
      </label>

      <p class="field-group-note">
        Beat shape analysis — each beat is cut into an epoch sized from this recording's own dominant RR interval,
        then compared by shape.
      </p>

      <label class="field">
        Beat window (multiples of RR)
        <input
          data-testid={id('arrhythmia-beat-window-input')}
          type="number"
          step="0.1"
          bind:value={arrhythmia.beat_window}
        />
      </label>

      <label class="field">
        Window bias (-1 before beat … 1 after)
        <input
          data-testid={id('arrhythmia-beat-window-bias-input')}
          type="number"
          step="0.1"
          bind:value={arrhythmia.beat_window_bias}
        />
      </label>

      <label class="field">
        Epoch length (samples)
        <input data-testid={id('arrhythmia-beat-length-input')} type="number" bind:value={arrhythmia.beat_length} />
      </label>

      <label class="field">
        RR distribution smoothing
        <input
          data-testid={id('arrhythmia-kde-bandwidth-input')}
          type="number"
          step="0.01"
          bind:value={arrhythmia.kde_bandwidth}
        />
      </label>

      <label class="field">
        Shortest plausible RR (s)
        <input
          data-testid={id('arrhythmia-min-rr-input')}
          type="number"
          step="0.01"
          bind:value={arrhythmia.min_rr}
        />
      </label>

      <label class="field">
        Longest plausible RR (s)
        <input
          data-testid={id('arrhythmia-max-rr-input')}
          type="number"
          step="0.01"
          bind:value={arrhythmia.max_rr}
        />
      </label>

      <label class="field field-inline">
        <input data-testid={id('arrhythmia-eps-auto-input')} type="checkbox" bind:checked={arrhythmia.eps_auto} />
        Scale cluster threshold to each recording (recommended)
      </label>

      {#if arrhythmia.eps_auto}
        <label class="field">
          Outlier sensitivity (percentile)
          <input
            data-testid={id('arrhythmia-eps-percentile-input')}
            type="number"
            bind:value={arrhythmia.eps_percentile}
          />
        </label>
      {:else}
        <label class="field">
          Cluster radius (eps)
          <input data-testid={id('arrhythmia-eps-input')} type="number" step="0.01" bind:value={arrhythmia.eps} />
        </label>
      {/if}

      <label class="field">
        Minimum samples per cluster
        <input data-testid={id('arrhythmia-min-samples-input')} type="number" bind:value={arrhythmia.min_samples} />
      </label>
    </fieldset>
  {/if}
</div>

<style>
  .field-group-note {
    margin: var(--space-2) 0 0;
    font-size: var(--font-size-sm);
    color: var(--color-text-muted);
  }

  .dsf-compact .field-group-note {
    margin: 0;
    font-size: 0.75rem;
    line-height: 1.4;
  }

  .dsf-compact fieldset {
    border: none;
    padding: 0;
    margin: 0 0 var(--space-3);
    gap: var(--space-2);
  }

  .dsf-compact legend {
    padding: 0;
    margin-bottom: var(--space-1);
    font-size: 0.75rem;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: var(--color-text-muted);
  }

  .dsf-compact .field {
    font-size: 0.8rem;
  }

  .dsf-compact input[type='number'] {
    padding: var(--space-1) var(--space-2);
  }
</style>
