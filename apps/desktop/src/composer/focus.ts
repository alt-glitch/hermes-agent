/** Whether the keyboard is in a field other than the composer: an input, a text area or an editable element. */
export const typingElsewhere = (active: Element | null): boolean => {
  if (active === null || active.closest('[data-composer-input]') !== null) return false
  if (
    active instanceof HTMLInputElement ||
    active instanceof HTMLTextAreaElement ||
    active instanceof HTMLSelectElement
  )
    return true
  return active instanceof HTMLElement && active.isContentEditable
}
