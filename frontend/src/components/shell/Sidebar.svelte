<script module lang="ts">
  import { emptyFacets, readSortPref, type FileFilter, type SortChoice, type SortKey } from '../../lib/fileFacts'

  // The sidebar's sort and filter. The filter is kept for the session (not
  // across restarts): it survives the sidebar collapsing and the screen
  // changing under it. The sort is remembered across restarts.
  const SORT_KEYS: SortKey[] = ['added', 'name', 'opened', 'beats', 'hr', 'arrhythmias', 'toReview', 'progress', 'size', 'saved']
  const DEFAULT_SORT: SortChoice = { key: 'added', dir: 'asc' }
  const SORT_STORAGE_KEY = 'pat.sidebar.sort'
  export const sidebarFilter: FileFilter = $state({
    query: '',
    sort: readSortPref(SORT_STORAGE_KEY, SORT_KEYS, DEFAULT_SORT),
    ...emptyFacets(),
  })
</script>

<script lang="ts">
  import { onMount, tick, untrack } from 'svelte'
  import {
    activeFacetCount,
    buildFacts,
    clearFacets,
    compareFacts,
    matchesFacets,
    matchesFileQuery,
    needsSummaries,
    sortValueLabel,
    writeSortPref,
    type FileFacts,
  } from '../../lib/fileFacts'
  import { formatRelativeTime } from '../../lib/format'
  import { matchesQuery } from '../../lib/search'
  import { fileSummaries, loadSummaries, summaryLoading } from '../../lib/stores/fileSummaries.svelte'
  import {
    clearFileRegistry,
    fileRegistry,
    removeFile,
    type FileRow,
    type ReviewSelection,
  } from '../../lib/stores/fileRegistry.svelte'
  import {
    formatEta,
    handleImportFiles,
    handleImportFolder,
    handleStop,
    importQueue,
    openRecentFile,
  } from '../../lib/stores/importQueue.svelte'
  import {
    closeFlagProject,
    openFlagProjects,
    openProjectPaths,
    projectRecordings,
    startFlagListImport,
    type FlagProject,
    type FlagProjectAnimal,
  } from '../../lib/stores/flagProjects.svelte'
  import { recentFiles } from '../../lib/stores/recentFiles.svelte'
  import ActiveFilterChips from '../shared/ActiveFilterChips.svelte'
  import Icon from '../shared/Icon.svelte'
  import ImportProgress from '../shared/ImportProgress.svelte'
  import MenuButton, { type MenuItem } from '../shared/MenuButton.svelte'
  import SearchField from '../shared/SearchField.svelte'
  import SortFilterPanel from '../shared/SortFilterPanel.svelte'
  import FileHoverCard from './FileHoverCard.svelte'
  import SidebarProjectTree from './SidebarProjectTree.svelte'
  import SidebarRowStatus from './SidebarRowStatus.svelte'
  import SidebarStatusDot from './SidebarStatusDot.svelte'

  let {
    collapsed = false,
    activePath = null,
    onReview,
    onResize,
    onFilesCleared,
    onFileRemoved,
    onRequestExpand,
    peek = false,
    onPeek,
    showImportProgress = true,
  }: {
    // Home shows its own, larger import progress; the sidebar's is for the
    // other screens.
    showImportProgress?: boolean
    collapsed?: boolean
    activePath?: string | null
    onReview?: (selection: ReviewSelection) => void
    onResize?: (width: number) => void
    // Clearing the list while a file is open would leave the review
    // workspace showing something no longer listed anywhere, so the app
    // shell is told to go back to the welcome screen.
    onFilesCleared?: () => void
    // Removing the file that is currently open leaves the same problem, so
    // the shell is told which one went.
    onFileRemoved?: (path: string) => void
    // Ctrl+K on a collapsed sidebar: the shell expands it so the filter can
    // take the focus.
    onRequestExpand?: () => void
    // Opened for a moment from the rail: drawn over the page, at full width.
    peek?: boolean
    // A click on the rail's empty space asks for that.
    onPeek?: () => void
  } = $props()

  // Rows, buttons and menus on the rail keep their own clicks.
  const RAIL_CONTROLS =
    'button, a, input, select, textarea, [role="button"], [role="menu"], [role="menuitem"], [role="separator"], [role="dialog"]'

  function handleRailClick(event: MouseEvent) {
    if (!collapsed || !onPeek) return
    if ((event.target as Element | null)?.closest(RAIL_CONTROLS)) return
    onPeek()
  }

  // "Opened 5 minutes ago" would go stale on screen, so re-read the clock
  // once a minute.
  let now: number = $state(Date.now())
  onMount(() => {
    const timer = setInterval(() => (now = Date.now()), 60_000)
    return () => clearInterval(timer)
  })

  function openedLabel(path: string): string | null {
    const recent = recentFiles.find((f) => f.path === path)
    return recent ? `Opened ${formatRelativeTime(recent.openedAt, now)}` : null
  }

  function canOpen(row: FileRow): boolean {
    return row.defaultChannel !== null && row.status !== 'error'
  }

  function handleRowKeydown(event: KeyboardEvent, row: FileRow) {
    if (event.target !== event.currentTarget) return
    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault()
      handleReview(row)
    }
  }

  function handleRemove(event: MouseEvent, row: FileRow) {
    // The X sits inside the clickable row; removing must not also open it.
    event.stopPropagation()
    removeFile(row.path)
    onFileRemoved?.(row.path)
  }

  let asideEl: HTMLElement | undefined = $state()

  // ---- A file's details on hover ----------------------------------------------
  // Resting the pointer on a file row for a moment shows its details beside
  // the sidebar (FileHoverCard). Once one shows, moving to another row swaps
  // it over straight away. A press, a scroll or leaving the window hides it.
  const HOVER_CARD_DELAY_MS = 450
  const HOVER_CARD_GRACE_MS = 120
  let hoverCard: { path: string; note: string | null; top: number; left: number } | null = $state(null)
  let hoverTimer: ReturnType<typeof setTimeout> | undefined

  function clearHoverTimer() {
    if (hoverTimer !== undefined) {
      clearTimeout(hoverTimer)
      hoverTimer = undefined
    }
  }

  function hideHoverCard() {
    clearHoverTimer()
    hoverCard = null
  }

  function handleRowHover(path: string | null, rowEl?: HTMLElement, note: string | null = null) {
    clearHoverTimer()
    if (path === null || !rowEl) {
      // A moment's grace, so going straight on to the next row keeps a card up.
      hoverTimer = setTimeout(() => {
        hoverTimer = undefined
        hoverCard = null
      }, HOVER_CARD_GRACE_MS)
      return
    }
    const show = () => {
      hoverTimer = undefined
      if (!rowEl.isConnected) return
      const rect = rowEl.getBoundingClientRect()
      const side = asideEl?.getBoundingClientRect().right ?? rect.right
      hoverCard = { path, note, top: rect.top, left: side + 8 }
    }
    if (hoverCard) show()
    else hoverTimer = setTimeout(show, HOVER_CARD_DELAY_MS)
  }

  // Folding or unfolding moves every row; a file gone from the list has no card.
  $effect(() => {
    void collapsed
    untrack(hideHoverCard)
  })
  $effect(() => {
    const path = hoverCard?.path
    if (path && !fileRegistry.some((row) => row.path === path)) untrack(hideHoverCard)
  })

  onMount(() => {
    window.addEventListener('pointerdown', hideHoverCard, true)
    window.addEventListener('blur', hideHoverCard)
    return () => {
      window.removeEventListener('pointerdown', hideHoverCard, true)
      window.removeEventListener('blur', hideHoverCard)
      clearHoverTimer()
    }
  })
  // Collapsed by default — this section is a secondary, quick-recall
  // affordance (reopening something without re-importing), not the
  // primary file list, so it starts out of the way.
  let recentSectionOpen: boolean = $state(false)

  // Files already in this session's registry are omitted here — they're
  // already visible (and openable) in the main list above, so listing them
  // again under "Recent files" would just be a duplicate entry. The filter's
  // words apply here too (a status does not: these aren't loaded).
  let recentOnly = $derived(
    recentFiles.filter(
      (f) =>
        !fileRegistry.some((row) => row.path === f.path) && matchesQuery(sidebarFilter.query, f.filename, f.path),
    ),
  )

  function handleReview(row: FileRow) {
    if (!canOpen(row) || row.defaultChannel === null) return
    onReview?.({ path: row.path, channels: row.channels, defaultChannel: row.defaultChannel })
  }

  // FP/FN review projects open this session. Their recordings are ordinary
  // registry rows, but they are listed inside their project's tree, so the
  // plain "Files" list leaves them out.
  let projects = $derived(openFlagProjects())
  let projectPaths = $derived(openProjectPaths())
  let fileRows = $derived(fileRegistry.filter((row) => !projectPaths.has(row.path)))
  let hasAnything = $derived(fileRegistry.length > 0 || projects.length > 0)

  // ---- Sort and filter --------------------------------------------------------
  // The search words (file name, path, channel names; for FP/FN reviews also
  // the project and animal IDs) and the panel's facets narrow the files and
  // the project trees; the sort orders the plain file list (a project keeps
  // its recordings in its own order).
  const STATUS_GROUP: Record<FileRow['status'], string> = {
    ready: 'ready',
    detected: 'ready',
    queued: 'progress',
    detecting: 'progress',
    error: 'problems',
    'detection-error': 'problems',
  }
  const STATUS_LABELS: Record<string, string> = {
    ready: 'Ready to review',
    progress: 'In progress',
    problems: 'Problems',
  }

  let panelOpen = $state(false)
  let facetCount = $derived(activeFacetCount(sidebarFilter))
  let filtering = $derived(sidebarFilter.query.trim() !== '' || facetCount > 0)
  let rowsByPath = $derived(new Map(fileRegistry.map((row) => [row.path, row])))
  let openedAtByPath = $derived(new Map(recentFiles.map((file) => [file.path, file.openedAt])))

  let factsByPath: Map<string, FileFacts> = $derived(
    new Map(
      fileRegistry.map((row, index) => [
        row.path,
        buildFacts({
          path: row.path,
          filename: row.filename,
          addedIndex: index,
          openedAt: openedAtByPath.get(row.path) ?? null,
          status: STATUS_GROUP[row.status],
          beats: row.beatCount,
          meanHr: row.meanHr,
          sizeBytes: row.size,
          channels: row.channels,
          channelLabels: row.channelLabels,
          summary: fileSummaries[row.path],
        }),
      ]),
    ),
  )

  function factsOf(row: FileRow): FileFacts {
    return (
      factsByPath.get(row.path) ??
      buildFacts({ path: row.path, filename: row.filename, status: STATUS_GROUP[row.status], channels: row.channels })
    )
  }

  // The saved-review counts (beats, left to review...) come from the backend,
  // fetched only while the panel is open or the sort/filter uses them.
  $effect(() => {
    if (!(panelOpen || needsSummaries(sidebarFilter))) return
    const paths = fileRegistry.map((row) => row.path)
    untrack(() => void loadSummaries(paths))
  })

  $effect(() => {
    writeSortPref(SORT_STORAGE_KEY, sidebarFilter.sort)
  })

  function rowMatches(row: FileRow): boolean {
    const facts = factsOf(row)
    return matchesFacets(facts, sidebarFilter) && matchesFileQuery(facts, sidebarFilter.query)
  }

  // A recording of a project shows when it passes the facets and the words
  // are found in the project's name or in the recording itself (so a
  // project's name shows all its recordings, an animal ID just that one).
  function animalMatches(project: FlagProject, animal: FlagProjectAnimal): boolean {
    const row = rowsByPath.get(animal.filePath ?? '')
    const facts = row ? factsOf(row) : null
    if (facetCount > 0 && (facts === null || !matchesFacets(facts, sidebarFilter))) return false
    return matchesQuery(
      sidebarFilter.query,
      project.name,
      project.csvPath,
      animal.animalId,
      row?.filename,
      animal.filePath,
      ...(facts?.channels ?? []),
    )
  }

  let visibleFileRows = $derived.by(() => {
    const rows = filtering ? fileRows.filter(rowMatches) : fileRows
    const sort = sidebarFilter.sort
    if (sort.key === 'added' && sort.dir === 'asc') return rows
    return [...rows].sort((a, b) => compareFacts(factsOf(a), factsOf(b), sort))
  })
  let visibleProjects = $derived(
    filtering
      ? projects.filter(
          (project) =>
            projectRecordings(project).some((animal) => animalMatches(project, animal)) ||
            // A project with no recordings found yet still answers to its name.
            (facetCount === 0 && matchesQuery(sidebarFilter.query, project.name, project.csvPath)),
        )
      : projects,
  )
  let nothingMatches = $derived(filtering && hasAnything && visibleFileRows.length === 0 && visibleProjects.length === 0)

  // What the panel counts over: every loaded file the search words find.
  let panelFacts = $derived(fileRegistry.map(factsOf).filter((facts) => matchesFileQuery(facts, sidebarFilter.query)))
  // Loaded files on screen (plain rows and project recordings), for the panel's footer.
  let shownCount = $derived.by(() => {
    const shown = new Set(visibleFileRows.map((row) => row.path))
    for (const project of visibleProjects) {
      for (const animal of projectRecordings(project)) {
        const path = animal.filePath ?? ''
        if (rowsByPath.has(path) && (!filtering || animalMatches(project, animal))) shown.add(path)
      }
    }
    return shown.size
  })

  // The "Files" label heads the list unless only projects are shown, in which
  // case "FP/FN reviews" takes the top spot (and carries the Clear button).
  let filesFirst = $derived(visibleFileRows.length > 0 || visibleProjects.length === 0)

  function clearFilter() {
    sidebarFilter.query = ''
    clearFacets(sidebarFilter)
  }

  // A row's second line: the value the list is sorted by when the row would
  // not show it otherwise (beats, left to review...), else when it was opened.
  function rowHint(row: FileRow): { text: string; sorted: boolean } | null {
    const key = sidebarFilter.sort.key
    // A detected row's status line already says its beats and mean HR.
    const repeats = row.status === 'detected' && (key === 'beats' || key === 'hr')
    const sorted = repeats ? null : sortValueLabel(factsOf(row), key, now)
    if (sorted) return { text: sorted, sorted: true }
    const opened = openedLabel(row.path)
    return opened ? { text: opened, sorted: false } : null
  }

  let importItems: MenuItem[] = $derived([
    {
      id: 'files',
      label: 'Files…',
      icon: 'file-plus',
      testid: 'sidebar-import-files-button',
      disabled: importQueue.importing,
      onSelect: () => void handleImportFiles(),
    },
    {
      id: 'folder',
      label: 'Folder…',
      icon: 'folder',
      testid: 'sidebar-import-folder-button',
      disabled: importQueue.importing,
      onSelect: () => void handleImportFolder(),
    },
    {
      id: 'flags',
      label: 'FP/FN list…',
      icon: 'target',
      testid: 'sidebar-import-flag-list-button',
      disabled: importQueue.importing,
      onSelect: () => void startFlagListImport(),
    },
  ])

  let searchInput: HTMLInputElement | undefined = $state()

  // Ctrl+K (Cmd+K) jumps to the filter from anywhere, unless a dialog owns
  // the keyboard.
  async function focusFilter() {
    if (collapsed) {
      onRequestExpand?.()
      await tick()
    }
    searchInput?.focus()
    searchInput?.select()
  }

  onMount(() => {
    function onKeydown(event: KeyboardEvent) {
      if (!(event.ctrlKey || event.metaKey) || event.altKey || event.shiftKey) return
      if (event.key.toLowerCase() !== 'k') return
      if (document.querySelector('[role="dialog"]')) return
      event.preventDefault()
      void focusFilter()
    }
    window.addEventListener('keydown', onKeydown)
    return () => window.removeEventListener('keydown', onKeydown)
  })

  function handleClearFiles() {
    // Clear means everything: closing the projects also takes their
    // recordings out of the registry; the rest goes with the registry itself.
    for (const project of [...projects]) closeFlagProject(project.id)
    clearFileRegistry()
    onFilesCleared?.()
  }

  // The rail's Recent files: a menu beside the clock at its foot.
  let recentItems: MenuItem[] = $derived(
    recentOnly.length === 0
      ? [
          {
            id: 'none',
            label: sidebarFilter.query.trim() ? 'No recent files match' : 'No recent files',
            disabled: true,
            onSelect: () => {},
          },
        ]
      : recentOnly.map((file) => ({
          id: file.path,
          label: file.filename,
          icon: 'file-text',
          hint: importQueue.importing ? 'Wait for the import to finish' : file.path,
          disabled: importQueue.importing,
          testid: 'sidebar-recent-menu-file',
          onSelect: () => handleRecent(file.path),
        })),
  )

  function toggleRecentSection() {
    recentSectionOpen = !recentSectionOpen
  }

  // Opening another file mid-import would race the one still landing (and a
  // double-click could register it twice), so recent files wait for it.
  function handleRecent(path: string) {
    if (importQueue.importing) return
    void openRecentFile(path)
  }

  // `openRecentFile` (see importQueue.svelte.ts) sets the shared
  // `autoOpenRequest` rather than calling back into this component
  // directly — App.svelte owns navigation and is the sole consumer of that
  // request (see its own effect); this component doesn't need `onReview`
  // for recent-file clicks at all, only for the main file list's Open
  // button below.

  // Drag-to-resize: a thin handle on the sidebar's right edge. Reads the
  // starting width straight off the live element (rather than needing a
  // `width` prop threaded down) so this stays a self-contained interaction —
  // `onResize` just reports the running width, and the caller (App.svelte,
  // which owns the persisted width) clamps/applies it.
  function startResize(event: MouseEvent) {
    if (!onResize) return
    event.preventDefault()
    const startX = event.clientX
    const startWidth = asideEl?.getBoundingClientRect().width ?? 240

    function onMove(moveEvent: MouseEvent) {
      onResize?.(startWidth + (moveEvent.clientX - startX))
    }
    function onUp() {
      document.removeEventListener('mousemove', onMove)
      document.removeEventListener('mouseup', onUp)
    }
    document.addEventListener('mousemove', onMove)
    document.addEventListener('mouseup', onUp)
  }
</script>

<!-- A click on the folded rail's empty space opens it (the menu button and
     Ctrl+K stay the keyboard's ways in). -->
<!-- svelte-ignore a11y_click_events_have_key_events -->
<!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
<aside
  class="sidebar"
  class:collapsed
  class:peek
  data-testid="sidebar"
  bind:this={asideEl}
  onclick={handleRailClick}
>
  <div class="sidebar-import">
    <!-- One Import menu (files, a folder, an FP/FN list) instead of three
         stacked buttons, leaving the room for the filter below. -->
    <MenuButton
      items={importItems}
      label={importQueue.importing ? 'Import (wait for the current import to finish)' : 'Import'}
      testid="sidebar-import-menu-button"
      triggerClass="btn btn-sm sidebar-import-btn"
      placement={collapsed ? 'right' : 'below'}
    >
      {#snippet trigger()}
        <Icon name="plus" size={16} />
        {#if !collapsed}<span>Import</span><Icon name="chevron-down" size={14} />{/if}
      {/snippet}
    </MenuButton>

    {#if !collapsed}
      <div class="sidebar-filter">
        <SearchField
          bind:value={sidebarFilter.query}
          bind:input={searchInput}
          placeholder="Filter files…  Ctrl+K"
          label="Filter files"
          testid="sidebar-filter-input"
          size="sm"
        />
        <SortFilterPanel
          filter={sidebarFilter}
          facts={panelFacts}
          sortKeys={SORT_KEYS}
          defaultSort={DEFAULT_SORT}
          facets={['review', 'status', 'channels', 'types', 'folders']}
          statusLabels={STATUS_LABELS}
          shown={shownCount}
          total={fileRegistry.length}
          loading={summaryLoading.count > 0}
          testid="sidebar-sort-filter"
          onOpenChange={(open) => (panelOpen = open)}
        />
      </div>
      <ActiveFilterChips
        filter={sidebarFilter}
        defaultSort={DEFAULT_SORT}
        sortKeys={SORT_KEYS}
        statusLabels={STATUS_LABELS}
        testid="sidebar-active-filters"
        compact
      />
    {:else}
      <!-- Highlighted while a filter narrows the rail below it. -->
      <button
        type="button"
        class="btn btn-sm sidebar-import-btn"
        class:sidebar-filter-on={filtering}
        data-testid="sidebar-search-collapsed-button"
        title={filtering ? 'Files are filtered — click to change (Ctrl+K)' : 'Filter files (Ctrl+K)'}
        aria-label={filtering ? 'Files are filtered; change the filter' : 'Filter files'}
        onclick={() => void focusFilter()}
      >
        <Icon name="search" size={16} />
      </button>
    {/if}
  </div>

  {#if !collapsed && showImportProgress}
    <ImportProgress compact />
  {/if}
  {#if importQueue.detecting && !collapsed}
    <div class="sidebar-detecting" data-testid="sidebar-detecting">
      <span class="text-muted">Detecting beats…</span>
      <button type="button" class="btn btn-sm" data-testid="sidebar-stop-button" onclick={handleStop}>Stop</button>
    </div>
  {/if}

  {#if !collapsed}
    <div class="sidebar-list-header">
      <h3 class="sidebar-list-label" data-testid="sidebar-list-label">
        {filesFirst ? 'Files' : 'FP/FN reviews'}
        {#if filtering && filesFirst && fileRows.length > 0}
          <span class="sidebar-list-count">· {visibleFileRows.length} of {fileRows.length}</span>
        {/if}
      </h3>
      {#if hasAnything}
        <button
          type="button"
          class="btn btn-sm sidebar-clear-button"
          data-testid="sidebar-clear-files-button"
          title="Clear the file list and close FP/FN reviews (does not delete anything or discard saved review work)"
          disabled={importQueue.importing || importQueue.detecting}
          onclick={handleClearFiles}
        >
          <Icon name="trash" size={12} /> Clear
        </button>
      {/if}
    </div>
  {/if}
  <div class="sidebar-list" data-testid="sidebar-file-list" onscroll={hideHoverCard}>
    {#each visibleFileRows as row (row.path)}
      <!-- The whole row opens the file: a click anywhere on it, or Enter/Space
           when focused. The X inside it is its own button. -->
      <div
        class="sidebar-row"
        class:active={row.path === activePath}
        class:clickable={canOpen(row)}
        data-testid="file-row"
        aria-label={collapsed ? row.filename : undefined}
        role="button"
        tabindex={canOpen(row) ? 0 : -1}
        aria-disabled={!canOpen(row)}
        onclick={() => handleReview(row)}
        onkeydown={(event) => handleRowKeydown(event, row)}
        onmouseenter={(event) => handleRowHover(row.path, event.currentTarget as HTMLElement)}
        onmouseleave={() => handleRowHover(null)}
      >
        <SidebarStatusDot status={row.status} />
        {#if !collapsed}
          {@const hint = rowHint(row)}
          <span class="sidebar-row-body">
            <span class="sidebar-row-name">{row.filename}</span>
            <SidebarRowStatus {row} />
            {#if hint}
              <span class="sidebar-row-opened text-muted" data-testid={hint.sorted ? 'file-row-sort-value' : 'file-row-opened'}
                >{hint.text}</span
              >
            {/if}
          </span>
          <button
            type="button"
            class="icon-btn sidebar-row-remove"
            data-testid="remove-file-button"
            title="Remove from this list (saved review work is kept)"
            aria-label={`Remove ${row.filename} from the list`}
            onclick={(event) => handleRemove(event, row)}
          >
            <Icon name="x" size={14} />
          </button>
        {/if}
      </div>
    {/each}
    {#if visibleProjects.length > 0}
      {#if filesFirst && !collapsed}
        <h3 class="sidebar-list-label sidebar-group-label">FP/FN reviews</h3>
      {/if}
      <SidebarProjectTree
        projects={visibleProjects}
        {collapsed}
        {activePath}
        {onFileRemoved}
        animalFilter={filtering ? animalMatches : null}
        onRowHover={handleRowHover}
      />
    {/if}
    {#if !hasAnything && !collapsed}
      <p class="sidebar-empty text-muted">No files imported yet</p>
    {/if}
    {#if nothingMatches && !collapsed}
      <div class="sidebar-empty text-muted" data-testid="sidebar-no-matches">
        <p>
          {sidebarFilter.query.trim() ? `No files match “${sidebarFilter.query.trim()}”` : 'No files match these filters'}
        </p>
        <button type="button" class="btn btn-sm" data-testid="sidebar-clear-filter-button" onclick={clearFilter}>
          Clear filter
        </button>
      </div>
    {/if}
  </div>

  {#if !collapsed}
    <div class="sidebar-section">
      <button
        type="button"
        class="sidebar-section-toggle"
        data-testid="recent-files-toggle"
        onclick={toggleRecentSection}
        aria-expanded={recentSectionOpen}
      >
        <Icon name={recentSectionOpen ? 'chevron-down' : 'chevron-right'} size={14} />
        <Icon name="history" size={14} />
        <span>Recent files</span>
      </button>
      {#if recentSectionOpen}
        <div class="sidebar-recent-list" data-testid="sidebar-recent-list">
          {#if recentOnly.length === 0}
            <p class="sidebar-empty text-muted">
              {sidebarFilter.query.trim() ? 'No recent files match' : 'No recent files'}
            </p>
          {:else}
            {#each recentOnly as file (file.path)}
              <button
                type="button"
                class="sidebar-recent-row"
                data-testid="sidebar-recent-file"
                title={importQueue.importing ? 'Wait for the import to finish' : file.filename}
                disabled={importQueue.importing}
                onclick={() => handleRecent(file.path)}
              >
                <Icon name="file-text" size={14} />
                <span class="sidebar-recent-name">{file.filename}</span>
              </button>
            {/each}
          {/if}
        </div>
      {/if}
    </div>
  {/if}

  {#if collapsed}
    <!-- Folded to its rail, the sidebar keeps Recent files at its foot: a
         clock that lists them beside it. -->
    <div class="sidebar-footer">
      <MenuButton
        items={recentItems}
        label="Recent files"
        testid="sidebar-recent-menu-button"
        triggerClass="btn btn-sm sidebar-rail-btn"
        placement="right"
      >
        {#snippet trigger()}
          <Icon name="history" size={16} />
        {/snippet}
      </MenuButton>
    </div>
  {/if}

  {#if hoverCard}
    {#key hoverCard.path}
      <FileHoverCard path={hoverCard.path} top={hoverCard.top} left={hoverCard.left} note={hoverCard.note} />
    {/key}
  {/if}

  {#if !collapsed}
    <!-- svelte-ignore a11y_no_static_element_interactions -->
    <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
    <div
      class="sidebar-resize-handle"
      data-testid="sidebar-resize-handle"
      onmousedown={startResize}
      role="separator"
      aria-orientation="vertical"
      aria-label="Resize sidebar"
    ></div>
  {/if}
</aside>

<style>
  .sidebar {
    grid-area: sidebar;
    position: relative;
    display: flex;
    flex-direction: column;
    background: var(--color-surface);
    border-right: 1px solid var(--color-border);
    overflow: hidden;
  }

  .sidebar.collapsed {
    cursor: pointer;
  }

  /* Opened from the rail: over the page, so nothing beside it moves. */
  .sidebar.peek {
    width: var(--sidebar-width);
    z-index: 55;
    box-shadow: var(--shadow-lg);
    animation: sidebar-peek-in 150ms ease-out;
  }

  @keyframes sidebar-peek-in {
    from {
      clip-path: inset(0 100% 0 0);
    }
    to {
      clip-path: inset(0 0 0 0);
    }
  }

  .sidebar-resize-handle {
    position: absolute;
    top: 0;
    right: -3px;
    width: 6px;
    height: 100%;
    cursor: col-resize;
    z-index: 10;
  }

  .sidebar-resize-handle:hover,
  .sidebar-resize-handle:active {
    background: var(--color-accent-soft);
  }

  .sidebar-detecting {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: var(--space-2);
    padding: var(--space-2) var(--space-3);
    border-bottom: 1px solid var(--color-border);
    font-size: var(--font-size-sm);
  }

  .sidebar-import {
    display: flex;
    flex-direction: column;
    align-items: stretch;
    gap: var(--space-2);
    padding: var(--space-3);
    border-bottom: 1px solid var(--color-border);
  }

  .sidebar.collapsed .sidebar-import {
    align-items: center;
  }

  .sidebar-import :global(.sidebar-import-btn) {
    justify-content: center;
  }

  .sidebar.collapsed .sidebar-import :global(.sidebar-import-btn) {
    width: 32px;
    height: 32px;
    padding: 0;
  }

  .sidebar-filter {
    display: flex;
    align-items: center;
    gap: var(--space-1);
  }

  .sidebar-import .sidebar-filter-on {
    border-color: var(--color-accent);
    background: var(--color-accent-soft);
    color: var(--color-accent);
  }

  .sidebar-list-count {
    font-weight: 500;
    text-transform: none;
    letter-spacing: 0;
  }

  .sidebar-list-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: var(--space-2);
    padding-right: var(--space-2);
  }

  .sidebar-list-label {
    padding: var(--space-2) var(--space-3) 0;
    font-size: 0.75rem;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: var(--color-text-muted);
  }

  /* The "FP/FN reviews" label inside the scrolling list, under the files. */
  .sidebar-group-label {
    padding: var(--space-2) var(--space-1) 0;
  }

  .sidebar-clear-button {
    margin-top: var(--space-2);
    font-size: 0.7rem;
  }

  .sidebar-list {
    flex: 1;
    overflow-y: auto;
    padding: var(--space-2);
    display: flex;
    flex-direction: column;
    gap: var(--space-1);
  }

  .sidebar-empty {
    padding: var(--space-3);
    font-size: var(--font-size-sm);
    text-align: center;
  }

  .sidebar-row {
    display: flex;
    align-items: center;
    gap: var(--space-2);
    padding: var(--space-2);
    border-radius: var(--radius-sm);
    border-left: 3px solid transparent;
    min-width: 0;
    transition: background var(--transition-fast);
  }

  .sidebar-row:hover {
    background: var(--color-surface-hover);
  }

  .sidebar-row.active {
    background: var(--color-accent-soft);
    border-left-color: var(--color-accent);
  }

  .sidebar-row.clickable {
    cursor: pointer;
  }

  .sidebar.collapsed .sidebar-row {
    justify-content: center;
    padding: var(--space-2) 0;
  }

  .sidebar-row-body {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 2px;
  }

  .sidebar-row-name {
    font-size: var(--font-size-sm);
    font-weight: 500;
    color: var(--color-text);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .sidebar-row-opened {
    font-size: 0.7rem;
  }

  .sidebar-row-remove {
    flex-shrink: 0;
    opacity: 0;
    transition: opacity var(--transition-fast);
  }

  /* Shown on hover and whenever the row or the X has keyboard focus. */
  .sidebar-row:hover .sidebar-row-remove,
  .sidebar-row:focus-within .sidebar-row-remove {
    opacity: 1;
  }

  .sidebar-section {
    border-top: 1px solid var(--color-border);
  }

  .sidebar-section-toggle {
    width: 100%;
    display: flex;
    align-items: center;
    gap: var(--space-2);
    padding: var(--space-3);
    background: none;
    border: none;
    color: var(--color-text-muted);
    font-size: var(--font-size-sm);
    font-weight: 600;
  }

  .sidebar-section-toggle:hover {
    background: var(--color-surface-hover);
    color: var(--color-text);
  }

  .sidebar-recent-list {
    display: flex;
    flex-direction: column;
    gap: var(--space-1);
    padding: 0 var(--space-2) var(--space-2);
    max-height: 200px;
    overflow-y: auto;
  }

  .sidebar-recent-row {
    display: flex;
    align-items: center;
    gap: var(--space-2);
    padding: var(--space-2);
    border-radius: var(--radius-sm);
    background: none;
    border: none;
    color: var(--color-text-muted);
    font-size: var(--font-size-sm);
    text-align: left;
  }

  .sidebar-recent-row:hover:not(:disabled) {
    background: var(--color-surface-hover);
    color: var(--color-text);
  }

  .sidebar-recent-row:disabled {
    opacity: 0.5;
  }

  .sidebar-recent-name {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .sidebar-footer {
    display: flex;
    flex-direction: column;
    gap: var(--space-1);
    padding: var(--space-2);
    border-top: 1px solid var(--color-border);
  }

  .sidebar.collapsed .sidebar-footer {
    align-items: center;
  }

  .sidebar-footer :global(.sidebar-rail-btn) {
    width: 32px;
    height: 32px;
    padding: 0;
    justify-content: center;
  }
</style>
