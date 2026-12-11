/**
 * The settings pages' owed verbs (`app/owed.ts`): each agreed reply shape, checked once with the
 * wire's own validator, and a hook that reads one per page view. `waiting` means this backend has
 * no such verb yet: the page draws main's disabled state and names the verb it waits on.
 */

import { s, type Schema } from '@hermes/desktop-ipc'
import { decode, ShapeError, type GatewayStatus } from '@hermes/wire'
import { useEffect, useRef, useState } from 'react'

import type { Backends } from '../app/backends'
import type { OwedReply, OwedVerb } from '../app/owed'
import { useServices } from '../app/services'

/** One sign-in (OAuth) provider and whether this profile is signed in to it. */
export interface ProviderAccount {
  readonly id: string
  readonly name: string
  /** How signing in works: a browser page (`pkce`, `device_code`) or a command run in a terminal. */
  readonly flow: 'pkce' | 'device_code' | 'external'
  readonly logged_in: boolean
  /** Nous's free tier holds a token but no account: never shown as connected. */
  readonly free_tier: boolean
  /** Hermes can clear the credential itself. */
  readonly disconnectable: boolean
  /** A command that clears a credential Hermes cannot (a CLI-managed sign-in). */
  readonly disconnect_command: string | null
  readonly disconnect_hint: string | null
  /** The terminal command that signs in (`hermes auth add nous`, `claude setup-token`). */
  readonly cli_command: string
  readonly docs_url: string | null
}

export interface ProviderAccounts {
  readonly accounts: readonly ProviderAccount[]
}

/** Usage over a period for one profile (main: `/api/analytics/usage`). */
export interface UsageSummary {
  readonly sessions: number
  readonly api_calls: number
  readonly input_tokens: number
  readonly output_tokens: number
}

export const LOG_FILES = ['agent', 'errors', 'gateway', 'desktop'] as const
export const LOG_LEVELS = ['all', 'info', 'warning', 'error'] as const
export type LogFile = (typeof LOG_FILES)[number]
export type LogLevel = (typeof LOG_LEVELS)[number]

export interface LogLines {
  readonly lines: readonly string[]
}

/** Each verb's params and its reply's shape, checked as the wire checks its own. */
interface OwedShapes {
  readonly 'providers.accounts': { readonly params: Record<string, never>; readonly result: ProviderAccounts }
  readonly 'providers.disconnect': {
    readonly params: { readonly id: string }
    readonly result: ProviderAccounts
  }
  readonly 'endpoints.probe': {
    readonly params: { readonly base_url: string; readonly api_key: string; readonly api_mode: string }
    readonly result: { readonly models: readonly string[] }
  }
  readonly 'usage.summary': { readonly params: { readonly days: number }; readonly result: UsageSummary }
  readonly 'logs.read': {
    readonly params: { readonly file: LogFile; readonly level: LogLevel; readonly lines: number }
    readonly result: LogLines
  }
  readonly 'gateway.restart': { readonly params: Record<string, never>; readonly result: GatewayStatus }
}

const ACCOUNTS: Schema<ProviderAccounts> = s.looseObject({
  accounts: s.array(
    s.looseObject({
      id: s.string(),
      name: s.string(),
      flow: s.literal('pkce', 'device_code', 'external'),
      logged_in: s.boolean,
      free_tier: s.boolean,
      disconnectable: s.boolean,
      disconnect_command: s.nullable(s.string()),
      disconnect_hint: s.nullable(s.string()),
      cli_command: s.string(),
      docs_url: s.nullable(s.string()),
    }),
  ),
})

const count = s.number({ int: true })

/** The wire's own `GatewayStatus`, decoded by the wire's validator. */
const GATEWAY: Schema<GatewayStatus> = {
  node: { type: 'none' },
  parse: input => {
    try {
      return { ok: true, value: decode('GatewayStatus', input) }
    } catch (error) {
      if (error instanceof ShapeError) return { ok: false, error: error.message }
      throw error
    }
  },
}

/** Each verb's reply, parsed once where it arrives. */
const REPLIES: { readonly [V in OwedVerb]: Schema<OwedShapes[V]['result']> } = {
  'providers.accounts': ACCOUNTS,
  'providers.disconnect': ACCOUNTS,
  'endpoints.probe': s.looseObject({ models: s.array(s.string()) }),
  'usage.summary': s.looseObject({
    sessions: count,
    api_calls: count,
    input_tokens: count,
    output_tokens: count,
  }),
  'logs.read': s.looseObject({ lines: s.array(s.string()) }),
  'gateway.restart': GATEWAY,
}

export type Owed<T> =
  | { readonly kind: 'loading' }
  | { readonly kind: 'answered'; readonly value: T }
  /** The backend does not answer the verb yet. */
  | { readonly kind: 'waiting' }
  | { readonly kind: 'failed'; readonly message: string }

/** Check one reply against its verb's shape: the boundary where owed JSON becomes a type. */
const settle = <V extends OwedVerb>(verb: V, reply: OwedReply): Owed<OwedShapes[V]['result']> => {
  switch (reply.kind) {
    case 'missing':
      return { kind: 'waiting' }
    case 'failed':
      return reply
    case 'answered': {
      const schema: Schema<OwedShapes[V]['result']> = REPLIES[verb]
      const parsed = schema.parse(reply.value, verb)
      return parsed.ok ? { kind: 'answered', value: parsed.value } : { kind: 'failed', message: parsed.error }
    }
    default: {
      const exhaustive: never = reply
      return exhaustive
    }
  }
}

/** Call an owed verb on `profile`'s server (null: the window's) and check the reply. */
export const callOwed = async <V extends OwedVerb>(
  backends: Pick<Backends, 'owed'>,
  args: { readonly verb: V; readonly profile: string | null; readonly params: OwedShapes[V]['params'] },
): Promise<Owed<OwedShapes[V]['result']>> => {
  const call = await backends.owed(args.profile)
  return settle(args.verb, await call(args.verb, args.params))
}

/** Read an owed verb once per change of `key` (profile, params) and on `reload`; latest wins. */
export const useOwed = <V extends OwedVerb>(
  verb: V,
  profile: string | null,
  params: OwedShapes[V]['params'],
  key = '',
): { readonly state: Owed<OwedShapes[V]['result']>; readonly reload: () => void } => {
  const { backends } = useServices()
  const [state, setState] = useState<Owed<OwedShapes[V]['result']>>({ kind: 'loading' })
  const [nonce, setNonce] = useState(0)
  // `key` stands for `params`: a new object each render must not read again.
  const latest = useRef(params)
  latest.current = params
  useEffect(() => {
    let live = true
    void callOwed(backends, { verb, profile, params: latest.current }).then(next => live && setState(next))
    return () => {
      live = false
    }
  }, [backends, verb, profile, key, nonce])
  return { state, reload: () => setNonce(n => n + 1) }
}
