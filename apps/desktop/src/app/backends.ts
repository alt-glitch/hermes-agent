/**
 * One wire client per profile: a Hermes server serves one profile, and the app shows several
 * (the sidebar lists every agent's chats). A client is dialed on first use and kept; `dial` is
 * the only thing that differs between the app (main hands out an endpoint, we open a WebSocket)
 * and the judge (an in-page backend).
 */

import { WireClient, type Transport } from '@hermes/wire'

import { shareTransport, type OwedCall } from './owed'

/**
 * Open a transport to the server of `profile` (null: the window's default profile). With
 * `recycle`, the running server is replaced first ("Restart Hermes").
 */
export type Dial = (
  profile: string | null,
  options?: { readonly recycle: boolean },
) => Promise<{ readonly profile: string; readonly transport: Transport }>

export interface Backends {
  /** The profile the window opened on. */
  readonly home: () => string
  client(profile?: string | null): Promise<WireClient>
  /** Call a verb the contract does not list yet on the same connection (`owed.ts`). */
  owed(profile?: string | null): Promise<OwedCall>
  /**
   * Replace `profile`'s server and move its client onto the new connection; every followed
   * stream resumes from its cursor (`WireClient.attach`).
   */
  restart(profile: string): Promise<void>
}

export const APP_CLIENT = 'desktop'

export const createBackends = async (dial: Dial, version: string): Promise<Backends> => {
  interface Opened {
    readonly profile: string
    readonly client: WireClient
    /** The owed-verb caller of the client's current connection. */
    readonly owed: { current: OwedCall }
  }
  const servers = new Map<string, Promise<Opened>>()
  const open = async (profile: string | null): Promise<Opened> => {
    const { profile: served, transport } = await dial(profile)
    const shared = shareTransport(transport)
    const client = new WireClient({ client: APP_CLIENT, version })
    await client.attach(shared.transport)
    return { profile: served, client, owed: { current: shared.call } }
  }
  const first = await open(null)
  const home = first.profile
  servers.set(home, Promise.resolve(first))
  const server = (profile: string | null | undefined): Promise<Opened> => {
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
    home: () => home,
    client: async profile => (await server(profile)).client,
    owed: async profile => {
      const { owed } = await server(profile)
      return (verb, params) => owed.current(verb, params)
    },
    restart: async profile => {
      const opened = await server(profile)
      const { transport } = await dial(profile, { recycle: true })
      const shared = shareTransport(transport)
      opened.owed.current = shared.call
      await opened.client.attach(shared.transport)
    },
  }
}
