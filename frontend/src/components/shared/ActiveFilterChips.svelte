<script lang="ts">
  import {
    DEFAULT_SORT_DIR,
    FACET_TITLES,
    REVIEW_GROUP_LABELS,
    SORT_LABELS,
    clearFacets,
    folderName,
    sortDirLabel,
    type FileFilter,
    type SortChoice,
    type SortKey,
  } from '../../lib/fileFacts'
  import Icon from './Icon.svelte'
  import MenuButton, { type MenuItem } from './MenuButton.svelte'

  // What a list is sorted and filtered by, as small chips under its search
  // field; each filter's x takes it off. The sort is a chip too ("Sort: Name ↑"),
  // which opens a menu to change it rather than being taken off. Shown only
  // when something differs from the list's defaults.
  let {
    filter,
    defaultSort,
    sortKeys,
    statusLabels = {},
    testid = 'active-filters',
    compact = false,
  }: {
    filter: FileFilter
    defaultSort: SortChoice
    // The orders the sort menu offers. Without them the sort chip has an x
    // that goes back to the usual order.
    sortKeys?: SortKey[]
    statusLabels?: Record<string, string>
    testid?: string
    // The sidebar: smaller chips, no facet names.
    compact?: boolean
  } = $props()

  let sorted = $derived(filter.sort.key !== defaultSort.key || filter.sort.dir !== defaultSort.dir)
  let sortArrow = $derived(filter.sort.dir === 'asc' ? '↑' : '↓')

  let sortItems: MenuItem[] = $derived.by(() => {
    const keys = sortKeys ?? []
    const flipped = filter.sort.dir === 'asc' ? 'desc' : 'asc'
    return [
      ...keys.map((key) => ({
        id: `key:${key}`,
        label: SORT_LABELS[key],
        checked: filter.sort.key === key,
        testid: `${testid}-sort-${key}`,
        // A new order starts in its natural direction (names A to Z, counts most first).
        onSelect: () => (filter.sort = { key, dir: DEFAULT_SORT_DIR[key] }),
      })),
      {
        id: 'flip',
        label: `Reverse: ${sortDirLabel(filter.sort.key, flipped)}`,
        icon: flipped === 'asc' ? 'arrow-up' : 'arrow-down',
        testid: `${testid}-sort-reverse`,
        onSelect: () => (filter.sort = { key: filter.sort.key, dir: flipped }),
      },
      {
        id: 'usual',
        label: `Usual order (${SORT_LABELS[defaultSort.key]})`,
        icon: 'refresh-cw',
        testid: `${testid}-sort-usual`,
        onSelect: () => (filter.sort = { ...defaultSort }),
      },
    ]
  })

  interface Chip {
    key: string
    label: string
    title: string
    remove: () => void
  }

  let chips: Chip[] = $derived.by(() => {
    const out: Chip[] = []
    const named = (facet: keyof typeof FACET_TITLES, value: string) =>
      compact ? value : `${FACET_TITLES[facet]}: ${value}`
    if (sorted && !sortKeys) {
      const arrow = filter.sort.dir === 'asc' ? '↑' : '↓'
      out.push({
        key: 'sort',
        label: `${compact ? '' : 'Sort: '}${SORT_LABELS[filter.sort.key]} ${arrow}`,
        title: `Sorted by ${SORT_LABELS[filter.sort.key].toLowerCase()}; remove to go back to the usual order`,
        remove: () => (filter.sort = { ...defaultSort }),
      })
    }
    for (const group of filter.review) {
      out.push({
        key: `review:${group}`,
        label: named('review', REVIEW_GROUP_LABELS[group]),
        title: 'Remove this filter',
        remove: () => (filter.review = filter.review.filter((v) => v !== group)),
      })
    }
    if (filter.uncertainOnly) {
      out.push({
        key: 'uncertain',
        label: 'Uncertain beats',
        title: 'Remove this filter',
        remove: () => (filter.uncertainOnly = false),
      })
    }
    for (const value of filter.status) {
      out.push({
        key: `status:${value}`,
        label: named('status', statusLabels[value] ?? value),
        title: 'Remove this filter',
        remove: () => (filter.status = filter.status.filter((v) => v !== value)),
      })
    }
    for (const value of filter.channels) {
      out.push({
        key: `channels:${value}`,
        label: compact ? value : `Channel: ${value}`,
        title: 'Remove this filter',
        remove: () => (filter.channels = filter.channels.filter((v) => v !== value)),
      })
    }
    for (const value of filter.types) {
      out.push({
        key: `types:${value}`,
        label: named('types', value),
        title: 'Remove this filter',
        remove: () => (filter.types = filter.types.filter((v) => v !== value)),
      })
    }
    for (const value of filter.folders) {
      out.push({
        key: `folders:${value}`,
        label: named('folders', folderName(value) || value),
        title: value,
        remove: () => (filter.folders = filter.folders.filter((v) => v !== value)),
      })
    }
    return out
  })

  function clearAll() {
    clearFacets(filter)
    filter.sort = { ...defaultSort }
  }
</script>

{#if chips.length > 0 || (sorted && sortKeys)}
  <div class="afc" class:afc-compact={compact} data-testid={testid}>
    {#if sorted && sortKeys}
      <MenuButton
        items={sortItems}
        label={`Sorted by ${SORT_LABELS[filter.sort.key].toLowerCase()}, ${sortDirLabel(filter.sort.key, filter.sort.dir).toLowerCase()}: change the order`}
        testid={`${testid}-sort`}
        triggerClass="afc-chip afc-sort"
      >
        {#snippet trigger()}
          <span class="afc-label">Sort: {SORT_LABELS[filter.sort.key]} {sortArrow}</span>
          <Icon name="chevron-down" size={10} />
        {/snippet}
      </MenuButton>
    {/if}
    {#each chips as chip (chip.key)}
      <span class="afc-chip" title={chip.title}>
        <span class="afc-label">{chip.label}</span>
        <button
          type="button"
          class="afc-remove"
          data-testid={`${testid}-remove`}
          aria-label={`Remove ${chip.label}`}
          onclick={chip.remove}
        >
          <Icon name="x" size={10} />
        </button>
      </span>
    {/each}
    {#if chips.length + (sorted && sortKeys ? 1 : 0) > 1}
      <button type="button" class="afc-clear" data-testid={`${testid}-clear`} onclick={clearAll}>Clear all</button>
    {/if}
  </div>
{/if}

<style>
  .afc {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: var(--space-1);
  }

  .afc-chip {
    display: inline-flex;
    align-items: center;
    gap: 2px;
    max-width: 100%;
    padding: 1px 2px 1px var(--space-2);
    border: 1px solid var(--color-accent);
    border-radius: 999px;
    background: var(--color-accent-soft);
    color: var(--color-text);
    font-size: 0.75rem;
  }

  .afc-compact .afc-chip {
    font-size: 0.7rem;
  }

  /* The sort chip is MenuButton's own button: styled from here. */
  .afc :global(.afc-sort) {
    display: inline-flex;
    align-items: center;
    gap: 2px;
    max-width: 100%;
    padding: 1px var(--space-1) 1px var(--space-2);
    border: 1px solid var(--color-accent);
    border-radius: 999px;
    background: var(--color-accent-soft);
    color: var(--color-text);
    font-size: 0.75rem;
  }

  .afc :global(.afc-sort:hover) {
    background: color-mix(in srgb, var(--color-accent) 22%, var(--color-surface));
  }

  .afc-compact :global(.afc-sort) {
    font-size: 0.7rem;
  }

  .afc-label {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .afc-remove {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 16px;
    height: 16px;
    flex-shrink: 0;
    padding: 0;
    border: none;
    border-radius: 50%;
    background: transparent;
    color: var(--color-text-muted);
  }

  .afc-remove:hover {
    background: var(--color-surface-hover);
    color: var(--color-text);
  }

  .afc-clear {
    padding: 0 var(--space-1);
    border: none;
    background: none;
    color: var(--color-accent);
    font-size: 0.75rem;
  }

  .afc-clear:hover {
    text-decoration: underline;
  }
</style>
