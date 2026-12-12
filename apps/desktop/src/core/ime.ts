/** Chromium can end composition before dispatching the key that accepted
 * a candidate. In that case the keyboard event can still carry code 229. */
export const composing = (event: Pick<KeyboardEvent, 'isComposing' | 'keyCode'>): boolean =>
  event.isComposing || event.keyCode === 229
