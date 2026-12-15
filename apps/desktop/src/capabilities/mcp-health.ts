/**
 * Background MCP health (main's `store/mcp-health.ts`). When the backend connects, and every 30
 * minutes after, read the focused agent's MCP runtime state and nudge the person when a server
 * needs signing in again or a REMOTE server is failing: on the transition, then at most once a
 * day while it stays broken, with a way to the server and a Disable button.
 *
 * The sweep never connects to anything: it reads `mcp.status`, what the agent's own conversations
 * saw. A probe of its own raced start-up connects into false failures (main #133155), evicted
 * single-session servers (#89576) and could open a sign-in tab nobody asked for (#142406).
 *
 * Local servers (a command, or a loopback URL) never nag: they are usually an app that comes and
 * goes (an editor's built-in server answers only while the editor runs). Their state stays on the
 * Connections page.
 */

import type { McpServerStatus, WireClient } from '@hermes/wire'

import type { KeyValue } from '../core/kv'
import type { ReadStore, Unsubscribe } from '../core/store'
import type { Translator } from '../i18n/load'
import { reportFailure, type Toasts } from '../notify/toasts'

/** `offline`: a local server that is not answering; it never notifies. */
export type McpHealth = 'error' | 'needs-auth' | 'offline' | 'ok'

// Constants, not settings: a sweep is one cached-state read and a toast is transition-gated.
export const CHECK_INTERVAL_MS = 30 * 60_000
export const SNOOZE_MS = 24 * 60 * 60 * 1000
/** main's key, so a snooze set there still applies. */
export const SNOOZE_KEY_PREFIX = 'hermes:mcp-health-snooze-until:'

/**
 * Nudge on a transition into a bad state, never for ok. With no previous state (the first sweep
 * after a restart) only an absent or elapsed snooze lets it through, so an expired sign-in found
 * at launch still shows without repeating after a reload. A server that STAYS broken is nudged
 * again once its day-long snooze lapses.
 */
export const shouldNotify = (
  previous: McpHealth | null,
  next: McpHealth,
  snoozedUntil: number,
  now: number,
): boolean => {
  if (next !== 'error' && next !== 'needs-auth') return false
  if (previous === null) return now >= snoozedUntil
  return previous !== next || now >= snoozedUntil
}

/** Only a FAILED connect is unhealthy: connecting, lazy and untried servers have nothing to say yet. */
export const healthOf = (row: McpServerStatus): McpHealth =>
  row.needs_auth ? 'needs-auth' : row.status !== 'failed' ? 'ok' : row.local ? 'offline' : 'error'

export interface McpHealthDeps {
  /** `local`, or the remote connection's id: one backend's broken server never mutes another's. */
  readonly connection: string
  readonly connected: ReadStore<boolean>
  /** The agent the window is focused on. */
  readonly profile: ReadStore<string>
  readonly client: (profile: string) => Promise<WireClient>
  readonly kv: KeyValue
  readonly toasts: Toasts
  /** The current language's messages (a toast speaks the language the window shows now). */
  readonly t: ReadStore<Translator>
  readonly now: () => number
  readonly every: (ms: number, run: () => void) => Unsubscribe
  /** Show the server on the Connections page. */
  readonly open: (profile: string, server: string) => void
}

/** Start the sweep; the returned function stops it. */
export const watchMcpHealth = (deps: McpHealthDeps): Unsubscribe => {
  const { kv, toasts } = deps
  const say: Translator['t'] = (key, args) => deps.t.get().t(key, args)
  // Last-known health per (source, server): the transition memory.
  const last = new Map<string, McpHealth>()
  // Bumped on a profile switch or disconnect: a slow sweep for the old agent records nothing.
  let epoch = 0
  let running: Promise<void> | null = null
  let queued = false
  let stopTimer: Unsubscribe | null = null

  const source = (profile: string) =>
    deps.connection === 'local' ? profile : `${deps.connection}::${profile}`
  const snoozedUntil = (key: string) => {
    const until = Number(kv.get(SNOOZE_KEY_PREFIX + key) ?? 0)
    return Number.isFinite(until) ? until : 0
  }

  const disable = async (profile: string, key: string, name: string) => {
    try {
      const client = await deps.client(profile)
      const { revision } = await client.call('mcp.list')
      await client.call('mcp.enable', { name, revision, enabled: false })
      last.delete(key)
      toasts.show({ kind: 'success', message: say('notifications.mcp.disabledMessage', { name }) })
    } catch (error) {
      reportFailure(toasts, say('notifications.mcp.disableFailed', { name }))(error)
    }
  }

  const record = (profile: string, name: string, health: McpHealth) => {
    const key = `${source(profile)}::${name}`
    const previous = last.get(key) ?? null
    last.set(key, health)
    const now = deps.now()
    if (!shouldNotify(previous, health, snoozedUntil(key), now)) return
    kv.set(SNOOZE_KEY_PREFIX + key, String(now + SNOOZE_MS))
    const signIn = health === 'needs-auth'
    toasts.show({
      id: `mcp-health-${key}`,
      kind: 'warning',
      title: say(signIn ? 'notifications.mcp.needsAuthTitle' : 'notifications.mcp.errorTitle'),
      message: say(signIn ? 'notifications.mcp.needsAuthMessage' : 'notifications.mcp.errorMessage', {
        name,
      }),
      action: {
        label: say(signIn ? 'notifications.mcp.signIn' : 'notifications.mcp.view'),
        run: () => deps.open(profile, name),
      },
      secondary: { label: say('notifications.mcp.disable'), run: () => void disable(profile, key, name) },
    })
  }

  const sweep = async () => {
    const started = epoch
    const profile = deps.profile.get()
    let rows: readonly McpServerStatus[]
    try {
      // One source for both: the status row is only judged for a server this agent's config has on.
      const client = await deps.client(profile)
      const [listing, status] = await Promise.all([client.call('mcp.list'), client.call('mcp.status')])
      const on = new Set(listing.servers.filter(server => server.enabled).map(server => server.name))
      rows = status.servers.filter(row => row.source === 'config' && on.has(row.name))
    } catch {
      return // unreachable or mid-restart, or a backend without the method: the next tick tries again
    }
    if (started !== epoch || !deps.connected.get()) return
    for (const row of rows) record(profile, row.name, healthOf(row))
  }

  const queue = () => {
    if (running) {
      queued = true
      return
    }
    const settle = () => {
      running = null
      if (queued) {
        queued = false
        queue()
      }
    }
    running = sweep().then(settle, settle)
  }
  const arm = () => {
    if (stopTimer) return
    queue()
    stopTimer = deps.every(CHECK_INTERVAL_MS, queue)
  }
  const disarm = () => {
    queued = false
    stopTimer?.()
    stopTimer = null
  }
  const rearm = () => {
    epoch += 1
    disarm()
    if (deps.connected.get()) arm()
  }

  if (deps.connected.get()) arm()
  const offConnected = deps.connected.subscribe(() => (deps.connected.get() ? arm() : rearm()))
  let focused = deps.profile.get()
  const offProfile = deps.profile.subscribe(() => {
    if (deps.profile.get() === focused) return
    focused = deps.profile.get()
    rearm()
  })
  return () => {
    epoch += 1
    disarm()
    offConnected()
    offProfile()
  }
}
