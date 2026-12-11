<script lang="ts">
  import { onMount } from 'svelte'
  import Icon from '../shared/Icon.svelte'

  // Every keyboard shortcut of the review screen on one sheet. Opened from the
  // status line's keyboard button or with `?`; Escape, the backdrop or the
  // close button shut it.
  let { onClose }: { onClose: () => void } = $props()

  interface Shortcut {
    keys: string[]
    action: string
    // Between the keys: '/' (either one) unless pressed together ('+').
    joiner?: string
  }

  const GROUPS: { title: string; items: Shortcut[] }[] = [
    {
      title: 'Reviewing flagged beats',
      items: [
        { keys: ['N', '→'], action: 'Next flagged beat' },
        { keys: ['P', '←'], action: 'Previous flagged beat' },
        { keys: ['C'], action: 'Arrhythmia (the selected beat)' },
        { keys: ['R'], action: 'Not arrhythmia (the selected beat)' },
        { keys: ['U'], action: 'Unsure: mark or unmark' },
      ],
    },
    {
      title: 'Graph',
      items: [
        { keys: ['F'], action: 'Full screen on or off' },
        { keys: ['B'], action: 'Mark bad data (drag across the graph)' },
        { keys: ['A'], action: 'Add a beat (click where it is)' },
        { keys: ['Enter'], action: 'Place the beat being added' },
        { keys: ['Delete'], action: 'Remove the selected bad-data range or period arrhythmia' },
        { keys: ['Esc'], action: 'Leave the current mode, or full screen' },
      ],
    },
    {
      title: 'Overview strip (when it has focus)',
      items: [
        { keys: ['←', '→'], action: 'Move the view a little' },
        { keys: ['Page Up', 'Page Down'], action: 'Move the view by a screen' },
        { keys: ['Home', 'End'], action: 'Go to the start or the end' },
      ],
    },
    {
      title: 'Report and model flags',
      items: [
        { keys: [',', '.'], action: 'Previous / next report beat (a report is loaded)' },
        { keys: ['[', ']'], action: 'Previous / next model flag (FP/FN review)' },
      ],
    },
    {
      title: 'Undo and redo',
      items: [
        { keys: ['Ctrl', 'Z'], joiner: '+', action: 'Undo the last review change' },
        { keys: ['Ctrl', 'Shift', 'Z'], joiner: '+', action: 'Redo' },
        { keys: ['Ctrl', 'Y'], joiner: '+', action: 'Redo' },
      ],
    },
    {
      title: 'Anywhere',
      items: [
        { keys: ['Ctrl', 'K'], joiner: '+', action: 'Filter the file list' },
        { keys: ['?'], action: 'Show this list' },
      ],
    },
  ]

  let closeButton: HTMLButtonElement | undefined = $state()

  onMount(() => {
    closeButton?.focus()
    function handleKeydown(event: KeyboardEvent) {
      if (event.key === 'Escape') {
        event.preventDefault()
        event.stopPropagation()
        onClose()
      }
    }
    document.addEventListener('keydown', handleKeydown, true)
    return () => document.removeEventListener('keydown', handleKeydown, true)
  })

  function handleBackdropClick(event: MouseEvent) {
    if (event.target === event.currentTarget) onClose()
  }
</script>

<!-- svelte-ignore a11y_click_events_have_key_events -->
<!-- svelte-ignore a11y_no_static_element_interactions -->
<div class="shortcuts-backdrop" data-testid="shortcuts-sheet-backdrop" onclick={handleBackdropClick}>
  <div
    class="shortcuts-sheet"
    data-testid="shortcuts-sheet"
    role="dialog"
    aria-modal="true"
    aria-labelledby="shortcuts-sheet-title"
  >
    <div class="shortcuts-header">
      <h2 id="shortcuts-sheet-title">Keyboard shortcuts</h2>
      <button
        type="button"
        class="icon-btn"
        data-testid="shortcuts-sheet-close"
        aria-label="Close"
        bind:this={closeButton}
        onclick={onClose}
      >
        <Icon name="x" />
      </button>
    </div>
    <div class="shortcuts-groups">
      {#each GROUPS as group (group.title)}
        <section class="shortcuts-group">
          <h3>{group.title}</h3>
          <dl>
            {#each group.items as item (item.action)}
              <dt>
                {#each item.keys as key, i (key)}
                  {#if i > 0}<span class="key-sep">{item.joiner ?? '/'}</span>{/if}
                  <kbd>{key}</kbd>
                {/each}
              </dt>
              <dd>{item.action}</dd>
            {/each}
          </dl>
        </section>
      {/each}
    </div>
    <p class="shortcuts-note text-muted">
      Single keys work while no text field or dialog has the keyboard.
    </p>
  </div>
</div>

<style>
  .shortcuts-backdrop {
    position: fixed;
    inset: 0;
    z-index: 100;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: var(--space-4);
    background: var(--color-overlay);
  }

  .shortcuts-sheet {
    width: min(720px, 100%);
    max-height: calc(100vh - 2 * var(--space-4));
    overflow-y: auto;
    display: flex;
    flex-direction: column;
    gap: var(--space-3);
    padding: var(--space-4) var(--space-5);
    background: var(--color-surface-raised);
    color: var(--color-text);
    border-radius: var(--radius-lg);
    box-shadow: var(--shadow-lg);
  }

  .shortcuts-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
  }

  .shortcuts-header h2 {
    font-size: var(--font-size-lg);
  }

  .shortcuts-groups {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(300px, 1fr));
    gap: var(--space-4) var(--space-5);
  }

  .shortcuts-group h3 {
    margin-bottom: var(--space-2);
    font-size: 0.75rem;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: var(--color-text-muted);
  }

  dl {
    display: grid;
    grid-template-columns: max-content 1fr;
    gap: var(--space-1) var(--space-3);
    margin: 0;
    font-size: var(--font-size-sm);
  }

  dt {
    display: flex;
    align-items: center;
    gap: 3px;
    white-space: nowrap;
  }

  dd {
    margin: 0;
  }

  kbd {
    display: inline-block;
    min-width: 1.6em;
    padding: 1px 6px;
    border: 1px solid var(--color-border);
    border-bottom-width: 2px;
    border-radius: 4px;
    background: var(--color-surface);
    font-family: inherit;
    font-size: 0.75rem;
    text-align: center;
  }

  .key-sep {
    color: var(--color-text-muted);
    font-size: 0.75rem;
  }

  .shortcuts-note {
    font-size: 0.75rem;
  }
</style>
