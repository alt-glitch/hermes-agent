/** One stable wire client per profile, all on the window's gateway. A reconnect
 * keeps this client's cursors. A machine switch starts a fresh set of clients. */
import { WireClient, type DesktopEndpoint, type Transport } from '@hermes/wire'
import { createStore, type ReadStore } from '../core/store'
import type { TerminalOwner } from '@hermes/desktop-ipc'

type WindowTarget = Omit<TerminalOwner, 'profile'>

/** Null opens the window's default profile. Recycle requests a server restart,
 * retry clears a previous dial failure without replacing a healthy server. */
export type Dial = (
  profile: string | null,
  options?: { readonly recycle: boolean; readonly retry?: boolean },
) => Promise<{
  readonly profile: string
  readonly transport: Transport
  readonly screenSecure?: boolean
  readonly connection?: string
  readonly terminal?: WindowTarget
}>

/** A reconnect can reuse a WireClient. Its old status and private preview must expire. */
type ScreenAttachment = { readonly client: WireClient; readonly sequence: number }

/** Persists across socket reconnects, never across profile replacement.
 * A passive profile has a lifetime even without a gateway connection. */
export interface ProfileLifetime {
  readonly generation: number
  readonly signal: AbortSignal
}

export interface Backends {
  readonly terminal?: WindowTarget
  readonly connection: string
  /** Whether this window's primary profile has an attached gateway. */
  readonly connected: ReadStore<boolean>
  /** Observe the owning gateway without dialing it. */
  attached(profile: string): ReadStore<boolean>
  lifetime(profile: string): ProfileLifetime
  readonly home: () => string
  client(profile?: string | null): Promise<WireClient>
  /** A retired peer cannot be reattached, even if its name is reused. */
  retire(profile: string): void
  screenAllowed(client: WireClient): boolean
  /** Inspect only a secure session already attached by this window. Never dial. */
  screenAttachment(profile: string): ScreenAttachment | undefined
  reconnect(profile: string): Promise<void>
  restart(profile: string): Promise<void>
}

export const APP_CLIENT = 'desktop'

/** Private frames and input require TLS or the loopback hop of a local or
 * forwarded gateway. The gateway still authorizes the socket and profile. */
export const secureScreenSocket = (address: string): boolean => {
  const url = URL.parse(address)
  return (
    url?.protocol === 'wss:' ||
    (url?.protocol === 'ws:' && ['127.0.0.1', '[::1]', 'localhost'].includes(url.hostname))
  )
}

export const createBackends = async (
  dial: Dial,
  version: string,
  desktop?: (profile: string) => DesktopEndpoint,
): Promise<Backends> => {
  const first = await dial(null)
  const connection = first.connection ?? 'local'
  let generation = 0
  const link = () => {
    const controller = new AbortController()
    const lifetime = { generation: ++generation, signal: controller.signal }
    return { online: createStore(false), lifetime, retire: () => controller.abort() }
  }
  const primary = link()
  const connected = primary.online
  const screenClients = new Map<string, ScreenAttachment>()
  let sequence = 0
  const links = new Map([[first.profile, primary]])
  const connectionFor = (profile: string) => {
    let peer = links.get(profile)
    if (!peer) {
      peer = link()
      links.set(profile, peer)
    }
    return peer
  }
  const attached = (profile: string) => connectionFor(profile).online

  const open = async (profile: string | null, signal: AbortSignal) => {
    const online = profile === null ? connected : attached(profile)
    const endpoint = profile === null ? first : await dial(profile, { recycle: false, retry: true })
    const revoke = () => {
      const key = profile ?? endpoint.profile
      if (screenClients.get(key)?.client === client) screenClients.delete(key)
    }
    let lost = false
    const accept = async (next: typeof first, expected: string) => {
      if (signal.aborted || (next.connection ?? 'local') !== connection) {
        next.transport.close()
        throw new Error('The active gateway has changed.')
      }
      revoke()
      online.set(false)
      lost = false
      const hello = await client.attach(next.transport, expected)
      // A transport can disappear between the hello response and subscription recovery.
      if (lost || signal.aborted) throw new Error('The gateway disconnected during startup.')
      if (next.screenSecure) screenClients.set(hello.profile, { client, sequence: ++sequence })
      online.set(true)
      return hello
    }
    let timer: ReturnType<typeof setTimeout> | undefined
    let pending: Promise<void> | null = null
    // A dropped remote socket may leave /health green. Re-open the transport
    // without replaying a failed request or disturbing another profile.
    const retry = (delay: number) => {
      if (signal.aborted || connection === 'local' || timer !== undefined || delay > 16_000) return
      timer = setTimeout(() => {
        timer = undefined
        void attach(false, delay * 2).catch(() => undefined)
      }, delay)
    }
    const client = new WireClient({
      client: APP_CLIENT,
      ...(desktop && connection === 'local' ? { desktop: desktop(endpoint.profile) } : {}),
      version,
      onDisconnect: () => {
        lost = true
        revoke()
        if (online.get() && pending === null) retry(500)
        online.set(false)
      },
    })
    signal.addEventListener('abort', () => {
      clearTimeout(timer)
      revoke()
      online.set(false)
      client.detach('Profile retired.')
    })
    const owner = await accept(endpoint, profile ?? endpoint.profile)
    const attach = (recycle: boolean, delay = 500): Promise<void> => {
      if (signal.aborted) return Promise.reject(new Error('Profile retired.'))
      if (pending) return pending
      clearTimeout(timer)
      timer = undefined
      pending = dial(owner.profile, { recycle, retry: true })
        .then(async next => {
          // A different gateway cannot replace a still healthy socket.
          await accept(next, owner.profile)
          return undefined
        })
        .finally(() => {
          pending = null
          // A manual attempt supersedes any pending timer. If it failed
          // while offline, keep the automatic recovery path alive.
          if (!online.get()) retry(delay)
        })
      return pending
    }
    return { profile: owner.profile, client, attach }
  }
  const start = (profile: string | null) => {
    const controller = new AbortController()
    return { controller, ready: open(profile, controller.signal) }
  }
  const initial = start(null)
  const home = (await initial.ready).profile
  const servers = new Map([[home, initial]])
  const server = (profile: string | null | undefined) => {
    const key = profile ?? home
    const existing = servers.get(key)
    if (existing) return existing.ready
    const opened = start(key)
    servers.set(key, opened)
    opened.ready.catch(() => {
      if (servers.get(key) === opened) servers.delete(key)
    })
    return opened.ready
  }
  return {
    connection,
    ...(first.terminal ? { terminal: first.terminal } : {}),
    connected,
    attached,
    lifetime: profile => connectionFor(profile).lifetime,
    home: () => home,
    retire: profile => {
      if (profile === home) return
      const peer = servers.get(profile)
      servers.delete(profile)
      const previous = links.get(profile)
      links.delete(profile)
      previous?.retire()
      peer?.controller.abort()
    },
    client: async profile => (await server(profile)).client,
    screenAllowed: client => !!client.hello && screenClients.get(client.hello.profile)?.client === client,
    screenAttachment: profile => screenClients.get(profile),
    reconnect: async profile => (await server(profile)).attach(false),
    restart: async profile => (await server(profile)).attach(true),
  }
}
