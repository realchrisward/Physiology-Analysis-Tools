<script lang="ts">
  import { onMount, tick } from 'svelte'
  import { getFileStateSummary } from '../../lib/api/persistence'
  import type { FileStateSummaryResult, ReviewAction, ReviewVersionInfo, VersionDiff } from '../../lib/api/types'
  import { listActions, saveVersionAt } from '../../lib/api/actions'
  import { describeAction } from '../../lib/actionText'
  import {
    diffVersion,
    exportVersion,
    pinVersion,
    renameVersion,
    saveVersion,
  } from '../../lib/api/versions'
  import { fileNameOf, formatBytes, formatDate, formatEditTime, formatRelativeTime } from '../../lib/format'
  import Icon from '../shared/Icon.svelte'

  // The review panel's "Version history" button: where the recording's review
  // came from, and every version kept of it (saved automatically while it
  // changed, before something replaced it, or by hand), grouped by day. A
  // version can be compared with the review now, restored, pinned, named or
  // exported as a report. See backend/versions.py.
  let {
    path,
    sourceReport,
    sourceReportAt,
    versions,
    restoring = false,
    error = null,
    channelName = (channel: string) => channel,
    onRestore,
    onRefresh,
    inline = false,
  }: {
    path: string
    // The report the review was taken from, and when (ISO), if it was.
    sourceReport: string | null
    sourceReportAt: string | null
    // Newest first.
    versions: ReviewVersionInfo[]
    restoring?: boolean
    error?: string | null
    // How a channel is shown (its custom name, if it has one).
    channelName?: (channel: string) => string
    // Restores version `id`. Resolves to whether it was restored.
    onRestore: (id: number) => Promise<boolean>
    // Reads the list again (a version was saved, pinned or named, or the
    // panel opened and checkpoints may have been made since).
    onRefresh: () => Promise<void>
    // Opens in the flow under the button instead of floating (the review's
    // side panel, which scrolls and would clip a popover).
    inline?: boolean
  } = $props()

  const uid = $props.id()

  let open = $state(false)
  let confirming = $state(false)
  let selectedId: number | null = $state(null)
  let selected = $derived(versions.find((item) => item.id === selectedId) ?? null)
  let alignRight = $state(false)
  let current: FileStateSummaryResult | null = $state(null)
  let currentError: string | null = $state(null)
  let root: HTMLDivElement | undefined = $state()
  let panel: HTMLDivElement | undefined = $state()
  let trigger: HTMLButtonElement | undefined = $state()

  // Saving a version, and naming one.
  let saving = $state(false)
  let saveName = $state('')
  let naming = $state(false)
  let nameDraft = $state('')
  let busy = $state(false)
  let message: string | null = $state(null)
  let actionError: string | null = $state(null)

  // The comparison of the selected version with the review now.
  let diff: VersionDiff | null = $state(null)
  let diffFor: number | null = $state(null)
  let diffError: string | null = $state(null)
  let comparing = $state(false)

  // "5 minutes ago" stays true while the app is open.
  let now = $state(Date.now())
  onMount(() => {
    const timer = setInterval(() => (now = Date.now()), 60_000)
    return () => clearInterval(timer)
  })

  function plural(n: number, one: string, many = `${one}s`): string {
    return `${n.toLocaleString()} ${n === 1 ? one : many}`
  }

  function holds(counts: {
    beats: number
    reviewed: number
    decided: number
    bad_data_marks: number
    arrhythmia_ranges?: number
  }): string {
    return [
      plural(counts.beats, 'beat'),
      `${counts.reviewed.toLocaleString()} reviewed (${counts.decided.toLocaleString()} with a decision)`,
      plural(counts.bad_data_marks, 'bad-data range'),
      ...(counts.arrhythmia_ranges ? [plural(counts.arrhythmia_ranges, 'arrhythmia period')] : []),
    ].join(' · ')
  }

  // Why a version was made, in a few words.
  function reasonText(item: ReviewVersionInfo): string {
    switch (item.reason) {
      case 'report':
        return item.replaced_by
          ? `Before ${fileNameOf(item.replaced_by)} replaced it`
          : 'Before a report replaced it'
      case 'restore':
        return 'Before a version was restored over it'
      case 'redetect':
        return 'Before beats were detected again'
      case 'channel':
        return "Before another channel's review replaced it"
      case 'fresh':
        return 'Before Start fresh'
      case 'earlier':
        return 'Before the review of an earlier version of the file was continued'
      case 'snapshot':
        return 'Recovered from a database snapshot'
      case 'archive':
        return 'Brought back from a storage cleanup archive'
      case 'leave':
        return 'Saved when you opened another recording'
      case 'quit':
        return 'Saved when the app closed'
      case 'manual':
        return 'Saved by you'
      case 'rebuilt':
        return 'The review as it was at a moment, rebuilt from the activity log'
      default:
        return 'Saved automatically while you reviewed'
    }
  }

  function keptText(item: ReviewVersionInfo): string {
    if (item.pinned) return 'Pinned: kept until you unpin it'
    const newest = item.newest ? ' (the newest version is always kept)' : ''
    if (item.kind === 'checkpoint') {
      return `By age: every recent checkpoint, then one a day, then one a week${newest}`
    }
    return item.keep_until ? `Until ${formatDate(item.keep_until)}${newest}` : `Kept${newest}`
  }

  // Versions grouped under Today / Yesterday / a date, newest first.
  let groups = $derived.by(() => {
    const out: { heading: string; items: ReviewVersionInfo[] }[] = []
    const today = new Date(now)
    const yesterday = new Date(now - 86_400_000)
    for (const item of versions) {
      const date = new Date(item.created_at)
      const heading = Number.isNaN(date.getTime())
        ? 'Unknown date'
        : date.toDateString() === today.toDateString()
          ? 'Today'
          : date.toDateString() === yesterday.toDateString()
            ? 'Yesterday'
            : formatDate(item.created_at)
      const last = out[out.length - 1]
      if (last && last.heading === heading) last.items.push(item)
      else out.push({ heading, items: [item] })
    }
    return out
  })

  function timeOf(iso: string): string {
    const date = new Date(iso)
    if (Number.isNaN(date.getTime())) return iso
    return date.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' })
  }

  let newest = $derived(versions[0] ?? null)
  let mainLabel = $derived(versions.length ? `Version history (${versions.length})` : 'Version history')
  let subLabel = $derived(
    newest
      ? `last ${formatRelativeTime(new Date(newest.created_at).getTime(), now)}`
      : sourceReport
        ? `from ${fileNameOf(sourceReport)}`
        : 'no versions yet',
  )

  function diffLines(d: VersionDiff): string[] {
    if (d.identical) return ['Same as your review now: restoring it would change nothing.']
    const lines: string[] = []
    if (d.channel_differs) lines.push('It is the review of another channel.')
    if (d.settings_differ) lines.push('Its beats were detected with other settings.')
    if (d.decisions_differ) lines.push(`${plural(d.decisions_differ, 'beat')} with another review state`)
    if (d.uncertain_differ) lines.push(`${plural(d.uncertain_differ, 'beat')} marked Unsure differently`)
    if (d.categories_differ) lines.push(`${plural(d.categories_differ, 'beat')} with other categories or flags`)
    if (d.beats_only_in_version) lines.push(`${plural(d.beats_only_in_version, 'beat')} only in this version`)
    if (d.beats_only_now) lines.push(`${plural(d.beats_only_now, 'beat')} only in your review now`)
    if (d.marks_only_in_version || d.marks_only_now) {
      lines.push(
        `Bad-data ranges: ${d.marks_only_in_version.toLocaleString()} only in this version, ${d.marks_only_now.toLocaleString()} only now`,
      )
    }
    if (d.ranges_only_in_version || d.ranges_only_now) {
      lines.push(
        `Arrhythmia periods: ${d.ranges_only_in_version.toLocaleString()} only in this version, ${d.ranges_only_now.toLocaleString()} only now`,
      )
    }
    return lines
  }

  function clearFeedback() {
    message = null
    actionError = null
  }

  function pick(id: number) {
    selectedId = selectedId === id ? null : id
    confirming = false
    naming = false
    diff = null
    diffFor = null
    diffError = null
    clearFeedback()
  }

  async function loadCurrent() {
    currentError = null
    const result = await getFileStateSummary(path)
    if (result.status === 'ok') current = result
    else currentError = result.error ?? 'Could not read the saved review.'
  }

  async function openPanel() {
    open = true
    confirming = false
    naming = false
    selectedId = null
    diff = null
    diffFor = null
    clearFeedback()
    void loadCurrent()
    void onRefresh()
    await tick()
    const rect = panel?.getBoundingClientRect()
    alignRight = !!rect && rect.right > window.innerWidth - 8
  }

  function close(refocus: boolean) {
    if (!open) return
    open = false
    confirming = false
    naming = false
    if (refocus) trigger?.focus()
  }

  async function save() {
    if (saving) return
    saving = true
    clearFeedback()
    try {
      const result = await saveVersion(path, saveName.trim() || null)
      if (result.status !== 'ok' || result.error || !result.version) {
        actionError = result.error ?? 'Could not save a version.'
        return
      }
      saveName = ''
      message = 'Version saved.'
      await onRefresh()
      void loadCurrent()
    } finally {
      saving = false
    }
  }

  // ---- Activity: every change logged, and the review at a moment ----------
  let activityOpen = $state(false)
  let activity: ReviewAction[] | null = $state(null)
  let activityError: string | null = $state(null)
  // The moment to rebuild the review at (a datetime-local value).
  let atValue = $state('')
  let rebuilding = $state(false)

  async function loadActivity() {
    const result = await listActions(path, 300)
    if (result.status !== 'ok' || result.error) {
      activityError = result.error ?? 'Could not read the activity.'
      return
    }
    activityError = null
    activity = result.actions ?? []
  }

  function onActivityToggle(event: Event) {
    activityOpen = (event.currentTarget as HTMLDetailsElement).open
    if (activityOpen) void loadActivity()
  }

  function activityTime(iso: string): string {
    const date = new Date(iso)
    if (Number.isNaN(date.getTime())) return iso
    return date.toLocaleString(undefined, {
      day: 'numeric',
      month: 'short',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
    })
  }

  // The review as it was at the chosen moment, or just before a change in
  // the activity, kept as a version (listed above, to compare, export or
  // restore like any other).
  async function rebuildAt(moment: { time: string } | { beforeAction: number }, label: string) {
    if (rebuilding) return
    rebuilding = true
    clearFeedback()
    try {
      const result = await saveVersionAt(path, moment, label)
      if (result.status !== 'ok' || result.error || !result.version) {
        actionError = result.error ?? 'Could not rebuild the review at that moment.'
        return
      }
      await onRefresh()
      pick(result.version.id)
      message = `${label} is kept as a version: compare it with now, export it or restore it.`
    } finally {
      rebuilding = false
    }
  }

  function rebuildAtChosen() {
    const date = new Date(atValue)
    if (!atValue || Number.isNaN(date.getTime())) {
      actionError = 'Choose a date and time.'
      return
    }
    void rebuildAt({ time: date.toISOString() }, `Review at ${activityTime(date.toISOString())}`)
  }

  function rebuildBefore(entry: ReviewAction) {
    void rebuildAt({ beforeAction: entry.id }, `Review before “${describeAction(entry)}”`)
  }

  async function compare(item: ReviewVersionInfo) {
    if (comparing) return
    comparing = true
    diffError = null
    try {
      const result = await diffVersion(path, item.id)
      if (result.status !== 'ok' || result.error || !result.diff) {
        diffError = result.error ?? 'Could not compare.'
        return
      }
      diff = result.diff
      diffFor = item.id
    } finally {
      comparing = false
    }
  }

  async function togglePin(item: ReviewVersionInfo) {
    if (busy) return
    busy = true
    clearFeedback()
    try {
      const result = await pinVersion(path, item.id, !item.pinned)
      if (result.status !== 'ok' || result.error) {
        actionError = result.error ?? 'Could not change the pin.'
        return
      }
      await onRefresh()
    } finally {
      busy = false
    }
  }

  function startNaming(item: ReviewVersionInfo) {
    nameDraft = item.label ?? ''
    naming = true
    clearFeedback()
  }

  async function applyName(item: ReviewVersionInfo) {
    if (busy) return
    busy = true
    clearFeedback()
    try {
      const result = await renameVersion(path, item.id, nameDraft.trim() || null)
      if (result.status !== 'ok' || result.error) {
        actionError = result.error ?? 'Could not name the version.'
        return
      }
      naming = false
      await onRefresh()
    } finally {
      busy = false
    }
  }

  async function exportAsReport(item: ReviewVersionInfo) {
    if (busy) return
    clearFeedback()
    const stem = fileNameOf(path).replace(/\.[^./\\]+$/, '')
    const stamp = new Date(item.created_at)
    const pad = (n: number) => String(n).padStart(2, '0')
    const suffix = Number.isNaN(stamp.getTime())
      ? `version-${item.id}`
      : `version-${stamp.getFullYear()}${pad(stamp.getMonth() + 1)}${pad(stamp.getDate())}-${pad(stamp.getHours())}${pad(stamp.getMinutes())}`
    let outputPath: string | null | undefined
    try {
      outputPath = await window.api?.pickReportSavePath(`${stem}-${suffix}.xlsx`)
    } catch (err) {
      actionError = `Could not open the save dialog: ${err instanceof Error ? err.message : String(err)}`
      return
    }
    if (!outputPath) {
      if (!window.api) actionError = 'Exporting needs the desktop app.'
      return
    }
    busy = true
    try {
      const result = await exportVersion(path, item.id, outputPath)
      if (result.status !== 'ok' || result.error) {
        actionError = result.error ?? 'Could not export the version.'
        return
      }
      message = `Exported to ${fileNameOf(result.output_path ?? outputPath)}.`
    } finally {
      busy = false
    }
  }

  async function restore(item: ReviewVersionInfo) {
    if (restoring) return
    clearFeedback()
    const done = await onRestore(item.id)
    if (done) close(false)
  }

  function onKeydown(event: KeyboardEvent) {
    if (open && event.key === 'Escape') {
      event.preventDefault()
      event.stopPropagation()
      if (confirming) confirming = false
      else if (naming) naming = false
      else close(true)
    }
  }

  function onOutside(event: Event) {
    if (!open || !root) return
    if (!root.contains(event.target as Node)) close(false)
  }
</script>

<svelte:window onkeydowncapture={onKeydown} onpointerdowncapture={onOutside} />

<div class="vh" bind:this={root}>
  <button
    type="button"
    class="btn btn-sm vh-trigger"
    data-testid="version-history-button"
    aria-haspopup="dialog"
    aria-expanded={open}
    aria-controls={open ? `${uid}-panel` : undefined}
    title="Versions of this recording's review: compare, restore, pin, name or export one, or save one now"
    bind:this={trigger}
    onclick={() => (open ? close(true) : void openPanel())}
  >
    <Icon name="history" size={14} />
    <span class="vh-lines">
      <span class="vh-main">{mainLabel}</span>
      <span class="vh-sub" data-testid="version-history-button-sub">{subLabel}</span>
    </span>
    <Icon name={open ? 'chevron-up' : 'chevron-down'} size={12} />
  </button>

  {#if open}
    <div
      class="vh-panel"
      class:align-right={alignRight && !inline}
      class:vh-panel-inline={inline}
      id={`${uid}-panel`}
      role="dialog"
      aria-label="Version history"
      data-testid="version-history-panel"
      bind:this={panel}
    >
      <section class="vh-section" data-testid="version-history-current">
        <h4>Your review now</h4>
        <dl>
          <dt>Comes from</dt>
          <dd>
            {#if sourceReport}
              report <strong title={sourceReport}>{fileNameOf(sourceReport)}</strong>{#if sourceReportAt}, on
                {formatEditTime(sourceReportAt)}{/if}
            {:else}
              this app (detected and reviewed here)
            {/if}
          </dd>
          <dt>Holds</dt>
          <dd data-testid="version-history-current-counts">
            {#if current}
              {current.found ? holds(current) : 'nothing saved yet'}
            {:else if currentError}
              <span class="text-danger">{currentError}</span>
            {:else}
              <span class="text-muted">counting…</span>
            {/if}
          </dd>
        </dl>
        <div class="vh-save">
          <input
            type="text"
            class="vh-input"
            placeholder="Name (optional)"
            maxlength="120"
            aria-label="Name for the version"
            data-testid="version-save-name"
            bind:value={saveName}
            disabled={saving}
            onkeydown={(event) => {
              if (event.key === 'Enter') void save()
            }}
          />
          <button
            type="button"
            class="btn btn-sm btn-primary"
            data-testid="version-save"
            title="Keep your review as it is now as a version you can come back to"
            disabled={saving || (current !== null && !current.found)}
            onclick={() => void save()}
          >
            {saving ? 'Saving…' : 'Save a version'}
          </button>
        </div>
      </section>

      <section class="vh-section" data-testid="version-history-list-section">
        <h4>Versions kept</h4>
        {#if versions.length === 0}
          <p class="text-muted vh-empty">
            None yet. Versions are saved every few minutes while you review, when you open another recording or close
            the app, before a report, a restore, a channel switch, detecting again or Start fresh replaces your review,
            and whenever you choose Save a version.
          </p>
        {:else}
          <div class="vh-list" data-testid="version-history-list">
            {#each groups as group (group.heading)}
              <div class="vh-day">{group.heading}</div>
              <ul>
                {#each group.items as item (item.id)}
                  <li>
                    <button
                      type="button"
                      class="vh-item"
                      class:selected={selectedId === item.id}
                      aria-pressed={selectedId === item.id}
                      data-testid="version-history-item"
                      onclick={() => pick(item.id)}
                    >
                      <span class="vh-item-main">
                        <span class="vh-time">{timeOf(item.created_at)}</span>
                        {#if item.label}<strong class="vh-label">{item.label}</strong>{/if}
                        {#if item.pinned}<span class="vh-pin" title="Pinned"><Icon name="bookmark" size={11} /></span>{/if}
                      </span>
                      <span class="vh-item-sub">
                        {reasonText(item)} · {plural(item.decided, 'decision')}{#if item.channel}&nbsp;· {channelName(
                            item.channel,
                          )}{/if}
                      </span>
                    </button>
                    {#if selected && selected.id === item.id}
                      <div class="vh-detail" data-testid="version-history-detail">
                        <dl>
                          <dt>Made</dt>
                          <dd>
                            {formatEditTime(item.created_at)}
                            <span class="text-muted">({formatRelativeTime(new Date(item.created_at).getTime(), now)})</span>
                          </dd>
                          <dt>Why</dt>
                          <dd data-testid="version-history-reason">{reasonText(item)}</dd>
                          <dt>Holds</dt>
                          <dd>
                            {holds(item)}{#if item.uncertain}, {plural(item.uncertain, 'Unsure beat')}{/if}
                            {#if item.source_report}
                              <span class="vh-note"
                                >That review came from report <span title={item.source_report}
                                  >{fileNameOf(item.source_report)}</span
                                >.</span
                              >
                            {/if}
                          </dd>
                          <dt>Kept</dt>
                          <dd>{keptText(item)}</dd>
                          <dt>Size</dt>
                          <dd>{formatBytes(item.payload_bytes)}</dd>
                        </dl>

                        {#if diffFor === item.id && diff}
                          <ul class="vh-diff" data-testid="version-history-diff">
                            {#each diffLines(diff) as line, index (index)}
                              <li>{line}</li>
                            {/each}
                          </ul>
                        {/if}
                        {#if diffError}<p class="text-danger vh-error">{diffError}</p>{/if}

                        {#if naming}
                          <div class="vh-save">
                            <input
                              type="text"
                              class="vh-input"
                              placeholder="Name (empty removes it)"
                              maxlength="120"
                              aria-label="Name for the version"
                              data-testid="version-name-input"
                              bind:value={nameDraft}
                              disabled={busy}
                              onkeydown={(event) => {
                                if (event.key === 'Enter') void applyName(item)
                              }}
                            />
                            <button type="button" class="btn btn-sm" disabled={busy} onclick={() => (naming = false)}>
                              Cancel
                            </button>
                            <button
                              type="button"
                              class="btn btn-sm btn-primary"
                              data-testid="version-name-save"
                              disabled={busy}
                              onclick={() => void applyName(item)}
                            >
                              Save
                            </button>
                          </div>
                        {/if}

                        {#if confirming}
                          <div class="vh-confirm" data-testid="version-restore-confirm" role="group" aria-label="Restore the version">
                            <p>
                              Restore the version from {formatEditTime(item.created_at)}? Your review now is saved as a
                              version first, so you can come back to it.
                            </p>
                            <div class="vh-actions">
                              <button type="button" class="btn btn-sm" disabled={restoring} onclick={() => (confirming = false)}>
                                Cancel
                              </button>
                              <button
                                type="button"
                                class="btn btn-sm btn-primary"
                                data-testid="version-restore"
                                disabled={restoring}
                                onclick={() => void restore(item)}
                              >
                                {#if restoring}<span class="spinner" aria-hidden="true"></span>{/if}
                                {restoring ? 'Restoring…' : 'Restore'}
                              </button>
                            </div>
                          </div>
                        {:else}
                          <div class="vh-actions vh-actions-start">
                            <button
                              type="button"
                              class="btn btn-sm btn-primary"
                              data-testid="version-start-restore"
                              onclick={() => (confirming = true)}
                            >
                              <Icon name="refresh-cw" size={12} /> Restore…
                            </button>
                            <button
                              type="button"
                              class="btn btn-sm"
                              data-testid="version-compare"
                              title="What restoring this version would change"
                              disabled={comparing}
                              onclick={() => void compare(item)}
                            >
                              {comparing ? 'Comparing…' : 'Compare with now'}
                            </button>
                            <button
                              type="button"
                              class="btn btn-sm"
                              data-testid="version-pin"
                              title={item.pinned ? 'Let it be removed by age again' : 'Keep it until you unpin it'}
                              disabled={busy}
                              onclick={() => void togglePin(item)}
                            >
                              <Icon name="bookmark" size={12} />
                              {item.pinned ? 'Unpin' : 'Pin'}
                            </button>
                            <button
                              type="button"
                              class="btn btn-sm"
                              data-testid="version-rename"
                              disabled={busy}
                              onclick={() => startNaming(item)}
                            >
                              <Icon name="pencil" size={12} />
                              {item.label ? 'Rename' : 'Name'}
                            </button>
                            <button
                              type="button"
                              class="btn btn-sm"
                              data-testid="version-export"
                              title="Save this version as an .xlsx report, without restoring it"
                              disabled={busy}
                              onclick={() => void exportAsReport(item)}
                            >
                              <Icon name="download" size={12} /> Export .xlsx
                            </button>
                          </div>
                        {/if}
                      </div>
                    {/if}
                  </li>
                {/each}
              </ul>
            {/each}
          </div>
        {/if}
      </section>

      <section class="vh-section" data-testid="version-history-activity">
        <details ontoggle={onActivityToggle}>
          <summary><h4 class="vh-summary-title">Activity</h4></summary>
          <p class="text-muted vh-empty">
            Every change to this review, newest first. Go back to just before one, or to any moment, and the review as it
            was then is kept as a version.
          </p>
          <div class="vh-save">
            <input
              type="datetime-local"
              step="1"
              class="vh-input"
              aria-label="Show the review at"
              data-testid="version-at-input"
              bind:value={atValue}
              disabled={rebuilding}
            />
            <button
              type="button"
              class="btn btn-sm"
              data-testid="version-at"
              title="Keep the review as it was at this moment as a version"
              disabled={rebuilding || !atValue}
              onclick={rebuildAtChosen}
            >
              {rebuilding ? 'Rebuilding…' : 'Show the review then'}
            </button>
          </div>
          {#if activityError}
            <p class="text-danger vh-error">{activityError}</p>
          {:else if activityOpen && activity === null}
            <p class="text-muted vh-empty">Loading…</p>
          {:else if activity && activity.length === 0}
            <p class="text-muted vh-empty">No changes logged yet.</p>
          {:else if activity}
            <ul class="vh-activity" data-testid="version-history-activity-list">
              {#each activity as entry (entry.id)}
                <li class:vh-undone={entry.undone}>
                  <span class="vh-activity-main">
                    <span class="vh-activity-text">{describeAction(entry)}{entry.undone ? ' (undone)' : ''}</span>
                    <span class="text-muted vh-activity-when"
                      >{activityTime(entry.at)}{#if entry.user}&nbsp;· {entry.user}{/if}</span
                    >
                  </span>
                  <button
                    type="button"
                    class="btn btn-sm vh-activity-before"
                    title="Keep the review as it was just before this change as a version"
                    disabled={rebuilding}
                    onclick={() => rebuildBefore(entry)}
                  >
                    Before this
                  </button>
                </li>
              {/each}
            </ul>
          {/if}
        </details>
        {#if message}<p class="text-success vh-error" data-testid="version-history-message">{message}</p>{/if}
        {#if actionError}<p class="text-danger vh-error" data-testid="version-history-error">{actionError}</p>{/if}
        {#if error}<p class="text-danger vh-error" data-testid="version-restore-error">{error}</p>{/if}
      </section>
    </div>
  {/if}
</div>

<style>
  .vh {
    position: relative;
    display: inline-flex;
  }

  .vh-summary-title {
    display: inline;
  }

  .vh-activity {
    display: flex;
    flex-direction: column;
    gap: 2px;
    max-height: 240px;
    margin: var(--space-1) 0 0;
    padding: 0;
    overflow-y: auto;
    list-style: none;
  }

  .vh-activity li {
    display: flex;
    align-items: center;
    gap: var(--space-2);
    font-size: var(--font-size-sm);
  }

  .vh-activity-main {
    display: flex;
    flex: 1;
    flex-direction: column;
    min-width: 0;
  }

  .vh-activity-text {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .vh-activity-when {
    font-size: var(--font-size-xs, 0.75rem);
  }

  .vh-activity-before {
    flex: none;
  }

  .vh-undone .vh-activity-text {
    text-decoration: line-through;
    opacity: 0.7;
  }

  .vh-trigger {
    gap: var(--space-2);
    padding-top: 2px;
    padding-bottom: 2px;
    max-width: 260px;
    text-align: left;
  }

  .vh-lines {
    display: flex;
    flex-direction: column;
    min-width: 0;
    line-height: 1.2;
  }

  .vh-main {
    font-weight: 600;
    white-space: nowrap;
  }

  .vh-sub {
    font-size: 0.7rem;
    color: var(--color-text-muted);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .vh-panel {
    position: absolute;
    top: calc(100% + 6px);
    left: 0;
    z-index: 60;
    width: min(420px, calc(100vw - 16px));
    display: flex;
    flex-direction: column;
    gap: var(--space-3);
    padding: var(--space-3);
    border: 1px solid var(--color-border);
    border-radius: var(--radius-md);
    background: var(--color-surface-raised);
    box-shadow: var(--shadow-md);
    font-size: var(--font-size-sm);
    color: var(--color-text);
  }

  .vh-panel.vh-panel-inline {
    position: static;
    width: auto;
    margin-top: var(--space-2);
    box-shadow: none;
  }

  .vh-panel.align-right {
    left: auto;
    right: 0;
  }

  .vh-section h4 {
    margin: 0 0 var(--space-2);
    font-size: 0.7rem;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: var(--color-text-muted);
  }

  .vh-section + .vh-section {
    padding-top: var(--space-3);
    border-top: 1px solid var(--color-border);
  }

  dl {
    display: grid;
    grid-template-columns: max-content minmax(0, 1fr);
    gap: var(--space-1) var(--space-3);
    margin: 0;
  }

  dt {
    color: var(--color-text-muted);
  }

  dd {
    margin: 0;
    min-width: 0;
  }

  .vh-save {
    display: flex;
    gap: var(--space-2);
    margin-top: var(--space-2);
  }

  .vh-input {
    flex: 1;
    min-width: 0;
    padding: 2px var(--space-2);
    font-size: var(--font-size-sm);
  }

  .vh-list {
    max-height: 320px;
    overflow-y: auto;
  }

  .vh-list ul {
    list-style: none;
    margin: 0 0 var(--space-2);
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: 2px;
  }

  .vh-day {
    margin: var(--space-1) 0 2px;
    font-size: 0.7rem;
    font-weight: 600;
    color: var(--color-text-muted);
  }

  .vh-item {
    width: 100%;
    display: flex;
    flex-direction: column;
    align-items: flex-start;
    gap: 1px;
    padding: var(--space-1) var(--space-2);
    border: 1px solid transparent;
    border-radius: var(--radius-sm);
    background: transparent;
    color: var(--color-text);
    font-size: var(--font-size-sm);
    text-align: left;
  }

  .vh-item:hover {
    background: var(--color-surface-hover);
  }

  .vh-item.selected {
    border-color: var(--color-accent);
    background: var(--color-accent-soft);
  }

  .vh-item-main {
    display: flex;
    align-items: center;
    gap: var(--space-2);
    font-weight: 500;
  }

  .vh-label {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .vh-pin {
    display: inline-flex;
    color: var(--color-accent);
  }

  .vh-item-sub {
    font-size: 0.75rem;
    color: var(--color-text-muted);
  }

  .vh-detail {
    margin: var(--space-1) 0 var(--space-2);
    padding: var(--space-2) var(--space-2) var(--space-2) var(--space-3);
    border-left: 2px solid var(--color-accent);
  }

  .vh-note {
    display: block;
    margin: var(--space-1) 0 0;
    font-size: 0.75rem;
    color: var(--color-text-muted);
  }

  .vh-diff {
    margin: var(--space-2) 0 0;
    padding-left: var(--space-4);
  }

  .vh-actions {
    display: flex;
    justify-content: flex-end;
    flex-wrap: wrap;
    gap: var(--space-2);
    margin-top: var(--space-2);
  }

  .vh-actions-start {
    justify-content: flex-start;
  }

  .vh-actions .btn {
    gap: var(--space-1);
  }

  .vh-confirm {
    margin-top: var(--space-2);
    padding: var(--space-2) var(--space-3);
    border: 1px solid var(--color-accent);
    border-radius: var(--radius-sm);
    background: var(--color-accent-soft);
  }

  .vh-confirm p {
    margin: 0;
    line-height: 1.5;
  }

  .vh-error,
  .vh-empty {
    margin: var(--space-2) 0 0;
  }

  .spinner {
    display: inline-block;
    width: 10px;
    height: 10px;
    border: 2px solid currentColor;
    border-top-color: transparent;
    border-radius: 50%;
    animation: spin 0.7s linear infinite;
  }

  @keyframes spin {
    to {
      transform: rotate(360deg);
    }
  }
</style>
