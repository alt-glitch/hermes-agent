/**
 * A yes/no card before something that cannot be undone (main's Ink `ConfirmPrompt`): the safe answer first and
 * selected, `y` confirms, `n`, Esc or Ctrl+C keep going.
 */

import type { Picker } from '../views/screen'
import type { Key } from './key'

export class Confirm implements Picker {
  readonly style = 'popup'
  readonly filter = ''
  readonly title: string
  readonly prompt: string
  readonly keys = '↑↓ choose · enter confirm · y/n · esc cancel'
  readonly items: readonly { readonly label: string; readonly detail: string }[]
  index = 0

  constructor(
    ask: { readonly title: string; readonly detail: string; readonly yes: string; readonly no: string },
    private readonly onYes: () => void,
  ) {
    this.title = `⚠ ${ask.title}`
    this.prompt = ask.detail
    this.items = [
      { label: ask.no, detail: '' },
      { label: ask.yes, detail: '' },
    ]
  }

  /** False when answered. */
  key(k: Key): boolean {
    const letter = k.text.toLowerCase()
    if (k.name === 'escape' || (k.ctrl && k.name === 'c') || letter === 'n') return false
    if (letter === 'y' || ((k.name === 'return' || k.name === 'enter') && this.index === 1)) {
      this.onYes()
      return false
    }
    if (k.name === 'return' || k.name === 'enter') return false
    if (k.name === 'up') this.index = 0
    if (k.name === 'down') this.index = 1
    return true
  }
}
