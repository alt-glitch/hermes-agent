/**
 * Identity types. Every id the renderer keys on is parsed once at the backend boundary
 * into one of these brands; stores accept only the brands, never bare strings.
 *
 * Ids are local to an owner (one profile on one connection): two profiles can hold the
 * same session id (T13), so a session is addressed by `SessionRef`, and every string key
 * derived from it comes from `refKey`.
 */

declare const brand: unique symbol
type Brand<T, B extends string> = T & { readonly [brand]: B }

export type ConnectionId = Brand<string, 'ConnectionId'>
export type ProfileId = Brand<string, 'ProfileId'>
/** The stable conversation id. It does not change when compression rotates storage (T14). */
export type SessionId = Brand<string, 'SessionId'>
/** Minted by the composer at Enter; the backend dedupes on it (T10). */
export type SubmissionId = Brand<string, 'SubmissionId'>
export type TurnId = Brand<string, 'TurnId'>
export type ToolCallId = Brand<string, 'ToolCallId'>
export type RequestId = Brand<string, 'RequestId'>
/** A stored row's id. Monotonic within a session, so it orders the transcript (T4). */
export type RowId = Brand<number, 'RowId'>
/** A per-session event sequence number. Contiguous from 1 within a session's stream. */
export type Seq = Brand<number, 'Seq'>

export interface Owner {
  readonly connection: ConnectionId
  readonly profile: ProfileId
}

export interface SessionRef {
  readonly owner: Owner
  readonly sessionId: SessionId
}

const nonEmpty = (kind: string, value: string): string => {
  if (value.length === 0) throw new TypeError(`${kind} must not be empty`)
  return value
}

const naturalNumber = (kind: string, value: number): number => {
  if (!Number.isSafeInteger(value) || value < 0)
    throw new TypeError(`${kind} must be a natural number, got ${value}`)
  return value
}

export const connectionId = (value: string): ConnectionId => nonEmpty('ConnectionId', value) as ConnectionId
export const profileId = (value: string): ProfileId => nonEmpty('ProfileId', value) as ProfileId
export const sessionId = (value: string): SessionId => nonEmpty('SessionId', value) as SessionId
export const submissionId = (value: string): SubmissionId => nonEmpty('SubmissionId', value) as SubmissionId
export const turnId = (value: string): TurnId => nonEmpty('TurnId', value) as TurnId
export const toolCallId = (value: string): ToolCallId => nonEmpty('ToolCallId', value) as ToolCallId
export const requestId = (value: string): RequestId => nonEmpty('RequestId', value) as RequestId
export const rowId = (value: number): RowId => naturalNumber('RowId', value) as RowId
export const seq = (value: number): Seq => {
  if (naturalNumber('Seq', value) === 0) throw new TypeError('Seq starts at 1')
  return value as Seq
}

export const owner = (connection: string, profile: string): Owner => ({
  connection: connectionId(connection),
  profile: profileId(profile),
})

export const sessionRef = (o: Owner, id: string): SessionRef => ({ owner: o, sessionId: sessionId(id) })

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
