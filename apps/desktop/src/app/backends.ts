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
  readonly connection?: string
  readonly terminal?: WindowTarget
}>

export interface Backends {
  readonly terminal?: WindowTarget
  readonly connection: string
  /** Whether this window's primary profile has an attached gateway. */
  readonly connected: ReadStore<boolean>
  /** Observe the owning gateway without dialing it. */
  attached(profile: string): ReadStore<boolean>
  readonly home: () => string
  client(profile?: string | null): Promise<WireClient>
  reconnect(profile: string): Promise<void>
  restart(profile: string): Promise<void>
}

export const APP_CLIENT = 'desktop'

export const createBackends = async (
  dial: Dial,
  version: string,
  desktop?: (profile: string) => DesktopEndpoint,
): Promise<Backends> => {
  const first = await dial(null)
  const connection = first.connection ?? 'local'
  const connected = createStore(false)
  const links = new Map([[first.profile, connected]])
  const attached = (profile: string) => {
    let link = links.get(profile)
    if (!link) {
      link = createStore(false)
      links.set(profile, link)
    }
    return link
  }

  const open = async (profile: string | null) => {
    const online = profile === null ? connected : attached(profile)
    const endpoint = profile === null ? first : await dial(profile, { recycle: false, retry: true })
    const accept = (next: typeof first) => {
      if ((next.connection ?? 'local') !== connection) {
        next.transport.close()
        throw new Error('The active gateway has changed.')
      }
      return next.transport
    }
    let timer: ReturnType<typeof setTimeout> | undefined
    let pending: Promise<void> | null = null
    // A dropped remote socket may leave /health green. Re-open the transport
    // without replaying a failed request or disturbing another profile.
    const retry = (delay: number) => {
      if (connection === 'local' || timer !== undefined || delay > 16_000) return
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
        online.set(false)
        if (client.hello !== null && pending === null) retry(500)
      },
    })
    const owner = await client.attach(accept(endpoint), profile ?? endpoint.profile)
    online.set(true)
    const attach = (recycle: boolean, delay = 500): Promise<void> => {
      if (pending) return pending
      clearTimeout(timer)
      timer = undefined
      pending = dial(owner.profile, { recycle, retry: true })
        .then(async next => {
          // A different gateway cannot replace a still healthy socket.
          const transport = accept(next)
          online.set(false)
          await client.attach(transport, owner.profile)
          online.set(true)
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
  const initial = await open(null)
  const home = initial.profile
  const servers = new Map([[home, Promise.resolve(initial)]])
  const server = (profile: string | null | undefined) => {
    const key = profile ?? home
    let opened = servers.get(key)
    if (opened === undefined) {
      opened = open(key)
      servers.set(key, opened)
      opened.catch(() => servers.delete(key))
    }
    return opened
  }
  return {
    connection,
    ...(first.terminal ? { terminal: first.terminal } : {}),
    connected,
    attached,
    home: () => home,
    client: async profile => (await server(profile)).client,
    reconnect: async profile => (await server(profile)).attach(false),
    restart: async profile => (await server(profile)).attach(true),
  }
}
