/** Exercise both Chromium composition signals before an ordinary key press.
 * The renderer must leave the default conversion action to the input method. */
export const candidateKeys = (key: 'Enter' | 'Escape') => `(() => {
  const field = document.activeElement
  const events = [{isComposing:true}, {keyCode:229}, {keyCode:229,ctrlKey:true}]
  return events.map(options => field.dispatchEvent(new KeyboardEvent('keydown', {
    key:'${key}', bubbles:true, cancelable:true, ...options
  })))
})()`
