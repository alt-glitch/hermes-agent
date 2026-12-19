/**
 * The main window's sockets for Bot Mode's relay (`relay.ts`): the active connection through the window's
 * own clients, every other saved connection through `connections.dial`. One socket per route stays open
 * while the relay runs (main #93594: one retained socket, not a dial per tick); a dropped one is dialed
 * again at its next use, and its opening counts as outbox work, so nothing queued meanwhile waits.
 */

import { isProfileId, type Bridge, type SavedConnection } from '@hermes/desktop-ipc'
import { dialWebSocket, WireClient } from '@hermes/wire'
import { useEffect } from 'react'

import { APP_CLIENT, type Backends } from '../app/backends'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { BotRelay, type RelayHost } from './relay'
import { relayConnections, type RelayRoute } from './relay-rules'

const DEFAULT_PROFILE = 'default'

/** The window's sockets to every saved connection; `close` detaches the ones it dialed. */
export const windowRelayHost = (bridge: Bridge, backends: Backends): RelayHost & { close(): void } => {
  let saved: readonly SavedConnection[] = []
  let signal: ((route: RelayRoute) => void) | null = null
  let stopped = false
  const peers = new Map<string, Promise<WireClient>>()
  const watched = new WeakSet<WireClient>()
  const unwatch: (() => void)[] = []

  /** Every open socket reports its gateway's pending outbox, and counts as work once when it opens. */
  const watch = (client: WireClient, route: RelayRoute) => {
    if (watched.has(client)) return
    watched.add(client)
    void client
      .follow(null, event => {
        if (event.kind === 'bot_relay.outbox.pending') signal?.(route)
      })
      .then(release => (stopped ? release() : unwatch.push(release)))
      .catch(() => watched.delete(client))
    signal?.(route)
  }

  const homeOf = (connection: string) =>
    saved.find(row => row.id === connection)?.remoteProfile?.trim() || DEFAULT_PROFILE

  const peer = (connection: string, profile: string): Promise<WireClient> => {
    const key = `${connection}\0${profile}`
    const known = peers.get(key)
    if (known) return known
    const forget = () => {
      if (peers.get(key) === opened) peers.delete(key)
    }
    const client = new WireClient({ client: APP_CLIENT, version: bridge.boot.version, onDisconnect: forget })
    const opened = (async () => {
      if (!isProfileId(profile)) throw new Error(`not a profile name: ${profile}`)
      const result = await bridge.invoke('connections.dial', { id: connection, profile })
      if (!result.ok) throw new Error(result.failure.message)
      await client.attach(await dialWebSocket(result.connection.wsUrl, result.connection.token), profile)
      if (stopped) client.detach('The relay stopped.')
      return client
    })()
    opened.catch(forget)
    peers.set(key, opened)
    return opened
  }

  const clientFor = async (connection: string, profile: string | null): Promise<WireClient> => {
    if (connection === backends.connection) {
      const client = await backends.client(profile)
      watch(client, { connection, profile: client.hello?.profile ?? profile ?? backends.home() })
      return client
    }
    const name = profile ?? homeOf(connection)
    const client = await peer(connection, name)
    watch(client, { connection, profile: name })
    return client
  }

  const close = () => {
    stopped = true
    signal = null
    for (const release of unwatch.splice(0)) release()
    for (const opened of peers.values())
      void opened.then(
        client => client.detach('The relay stopped.'),
        () => undefined,
      )
    peers.clear()
  }

  return {
    connections: async () => {
      saved = (await bridge.invoke('connections.list')).connections
      return relayConnections(saved, backends.connection)
    },
    client: clientFor,
    watch: next => {
      signal = next
      return close
    },
    close,
  }
}

/** Runs the relay while the main window is open. */
export const BotRelayRunner = () => {
  const { bridge, backends, features } = useServices()
  // main 7bde1dfe20: with Agents (Bot Mode, `hermes-bots`) switched off in the Market, no relay loop runs.
  const on = useStore(features.state, state => state['hermes-bots'])
  useEffect(() => {
    if (!on) return
    const relay = new BotRelay(windowRelayHost(bridge, backends))
    relay.start()
    return () => relay.stop()
  }, [on, bridge, backends])
  return null
}
