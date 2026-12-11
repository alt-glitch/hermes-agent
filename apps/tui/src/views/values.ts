/**
 * The things a user sees, as the product catalogue declares them (`notes/plans/product.md`
 * §Catalogue: §1 conversation row and match, §2 turn error, §4 tool call, §5 background process,
 * §6 delegation, §8 notice). The views render these and nothing else; this module invents no field.
 * When the wire carries them (product's slices 2a, 2b and changes 4-8) these declarations are
 * replaced by imports from `@hermes/wire`, and every view keeps compiling or fails where a shape
 * moved. Times are Unix seconds.
 */

import type { Usage } from '@hermes/wire'

// ---- §5 background process -----------------------------------------------------------------------

export type StopSource = 'user' | 'model' | 'session_close' | 'shutdown'
export type LostCause = 'backend_gone' | 'owner_died' | 'unknown'
export type BackendName = 'local' | 'docker' | 'ssh' | 'modal' | 'daytona' | 'singularity' | 'vercel'

/** One closed union: each state carries only what is true in it. Terminal states end in `*` in §5. */
export type ProcessState =
  | { readonly kind: 'starting' }
  | { readonly kind: 'running'; readonly since: number }
  | { readonly kind: 'start_failed'; readonly error: string }
  | { readonly kind: 'exited'; readonly code: number; readonly at: number }
  | {
      readonly kind: 'signalled'
      readonly signal: string
      readonly at: number
      readonly stopped_by: StopSource | null
    }
  | { readonly kind: 'timed_out'; readonly limit_s: number; readonly at: number }
  | { readonly kind: 'lost'; readonly cause: LostCause; readonly at: number }

export interface OutputRef {
  readonly path: string
  readonly bytes_total: number
  /** The last characters of the output, redacted, cut at a line. */
  readonly tail: string
  readonly tail_cut: number
  readonly truncated: boolean
}

export interface WatchMatch {
  readonly pattern: string
  readonly line: string
  readonly at: number
  readonly n: number
}

export interface Process {
  readonly id: string
  readonly command: string
  readonly cwd: string
  readonly backend: BackendName
  readonly started_by: {
    readonly via: 'terminal' | 'execute_code' | 'delegate' | 'cron' | 'plugin'
    readonly call: string | null
  }
  readonly pty: boolean
  readonly state: ProcessState
  readonly started_at: number
  readonly output: OutputRef
}

// ---- §6 delegation ------------------------------------------------------------------------------

export type ToolActivity = { readonly tool: string; readonly preview: string }

export type ChildState =
  | { readonly kind: 'queued' }
  /** `since`: asked of product (plans/product.md, "From terminal"), for the elapsed time. */
  | { readonly kind: 'running'; readonly activity: ToolActivity | 'thinking' | null; readonly since: number }
  | { readonly kind: 'succeeded'; readonly summary: string; readonly artifacts: readonly string[] }
  | { readonly kind: 'failed'; readonly error: string }
  | { readonly kind: 'cancelled'; readonly by: StopSource }
  | { readonly kind: 'timed_out' }
  | { readonly kind: 'lost' }

export interface Child {
  readonly index: number
  readonly goal: string
  /** The child's own conversation (null until it starts). */
  readonly session: string | null
  readonly model: string
  readonly state: ChildState
  readonly usage: Usage | null
  readonly children_count: number
}

export interface Delegation {
  readonly id: string
  readonly parent: string
  readonly parent_call: string
  readonly mode: 'sync' | 'background'
  readonly children: readonly Child[]
}

// ---- §4 tool call -------------------------------------------------------------------------------

export type ToolCallState =
  | { readonly kind: 'pending' }
  | { readonly kind: 'awaiting_approval' }
  | { readonly kind: 'running'; readonly progress: string | null; readonly since: number }
  | { readonly kind: 'succeeded'; readonly duration_s: number }
  | { readonly kind: 'failed'; readonly error: string; readonly duration_s: number }
  | { readonly kind: 'denied'; readonly by: 'user' | 'policy' }
  | { readonly kind: 'interrupted' }

// ---- §2 turn error ------------------------------------------------------------------------------

/** `hermes.model.errors.Reason`, the kinds a surface acts on; any other is shown by its message. */
export type ErrorKind =
  | 'auth'
  | 'auth_permanent'
  | 'billing'
  | 'rate_limit'
  | 'overloaded'
  | 'timeout'
  | 'context_overflow'
  | 'model_not_found'
  | 'other'

export interface TurnError {
  readonly kind: ErrorKind
  readonly message: string
  readonly provider: string
  readonly retry_after: number | null
}

// ---- §1 conversation row and §1a match ----------------------------------------------------------

export interface Match {
  readonly message: string
  readonly role: 'user' | 'assistant' | 'tool'
  readonly at: number
  readonly snippet: string
  /** Highlighted spans as offsets into `snippet`, never markers in the text. */
  readonly ranges: readonly (readonly [number, number])[]
}

export interface ConversationRow {
  readonly root: string
  readonly tip: string
  readonly title: string | null
  readonly title_source: 'derived' | 'llm' | 'user'
  readonly source: string
  readonly profile: string
  readonly model: string
  readonly started_at: number
  readonly last_active_at: number
  readonly counts: {
    readonly messages: number
    readonly user_turns: number
    readonly tool_calls: number
    readonly segments: number
  }
  readonly cost_usd: number | null
  readonly pinned: boolean
  readonly parent: string | null
  readonly cwd: string | null
  /** First user text. */
  readonly preview: string
  readonly match: Match | null
  /** Asked of product (plans/product.md, "From terminal"): a turn is running in it now. */
  readonly live: boolean
}
