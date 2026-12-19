/**
 * Saved connections: the machine's one list of backends (this device, remote gateways, Hermes
 * Cloud machines, SSH hosts), which one a window dials (the primary), and the sign-ins they need.
 * Secrets never cross: the renderer sees whether a token is set or a sign-in is held, not the
 * value. A change made here, by another window or by another writer of the list pushes
 * `connections.changed`; changing the primary also re-dials the backend (`backend.changed`).
 */

import * as s from '../schema.ts'
import { id, invoke, out, profileId, push } from '../define.ts'
import type { BackendFailure, ConnectResult } from '../types.ts'

export type ConnectionKind = 'local' | 'remote' | 'cloud' | 'ssh'

/** Public status, without account, credential or saved gateway data. */
export interface GatewayAuthentication {
  readonly baseUrl: string
  readonly authMode: 'token' | 'oauth' | 'manual'
  readonly provider: string | null
  readonly version: string | null
}

export interface SshDefaults {
  readonly user: string | null
  readonly port: number | null
  readonly keyPath: string | null
}

/** One saved connection as the renderer sees it. Fields that do not apply to its kind are null. */
export interface SavedConnection {
  readonly id: string
  readonly kind: ConnectionKind
  /** The device name, unique in the list (case-insensitive). */
  readonly label: string
  /** remote and cloud: the gateway's base URL. */
  readonly url: string | null
  readonly authMode: 'token' | 'oauth' | null
  /** A token-auth remote has its token stored. */
  readonly tokenSet: boolean
  readonly headerNames: readonly string[]
  readonly cloudLink?: { readonly accountId: string; readonly machineId: string }
  /** An OAuth remote or cloud machine has a sign-in stored. */
  readonly signedIn: boolean
  readonly host: string | null
  readonly user: string | null
  readonly port: number | null
  readonly keyPath: string | null
  readonly remoteHermesPath: string | null
  readonly remoteProfile: string | null
}

export interface ConnectionsView {
  /** The current target can differ from the primary after “Save for next restart”. */
  readonly active: string
  readonly generation: number
  readonly launchMode: 'primary' | 'last-used'
  readonly primary: string
  readonly connections: readonly SavedConnection[]
  /** `env`: `HERMES_DESKTOP_REMOTE_URL` decides; `local`: launched with `--local`. */
  readonly override: 'env' | 'local' | null
  /** The Hermes Cloud (Nous Portal) sign-in that cloud machines use. */
  readonly cloud: { readonly signedIn: boolean; readonly portal: string }
  /** Entries the list kept but could not use, and secrets this machine could not open. */
  readonly notices: readonly string[]
  /** An imported gateway secret can be retried on this machine. */
  readonly canRecover: boolean
}

/** A change to the list: the list after it, or why it was refused (a message to show). */
export type ConnectionsResult =
  | { readonly ok: true; readonly id: string; readonly view: ConnectionsView }
  | { readonly ok: false; readonly message: string }

export type ConnectionTest = { readonly ok: true } | { readonly ok: false; readonly failure: BackendFailure }

/** Portal credentials and the authority to choose an exchange audience stay in main. */
export interface CloudMachine {
  readonly id: string
  readonly name: string
  readonly status: string
  readonly sleeping: boolean
  readonly url: string | null
}

export type CloudDiscovery =
  | { readonly ok: false; readonly message: string }
  | {
      readonly ok: true
      readonly accountId: string
      readonly team: string
      readonly machines: readonly CloudMachine[]
    }

export interface CloudTransferStatus {
  readonly phase: 'idle' | 'uploading' | 'restoring' | 'complete' | 'undoing' | 'undone' | 'failed'
  readonly machineId: string
  readonly fraction: number
  readonly undoable: boolean
  readonly message: string | null
  readonly messagingOff: readonly string[]
  readonly routinesPaused: number
  readonly gatewayDown: boolean
}

const transfer = s.tagged(
  'kind',
  s.object({ kind: s.literal('status'), accountId: id }),
  s.object({ kind: s.literal('cancel'), accountId: id, machineId: id }),
  s.object({ kind: s.literal('undo'), accountId: id, machineId: id, confirmed: s.literal(true) }),
  s.object({
    kind: s.literal('start'),
    accountId: id,
    machineId: id,
    confirmed: s.literal(true),
    profile: profileId,
    archive: s.string({ pattern: /^hermes-transfer-\d{4}-\d{2}-\d{2}-\d{6}-[a-f0-9]{16}\.zip$/ }),
  }),
)

/**
 * One run of `hermes update` on a saved SSH host (main's managed SSH update): the host's install
 * updates, then every profile this app had attached there is attached again on the new code.
 * `refused` never touched the host (not an SSH connection, or one is already running for it).
 */
export type ManagedUpdateOutcome = 'updated' | 'update-failed' | 'restore-failed' | 'refused'

export interface ManagedUpdateScope {
  readonly profile: string
  readonly restored: boolean
  readonly error: string | null
}

export interface ManagedUpdateResult {
  readonly connectionId: string
  /** Names this run in the receipt and in the app's log. */
  readonly correlationId: string
  readonly ok: boolean
  readonly outcome: ManagedUpdateOutcome
  /** Why it failed or was refused, in words for the person; null when it updated. */
  readonly message: string | null
  /** The host's Hermes version before and after (`hermes --version`), null when unknown or refused. */
  readonly preVersion: string | null
  readonly postVersion: string | null
  readonly scopes: readonly ManagedUpdateScope[]
}

export type SignInResult =
  | { readonly ok: true; readonly view: ConnectionsView }
  | { readonly ok: false; readonly cancelled: boolean; readonly message: string }

const text = (max: number) => s.optional(s.string({ max }))

const draft = s.object({
  /** Boot recovery can replace only the active saved token it displayed. */
  repairGeneration: s.optional(s.number({ int: true, min: 0 })),
  id: s.optional(id),
  kind: s.literal('local', 'remote', 'cloud', 'ssh'),
  label: s.string({ max: 200 }),
  url: text(2048),
  authMode: s.optional(s.literal('token', 'oauth')),
  token: text(8192),
  headers: s.optional(
    s.array(s.object({ name: s.string({ max: 256 }), value: s.string({ max: 8192 }) }), { max: 32 }),
  ),
  host: text(512),
  user: text(256),
  port: s.optional(s.number({ int: true, min: 1, max: 65_535 })),
  keyPath: text(4096),
  remoteHermesPath: text(4096),
  remoteProfile: text(64),
})

export const connectionsChannels = {
  'connections.authentication': invoke(s.string({ max: 2048 }), out<GatewayAuthentication | null>()),
  'connections.list': invoke(s.none, out<ConnectionsView>()),
  /**
   * Dial `profile` on a saved connection other than the active one, for Bot Mode's relay between machines
   * (main's `host.requestProfile` on a registry route). This computer's own gateway is refused: it is reached
   * as the active connection only, so relaying never starts it.
   */
  'connections.dial': invoke(s.object({ id, profile: profileId }), out<ConnectResult>()),
  /** User-requested keychain retry for legacy imports only. No renderer-provided secrets. */
  'connections.recover': invoke(s.none, out<ConnectionsResult>()),
  /** Creates (no `id`) or edits a connection; fields left out of an edit keep their value. */
  'connections.save': invoke(draft, out<ConnectionsResult>()),
  'connections.select': invoke(s.object({ id }), out<ConnectionsResult>()),
  'connections.launchMode': invoke(s.literal('last-used', 'primary'), out<ConnectionsResult>()),
  'connections.remove': invoke(s.object({ id }), out<ConnectionsResult>()),
  /**
   * Makes `id` the primary connection and re-dials. `now: false` ("Save for next restart") saves it and keeps this
   * launch on the target it has; the next launch starts on the new primary.
   */
  'connections.setPrimary': invoke(s.object({ id, now: s.optional(s.boolean) }), out<ConnectionsResult>()),
  /** Tests a saved gateway or unsaved form. The draft never hits disk. */
  'connections.test': invoke(s.union(s.object({ id }), s.object({ draft })), out<ConnectionTest>()),
  /** OAuth sign-in for a remote gateway (its own login page) or a cloud machine (Hermes Cloud). */
  'connections.signIn': invoke(s.object({ id }), out<SignInResult>()),
  'connections.signOut': invoke(s.object({ id }), out<ConnectionsView>()),
  /** Host aliases from `~/.ssh/config` (and its `Include`s), for the SSH host field. */
  'connections.sshHosts': invoke(s.none, out<readonly string[]>()),
  /** Local, literal SSH defaults. Never run ssh or a configured command while editing. */
  'connections.sshResolve': invoke(s.string({ min: 1, max: 512 }), out<SshDefaults>()),
  /** Runs `hermes update` on a saved SSH host and attaches its profiles again; a second call while one runs joins it. */
  'connections.updateManaged': invoke(s.object({ id }), out<ManagedUpdateResult>()),
  'connections.changed': push(out<ConnectionsView>()),
  'cloud.signIn': invoke(s.none, out<SignInResult>()),
  'cloud.signOut': invoke(s.none, out<ConnectionsView>()),
  'cloud.transfer': invoke(transfer, out<CloudTransferStatus>()),
  'cloud.discover': invoke(s.none, out<CloudDiscovery>()),
  'cloud.reconnect': invoke(s.object({ accountId: id, machineId: id }), out<ConnectionsResult>()),
} as const
