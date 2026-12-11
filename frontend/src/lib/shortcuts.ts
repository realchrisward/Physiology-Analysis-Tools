/**
 * Shared guard for global keyboard shortcuts.
 *
 * A single-letter shortcut is only safe when the keystroke isn't meant for
 * something else — a text field the technician is typing in, or a modal
 * that has taken over the screen. Both checks live here so every component
 * that binds a shortcut applies the same rule.
 */
export function shouldIgnoreShortcut(event: KeyboardEvent): boolean {
  // Modifier combinations belong to the browser/OS, not to us.
  if (event.metaKey || event.ctrlKey || event.altKey) return true

  const target = event.target as HTMLElement | null
  if (target) {
    const tag = target.tagName
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || target.isContentEditable) {
      return true
    }
  }

  // A dialog is modal by definition: while one is open it owns the keyboard.
  return document.querySelector('[role="dialog"]') !== null
}

/**
 * Undo / Redo from the keyboard: Ctrl+Z (Cmd+Z on a Mac), Ctrl+Shift+Z and
 * Ctrl+Y. Null for any other key, and while the keystroke belongs to
 * something else: a text field (its own undo) or an open dialog.
 */
export function undoShortcut(event: KeyboardEvent): 'undo' | 'redo' | null {
  if (!(event.ctrlKey || event.metaKey) || event.altKey) return null
  const key = event.key.toLowerCase()
  let which: 'undo' | 'redo' | null = null
  if (key === 'z') which = event.shiftKey ? 'redo' : 'undo'
  else if (key === 'y' && !event.shiftKey) which = 'redo'
  if (which === null) return null
  const target = event.target as HTMLElement | null
  if (target) {
    const tag = target.tagName
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || target.isContentEditable) return null
  }
  if (document.querySelector('[role="dialog"]') !== null) return null
  return which
}
