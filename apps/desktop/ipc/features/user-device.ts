/**
 * "Execution on this computer" (`main`'s electron/user-device/ and its `hermes:user-device:*` channels):
 * an agent on a backend may run commands on the computer this app runs on, with the person's consent.
 *
 * The backend asks through four server requests on the chat's socket (`device.authorize`, `device.exec`,
 * `device.cancel`, `device.release`); the page relays each here with the connection it came from and
 * the chat, and answers with what comes back (a result, or a JSON-RPC error with `main`'s code). The main
 * process alone judges them: each agent's setting, the grants it minted after the person allowed an
 * action, and the commands it runs. The page also declares the computer on every connection
 * (`device.declare`, built by `userDeviceDeclaration`) and shows each agent's setting.
 */

import * as s from '../schema.ts'
import { invoke, out, push } from '../define.ts'

/** One agent's setting. `ask` is the default: each action waits for the person's Allow. */
export const USER_DEVICE_MODES = ['off', 'ask', 'always'] as const
export type UserDeviceMode = (typeof USER_DEVICE_MODES)[number]
export const DEFAULT_USER_DEVICE_MODE: UserDeviceMode = 'ask'

/** JSON-RPC error codes the device.* requests answer with (main's tui_gateway server_requests.py). */
export const DEVICE_REFUSED = 4403
export const DEVICE_NOT_THIS = 4404
export const DEVICE_CANNOT_RUN = 4500

export type DeviceGrantScope = 'once' | 'session'

/**
 * The agent a setting is for: its machine (`connection`, a saved connection's id; null for this
 * computer's own backend) and profile. A null profile is a request whose backend did not name the
 * agent: it is judged by that machine's strictest setting, never by the agent on screen.
 */
export interface UserDeviceAgent {
  readonly connection: string | null
  readonly profile: string | null
}

/** What the computer looks like to an agent (the wire's `UserDevice` without the per-connection fields). */
export interface UserDeviceFacts {
  readonly device_id: string
  readonly os: 'windows' | 'macos' | 'linux'
  readonly os_version: string
  readonly arch: string
  readonly hostname: string
  readonly username: string
  readonly home: string
  readonly shell: string
  readonly shell_available: boolean
  readonly cwd: string
  readonly temp_dir: string
  readonly computer_use: boolean
  readonly app_version: string
}

export interface UserDeviceState {
  /** Agents whose setting is not the default, by `userDeviceAgentKey`. */
  readonly agents: { readonly [key: string]: UserDeviceMode }
  readonly descriptor: UserDeviceFacts
}

/** What a connection is told: the computer with its Off agents, or only the install id when declaring Off. */
export type UserDeviceDeclaration =
  | (UserDeviceFacts & {
      readonly mode: 'ask'
      readonly off_profiles: readonly string[]
      readonly connection_id: string
    })
  | { readonly device_id: string; readonly mode: 'off' }

export type DeviceAuthorizeResult =
  | { readonly grant: string; readonly scope: DeviceGrantScope; readonly expires_in_s: number }
  | { readonly denied: true; readonly reason: string }

export interface DeviceExecResult {
  readonly output: string
  readonly exit_code: number
  readonly truncated: boolean
}

/** A main-process answer: the result, or the JSON-RPC error the page sends back to the backend. */
export type UserDeviceAnswer<T> =
  | { readonly ok: true; readonly result: T }
  | { readonly ok: false; readonly code: number; readonly message: string }

const id = s.string({ min: 1, max: 200 })
const text = s.string({ max: 1_000_000 })
/** A command or its stdin: main sets no cap (a file written on the device travels in the script). */
const script = s.string({ max: 1 << 30 })
const anyAgent = s.object({ connection: s.nullable(id), profile: s.nullable(id) })
const namedAgent = s.object({ connection: s.nullable(id), profile: id })
/** Every request carries the device it was meant for and the profile its backend named. */
const request = { device_id: s.string({ min: 1, max: 64 }), profile: s.optional(s.nullable(id)) }
/** The connection a request came in on (null: this computer's backend) and its chat. */
const from = { connection: s.nullable(id), session: id }

export const userDeviceChannels = {
  'userDevice.state': invoke(s.none, out<UserDeviceState>()),
  'userDevice.setMode': invoke(
    s.object({ agent: namedAgent, mode: s.literal(...USER_DEVICE_MODES) }),
    out<UserDeviceState>(),
  ),
  /** A deleted agent's setting goes; a renamed one's follows the new name. */
  'userDevice.forgetAgent': invoke(
    s.object({ agent: namedAgent, renamedTo: s.optional(s.nullable(id)) }),
    out<UserDeviceState>(),
  ),
  /** Off: denied; Always: a session grant now; Ask: `{ask: true}`, and the page shows the consent card. */
  'userDevice.authorize': invoke(
    s.object({
      ...from,
      params: s.looseObject({
        ...request,
        tool: s.optional(id),
        summary: s.optional(text),
        detail: s.optional(text),
        tool_call_id: s.optional(id),
      }),
    }),
    out<UserDeviceAnswer<DeviceAuthorizeResult | { readonly ask: true }>>(),
  ),
  /** The person allowed the consent card: a grant for that chat (refused once the agent is Off). */
  'userDevice.grant': invoke(
    s.object({ agent: anyAgent, session: id, scope: s.literal('once', 'session') }),
    out<UserDeviceAnswer<DeviceAuthorizeResult>>(),
  ),
  'userDevice.exec': invoke(
    s.object({
      ...from,
      params: s.looseObject({
        ...request,
        exec_id: id,
        command: script,
        grant: id,
        login: s.optional(s.boolean),
        timeout_s: s.optional(s.number({ min: 0, max: 1e9 })),
        stdin: s.optional(s.nullable(script)),
        cwd: s.optional(s.nullable(s.string({ max: 4096 }))),
      }),
    }),
    out<UserDeviceAnswer<DeviceExecResult>>(),
  ),
  'userDevice.cancel': invoke(
    s.object({ ...from, params: s.looseObject({ ...request, exec_id: id }) }),
    out<UserDeviceAnswer<{ readonly cancelled: boolean }>>(),
  ),
  'userDevice.release': invoke(
    s.object({ ...from, params: s.looseObject({ ...request, grant: id }) }),
    out<UserDeviceAnswer<{ readonly released: boolean }>>(),
  ),
  /** A setting changed (in any window): re-declare on every connection. */
  'userDevice.changed': push(out<UserDeviceState>()),
} as const

const machineOf = (connection: string | null): string => connection || 'local'
const profileOf = (profile: string | null): string | null => (profile === null ? null : profile || 'default')

/** The key an agent's setting is saved under: main's `JSON.stringify([machine, profile])`. */
export const userDeviceAgentKey = (agent: UserDeviceAgent): string =>
  JSON.stringify([machineOf(agent.connection), profileOf(agent.profile)])

const agentKeyShape = s.array(s.nullable(s.string({ max: 200 })), { max: 2 })

/** A saved key's machine, and its profile (null for an unnamed agent's grant), or null when it is not one. */
export const keyParts = (key: string): readonly [string, string | null] | null => {
  const parsed = s.parseJsonText(agentKeyShape, key)
  if (!parsed.ok || parsed.value.length !== 2) return null
  const [machine = null, profile = null] = parsed.value
  return machine === null || machine === '' || profile === '' ? null : [machine, profile]
}

/** The saved key's machine and profile, or null for a key main would not have written. */
export const parseAgentKey = (key: string): readonly [string, string] | null => {
  const parts = keyParts(key)
  return parts === null || parts[1] === null ? null : [parts[0], parts[1]]
}

/** An agent's setting; an unnamed agent gets Off when any agent of its machine is Off, else Ask. */
export function agentUserDeviceMode(
  agents: { readonly [key: string]: UserDeviceMode },
  agent: UserDeviceAgent,
): UserDeviceMode {
  if (profileOf(agent.profile) !== null) return agents[userDeviceAgentKey(agent)] ?? DEFAULT_USER_DEVICE_MODE
  const machine = machineOf(agent.connection)
  const anyOff = Object.entries(agents).some(
    ([key, mode]) => mode === 'off' && parseAgentKey(key)?.[0] === machine,
  )
  return anyOff ? 'off' : 'ask'
}

/**
 * The declaration for one connection: the computer, every agent there whose setting is Off in
 * `off_profiles`, and the connection itself (main's userDeviceDeclaration).
 */
export function userDeviceDeclaration(
  state: UserDeviceState,
  connection: string | null,
): UserDeviceDeclaration {
  const machine = machineOf(connection)
  const off = Object.entries(state.agents).flatMap(([key, mode]) => {
    const parsed = parseAgentKey(key)
    return mode === 'off' && parsed !== null && parsed[0] === machine ? [parsed[1]] : []
  })
  return { ...state.descriptor, mode: 'ask', off_profiles: off.toSorted(), connection_id: machine }
}
