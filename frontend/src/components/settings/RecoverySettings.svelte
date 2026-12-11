<script lang="ts">
  import { onMount } from 'svelte'
  import { getRecoverySettings, putRecoverySettings } from '../../lib/api/recovery'
  import { getVersionUsage, thinVersions } from '../../lib/api/versions'
  import type { RecoverySettings, VersionUsageResult } from '../../lib/api/types'
  import { formatBytes } from '../../lib/format'
  import Icon from '../shared/Icon.svelte'

  // Settings > Recovery: when database snapshots are made, how many are kept,
  // and a second folder they are copied to; how often version history saves
  // a checkpoint of a review, how long versions are kept, and the space they
  // may take. Applied as soon as a value changes, like the other preferences;
  // the backend checks each value.

  type LoadState = 'loading' | 'loaded' | 'error'
  let loadState: LoadState = $state('loading')
  let loadError: string | null = $state(null)
  let settings: RecoverySettings = $state({
    daily_enabled: true,
    daily_keep: 7,
    weekly_keep: 4,
    event_days: 90,
    second_location: null,
    checkpoint_minutes: 10,
    checkpoint_all_hours: 24,
    checkpoint_daily_days: 30,
    checkpoint_weekly_days: 182,
    version_event_days: 90,
    version_budget_mb: 2048,
    cleanup_after_months: 0,
    archive_folder: null,
  })
  // The archive folder in use (the default one when none is chosen).
  let archiveDir: string | null = $state(null)
  let archiveInput = $state('')
  const CLEANUP_MONTHS = [0, 6, 12, 24]
  // The last values the backend accepted, to go back to after a refusal.
  let saved: RecoverySettings | null = $state(null)
  let secondInput = $state('')
  let saving = $state(false)
  let saveError: string | null = $state(null)
  let savedNote = $state(false)
  let savedTimer: ReturnType<typeof setTimeout> | undefined

  // How much space version history takes, and thinning it to the budget.
  let usage: VersionUsageResult | null = $state(null)
  let thinning = $state(false)
  let thinMessage: string | null = $state(null)
  let thinError: string | null = $state(null)

  async function loadUsage() {
    const result = await getVersionUsage()
    if (result.status === 'ok') usage = result
  }

  async function thin() {
    if (thinning) return
    thinning = true
    thinMessage = null
    thinError = null
    try {
      const result = await thinVersions()
      if (result.status !== 'ok' || result.error) {
        thinError = result.error ?? 'Could not thin version history.'
        return
      }
      usage = result
      thinMessage =
        result.removed > 0
          ? `Removed ${result.removed.toLocaleString()} old ${result.removed === 1 ? 'checkpoint' : 'checkpoints'}.`
          : 'Nothing could be removed: what is left is pinned, a recording\'s newest version, or kept for an event.'
    } finally {
      thinning = false
    }
  }

  onMount(() => {
    void loadUsage()
    void (async () => {
      const result = await getRecoverySettings()
      if (result.status === 'error' || !result.settings) {
        loadState = 'error'
        loadError = result.error ?? 'Could not load the recovery settings.'
        return
      }
      settings = { ...result.settings }
      saved = { ...result.settings }
      secondInput = result.settings.second_location ?? ''
      archiveInput = result.settings.archive_folder ?? ''
      archiveDir = result.archive_dir ?? null
      loadState = 'loaded'
    })()
    return () => clearTimeout(savedTimer)
  })

  async function save(next: RecoverySettings) {
    saving = true
    saveError = null
    const result = await putRecoverySettings(next)
    saving = false
    if (result.status === 'error' || !result.settings) {
      saveError = result.error ?? 'Could not save the recovery settings.'
      if (saved) {
        settings = { ...saved }
        secondInput = saved.second_location ?? ''
        archiveInput = saved.archive_folder ?? ''
      }
      return
    }
    settings = { ...result.settings }
    saved = { ...result.settings }
    secondInput = result.settings.second_location ?? ''
    archiveInput = result.settings.archive_folder ?? ''
    archiveDir = result.archive_dir ?? null
    savedNote = true
    clearTimeout(savedTimer)
    savedTimer = setTimeout(() => (savedNote = false), 2000)
  }

  function saveNumbers() {
    void save({
      ...settings,
      daily_keep: Number(settings.daily_keep),
      weekly_keep: Number(settings.weekly_keep),
      event_days: Number(settings.event_days),
      checkpoint_minutes: Number(settings.checkpoint_minutes),
      checkpoint_all_hours: Number(settings.checkpoint_all_hours),
      checkpoint_daily_days: Number(settings.checkpoint_daily_days),
      checkpoint_weekly_days: Number(settings.checkpoint_weekly_days),
      version_event_days: Number(settings.version_event_days),
      version_budget_mb: Number(settings.version_budget_mb),
    }).then(loadUsage)
  }

  function saveSecond(path: string | null) {
    void save({ ...settings, second_location: path && path.trim() ? path.trim() : null })
  }

  function saveArchive(path: string | null) {
    void save({ ...settings, archive_folder: path && path.trim() ? path.trim() : null })
  }

  async function chooseArchive() {
    const picked = await window.api?.pickDirectory?.()
    if (picked) saveArchive(picked)
  }

  function monthsText(months: number): string {
    return months === 0 ? 'Never' : `${months} months`
  }

  async function chooseSecond() {
    const picked = await window.api?.pickDirectory?.()
    if (picked) saveSecond(picked)
  }
</script>

{#if loadState === 'loading'}
  <p class="text-muted">Loading…</p>
{:else if loadState === 'error'}
  <p class="text-danger">{loadError}</p>
{:else}
  <fieldset data-testid="recovery-snapshot-settings">
    <legend>Database snapshots</legend>
    <label class="check">
      <input type="checkbox" bind:checked={settings.daily_enabled} disabled={saving}
        data-testid="recovery-daily-enabled" onchange={() => void save({ ...settings })} />
      Make a snapshot every day the app is used (skipped when nothing changed)
    </label>
    <div class="numbers">
      <label for="recovery-daily-keep">Daily snapshots kept</label>
      <input id="recovery-daily-keep" type="number" min="1" max="60" step="1" bind:value={settings.daily_keep}
        disabled={saving} data-testid="recovery-daily-keep" onchange={saveNumbers} />
      <label for="recovery-weekly-keep">Older weeks kept (one each)</label>
      <input id="recovery-weekly-keep" type="number" min="0" max="52" step="1" bind:value={settings.weekly_keep}
        disabled={saving} data-testid="recovery-weekly-keep" onchange={saveNumbers} />
      <label for="recovery-event-days">Other snapshots kept for (days)</label>
      <input id="recovery-event-days" type="number" min="1" max="3650" step="1" bind:value={settings.event_days}
        disabled={saving} data-testid="recovery-event-days" onchange={saveNumbers} />
    </div>
    <p class="note">
      Other snapshots are the ones made before an app update, before the database is deleted, before a snapshot is
      restored, and those you make with Back up now. The newest snapshot is always kept.
    </p>
  </fieldset>

  <fieldset data-testid="recovery-version-settings">
    <legend>Version history</legend>
    <p class="note">
      Each recording keeps versions of its review: saved automatically while it changes, when you open another
      recording or close the app, before anything replaces it, and when you choose Save a version. Find them under
      Version history in the review's Graph &amp; data panel.
    </p>
    <div class="numbers">
      <label for="recovery-checkpoint-minutes">Save a checkpoint while reviewing every (minutes)</label>
      <input id="recovery-checkpoint-minutes" type="number" min="1" max="240" step="1"
        bind:value={settings.checkpoint_minutes} disabled={saving} data-testid="recovery-checkpoint-minutes"
        onchange={saveNumbers} />
      <label for="recovery-checkpoint-all">Keep every checkpoint for (hours)</label>
      <input id="recovery-checkpoint-all" type="number" min="1" max="720" step="1"
        bind:value={settings.checkpoint_all_hours} disabled={saving} data-testid="recovery-checkpoint-all"
        onchange={saveNumbers} />
      <label for="recovery-checkpoint-daily">Then one a day for (days)</label>
      <input id="recovery-checkpoint-daily" type="number" min="1" max="365" step="1"
        bind:value={settings.checkpoint_daily_days} disabled={saving} data-testid="recovery-checkpoint-daily"
        onchange={saveNumbers} />
      <label for="recovery-checkpoint-weekly">Then one a week for (days)</label>
      <input id="recovery-checkpoint-weekly" type="number" min="1" max="3650" step="1"
        bind:value={settings.checkpoint_weekly_days} disabled={saving} data-testid="recovery-checkpoint-weekly"
        onchange={saveNumbers} />
      <label for="recovery-version-days">Other versions kept for (days)</label>
      <input id="recovery-version-days" type="number" min="1" max="3650" step="1"
        bind:value={settings.version_event_days} disabled={saving} data-testid="recovery-version-days"
        onchange={saveNumbers} />
      <label for="recovery-version-budget">Space for version history (MB, 0: no limit)</label>
      <input id="recovery-version-budget" type="number" min="0" max="1000000" step="1"
        bind:value={settings.version_budget_mb} disabled={saving} data-testid="recovery-version-budget"
        onchange={saveNumbers} />
    </div>
    <p class="note">
      Other versions are the ones kept before something replaced a review, and those you save. Pinned versions and
      each recording's newest version are always kept. Identical versions are stored once.
    </p>
    {#if usage}
      <p class="usage" data-testid="recovery-version-usage">
        {formatBytes(usage.bytes)} used by {usage.versions.toLocaleString()}
        {usage.versions === 1 ? 'version' : 'versions'} of {usage.recordings.toLocaleString()}
        {usage.recordings === 1 ? 'recording' : 'recordings'}{#if usage.budget_bytes}, of
          {formatBytes(usage.budget_bytes)}{/if}.
        {#if usage.over_budget}
          <span class="text-danger">Over the limit.</span>
        {/if}
      </p>
      {#if usage.over_budget}
        <button type="button" class="btn" disabled={thinning} data-testid="recovery-version-thin" onclick={() => void thin()}>
          {thinning ? 'Thinning…' : 'Remove the oldest checkpoints'}
        </button>
      {/if}
      {#if thinMessage}<p class="note" data-testid="recovery-version-thin-message">{thinMessage}</p>{/if}
      {#if thinError}<p class="text-danger small">{thinError}</p>{/if}
    {/if}
  </fieldset>

  <fieldset data-testid="recovery-second-location">
    <legend>Second location</legend>
    <p class="note">
      Each finished snapshot is also copied to this folder, for example a network drive or a folder another disk
      keeps. If this computer's disk fails, the snapshots there can be restored on another one. The review
      database itself always stays on this computer.
    </p>
    <div class="second-row">
      <input type="text" class="second-input" placeholder="No second location" bind:value={secondInput}
        disabled={saving} aria-label="Second location folder" data-testid="recovery-second-input"
        onchange={() => saveSecond(secondInput)} />
      {#if window.api?.pickDirectory}
        <button type="button" class="btn" disabled={saving} data-testid="recovery-second-choose" onclick={chooseSecond}>
          <Icon name="folder" size={14} /> Choose…
        </button>
      {/if}
      {#if settings.second_location}
        <button type="button" class="btn" disabled={saving} data-testid="recovery-second-clear"
          onclick={() => saveSecond(null)}>
          Stop copying
        </button>
      {/if}
    </div>
  </fieldset>

  <fieldset data-testid="recovery-cleanup-settings">
    <legend>Storage cleanup</legend>
    <div class="numbers">
      <label for="recovery-cleanup-months">Suggest cleaning up recordings not opened in</label>
      <select id="recovery-cleanup-months" bind:value={settings.cleanup_after_months} disabled={saving}
        data-testid="recovery-cleanup-months"
        onchange={() => void save({ ...settings, cleanup_after_months: Number(settings.cleanup_after_months) })}>
        {#each CLEANUP_MONTHS.includes(settings.cleanup_after_months) ? CLEANUP_MONTHS : [...CLEANUP_MONTHS, settings.cleanup_after_months] as months (months)}
          <option value={months}>{monthsText(months)}</option>
        {/each}
      </select>
    </div>
    <p class="note">
      Recordings no longer on disk, and reviews of recordings saved again on disk since, are always listed under
      Storage in Settings › Database. Nothing is removed until you choose it there, and each recording is archived
      first, to this folder:
    </p>
    <div class="second-row">
      <input type="text" class="second-input" placeholder={archiveDir ?? 'The default folder'} bind:value={archiveInput}
        disabled={saving} aria-label="Archive folder" data-testid="recovery-archive-input"
        onchange={() => saveArchive(archiveInput)} />
      {#if window.api?.pickDirectory}
        <button type="button" class="btn" disabled={saving} data-testid="recovery-archive-choose" onclick={chooseArchive}>
          <Icon name="folder" size={14} /> Choose…
        </button>
      {/if}
      {#if settings.archive_folder}
        <button type="button" class="btn" disabled={saving} data-testid="recovery-archive-default"
          onclick={() => saveArchive(null)}>
          Use the default
        </button>
      {/if}
    </div>
  </fieldset>

  <p class="status" aria-live="polite">
    {#if saveError}
      <span class="text-danger" data-testid="recovery-settings-error">{saveError}</span>
    {:else if saving}
      <span class="text-muted">Saving…</span>
    {:else if savedNote}
      <span class="text-success">Saved.</span>
    {/if}
  </p>
{/if}

<style>
  .check {
    display: flex;
    align-items: center;
    gap: var(--space-2);
    font-size: var(--font-size-sm);
  }

  .numbers {
    display: grid;
    grid-template-columns: auto 6rem;
    gap: var(--space-2) var(--space-3);
    align-items: center;
    margin-top: var(--space-3);
    font-size: var(--font-size-sm);
  }

  .note {
    margin: var(--space-2) 0 0;
    font-size: var(--font-size-sm);
    color: var(--color-text-muted);
  }

  .usage {
    margin: var(--space-3) 0 var(--space-2);
    font-size: var(--font-size-sm);
  }

  .second-row {
    display: flex;
    gap: var(--space-2);
    margin-top: var(--space-3);
  }

  .second-input {
    flex: 1;
    min-width: 0;
  }

  .status {
    min-height: 1.25em;
    margin: 0;
    font-size: var(--font-size-sm);
  }
</style>
