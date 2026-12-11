/**
 * One wire client per profile: a Hermes server serves one profile, and the app shows several
 * (the sidebar lists every agent's chats). A client is dialed on first use and kept; `dial` is
 * the only thing that differs between the app (main hands out an endpoint, we open a WebSocket)
 * and the judge (an in-page backend).
 */

import { WireClient, type Transport } from '@hermes/wire'

import { shareTransport, type OwedCall } from './owed'

/** Open a transport to the server of `profile` (null: the window's default profile). */
export type Dial = (
  profile: string | null,
) => Promise<{ readonly profile: string; readonly transport: Transport }>

export interface Backends {
  /** The profile the window opened on. */
  readonly home: () => string
  client(profile?: string | null): Promise<WireClient>
  /** Call a verb the contract does not list yet on the same connection (`owed.ts`). */
  owed(profile?: string | null): Promise<OwedCall>
}

export const APP_CLIENT = 'desktop'

export const createBackends = async (dial: Dial, version: string): Promise<Backends> => {
  interface Opened {
    readonly profile: string
    readonly client: WireClient
    readonly owed: OwedCall
  }
  const servers = new Map<string, Promise<Opened>>()
  const open = async (profile: string | null): Promise<Opened> => {
    const { profile: served, transport } = await dial(profile)
    const shared = shareTransport(transport)
    const client = new WireClient({ client: APP_CLIENT, version })
    await client.attach(shared.transport)
    return { profile: served, client, owed: shared.call }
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
    owed: async profile => (await server(profile)).owed,
  }
}
