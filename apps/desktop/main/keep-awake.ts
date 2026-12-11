/**
 * Keep the computer awake: always, only while a turn is running, or never. One power-save
 * blocker, started and stopped as the mode and the live turns change.
 */

import { powerSaveBlocker } from 'electron'
import type { KeepAwake } from '@hermes/desktop-ipc'

export class KeepAwakeBlocker {
  #id: number | null = null

  apply(mode: KeepAwake, working: boolean): void {
    const wanted = mode === 'always' || (mode === 'while-working' && working)
    if (wanted && this.#id === null) this.#id = powerSaveBlocker.start('prevent-app-suspension')
    if (!wanted && this.#id !== null) {
      powerSaveBlocker.stop(this.#id)
      this.#id = null
    }
  }
}
