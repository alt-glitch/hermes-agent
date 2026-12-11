/**
 * One wire client per profile: a Hermes server serves one profile, and the app shows several
 * (the sidebar lists every agent's chats). A client is dialed on first use and kept; `dial` is
 * the only thing that differs between the app (main hands out an endpoint, we open a WebSocket)
 * and the judge (an in-page backend).
 */

import { WireClient, type Transport } from '@hermes/wire'

/** Open a transport to the server of `profile` (null: the window's default profile). */
export type Dial = (
  profile: string | null,
) => Promise<{ readonly profile: string; readonly transport: Transport }>

export interface Backends {
  /** The profile the window opened on. */
  readonly home: () => string
  client(profile?: string | null): Promise<WireClient>
}

export const APP_CLIENT = 'desktop'

export const createBackends = async (dial: Dial, version: string): Promise<Backends> => {
  const clients = new Map<string, Promise<WireClient>>()
  const open = async (profile: string | null): Promise<{ profile: string; client: WireClient }> => {
    const { profile: served, transport } = await dial(profile)
    const client = new WireClient({ client: APP_CLIENT, version })
    await client.attach(transport)
    return { profile: served, client }
  }
  const first = await open(null)
  const home = first.profile
  clients.set(home, Promise.resolve(first.client))
  return {
    home: () => home,
    client: profile => {
      const key = profile ?? home
      let client = clients.get(key)
      if (client === undefined) {
        client = open(key).then(opened => opened.client)
        clients.set(key, client)
        client.catch(() => clients.delete(key))
      }
      return client
    },
  }
}
