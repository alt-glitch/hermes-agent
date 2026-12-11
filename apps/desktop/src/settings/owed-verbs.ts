/**
 * The settings pages' owed verbs (`app/owed.ts`): each agreed reply shape, checked once with the
 * wire's own validator, and a hook that reads one per page view. `waiting` means this backend has
 * no such verb yet: the page draws main's disabled state and names the verb it waits on.
 */

import { check, type GatewayStatus, type Shape } from '@hermes/wire'
import { useEffect, useState } from 'react'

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

const str: Shape = { t: 'str' }
const int: Shape = { t: 'int' }
const bool: Shape = { t: 'bool' }
const nullable = (shape: Shape): Shape => ({ t: 'union', of: [shape, { t: 'null' }] })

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

const ACCOUNTS: Shape = {
  t: 'obj',
  fields: [
    [
      'accounts',
      {
        t: 'arr',
        of: {
          t: 'obj',
          fields: [
            ['id', str, true],
            ['name', str, true],
            ['flow', { t: 'lit', v: ['pkce', 'device_code', 'external'] }, true],
            ['logged_in', bool, true],
            ['free_tier', bool, true],
            ['disconnectable', bool, true],
            ['disconnect_command', nullable(str), true],
            ['disconnect_hint', nullable(str), true],
            ['cli_command', str, true],
            ['docs_url', nullable(str), true],
          ],
        },
      },
      true,
    ],
  ],
}

const SHAPES: { readonly [V in OwedVerb]: Shape } = {
  'providers.accounts': ACCOUNTS,
  'providers.disconnect': ACCOUNTS,
  'endpoints.probe': { t: 'obj', fields: [['models', { t: 'arr', of: str }, true]] },
  'usage.summary': {
    t: 'obj',
    fields: [
      ['sessions', int, true],
      ['api_calls', int, true],
      ['input_tokens', int, true],
      ['output_tokens', int, true],
    ],
  },
  'logs.read': { t: 'obj', fields: [['lines', { t: 'arr', of: str }, true]] },
  'gateway.restart': { t: 'ref', name: 'GatewayStatus' },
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
      const value: unknown = reply.value
      try {
        check(SHAPES[verb], value)
      } catch (error) {
        return { kind: 'failed', message: error instanceof Error ? error.message : String(error) }
      }
      return { kind: 'answered', value: value as OwedShapes[V]['result'] }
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
  useEffect(() => {
    let live = true
    void callOwed(backends, { verb, profile, params }).then(next => live && setState(next))
    return () => {
      live = false
    }
    // `key` stands for `params`; a new object each render must not re-read.
    // oxlint-disable-next-line react-hooks/exhaustive-deps
  }, [backends, verb, profile, key, nonce])
  return { state, reload: () => setNonce(n => n + 1) }
}
