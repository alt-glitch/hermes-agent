/** One config value read or saved for the terminal's own commands (`ClientHost.setting`, `ClientHost.save`). */

import type { Json, WireClient } from '@hermes/wire'
import { errorMessage } from '../errors'

export class ConfigIO {
  private edits = 0
  private saving = 0

  constructor(
    private readonly client: () => WireClient,
    /** A save the server refused: why, in its words. */
    private readonly refused: (why: string) => void,
    /** The profile read again after a save (the UI follows what was saved). */
    private readonly reread: () => Promise<void>,
  ) {}

  /** One config value (`config.get`); undefined when it cannot be read. */
  async read(key: string): Promise<Json | undefined> {
    const read = await this.client()
      .call('config.get', { keys: [key] })
      .catch(() => null)
    return read?.values[key]
  }

  /** Save one config value (`config.set`) and read the profile again; false (said why) when refused. */
  async save(key: string, value: string | boolean): Promise<boolean> {
    this.edits += 1
    this.saving += 1
    try {
      await this.client().call('config.set', { changes: { [key]: value } })
    } catch (error) {
      this.refused(errorMessage(error))
      return false
    } finally {
      this.saving -= 1
      this.edits += 1
    }
    await this.reread()
    return true
  }

  /** A mark for a profile read: the read may be applied only when the mark is the same, and not null, once it
   * answers. Null while a save is on its way; a save started or finished since changes it. A read that misses
   * is never the last word: each save reads again once it lands. */
  mark(): number | null {
    return this.saving > 0 ? null : this.edits
  }

  /** No save was on its way when *mark* was taken, and none started or finished since. */
  still(mark: number | null): boolean {
    return mark !== null && mark === this.mark()
  }
}
