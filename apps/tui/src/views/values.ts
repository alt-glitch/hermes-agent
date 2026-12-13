/**
 * The things a user sees, as the wire carries them (`@hermes/wire`, generated from the core's one
 * declaration: `notes/plans/product.md` §Catalogue). The views render these and nothing else; this
 * module adds no field. What is not on the wire yet (the session switcher's row until it moves onto
 * `sessions.query`) is declared below and goes when its value lands. Times are Unix seconds.
 */

export type {
  Child,
  ChildState,
  Delegation,
  LostCause,
  Process,
  ProcessState,
  StopSource,
  ToolEnd,
  TurnOutcome,
  WithdrawReason,
} from '@hermes/wire'
import type { ToolEnd } from '@hermes/wire'

/**
 * A tool call as a reader sees it, derived from the wire's values (not a wire value): running since
 * the server said it started; waiting on an approval card that names it (`ApprovalPrompt.call`);
 * or ended (`tool.finished.end`, or a stored row's `is_error` when the end was not seen), with how
 * long it ran when the server measured it.
 */
export type CallView =
  | { readonly kind: 'running'; readonly seconds: number | null; readonly progress: string }
  | { readonly kind: 'waiting' }
  | { readonly kind: 'ended'; readonly end: ToolEnd; readonly seconds: number | null }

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
