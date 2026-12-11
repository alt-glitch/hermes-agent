/**
 * Who owns a conversation. Ids are the wire's and the bridge's brands (`SessionId` from
 * `@hermes/wire`, `ProfileId` from `@hermes/desktop-ipc`), made only by their checking guards.
 *
 * Ids are local to an owner (one profile on one connection): two profiles can hold the same
 * session id (T13), so a session is addressed by `SessionRef`, and every string key derived from it
 * comes from `refKey`.
 */

import { isProfileId, type ProfileId } from '@hermes/desktop-ipc'
import { parseId, type SessionId } from '@hermes/wire'

export interface Owner {
  /** A saved connection's id, or `local`; connections name themselves, so it is any non-empty text. */
  readonly connection: string
  readonly profile: ProfileId
}

export interface SessionRef {
  readonly owner: Owner
  readonly sessionId: SessionId
}

/** An owner from text that crossed a boundary; throws when the profile is not a profile name. */
export const owner = (connection: string, profile: string): Owner => {
  if (connection === '') throw new TypeError('a connection id must not be empty')
  if (!isProfileId(profile)) throw new TypeError(`not a profile name: ${JSON.stringify(profile)}`)
  return { connection, profile }
}

/** A session of `o`; throws when `id` cannot be a session id. */
export const sessionRef = (o: Owner, id: string): SessionRef => {
  const sessionId = parseId('SessionId', id)
  if (sessionId === null || sessionId !== id) throw new TypeError(`not a session id: ${JSON.stringify(id)}`)
  return { owner: o, sessionId }
}

/** The only stringifier for owners. The separator cannot occur in an encoded part. */
export const ownerKey = (o: Owner): string =>
  `${encodeURIComponent(o.connection)}/${encodeURIComponent(o.profile)}`

/** The only stringifier for sessions: every map keyed by session uses this (T13). */
export const refKey = (ref: SessionRef): string =>
  `${ownerKey(ref.owner)}/${encodeURIComponent(ref.sessionId)}`

export const sameOwner = (a: Owner, b: Owner): boolean =>
  a.connection === b.connection && a.profile === b.profile

export const sameRef = (a: SessionRef, b: SessionRef): boolean =>
  a.sessionId === b.sessionId && sameOwner(a.owner, b.owner)
