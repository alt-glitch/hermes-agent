/**
 * Saved connections: the machine's one list of backends (this device, remote gateways, Hermes
 * Cloud machines, SSH hosts), which one a window dials (the primary), and the sign-ins they need.
 * Secrets never cross: the renderer sees whether a token is set or a sign-in is held, not the
 * value. A change made here, by another window or by another writer of the list pushes
 * `connections.changed`; changing the primary also re-dials the backend (`backend.changed`).
 */

import * as s from '../schema.ts'
import { id, invoke, out, push } from '../define.ts'
import type { BackendFailure } from '../types.ts'

export type ConnectionKind = 'local' | 'remote' | 'cloud' | 'ssh'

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
  /** The connection a window dials, unless `override` says this launch dials another. */
  readonly primary: string
  readonly connections: readonly SavedConnection[]
  /** `env`: `HERMES_DESKTOP_REMOTE_URL` decides; `local`: launched with `--local`. */
  readonly override: 'env' | 'local' | null
  /** The Hermes Cloud (Nous Portal) sign-in that cloud machines use. */
  readonly cloud: { readonly signedIn: boolean; readonly portal: string }
  /** Entries the list kept but could not use, and secrets this machine could not open. */
  readonly notices: readonly string[]
}

/** A change to the list: the list after it, or why it was refused (a message to show). */
export type ConnectionsResult =
  | { readonly ok: true; readonly id: string; readonly view: ConnectionsView }
  | { readonly ok: false; readonly message: string }

export type ConnectionTest = { readonly ok: true } | { readonly ok: false; readonly failure: BackendFailure }

export type SignInResult =
  | { readonly ok: true; readonly view: ConnectionsView }
  | { readonly ok: false; readonly cancelled: boolean; readonly message: string }

const text = (max: number) => s.optional(s.string({ max }))

export const connectionsChannels = {
  'connections.list': invoke(s.none, out<ConnectionsView>()),
  /** Creates (no `id`) or edits a connection; fields left out of an edit keep their value. */
  'connections.save': invoke(
    s.object({
      id: s.optional(id),
      kind: s.literal('local', 'remote', 'cloud', 'ssh'),
      label: s.string({ max: 200 }),
      url: text(2048),
      authMode: s.optional(s.literal('token', 'oauth')),
      token: text(8192),
      host: text(512),
      user: text(256),
      port: s.optional(s.number({ int: true, min: 1, max: 65_535 })),
      keyPath: text(4096),
      remoteHermesPath: text(4096),
      remoteProfile: text(64),
    }),
    out<ConnectionsResult>(),
  ),
  'connections.remove': invoke(s.object({ id }), out<ConnectionsResult>()),
  /**
   * Makes `id` the primary connection and re-dials. `now: false` ("Save for next restart") saves it and keeps this
   * launch on the target it has; the next launch starts on the new primary.
   */
  'connections.setPrimary': invoke(s.object({ id, now: s.optional(s.boolean) }), out<ConnectionsResult>()),
  /** Dials a saved connection once without making it primary. */
  'connections.test': invoke(s.object({ id }), out<ConnectionTest>()),
  /** OAuth sign-in for a remote gateway (its own login page) or a cloud machine (Hermes Cloud). */
  'connections.signIn': invoke(s.object({ id }), out<SignInResult>()),
  'connections.signOut': invoke(s.object({ id }), out<ConnectionsView>()),
  /** Host aliases from `~/.ssh/config` (and its `Include`s), for the SSH host field. */
  'connections.sshHosts': invoke(s.none, out<readonly string[]>()),
  'connections.changed': push(out<ConnectionsView>()),
  'cloud.signIn': invoke(s.none, out<SignInResult>()),
  'cloud.signOut': invoke(s.none, out<ConnectionsView>()),
} as const
