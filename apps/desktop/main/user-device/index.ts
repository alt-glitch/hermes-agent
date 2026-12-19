/**
 * "Execution on this computer" in the main process (`ipc/features/user-device.ts`, `main`'s
 * user-device/ipc.ts): the saved settings, the authority that judges every relayed `device.*` request,
 * the commands it runs and the computer's facts (read once, on first use: detection runs `sw_vers` and
 * walks the tools dirs). A setting change is saved first, then applied, then pushed to every window so
 * each re-declares the computer on its connections.
 */

import { delimiter, dirname, join } from 'node:path'
import type { UserDeviceAgent, UserDeviceMode, UserDeviceState } from '@hermes/desktop-ipc'
import { userDeviceAgentKey } from '@hermes/desktop-ipc'
import type { FeatureHandlers } from '../handlers.ts'
import type { Logger } from '../log.ts'
import { type Agents, UserDeviceAuthority, withAgentMode } from './authority.ts'
import {
  type DescriptorHost,
  type DeviceFacts,
  detectDeviceFacts,
  isFile,
  realDescriptorHost,
} from './descriptor.ts'
import { deviceExecEnv, runDeviceExec } from './executor.ts'
import { UserDeviceStore } from './settings.ts'

export interface UserDeviceDeps {
  readonly userData: string
  readonly hermesHome: string
  readonly appVersion: string
  readonly platform: NodeJS.Platform
  /** The environment commands start from (secrets and the app's own settings are stripped from it). */
  readonly env: NodeJS.ProcessEnv
  readonly broadcast: (state: UserDeviceState) => void
  readonly log: Logger
  /** The host's facts; this machine's by default. */
  readonly host?: (toolsDirs: readonly string[]) => DescriptorHost
}

/** Where Hermes installs tools for this user: `<hermes home>/tools`, and `%LOCALAPPDATA%\hermes\tools` on Windows. */
export function toolsDirs(hermesHome: string, env: NodeJS.ProcessEnv, isWindows: boolean): string[] {
  const dirs = [join(hermesHome, 'tools')]
  const local = env['LOCALAPPDATA']
  if (isWindows && local) dirs.push(join(local, 'hermes', 'tools'))
  return [...new Set(dirs)]
}

/** `command` on the PATH of `env` (with PATHEXT on Windows), or null. */
export function findOnPath(
  command: string,
  env: NodeJS.ProcessEnv,
  isWindows: boolean,
  fileAt: (file: string) => boolean,
): string | null {
  const path = Object.entries(env).find(([key]) => key.toUpperCase() === 'PATH')?.[1] ?? ''
  const extensions =
    isWindows && !/\.[a-z]+$/i.test(command) ? (env['PATHEXT'] ?? '.EXE;.CMD').split(';') : ['']
  for (const dir of path.split(isWindows ? ';' : delimiter)) {
    if (dir === '') continue
    for (const extension of extensions) {
      const file = join(dir, `${command}${extension}`)
      if (fileAt(file)) return file
    }
  }
  return null
}

/** The owner of a request: the profile its backend named on it, never the agent on screen. */
const owner = (connection: string | null, profile: string | null | undefined): UserDeviceAgent => ({
  connection,
  profile: profile || null,
})

export class UserDevices {
  readonly #deps: UserDeviceDeps
  readonly #store: UserDeviceStore
  readonly #authority: UserDeviceAuthority
  readonly #deviceId: string
  #facts: DeviceFacts | null = null

  private constructor(deps: UserDeviceDeps, store: UserDeviceStore, deviceId: string, agents: Agents) {
    this.#deps = deps
    this.#store = store
    this.#deviceId = deviceId
    const isWindows = deps.platform === 'win32'
    this.#authority = new UserDeviceAuthority({
      deviceId,
      agents,
      shell: () => this.#currentFacts().shell,
      execHost: () => {
        const facts = this.#currentFacts()
        return {
          env: deviceExecEnv(
            deps.env,
            isWindows,
            facts.cuaDriver === null ? null : dirname(facts.cuaDriver),
            isWindows ? ';' : delimiter,
          ),
          isWindows,
          spawnCwd: facts.descriptor.home,
        }
      },
      run: runDeviceExec,
    })
  }

  static async open(deps: UserDeviceDeps): Promise<UserDevices> {
    const store = new UserDeviceStore(deps.userData)
    const settings = await store.read()
    return new UserDevices(deps, store, settings.deviceId, settings.agents)
  }

  #currentFacts(): DeviceFacts {
    if (this.#facts === null) {
      const deps = this.#deps
      const isWindows = deps.platform === 'win32'
      const dirs = toolsDirs(deps.hermesHome, deps.env, isWindows)
      const host =
        deps.host?.(dirs) ??
        realDescriptorHost({
          appVersion: deps.appVersion,
          toolsDirs: dirs,
          findOnPath: command => findOnPath(command, deps.env, isWindows, isFile),
        })
      this.#facts = detectDeviceFacts(host, this.#deviceId)
    }
    return this.#facts
  }

  state(): UserDeviceState {
    return { agents: this.#authority.agents, descriptor: this.#currentFacts().descriptor }
  }

  /** Saved first: a failed save rejects with nothing changed here either. */
  async #save(agents: Agents, apply: () => void): Promise<UserDeviceState> {
    await this.#store.saveAgents(agents)
    apply()
    const state = this.state()
    this.#deps.broadcast(state)
    return state
  }

  async setMode(agent: UserDeviceAgent, mode: UserDeviceMode): Promise<UserDeviceState> {
    if (mode === this.#authority.modeFor(agent)) return this.state()
    const state = await this.#save(withAgentMode(this.#authority.agents, agent, mode), () =>
      this.#authority.setMode(agent, mode),
    )
    this.#deps.log.info('user-device', `execution on this computer for one agent: ${mode}`)
    return state
  }

  /** Deleted: a later agent of that name starts on the default. Renamed: the setting follows it. */
  forgetAgent(agent: UserDeviceAgent, renamedTo: string | null): Promise<UserDeviceState> {
    const key = userDeviceAgentKey(agent)
    const mode = this.#authority.agents[key]
    const others = Object.fromEntries(Object.entries(this.#authority.agents).filter(([k]) => k !== key))
    const agents =
      renamedTo !== null && renamedTo !== '' && mode !== undefined
        ? withAgentMode(others, { ...agent, profile: renamedTo }, mode)
        : others
    return this.#save(agents, () => this.#authority.replaceAgents(agents, [key]))
  }

  /** A connection was removed or pointed at another machine: its agents' settings and grants go. */
  async forgetConnection(connection: string): Promise<void> {
    const before = Object.keys(this.#authority.agents).length
    // Revoked first: the connection is gone, so a failed save must not keep its grants.
    const agents = this.#authority.forgetMachine(connection)
    if (Object.keys(agents).length === before) return
    await this.#save(agents, () => undefined).catch((error: unknown) =>
      this.#deps.log.warn('user-device', "could not forget a removed connection's settings", {
        error: String(error),
      }),
    )
  }

  /** At quit: every command still running on this computer is stopped. */
  close(): void {
    this.#authority.cancelAll()
  }

  handlers(): Pick<
    FeatureHandlers,
    | 'userDevice.state'
    | 'userDevice.setMode'
    | 'userDevice.forgetAgent'
    | 'userDevice.authorize'
    | 'userDevice.grant'
    | 'userDevice.exec'
    | 'userDevice.cancel'
    | 'userDevice.release'
  > {
    const authority = this.#authority
    return {
      'userDevice.state': async () => this.state(),
      'userDevice.setMode': ({ agent, mode }) => this.setMode(agent, mode),
      'userDevice.forgetAgent': ({ agent, renamedTo }) => this.forgetAgent(agent, renamedTo ?? null),
      'userDevice.authorize': async ({ connection, session, params }) =>
        authority.authorize(params.device_id, session, owner(connection, params.profile)),
      'userDevice.grant': async ({ agent, session, scope }) => authority.grant(agent, session, scope),
      'userDevice.exec': ({ connection, session, params }) =>
        authority.exec(params, session, owner(connection, params.profile)),
      'userDevice.cancel': async ({ connection, session, params }) =>
        authority.cancel(params.device_id, params.exec_id, session, owner(connection, params.profile)),
      'userDevice.release': async ({ connection, session, params }) =>
        authority.release(params.device_id, params.grant, session, owner(connection, params.profile)),
    }
  }
}
