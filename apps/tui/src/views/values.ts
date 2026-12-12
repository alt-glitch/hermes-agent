/** Gallery examples for pending tool states and errors. */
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
