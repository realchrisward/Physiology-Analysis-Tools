<script lang="ts">
  import { onMount, untrack } from 'svelte'
  import { deleteBeat, updateBeatCategory, type BeatReviewAction } from '../../lib/api/persistence'
  import { clearPendingUncertain, isPendingUncertain, setPendingUncertain } from '../../lib/stores/reviewGuard.svelte'
  import { shouldIgnoreShortcut } from '../../lib/shortcuts'
  import type { ArrhythmiaRange, CategoryUpdateResult, WindowBeat } from '../../lib/api/types'
  import Icon from '../shared/Icon.svelte'
  import ActionHistory from './ActionHistory.svelte'
  import { formatDecimal, formatDuration, formatEditTime } from '../../lib/format'
  import { formatTime } from '../../lib/timeFormat'
  import { currentTimeStyle } from '../../lib/stores/graphPrefs.svelte'
  import { CATEGORY_COLOR_VAR } from '../../lib/categories'

  // The 6 reassignable categories, exactly per `backend/categories.py`'s
  // `REASSIGNABLE_CATEGORIES` (documented in BACKEND_OVERVIEW.md).
  // `any_arrhythmia` is a derived summary flag, never a reassignment target
  // or a per-category badge — it is deliberately excluded from this list.
  const REASSIGNABLE_CATEGORIES = [
    'bradycardia_absolute',
    'tachycardia_absolute',
    'skipped_beat',
    'prem_beat',
    'abn_cluster',
    'other_arrhythmia',
  ] as const

  type ReassignableCategory = (typeof REASSIGNABLE_CATEGORIES)[number]

  const UNCERTAIN_TITLE =
    'Tick this if you are not sure of your call. It helps grade the quality of the training data. The beat still needs Arrhythmia or Not arrhythmia — the mark is saved together with that decision. (U)'

  const CATEGORY_LABELS: Record<ReassignableCategory, string> = {
    bradycardia_absolute: 'Bradycardia (absolute)',
    tachycardia_absolute: 'Tachycardia (absolute)',
    skipped_beat: 'Skipped beat',
    prem_beat: 'Premature beat',
    abn_cluster: 'Abnormal cluster',
    other_arrhythmia: 'Other arrhythmia',
  }

  let {
    path,
    beat,
    onUpdated,
    onDeleted,
    onTouched,
    periods = [],
    periodPicking = false,
    periodSaving = false,
    periodBusy = false,
    onPeriodStart,
    onPeriodCancel,
    onPeriodRemove,
    onPeriodOpen,
  }: {
    path: string
    beat: WindowBeat
    onUpdated: (result: CategoryUpdateResult) => void
    // Fired after a beat is deleted outright (a detection false positive),
    // so the parent can refresh the graph and drop the selection.
    onDeleted?: () => void
    // Something was done to the beat that saves nothing yet (Unsure ticked
    // before deciding): the parent counts the beat as looked at.
    onTouched?: () => void
    // The periods of arrhythmia (arrhythmia ranges) the beat lies in, and
    // whether one is being picked around it on the graph (`periodPicking`)
    // or saved (`periodSaving`). Ticking Period arrhythmia asks for a period
    // around the beat (`onPeriodStart`); unticking stops the pick
    // (`onPeriodCancel`) or deletes the periods it lies in (`onPeriodRemove`,
    // with Undo). `onPeriodOpen` opens one in the period editor.
    periods?: ArrhythmiaRange[]
    periodPicking?: boolean
    periodSaving?: boolean
    periodBusy?: boolean
    onPeriodStart?: () => void
    onPeriodCancel?: () => void
    onPeriodRemove?: (ids: number[]) => void
    onPeriodOpen?: (period: ArrhythmiaRange) => void
  } = $props()

  // `beat` is a plain prop from the parent's last fetch and never updates
  // on its own after a successful remove/reassign call — so once
  // any action that changes WHICH categories are flagged succeeds, this
  // takes over as the source of truth for what's displayed, tracked
  // locally the same way `reviewState`/`reassignedCategory` already are,
  // rather than requiring the parent to re-fetch and re-pass a fresh
  // `beat`. `null` means "nothing's changed yet — derive from `beat` as
  // normal"; every action that touches flags (remove_flag, reassign — never
  // confirm or reject, which leave flags untouched) sets it to the exact new
  // set the backend now has.
  let categoryOverride: ReassignableCategory[] | null = $state(null)

  // Only categories that actually fired (`=== true`) are ever shown as
  // auto-detected, matching the workflow spec exactly (see task brief step
  // 3) — unless overridden locally by a successful action (see above).
  let detectedCategories = $derived(
    categoryOverride ?? REASSIGNABLE_CATEGORIES.filter((cat) => beat[cat] === true),
  )

  // Seeded from the beat itself (so stepping onto a beat judged earlier —
  // this session or a prior one — shows that judgment immediately, not a
  // blank unreviewed state), then kept current locally from each
  // `CategoryUpdateResult` this component's own actions receive, without
  // re-fetching anything, and from the parent's own changes to `beat` (see
  // the effect below). This component is remounted per beat (see the
  // `{#key selectedBeat.ts}` wrapper in ReviewWorkspace).
  let reviewState: string | null = $state(
    beat.review_state && beat.review_state !== 'unreviewed' ? beat.review_state : null,
  )
  let reassignedCategory: string | null = $state(beat.reassigned_category ?? null)

  // The parent marks a beat reviewed as soon as it is selected, and keeps
  // `beat` current with every saved action: follow its review state.
  $effect.pre(() => {
    const state = beat.review_state
    const category = beat.reassigned_category ?? null
    untrack(() => {
      reviewState = state && state !== 'unreviewed' ? state : null
      reassignedCategory = category
    })
  })

  // A rejected beat keeps the detector's flags (for the report), but none of
  // them stands: it lists no categories. Arrhythmia brings them back.
  let flaggedCategories = $derived(reviewState === 'rejected' ? [] : detectedCategories)

  // Review states: null (not looked at), 'reviewed' (looked at, no
  // decision), 'confirmed' (Arrhythmia) or 'rejected' (Not arrhythmia).
  // `reassignedCategory` can also be set from the one existing test
  // fixture that feeds this component a synthetic `review_state:
  // 'reassigned'` the backend itself never actually sends (reassign really
  // returns `review_state: 'confirmed'` — see backend/db.py) — treated the
  // same way `reviewState === 'rejected'` only ever excludes it, not the
  // reverse, so a rejected beat is never mislabeled as reassigned.
  let isReassigned = $derived(!!reassignedCategory && reviewState !== 'rejected')
  let hasStatus = $derived(reviewState === 'confirmed' || reviewState === 'rejected')

  // "Uncertain / not sure" is only ever saved together with a decision. Once the
  // beat has one, `savedUncertain` is the saved mark and the box saves a change
  // at once; before that, ticking it only leaves a PENDING mark in the review
  // guard (a store, since this panel is remounted per beat and moves between
  // the side panel and the focus overlay), sent with the next Confirm / Reject /
  // Reassign. The box shows whichever applies.
  type CategoryAction = BeatReviewAction
  let savedUncertain: boolean = $state(beat.uncertain === true)
  let pendingUncertain = $derived(!hasStatus && isPendingUncertain(path, beat.ts))
  let uncertain = $derived(hasStatus ? savedUncertain : pendingUncertain)

  let submitting: boolean = $state(false)

  // The category picker: a checkbox per category, the beat's own ticked;
  // ticking or unticking saves at once. `needCategory`: Arrhythmia was chosen
  // for a beat with no category, so the picker asks for one, and the first
  // tick marks the beat Arrhythmia with it.
  let pickerOpen: boolean = $state(false)
  let needCategory: boolean = $state(false)

  // Arrhythmia and Not arrhythmia work as a pair: pressing the other one
  // changes the decision, pressing the chosen one again takes it off (the
  // beat stays reviewed). Not while Unsure is ticked: an unsure beat keeps a
  // decision, so the chosen one stays put until Unsure is unticked.
  let decisionLocked = $derived(hasStatus && savedUncertain)

  function isChosen(action: 'confirm' | 'reject'): boolean {
    return action === 'confirm' ? reviewState === 'confirmed' : reviewState === 'rejected'
  }

  // An arrhythmia beat always has at least one category.
  // - Choosing Arrhythmia for a beat with none asks for one first.
  // - An arrhythmia beat with none (older data) asks too.
  // - Its last category can't be removed.
  // A beat marked Not arrhythmia has none to edit.
  let missingCategory = $derived(reviewState === 'confirmed' && flaggedCategories.length === 0)
  let pickerShown = $derived(needCategory || (reviewState !== 'rejected' && (pickerOpen || missingCategory)))
  let lastCategoryLocked = $derived(reviewState === 'confirmed' && flaggedCategories.length === 1)

  function chooseArrhythmia() {
    if (reviewState !== 'confirmed' && detectedCategories.length === 0) {
      // The list stays open after the first tick, for adding more.
      needCategory = true
      pickerOpen = true
      return
    }
    void submit('confirm')
  }

  // Period arrhythmia: offered among the categories of an Arrhythmia beat,
  // ticked while the beat lies in a period or one is being picked (or saved)
  // around it. Not a beat category: it marks a period (an arrhythmia range,
  // saved with the beat's categories), so it doesn't count toward them.
  let periodOffered = $derived(reviewState === 'confirmed' && !needCategory)
  let periodChecked = $derived(periodPicking || periodSaving || periods.length > 0)

  function handlePeriodChange(event: Event) {
    const box = event.currentTarget as HTMLInputElement
    if (box.checked) onPeriodStart?.()
    else if (periodPicking) onPeriodCancel?.()
    else if (periods.length > 0) onPeriodRemove?.(periods.map((period) => period.id))
    // Shows what holds now (a deletion shows once it is done).
    box.checked = periodChecked
  }

  function periodTitle(): string {
    if (periodPicking) return 'Untick to stop selecting the period'
    if (periods.length > 0) {
      return periods.length === 1
        ? 'Untick to delete the period this beat lies in'
        : `Untick to delete the ${periods.length} periods this beat lies in`
    }
    return 'Tick to mark a period of arrhythmia around this beat: you then select it on the graph'
  }

  // A period is picked around an Arrhythmia beat: a decision taken off or
  // changed meanwhile stops the pick.
  $effect(() => {
    if (periodPicking && reviewState !== 'confirmed') untrack(() => onPeriodCancel?.())
  })

  function decide(action: 'confirm' | 'reject') {
    if (!isChosen(action)) {
      if (action === 'confirm') chooseArrhythmia()
      else void submit(action)
    } else if (!decisionLocked) void submit('clear_decision')
  }

  // Saves `next` as the beat's categories (with Arrhythmia, when that is
  // what the picker was asked for).
  function setCategories(next: ReassignableCategory[]) {
    const ordered = REASSIGNABLE_CATEGORIES.filter((cat) => next.includes(cat))
    if (needCategory) {
      if (ordered.length > 0) void submit('confirm', undefined, undefined, ordered)
      return
    }
    if (reviewState === 'confirmed' && ordered.length === 0) return
    void submit('set_categories', undefined, undefined, ordered)
  }

  function toggleCategory(cat: ReassignableCategory, checked: boolean) {
    setCategories(checked ? [...flaggedCategories, cat] : flaggedCategories.filter((c) => c !== cat))
  }

  function removeCategory(cat: ReassignableCategory) {
    setCategories(flaggedCategories.filter((c) => c !== cat))
  }

  function togglePicker() {
    if (pickerShown) {
      pickerOpen = false
      needCategory = false
    } else {
      pickerOpen = true
    }
  }

  function pickerTitle(): string {
    if (reviewState === 'rejected' && !needCategory) {
      return 'A beat marked Not arrhythmia has no categories — mark it Arrhythmia to choose them'
    }
    return 'Choose this beat’s arrhythmia categories (one or several)'
  }

  function optionTitle(cat: ReassignableCategory, checked: boolean): string {
    if (checked && lastCategoryLocked) return 'An arrhythmia beat needs at least one category — tick another one first'
    return checked ? `Untick to remove "${CATEGORY_LABELS[cat]}"` : `Tick to add "${CATEGORY_LABELS[cat]}"`
  }

  function decisionTitle(action: 'confirm' | 'reject'): string {
    if (isChosen(action)) {
      return decisionLocked
        ? 'Untick Unsure to take this decision off: an unsure beat keeps its decision'
        : 'Click again to take the decision off (the beat stays reviewed)'
    }
    return action === 'confirm' ? 'This beat is an arrhythmia (C)' : 'This beat is not an arrhythmia (R)'
  }

  // The error from the most recent failed action, and the action that
  // produced it (so "Retry" can replay the exact same call rather than
  // requiring the technician to re-pick a category first).
  let errorMessage: string | null = $state(null)
  let lastAttempt: {
    action: CategoryAction
    category?: string
    uncertain?: boolean
    categories?: ReassignableCategory[]
  } | null = $state(null)

  // The backend's specific "category isn't persisted yet" error (see
  // BACKEND_OVERVIEW.md / `backend/db_routes.py`) gets a distinct, retryable
  // presentation from an ordinary validation error (e.g. an invalid
  // category) — the former is a transient, recoverable precondition, the
  // latter means the request itself was wrong and retrying identically
  // would just fail again the same way.
  let isPersistRequiredError = $derived((errorMessage ?? '').includes('No persisted data for this file'))

  async function submit(
    action: CategoryAction,
    category?: string,
    newMark?: boolean,
    categories?: ReassignableCategory[],
  ) {
    const decides = action === 'confirm' || action === 'reject' || action === 'reassign'
    // A mark ticked before deciding goes with the decision; with none pending
    // the beat's current mark is left as it is. `newMark` is the value a
    // `set_uncertain` call saves.
    const sentUncertain = action === 'set_uncertain' ? newMark : decides && pendingUncertain ? true : undefined

    submitting = true
    errorMessage = null
    lastAttempt = { action, category, uncertain: newMark, categories }

    const result = await updateBeatCategory(path, beat.ts, action, category, sentUncertain, categories)
    submitting = false

    if (result.status === 'ok' && !result.error) {
      // Changing only the mark leaves the decision as it is.
      if (action !== 'set_uncertain') {
        reviewState = result.review_state
        reassignedCategory = result.reassigned_category
      }
      savedUncertain = result.uncertain ?? sentUncertain ?? savedUncertain
      if (decides) clearPendingUncertain(path, beat.ts)

      // Mirrors exactly what `backend/db.py`'s `update_beat_category` just
      // did server-side, so the chip list updates immediately without a
      // re-fetch — see `categoryOverride`'s own comment above.
      const saved = result.categories?.filter((cat): cat is ReassignableCategory =>
        (REASSIGNABLE_CATEGORIES as readonly string[]).includes(cat),
      )
      if (saved) {
        categoryOverride = saved
      } else if (action === 'set_categories' || (action === 'confirm' && categories)) {
        categoryOverride = categories ?? []
      } else if (action === 'remove_flag' && category) {
        categoryOverride = detectedCategories.filter((cat) => cat !== category)
      } else if (action === 'reassign' && category) {
        categoryOverride = [category as ReassignableCategory]
      }
      if (action === 'confirm' || action === 'reject') needCategory = false
      // Marked Arrhythmia: the categories open, Period arrhythmia among them.
      if (action === 'confirm') pickerOpen = true
      if (action === 'reject') pickerOpen = false
    } else {
      errorMessage = result.error ?? 'Category update failed'
    }

    onUpdated(result)
  }

  // Deleting a beat is different from rejecting it: reject says "this beat
  // is real but isn't an arrhythmia", delete says "this isn't a beat at
  // all" and removes it from the counts, the graph, and the export. Asks
  // first, since unlike every other action here it cannot be undone.
  let confirmingDelete: boolean = $state(false)

  async function confirmDelete() {
    submitting = true
    errorMessage = null
    const result = await deleteBeat(path, beat.ts)
    submitting = false
    confirmingDelete = false

    if (result.status === 'ok' && !result.error) {
      // The beat is gone, and so is anything pending on it.
      clearPendingUncertain(path, beat.ts)
      onDeleted?.()
    } else {
      errorMessage = result.error ?? 'Could not delete this beat'
    }
  }

  // Ticks or unticks "Uncertain". On a beat that already has a decision that
  // saves at once; otherwise it only (un)sets the pending mark.
  async function setUncertain(next: boolean) {
    if (submitting || next === uncertain) return
    if (hasStatus) await submit('set_uncertain', undefined, next)
    else if (next) {
      setPendingUncertain(path, beat.ts)
      onTouched?.()
    }
    else clearPendingUncertain(path, beat.ts)
  }

  // A mouse click leaves the checkbox focused, and a focused <input> makes the
  // shared shortcut guard drop C / R / U (see `shouldIgnoreShortcut`): hand
  // focus back, as EcgGraph does for its report filter. A keyboard toggle
  // (Space) keeps it.
  let boxPointer = false

  async function handleUncertainChange(event: Event) {
    const box = event.currentTarget as HTMLInputElement
    if (boxPointer) box.blur()
    boxPointer = false
    await setUncertain(box.checked)
    // A failed save leaves the saved mark as it was: show that, not the click.
    box.checked = uncertain
  }

  // Confirm/reject/uncertain from the keyboard, so the common case (walk to a
  // flagged beat, judge it, move on) never needs the mouse. Mounted per
  // selected beat, so the shortcut always acts on the beat currently shown.
  onMount(() => {
    function handleKeydown(event: KeyboardEvent) {
      if (shouldIgnoreShortcut(event) || submitting) return
      if (event.key === 'c' || event.key === 'C') {
        event.preventDefault()
        chooseArrhythmia()
      } else if (event.key === 'r' || event.key === 'R') {
        event.preventDefault()
        void submit('reject')
      } else if (event.key === 'u' || event.key === 'U') {
        event.preventDefault()
        void setUncertain(!uncertain)
      }
    }
    document.addEventListener('keydown', handleKeydown)
    return () => document.removeEventListener('keydown', handleKeydown)
  })

  function retry() {
    if (lastAttempt === null) return
    void submit(lastAttempt.action, lastAttempt.category, lastAttempt.uncertain, lastAttempt.categories)
  }
</script>

<div class="beat-category-panel" data-testid="beat-category-panel">
  <!-- What the beat is first, then the decision (the keys C, R and U act
       on it from anywhere), where its review stands, and its categories. -->
  <div class="beat-summary" data-testid="selected-beat-summary">
    <span class="beat-summary-time">Beat at <strong>{formatTime(beat.ts, currentTimeStyle())}</strong></span>
    <span class="beat-summary-stats">HR {formatDecimal(beat.hr)} bpm · RR {formatDecimal(beat.rr)} s</span>
  </div>
  {#if beat.manual_added_at}
    <p class="manual-flag" data-testid="manual-beat-flag">
      <Icon name="plus" size={12} />
      Added manually · {formatEditTime(beat.manual_added_at)}
    </p>
  {/if}

  <div class="actions">
    <div class="decision" role="group" aria-label="Decision">
      <button
        type="button"
        class="btn decision-btn decision-btn--arrhythmia"
        class:decision-btn--on={isChosen('confirm')}
        aria-pressed={isChosen('confirm')}
        data-testid="confirm-button"
        disabled={submitting || (isChosen('confirm') && decisionLocked)}
        onclick={() => decide('confirm')}
        title={decisionTitle('confirm')}
      >
        Arrhythmia <kbd>C</kbd>
      </button>
      <button
        type="button"
        class="btn decision-btn decision-btn--not"
        class:decision-btn--on={isChosen('reject')}
        aria-pressed={isChosen('reject')}
        data-testid="reject-button"
        disabled={submitting || (isChosen('reject') && decisionLocked)}
        onclick={() => decide('reject')}
        title={decisionTitle('reject')}
      >
        Not arrhythmia <kbd>R</kbd>
      </button>
    </div>

  </div>

  <div class="uncertain-row">
    <label class="uncertain-toggle" title={UNCERTAIN_TITLE} onpointerdown={() => (boxPointer = true)}>
      <input
        type="checkbox"
        data-testid="uncertain-checkbox"
        title={UNCERTAIN_TITLE}
        checked={uncertain}
        disabled={submitting}
        onchange={handleUncertainChange}
        onkeydown={() => (boxPointer = false)}
      />
      Uncertain / not sure <kbd>U</kbd>
    </label>
    {#if pendingUncertain}
      <p class="uncertain-hint" data-testid="uncertain-pending-hint">
        Now choose Arrhythmia or Not arrhythmia — the mark is saved with your decision.
      </p>
    {/if}
  </div>

  <div class="judged-status" data-testid="review-state-row">
    <p
      data-testid="review-state"
      class="review-state"
      class:review-state--confirmed={reviewState === 'confirmed' || isReassigned}
      class:review-state--rejected={reviewState === 'rejected'}
      class:review-state--open={!hasStatus && !isReassigned}
    >
      {#if reviewState === 'confirmed' || isReassigned}
        Arrhythmia
      {:else if reviewState === 'rejected'}
        Not arrhythmia
      {:else if reviewState}
        Reviewed · no decision
      {:else}
        Not reviewed yet
      {/if}
      {#if hasStatus && savedUncertain}
        <span data-testid="uncertain-state"> · uncertain</span>
      {/if}
    </p>
    {#if reviewState}
      <button
        type="button"
        class="btn btn-sm btn-ghost"
        data-testid="mark-unreviewed-button"
        disabled={submitting || decisionLocked}
        title={decisionLocked
          ? 'Untick Unsure first: an unsure beat keeps its decision'
          : 'Mark this beat as not reviewed yet (takes its decision off)'}
        onclick={() => submit('unreview')}
      >
        Mark as unreviewed
      </button>
    {/if}
  </div>

  {#if errorMessage}
    {#if isPersistRequiredError}
      <div class="banner banner-error" data-testid="persist-required-error">
        <p>{errorMessage}</p>
        <button type="button" class="btn btn-sm" data-testid="retry-category-action-button" onclick={retry}>
          Retry
        </button>
      </div>
    {:else}
      <p class="text-danger" data-testid="validation-error">{errorMessage}</p>
    {/if}
  {/if}

  <div class="beat-categories" data-testid="beat-categories">
    <div class="categories-head">
      <span class="categories-title">Categories</span>
      <button
        type="button"
        class="btn btn-sm category-picker-toggle"
        data-testid="categories-picker-toggle"
        aria-expanded={pickerShown}
        aria-controls={`category-picker-${beat.ts}`}
        disabled={submitting || (reviewState === 'rejected' && !needCategory)}
        title={pickerTitle()}
        onclick={togglePicker}
      >
        Choose categories <Icon name={pickerShown ? 'chevron-up' : 'chevron-down'} size={12} />
      </button>
    </div>
    {#if flaggedCategories.length === 0}
      <p class="text-muted" data-testid="no-categories">
        {reviewState === 'rejected' ? 'No categories: this beat is marked Not arrhythmia.' : 'No arrhythmia categories flagged for this beat.'}
      </p>
    {:else}
      <ul class="category-list">
        {#each flaggedCategories as cat (cat)}
          <li class="category-chip" data-testid={`category-${cat}`}>
            <span class="category-swatch" style={`background: var(${CATEGORY_COLOR_VAR[cat]})`} aria-hidden="true"></span>
            {CATEGORY_LABELS[cat]}
            <button
              type="button"
              class="category-chip-remove"
              data-testid={`remove-category-${cat}`}
              disabled={submitting || lastCategoryLocked}
              title={lastCategoryLocked ? optionTitle(cat, true) : `Remove "${CATEGORY_LABELS[cat]}"`}
              aria-label={`Remove ${CATEGORY_LABELS[cat]}`}
              onclick={() => removeCategory(cat)}
            >
              <Icon name="x" size={10} />
            </button>
          </li>
        {/each}
      </ul>
    {/if}
    {#if periodPicking}
      <div class="period-row" data-testid="period-picking" role="status">
        <span class="period-swatch" aria-hidden="true"></span>
        <span class="period-text">Select the period on the graph: drag across it, or click its first and last beats.</span>
        <button type="button" class="btn btn-sm" data-testid="period-pick-cancel" onclick={() => onPeriodCancel?.()}>
          Cancel
        </button>
      </div>
    {:else if periodSaving}
      <div class="period-row" role="status">
        <span class="period-swatch" aria-hidden="true"></span>
        <span class="period-text">Saving the period…</span>
      </div>
    {/if}
    {#each periods as period (period.id)}
      <div class="period-row" data-testid="beat-period">
        <span class="period-swatch" aria-hidden="true"></span>
        <span class="period-text">
          Period arrhythmia · {formatTime(period.start, currentTimeStyle(), 2)} – {formatTime(period.stop, currentTimeStyle(), 2)}
          <span class="text-muted">({formatDuration(period.stop - period.start)}{period.uncertain ? ', unsure' : ''})</span>
        </span>
        <button
          type="button"
          class="btn btn-sm btn-ghost"
          data-testid="beat-period-edit"
          title="Open the period: its categories, an Unsure mark, a note, or delete it"
          onclick={() => onPeriodOpen?.(period)}
        >
          Edit
        </button>
      </div>
    {/each}
    {#if needCategory || missingCategory}
      <p class="category-prompt" data-testid="categories-needed" role="status">
        {needCategory
          ? 'Choose at least one category to mark this beat Arrhythmia.'
          : 'This arrhythmia beat has no category — choose at least one.'}
      </p>
    {/if}
    {#if pickerShown}
      <fieldset class="category-picker" id={`category-picker-${beat.ts}`} data-testid="categories-picker">
        <legend class="visually-hidden">Arrhythmia categories</legend>
        {#each REASSIGNABLE_CATEGORIES as cat (cat)}
          {@const checked = !needCategory && flaggedCategories.includes(cat)}
          <label class="category-option" title={optionTitle(cat, checked)}>
            <input
              type="checkbox"
              data-testid={`categories-option-${cat}`}
              {checked}
              disabled={submitting || (checked && lastCategoryLocked)}
              onchange={(event) => toggleCategory(cat, (event.currentTarget as HTMLInputElement).checked)}
            />
            <span class="category-swatch" style={`background: var(${CATEGORY_COLOR_VAR[cat]})`} aria-hidden="true"></span>
            {CATEGORY_LABELS[cat]}
          </label>
        {/each}
        {#if periodOffered}
          <label class="category-option period-option" title={periodTitle()}>
            <input
              type="checkbox"
              data-testid="period-arrhythmia-option"
              checked={periodChecked}
              disabled={submitting || periodBusy || periodSaving}
              onchange={handlePeriodChange}
            />
            <span class="period-swatch" aria-hidden="true"></span>
            Period arrhythmia
          </label>
        {/if}
      </fieldset>
    {/if}
  </div>

  <div class="danger-zone">
    {#if confirmingDelete}
      <span class="text-danger" data-testid="delete-beat-confirm-prompt">
        Delete this beat entirely? It will leave the graph, the counts, and the report.
      </span>
      <button
        type="button"
        class="btn btn-sm"
        data-testid="cancel-delete-beat-button"
        disabled={submitting}
        onclick={() => (confirmingDelete = false)}
      >
        Cancel
      </button>
      <button
        type="button"
        class="btn btn-sm btn-danger-text"
        data-testid="confirm-delete-beat-button"
        disabled={submitting}
        onclick={confirmDelete}
      >
        Delete beat
      </button>
    {:else}
      <button
        type="button"
        class="btn btn-sm btn-danger-text"
        data-testid="delete-beat-button"
        title="Not a real beat? Remove it from the data entirely"
        disabled={submitting}
        onclick={() => (confirmingDelete = true)}
      >
        <Icon name="trash" size={12} /> Not a beat
      </button>
    {/if}
  </div>

  <ActionHistory {path} target={{ beat: beat.ts }} />
</div>

<style>
  .beat-category-panel {
    display: flex;
    flex-direction: column;
    gap: var(--space-3);
  }

  .beat-summary {
    display: flex;
    flex-direction: column;
    gap: 2px;
    margin: 0;
    font-size: var(--font-size-sm);
  }

  .beat-summary-time {
    font-size: var(--font-size-md, 1rem);
  }

  .beat-summary-stats {
    color: var(--color-text-muted, #5b6b7c);
    font-variant-numeric: tabular-nums;
  }

  .manual-flag {
    display: inline-flex;
    align-items: center;
    gap: var(--space-1);
    align-self: flex-start;
    margin: 0;
    padding: 2px var(--space-2);
    border-radius: var(--radius-sm, 4px);
    background: var(--color-accent-soft);
    color: var(--color-accent);
    font-size: 0.75rem;
    font-weight: 600;
  }

  .category-list {
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    flex-wrap: wrap;
    gap: var(--space-2);
  }

  .category-chip {
    display: inline-flex;
    align-items: center;
    gap: var(--space-1);
    font-size: 0.75rem;
    font-weight: 500;
    padding: var(--space-1) var(--space-1) var(--space-1) var(--space-2);
    border-radius: 999px;
    background: var(--color-accent-soft, #eef1f5);
    color: var(--color-accent, #2563eb);
  }

  .category-chip-remove {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 14px;
    height: 14px;
    padding: 0;
    border: none;
    border-radius: 50%;
    background: none;
    color: inherit;
    opacity: 0.7;
  }

  .category-chip-remove:hover:not(:disabled) {
    opacity: 1;
    background: rgba(0, 0, 0, 0.1);
  }

  .category-chip-remove:disabled {
    opacity: 0.4;
    cursor: not-allowed;
  }

  .judged-status {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: var(--space-2);
  }

  /* Semantic status colors from tokens.css, distinguishing the three
     terminal review states at a glance during extended review sessions. */
  .review-state {
    font-weight: 600;
    font-size: var(--font-size-sm);
  }
  .review-state--confirmed {
    color: var(--color-success, #15803d);
  }
  .review-state--rejected {
    color: var(--color-danger, #b91c1c);
  }
  .review-state--open {
    color: var(--color-text-muted);
  }

  .categories-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: var(--space-2);
    margin-bottom: var(--space-1);
  }

  .categories-title {
    font-size: 0.75rem;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: var(--color-text-muted);
  }

  .category-picker-toggle {
    gap: var(--space-1);
  }

  .category-swatch {
    display: inline-block;
    width: 8px;
    height: 8px;
    flex-shrink: 0;
    border-radius: 50%;
  }

  .category-prompt {
    margin: var(--space-1) 0 0;
    font-size: var(--font-size-sm);
    font-weight: 500;
    color: var(--color-warning, #b45309);
  }

  .category-picker {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(170px, 1fr));
    gap: 2px var(--space-3);
    margin: var(--space-2) 0 0;
    padding: var(--space-2) var(--space-3);
    border: 1px solid var(--color-border);
    border-radius: var(--radius-md);
    background: var(--color-surface);
  }

  .category-option {
    display: flex;
    align-items: center;
    gap: var(--space-2);
    padding: 3px 0;
    font-size: var(--font-size-sm);
    cursor: pointer;
  }

  .category-option:has(input:disabled) {
    cursor: default;
    opacity: 0.7;
  }

  /* Period arrhythmia: under the categories, as it marks a stretch of beats. */
  .period-option {
    grid-column: 1 / -1;
    margin-top: 2px;
    padding-top: var(--space-2);
    border-top: 1px dashed var(--color-border);
  }

  .period-swatch {
    display: inline-block;
    width: 10px;
    height: 10px;
    flex-shrink: 0;
    border: 1px solid var(--color-range-stroke, #4f46e5);
    border-radius: 2px;
    background: var(--color-range-fill-hover, rgba(79, 70, 229, 0.22));
  }

  .period-row {
    display: flex;
    align-items: center;
    gap: var(--space-2);
    margin: var(--space-2) 0 0;
    padding: var(--space-1) var(--space-2);
    border-left: 3px solid var(--color-range-stroke, #4f46e5);
    border-radius: var(--radius-sm, 4px);
    background: var(--color-range-fill, rgba(79, 70, 229, 0.1));
    font-size: var(--font-size-sm);
  }

  .period-text {
    flex: 1;
    min-width: 0;
    font-variant-numeric: tabular-nums;
  }

  .visually-hidden {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip: rect(0 0 0 0);
    white-space: nowrap;
  }

  .decision {
    display: flex;
    flex-wrap: wrap;
    gap: var(--space-2);
  }

  .decision-btn--arrhythmia.decision-btn--on {
    background: var(--color-accent);
    border-color: var(--color-accent);
    color: #ffffff;
  }

  .decision-btn--not {
    color: var(--color-danger, #b91c1c);
  }

  .decision-btn--not.decision-btn--on {
    background: var(--color-danger, #b91c1c);
    border-color: var(--color-danger, #b91c1c);
    color: #ffffff;
  }

  .decision-btn--on kbd {
    color: inherit;
    border-color: currentColor;
    background: transparent;
  }

  .uncertain-row {
    display: flex;
    flex-direction: column;
    gap: var(--space-1);
  }

  .uncertain-toggle {
    display: inline-flex;
    align-items: center;
    align-self: flex-start;
    gap: var(--space-2);
    font-size: var(--font-size-sm);
    cursor: pointer;
  }

  .uncertain-toggle input {
    accent-color: var(--color-accent);
  }

  .uncertain-hint {
    margin: 0;
    font-size: 0.75rem;
    color: var(--color-warning, #b45309);
  }

  .danger-zone {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: var(--space-2);
    padding-top: var(--space-2);
    border-top: 1px solid var(--color-border, #d3dae1);
    font-size: var(--font-size-sm);
  }

  .danger-zone .text-danger {
    flex: 1;
  }

  kbd {
    margin-left: 4px;
    padding: 0 4px;
    border: 1px solid currentColor;
    border-radius: 3px;
    font-size: 0.65rem;
    font-family: inherit;
    opacity: 0.6;
  }

  .actions {
    display: flex;
    flex-wrap: wrap;
    align-items: flex-end;
    gap: var(--space-2);
  }
</style>
