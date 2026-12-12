/** Chromium can end composition before dispatching the key that accepted
 * a candidate. In that case the keyboard event can still carry code 229. */
export const composing = (event: Pick<KeyboardEvent, 'isComposing' | 'keyCode'>): boolean =>
  event.isComposing || event.keyCode === 229

/** Radix listens for Escape at the document in capture phase, before a
 * focused field can keep a candidate cancellation inside the input method.
 * Only intercept a conversion in one of our own fields. Do not prevent the
 * browser's default conversion or take keys from embedded editors. */
export const guardCandidateEscape = (event: KeyboardEvent): void => {
  if (event.key !== 'Escape' || !composing(event)) return
  const field = event.target
  if (!(field instanceof HTMLElement) || field.closest('.workspace-xterm,.cm-editor')) return
  if (field.isContentEditable || field.matches('input,textarea')) event.stopImmediatePropagation()
}
