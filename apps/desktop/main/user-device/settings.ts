/**
 * The saved half of "Execution on this computer": each agent's setting and this install's device id,
 * in `user-device.json` in the user-data dir, the file `main` writes (`{agents: {"[machine,profile]":
 * mode}, deviceId}`), so a setting made in either app holds in the other. A missing or malformed file
 * reads as a fresh install; an agent back on the default (Ask) is not stored; the machine-wide `mode`
 * an older main saved is not read (the setting is per agent and on by default, as in main).
 */

import { randomUUID } from 'node:crypto'
import { join } from 'node:path'
import { s } from '@hermes/desktop-ipc'
import type { UserDeviceMode } from '@hermes/desktop-ipc'
import { DEFAULT_USER_DEVICE_MODE, parseAgentKey, USER_DEVICE_MODES } from '@hermes/desktop-ipc'
import { JsonFile } from '../json-file.ts'

export const USER_DEVICE_SETTINGS_FILE = 'user-device.json'

export interface UserDeviceSettings {
  readonly agents: { readonly [key: string]: UserDeviceMode }
  readonly deviceId: string
}

const DEVICE_ID = /^[a-z0-9-]{8,64}$/

const agentsOf = (raw: unknown): { readonly [key: string]: UserDeviceMode } =>
  s.isRecord(raw)
    ? Object.fromEntries(
        Object.entries(raw).filter(
          (entry): entry is [string, UserDeviceMode] =>
            parseAgentKey(entry[0]) !== null &&
            s.isOneOf(USER_DEVICE_MODES, entry[1]) &&
            entry[1] !== DEFAULT_USER_DEVICE_MODE,
        ),
      )
    : {}

export class UserDeviceStore {
  readonly #file: JsonFile<UserDeviceSettings>
  readonly #minted: string = randomUUID()

  constructor(userData: string) {
    this.#file = new JsonFile(join(userData, USER_DEVICE_SETTINGS_FILE), {
      decode: raw => ({
        agents: agentsOf(raw['agents']),
        deviceId:
          typeof raw['deviceId'] === 'string' && DEVICE_ID.test(raw['deviceId']) ? raw['deviceId'] : '',
      }),
      encode: settings => ({ agents: settings.agents, deviceId: settings.deviceId }),
    })
  }

  /** The settings; a missing device id is minted and saved the first time (main's readUserDeviceSettings). */
  async read(): Promise<UserDeviceSettings> {
    const read = this.#file.get()
    if (read.deviceId !== '') return read
    return this.#file.update(current =>
      current.deviceId !== '' ? current : { ...current, deviceId: this.#minted },
    )
  }

  /** Saves the agents table; rejects (nothing saved) when the file cannot be written. */
  saveAgents(agents: { readonly [key: string]: UserDeviceMode }): Promise<UserDeviceSettings> {
    return this.#file.update(current => ({ ...current, agents }))
  }
}
