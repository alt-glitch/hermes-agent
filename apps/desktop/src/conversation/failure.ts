/**
 * A failed turn's card: which layer failed, which code, whether a plain Retry can help, and the one
 * action (plus at most one second option) that fixes it. main splits this between its server
 * (`agent/error_surface.py` builds `{layer, code, retryable}` from the classifier's verdict) and its
 * window (`lib/error-surface.ts`: copy keys, actions, severity). The rewrite's wire sends the
 * verdict as a typed value (`turn.finished.failure`), so the window derives the same descriptor from
 * it with main's own tables and then picks words and actions with main's rules.
 */

import type { TurnError } from '@hermes/wire'

export type FailureLayer =
  | 'provider'
  | 'endpoint'
  | 'streaming'
  | 'auth'
  | 'billing'
  | 'gateway'
  | 'runtime'
  | 'disk'

export interface FailureSurface {
  readonly layer: FailureLayer
  /** main's failure code (a FailoverReason, or a site code: `disk_full`, `stream_drop`). */
  readonly code: string
  /** False when retrying unchanged reproduces the same failure. */
  readonly retryable: boolean
  readonly provider: string
  readonly model: string
  /** Auth layer: how the failing provider is credentialed (a sign-in, or a key to replace). */
  readonly authKind?: 'api_key' | 'oauth'
  /** Epoch seconds the provider said its limit lifts (`Retry-After`). */
  readonly resetsAt?: number
  /** The server's own sentence for a refusal before the turn ran: the card's body. */
  readonly message?: string
}

// agent/error_surface.py `_REASON_TO_LAYER`: unlisted reasons are the provider's.
const REASON_TO_LAYER: Readonly<Record<string, FailureLayer>> = {
  auth: 'auth',
  auth_permanent: 'auth',
  billing: 'billing',
  billing_unverified: 'billing',
  loop_error: 'gateway',
  interpreter_shutdown: 'gateway',
  session_busy: 'gateway',
  gateway_connection: 'gateway',
  host_error: 'gateway',
  workspace_unavailable: 'gateway',
  launch_credentials_unavailable: 'gateway',
  local_runtime_unavailable: 'endpoint',
  truncated: 'provider',
  empty_response: 'provider',
  invalid_response: 'provider',
  context_overflow: 'provider',
}

// Failures between Hermes and the base URL: on a custom or local endpoint they are the endpoint's.
const TRANSPORT_REASONS: ReadonlySet<string> = new Set(['timeout', 'ssl_cert_verification'])

// `_NON_RETRYABLE_REASONS`: deterministic for the request, a bare Retry repeats the failure.
const NON_RETRYABLE: ReadonlySet<string> = new Set([
  'auth',
  'auth_permanent',
  'billing',
  'billing_unverified',
  'content_policy_blocked',
  'provider_policy_blocked',
  'data_policy_denied',
  'model_not_found',
  'format_error',
  'ssl_cert_verification',
  'context_overflow',
  'interpreter_shutdown',
  'upstream_blocked',
  'region_blocked',
  'guardrail_blocked',
  'reasoning_configuration',
])

const CUSTOM_ENDPOINTS: ReadonlySet<string> = new Set([
  'custom',
  'local',
  'llama.cpp',
  'llamacpp',
  'ollama',
  'lmstudio',
  'vllm',
])

const isCustomEndpoint = (provider: string): boolean => {
  const p = provider.trim().toLowerCase()
  return CUSTOM_ENDPOINTS.has(p) || p.startsWith('custom:')
}

const STREAM_DROP = [
  'stream connection',
  'peer closed connection',
  'incomplete chunked read',
  'connection broken',
  'stream ended prematurely',
  'sse',
  'mid-stream',
]

const looksLikeStreamDrop = (text: string): boolean => {
  const lower = text.toLowerCase()
  return STREAM_DROP.some(fragment => lower.includes(fragment))
}

// storage_errors.is_disk_full_error's markers: the fix is free space, whatever layer reported it.
const DISK_FULL_MARKERS = [
  'no space left on device',
  'not enough space',
  'database or disk is full',
  'disk full',
  'full disk',
  'enospc',
  'disk quota exceeded',
]

const diskFull = (text: string): boolean => {
  const lower = text.toLowerCase()
  return DISK_FULL_MARKERS.some(marker => lower.includes(marker))
}

// OAuth-only providers are fixed by signing in again, never by pasting a key (main's client
// fallback when the server named no credential kind: `resolveAuthErrorSurface`).
// main's provider catalog: the providers on the Accounts tab (`auth_kind`).
const OAUTH_ONLY: ReadonlySet<string> = new Set([
  'minimax-oauth',
  'nous',
  'openai-codex',
  'qwen-oauth',
  'xai-oauth',
])

const resultLayer = (reason: string, text: string, provider: string): FailureLayer =>
  REASON_TO_LAYER[reason] ??
  (TRANSPORT_REASONS.has(reason) && isCustomEndpoint(provider)
    ? 'endpoint'
    : looksLikeStreamDrop(text)
      ? 'streaming'
      : 'provider')

/** The descriptor main's server would send for this failure; `finishedAt` in epoch seconds. */
export const surfaceOf = (failure: TurnError, error: string | null, finishedAt: number): FailureSurface => {
  // main reads the error's own text (the provider's words) and what the turn told the person.
  const said = error === null ? failure.message : `${failure.message}\n${error}`
  const identity =
    failure.kind === 'model'
      ? { provider: failure.provider, model: failure.model }
      : { provider: '', model: '' }
  if (diskFull(said)) return { layer: 'disk', code: 'disk_full', retryable: false, ...identity }
  switch (failure.kind) {
    case 'model': {
      const { reason, provider } = failure
      const layer = resultLayer(reason, said, provider)
      return {
        layer,
        code: reason,
        retryable: !NON_RETRYABLE.has(reason),
        ...identity,
        ...(layer === 'auth' && {
          authKind: OAUTH_ONLY.has(provider.trim().toLowerCase()) ? ('oauth' as const) : ('api_key' as const),
        }),
        ...(failure.retry_after !== null && { resetsAt: finishedAt + failure.retry_after }),
      }
    }
    case 'input':
      // A refusal before the turn ran: its own sentence says what to do (main's pre-turn refusals).
      return {
        layer: 'gateway',
        code: 'input_unavailable',
        retryable: false,
        ...identity,
        message: failure.message,
      }
    case 'crashed':
      // Not a provider's verdict: main's gateway layer for an exception outside the API call.
      return { layer: 'gateway', code: 'unknown', retryable: true, ...identity }
  }
}

/**
 * A reply cut at the model's output cap ends `truncated`, not `failed`: main stamps it
 * `failure_reason="truncated"` (provider layer, retryable) and draws it as this card, with Continue.
 */
export const CUT_REPLY: FailureSurface = {
  layer: 'provider',
  code: 'truncated',
  retryable: true,
  provider: '',
  model: '',
}

/** Codes with words of their own in the catalog (`assistant.thread.errorCodes`). */
export const ERROR_CODE_KEYS = [
  'auth',
  'auth_permanent',
  'billing',
  'rate_limit',
  'upstream_rate_limit',
  'overloaded',
  'server_error',
  'timeout',
  'stream_drop',
  'no_reply',
  'upstream_blocked',
  'ssl_cert_verification',
  'context_overflow',
  'payload_too_large',
  'model_not_found',
  'provider_policy_blocked',
  'data_policy_denied',
  'content_policy_blocked',
  'format_error',
  'truncated',
  'invalid_response',
  'empty_response',
  'loop_error',
  'SESSION_OWNER_BUSY',
  'cron_session_read_only',
  'session_read_only',
  'workspace_unavailable',
  'launch_credentials_unavailable',
  'local_runtime_unavailable',
  'SESSION_OWNER_UNCONFIRMED',
  'agent_init_failed',
  'SESSION_NOT_OWNED',
  'disk_full',
] as const

export type ErrorCodeKey = (typeof ERROR_CODE_KEYS)[number]

const isCodeKey = (code: string): code is ErrorCodeKey =>
  (ERROR_CODE_KEYS as readonly string[]).includes(code)

export type CardKey = { readonly code: ErrorCodeKey } | { readonly layer: FailureLayer | 'generic' }

/** Which copy the card reads: the code's, else the layer's, else `generic` (main's `errorCardKey`). */
export const cardKey = (surface: FailureSurface | null): CardKey => {
  if (surface === null) return { layer: 'generic' }
  // A custom or local server's timeout or TLS failure reads as "Can't reach your model server".
  if (
    surface.layer === 'endpoint' &&
    (surface.code === 'timeout' || surface.code === 'ssl_cert_verification')
  )
    return { layer: 'endpoint' }
  return isCodeKey(surface.code) ? { code: surface.code } : { layer: surface.layer }
}

export type FailureAction =
  | 'retry'
  | 'retry_at_reset'
  | 'update_api_key'
  | 'sign_in_again'
  | 'switch_provider'
  | 'choose_model'
  | 'compress'
  | 'start_new_session'
  | 'edit_message'
  | 'open_hermes_folder'
  | 'continue'
  | 'open_provider_settings'
  | 'open_setup_guide_tls'
  | 'open_setup_guide_local'
  | 'open_model_settings'
  | 'open_billing'

export interface FailureActions {
  readonly primary: FailureAction | null
  readonly secondary?: FailureAction
}

export const SETUP_GUIDE_URLS = {
  tls: 'https://hermes-agent.nousresearch.com/docs/user-guide/security#tls-certificate-trust',
  local: 'https://hermes-agent.nousresearch.com/docs/user-guide/local-models#using-your-own-llama-server',
} as const

const PROVIDER_SETTINGS_URLS: Readonly<Record<string, string>> = {
  openrouter: 'https://openrouter.ai/settings/privacy',
  nous: 'https://portal.nousresearch.com',
}

/** The provider's own privacy/data-policy page, when Hermes knows one. */
export const providerSettingsUrl = (surface: FailureSurface | null): string | undefined =>
  PROVIDER_SETTINGS_URLS[(surface?.provider ?? '').toLowerCase()]

// One main action and at most one second option per code (main's CODE_ACTIONS).
const CODE_ACTIONS: Partial<Record<ErrorCodeKey, FailureActions>> = {
  billing: { primary: 'open_billing', secondary: 'switch_provider' },
  content_policy_blocked: { primary: 'edit_message' },
  context_overflow: { primary: 'compress', secondary: 'start_new_session' },
  data_policy_denied: { primary: 'choose_model', secondary: 'start_new_session' },
  disk_full: { primary: 'open_hermes_folder', secondary: 'retry' },
  format_error: { primary: 'switch_provider', secondary: 'start_new_session' },
  model_not_found: { primary: 'choose_model' },
  payload_too_large: { primary: 'compress', secondary: 'start_new_session' },
  provider_policy_blocked: { primary: 'open_provider_settings', secondary: 'choose_model' },
  SESSION_NOT_OWNED: { primary: 'start_new_session' },
  ssl_cert_verification: { primary: 'open_setup_guide_tls' },
  truncated: { primary: 'continue' },
  upstream_blocked: { primary: 'switch_provider' },
  agent_init_failed: { primary: 'retry', secondary: 'open_model_settings' },
  SESSION_OWNER_BUSY: { primary: 'retry' },
  SESSION_OWNER_UNCONFIRMED: { primary: null },
  cron_session_read_only: { primary: 'start_new_session' },
  session_read_only: { primary: 'start_new_session' },
  workspace_unavailable: { primary: 'retry', secondary: 'start_new_session' },
  launch_credentials_unavailable: { primary: 'start_new_session' },
  loop_error: { primary: 'retry', secondary: 'start_new_session' },
}

// Browsers fire a longer timer at once: a reset that far out gets no scheduled retry.
const MAX_TIMER_DELAY_MS = 2 ** 31 - 1

/** Milliseconds until a scheduled retry may fire; null when the reset passed or is too far off. */
export const scheduledRetryDelayMs = (resetsAt: number | undefined, now: number): number | null => {
  if (resetsAt === undefined || !Number.isFinite(resetsAt)) return null
  const delay = resetsAt * 1000 - now
  return delay > 0 && delay <= MAX_TIMER_DELAY_MS ? delay : null
}

// Layers where another provider can be the fix.
const SWITCH_PROVIDER_LAYERS: ReadonlySet<FailureLayer> = new Set(['auth', 'billing', 'endpoint', 'provider'])

/** The card's actions (main's `errorCardActions`); `now` in epoch milliseconds. */
export const cardActions = (surface: FailureSurface | null, now: number): FailureActions => {
  if (surface === null) return { primary: 'retry' }
  // Fixing the credential changes the outcome, so Retry stays as the follow-up click.
  if (surface.layer === 'auth')
    return {
      primary: surface.authKind === 'oauth' && surface.provider ? 'sign_in_again' : 'update_api_key',
      secondary: 'retry',
    }
  const key = cardKey(surface)
  if (surface.code === 'local_runtime_unavailable')
    return surface.retryable
      ? { primary: 'retry', secondary: 'switch_provider' }
      : { primary: 'switch_provider' }
  if ('layer' in key && key.layer === 'endpoint')
    return surface.code === 'timeout'
      ? { primary: 'retry', secondary: 'open_setup_guide_local' }
      : { primary: 'open_setup_guide_local' }
  if (surface.code === 'provider_policy_blocked' && providerSettingsUrl(surface) === undefined)
    return { primary: 'choose_model' }
  const byCode = 'code' in key ? CODE_ACTIONS[key.code] : undefined
  if (byCode !== undefined) return byCode
  if (
    (surface.code === 'rate_limit' || surface.code === 'upstream_rate_limit') &&
    scheduledRetryDelayMs(surface.resetsAt, now) !== null
  )
    return { primary: 'retry_at_reset', secondary: 'retry' }
  if (surface.retryable) return { primary: 'retry' }
  return { primary: SWITCH_PROVIDER_LAYERS.has(surface.layer) ? 'switch_provider' : null }
}

const DEGRADED: ReadonlySet<FailureAction> = new Set(['retry', 'retry_at_reset', 'continue'])

/**
 * blocking: the person cannot keep chatting until they act (rust tint); degraded: a retry or a
 * continue is enough (muted icon, dismissible). Main's `errorCardSeverity`.
 */
export const cardSeverity = (surface: FailureSurface | null, now: number): 'blocking' | 'degraded' => {
  if (surface?.code === 'agent_init_failed') return 'blocking'
  const { primary } = cardActions(surface, now)
  return primary !== null && DEGRADED.has(primary) ? 'degraded' : 'blocking'
}

/** The model's name for copy, without its vendor prefix ("anthropic/claude-x" -> "claude-x"). */
export const modelForCopy = (surface: FailureSurface | null): string => {
  const model = surface?.model.trim() ?? ''
  return model.includes('/') ? model.slice(model.lastIndexOf('/') + 1) : model
}

/** "HH:mm" of a reset moment, on this computer's clock. */
export const resetClock = (resetsAt: number): string => {
  const at = new Date(resetsAt * 1000)
  return `${String(at.getHours()).padStart(2, '0')}:${String(at.getMinutes()).padStart(2, '0')}`
}

/** The plain-text details "Copy details" puts on the clipboard (main's `formatErrorDiagnostics`). */
export const diagnostics = (input: {
  readonly errorText: string
  readonly failedAt: number | null
  readonly surface: FailureSurface | null
  readonly appVersion?: string
}): string =>
  [
    '── Hermes error details ──',
    input.failedAt === null ? null : `time: ${new Date(input.failedAt * 1000).toISOString()}`,
    input.surface ? `layer: ${input.surface.layer}` : null,
    input.surface ? `code: ${input.surface.code}` : null,
    input.surface ? `retryable: ${input.surface.retryable}` : null,
    input.surface?.resetsAt === undefined
      ? null
      : `resets_at: ${new Date(input.surface.resetsAt * 1000).toISOString()}`,
    input.surface?.provider ? `provider: ${input.surface.provider}` : null,
    input.surface?.model ? `model: ${input.surface.model}` : null,
    input.appVersion ? `app: ${input.appVersion}` : null,
    `error: ${input.errorText}`,
  ]
    .filter((line): line is string => line !== null)
    .join('\n')
