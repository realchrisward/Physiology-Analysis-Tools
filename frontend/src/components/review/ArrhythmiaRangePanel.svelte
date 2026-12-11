<script lang="ts">
  import { untrack } from 'svelte'
  import type { ArrhythmiaRange } from '../../lib/api/types'
  import type { ArrhythmiaRangeFields } from '../../lib/api/persistence'
  import {
    CATEGORY_COLOR_VAR,
    CATEGORY_LABELS,
    REASSIGNABLE_CATEGORIES,
    type ReassignableCategory,
  } from '../../lib/categories'
  import { RANGE_NOTE_MAX_LENGTH, changedAfter, orderedCategories } from '../../lib/arrhythmiaRanges'
  import { formatDuration, formatEditTime } from '../../lib/format'
  import { formatTime, type TimeStyle } from '../../lib/timeFormat'
  import Icon from '../shared/Icon.svelte'
  import ActionHistory from './ActionHistory.svelte'

  // The editor of one period of arrhythmia (an arrhythmia range, from one
  // beat to another): its categories (at least one), an Unsure mark and a
  // note. The parent keys this component on the period, so its fields start
  // from what is saved.
  let {
    path = null,
    range,
    beats,
    timeStyle,
    busy = false,
    error = null,
    onSave,
    onDelete,
    onClose,
    onShow,
  }: {
    // The recording, for the period's history (none: not shown).
    path?: string | null
    range: ArrhythmiaRange
    // How many beats it holds, when known.
    beats: number | null
    timeStyle: TimeStyle
    busy?: boolean
    error?: string | null
    onSave: (fields: ArrhythmiaRangeFields) => void
    onDelete: () => void
    onClose: () => void
    // Brings the period into view on the graph.
    onShow: () => void
  } = $props()

  const uid = $props.id()

  const initial = untrack(() => ({
    categories: orderedCategories(range.categories),
    uncertain: range.uncertain,
    note: range.note ?? '',
  }))
  let chosen: ReassignableCategory[] = $state(initial.categories)
  let uncertain: boolean = $state(initial.uncertain)
  let note: string = $state(initial.note)
  let confirmingDelete: boolean = $state(false)

  let dirty = $derived(
    orderedCategories(range.categories).join(',') !== chosen.join(',') ||
      range.uncertain !== uncertain ||
      (range.note ?? '') !== note.trim(),
  )
  let canSave = $derived(!busy && dirty && chosen.length > 0 && note.length <= RANGE_NOTE_MAX_LENGTH)

  function toggle(category: ReassignableCategory) {
    chosen = chosen.includes(category)
      ? chosen.filter((name) => name !== category)
      : orderedCategories([...chosen, category])
  }

  function save() {
    if (!canSave) return
    onSave({ categories: chosen, uncertain, note: note.trim() || null })
  }

  function handleNoteKeydown(event: KeyboardEvent) {
    // Esc leaves the note instead of closing the period (the graph's Esc
    // would close it, with what was typed not saved).
    if (event.key === 'Escape') {
      event.stopPropagation()
      ;(event.currentTarget as HTMLElement).blur()
    } else if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) {
      event.preventDefault()
      save()
    }
  }
</script>

<section class="range-panel" data-testid="range-panel" aria-labelledby={`${uid}-title`}>
  <header class="range-panel-header">
    <span class="range-swatch" aria-hidden="true"></span>
    <h3 class="range-panel-title" id={`${uid}-title`}>Period arrhythmia</h3>
    <button type="button" class="icon-btn" data-testid="range-close" aria-label="Close the period" title="Close (Esc)" onclick={onClose}>
      <Icon name="x" size={14} />
    </button>
  </header>

  <p class="range-span" data-testid="range-span">
    <span>{formatTime(range.start, timeStyle, 3)} – {formatTime(range.stop, timeStyle, 3)}</span>
    <span class="text-muted">
      · {formatDuration(range.stop - range.start)}{#if beats !== null}&nbsp;· {beats} beats{/if}
    </span>
    <button type="button" class="range-show" data-testid="range-show" onclick={onShow}>Show</button>
  </p>
  <p class="range-hint">
    From one beat to another. The beats inside keep their own labels: the period notes the rhythm over this
    stretch.
  </p>

  <fieldset class="range-categories">
    <legend>Categories <span class="text-muted">(at least one)</span></legend>
    {#each REASSIGNABLE_CATEGORIES as category (category)}
      <label class="range-category">
        <input
          type="checkbox"
          checked={chosen.includes(category)}
          data-testid={`range-category-${category}`}
          onchange={() => toggle(category)}
        />
        <span class="range-category-swatch" style={`background: var(${CATEGORY_COLOR_VAR[category]})`} aria-hidden="true"
        ></span>
        {CATEGORY_LABELS[category]}
      </label>
    {/each}
    {#if chosen.length === 0}
      <p class="range-need" data-testid="range-need-category">Choose at least one category.</p>
    {/if}
  </fieldset>

  <label class="range-unsure">
    <input type="checkbox" bind:checked={uncertain} data-testid="range-uncertain" />
    Unsure about this period
  </label>

  <label class="range-note-label" for={`${uid}-note`}>Note <span class="text-muted">(optional)</span></label>
  <textarea
    id={`${uid}-note`}
    class="range-note"
    rows="3"
    maxlength={RANGE_NOTE_MAX_LENGTH}
    placeholder="e.g. bigeminy, a run of 4 premature beats, 2:1 block"
    data-testid="range-note"
    bind:value={note}
    onkeydown={handleNoteKeydown}
  ></textarea>

  {#if range.created_at || (range.updated_at && changedAfter(range.created_at, range.updated_at))}
    <p class="range-dates" data-testid="range-dates">
      {#if range.created_at}<span>Marked {formatEditTime(range.created_at)}</span>{/if}
      {#if range.updated_at && changedAfter(range.created_at, range.updated_at)}
        <span>Changed {formatEditTime(range.updated_at)}</span>
      {/if}
    </p>
  {/if}

  {#if error}
    <p class="range-error" role="alert" data-testid="range-error">{error}</p>
  {/if}

  <div class="range-actions">
    <button type="button" class="btn btn-sm btn-primary" data-testid="range-save-button" disabled={!canSave} onclick={save}>
      {busy ? 'Saving…' : 'Save changes'}
    </button>
    <button type="button" class="btn btn-sm" data-testid="range-cancel-button" onclick={onClose}>Close</button>
    {#if confirmingDelete}
      <span class="range-delete-confirm">
        <button type="button" class="btn btn-sm btn-danger" data-testid="range-delete-confirm" disabled={busy} onclick={onDelete}>
          Delete period
        </button>
        <button type="button" class="btn btn-sm" onclick={() => (confirmingDelete = false)}>Keep</button>
      </span>
    {:else}
      <button
        type="button"
        class="btn btn-sm range-delete"
        data-testid="range-delete-button"
        onclick={() => (confirmingDelete = true)}
      >
        <Icon name="trash" size={14} /> Delete
      </button>
    {/if}
  </div>
  <p class="range-hint">Drag either edge of the period on the graph to move it to another beat.</p>

  {#if path}
    <ActionHistory {path} target={{ range: range.id }} formatTs={(ts) => formatTime(ts, timeStyle, 3)} />
  {/if}
</section>

<style>
  .range-panel {
    display: flex;
    flex-direction: column;
    gap: var(--space-2);
  }

  .range-panel-header {
    display: flex;
    align-items: center;
    gap: var(--space-2);
  }

  .range-swatch {
    width: 12px;
    height: 12px;
    border-radius: 2px;
    background: var(--color-range-stroke, #4f46e5);
    flex: none;
  }

  .range-panel-title {
    flex: 1;
    margin: 0;
    font-size: var(--font-size-md, 1rem);
  }

  .range-span {
    display: flex;
    flex-wrap: wrap;
    align-items: baseline;
    gap: var(--space-1);
    margin: 0;
    font-variant-numeric: tabular-nums;
  }

  .range-show {
    margin-left: auto;
    padding: 0;
    border: none;
    background: none;
    color: var(--color-accent);
    font: inherit;
    font-size: var(--font-size-sm);
    cursor: pointer;
  }

  .range-show:hover {
    text-decoration: underline;
  }

  .range-hint {
    margin: 0;
    color: var(--color-text-muted);
    font-size: var(--font-size-sm);
  }

  .range-categories {
    display: flex;
    flex-direction: column;
    gap: 2px;
    margin: 0;
    padding: var(--space-2);
    border: 1px solid var(--color-border);
    border-radius: var(--radius-sm, 4px);
  }

  .range-categories legend {
    padding: 0 var(--space-1);
    font-size: var(--font-size-sm);
    font-weight: 600;
  }

  .range-category,
  .range-unsure {
    display: flex;
    align-items: center;
    gap: var(--space-2);
    font-size: var(--font-size-sm);
    cursor: pointer;
  }

  .range-category-swatch {
    width: 10px;
    height: 10px;
    border-radius: 50%;
    flex: none;
  }

  .range-need,
  .range-error {
    margin: 0;
    color: var(--color-danger);
    font-size: var(--font-size-sm);
  }

  .range-note-label {
    font-size: var(--font-size-sm);
    font-weight: 600;
  }

  .range-note {
    width: 100%;
    box-sizing: border-box;
    resize: vertical;
    font: inherit;
    font-size: var(--font-size-sm);
  }

  .range-dates {
    display: flex;
    flex-wrap: wrap;
    gap: var(--space-2);
    margin: 0;
    color: var(--color-text-muted);
    font-size: var(--font-size-sm);
  }

  .range-actions {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: var(--space-2);
  }

  .range-delete {
    margin-left: auto;
    color: var(--color-danger);
  }

  .range-delete-confirm {
    display: inline-flex;
    gap: var(--space-1);
    margin-left: auto;
  }
</style>
