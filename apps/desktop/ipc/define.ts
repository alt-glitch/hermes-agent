/**
 * The building blocks of a channel row, shared by the core table (`channels.ts`) and each
 * feature's table (`features/*.ts`): the three directions and the schemas several rows use.
 */

import * as s from './schema.ts'
import { isProfileId, PROFILE_ID_PATTERN } from './types.ts'

/** Carries the type of a value main produces; never inspected at run time. */
export interface Out<T> {
  readonly __out?: T
}
export const out = <T>(): Out<T> => ({})

export interface InvokeChannel<P, R> {
  readonly kind: 'invoke'
  readonly params: s.Schema<P>
  readonly result: Out<R>
}
export interface SendChannel<P> {
  readonly kind: 'send'
  readonly params: s.Schema<P>
}
export interface PushChannel<P> {
  readonly kind: 'push'
  readonly payload: Out<P>
}
export type AnyChannel = InvokeChannel<unknown, unknown> | SendChannel<unknown> | PushChannel<unknown>

/** Renderer asks, main answers (a promise in the renderer). */
export const invoke = <P, R>(params: s.Schema<P>, result: Out<R>): InvokeChannel<P, R> => ({
  kind: 'invoke',
  params,
  result,
})
/** Renderer tells main, no answer. */
export const send = <P>(params: s.Schema<P>): SendChannel<P> => ({ kind: 'send', params })
/** Main tells the renderer. */
export const push = <P>(payload: Out<P>): PushChannel<P> => ({ kind: 'push', payload })

export const profileId = s.brand(s.string({ pattern: PROFILE_ID_PATTERN }), isProfileId, 'profile id')
export const path = s.string({ min: 1, max: 4096 })
export const id = s.string({ min: 1, max: 200 })
export const windowTarget = s.object({ gateway: id, generation: s.number({ int: true, min: 0 }) })
