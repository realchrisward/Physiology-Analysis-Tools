// What the graph draws, chosen in the review's Graph & data panel. Kept for
// the session, so another recording opens the way the last one was viewed.

export const graphView: { showFiltered: boolean } = $state({ showFiltered: false })

export function setShowFiltered(on: boolean): void {
  graphView.showFiltered = on
}

/** Test-only. */
export function resetForTesting(): void {
  graphView.showFiltered = false
}
