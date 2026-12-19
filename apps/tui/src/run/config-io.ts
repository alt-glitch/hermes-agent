/** One config value read or saved for the terminal's own commands (`ClientHost.setting`, `ClientHost.save`). */

import type { Json, WireClient } from '@hermes/wire'
import { errorMessage } from '../errors'

export class ConfigIO {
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
    try {
      await this.client().call('config.set', { changes: { [key]: value } })
    } catch (error) {
      this.refused(errorMessage(error))
      return false
    }
    await this.reread()
    return true
  }
}
