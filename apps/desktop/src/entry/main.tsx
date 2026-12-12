/** The app window's entry: the real bridge, and the backend main hands out. */

import { isProfileId } from '@hermes/desktop-ipc'
import { dialWebSocket, isId } from '@hermes/wire'

import { formatRoute } from '../app/routes'
import type { AppDeps } from '../app/services'
import { createStore } from '../core/store'
import { secureScreenSocket } from '../app/backends'
import { BackendUnavailable } from '../boot/driver'
import { browserKeyValue } from '../core/kv'
import { hashLocation, mount } from './root'

/** Main's preload puts the bridge here (typed by `@hermes/desktop-ipc/window`, in this package's tsconfig). */
const bridge = window.hermes

const root = document.getElementById('root')
if (root !== null) {
  // Each renderer owns the clients, stream cursors and drafts for one gateway. On a real
  // switch reopen the window on that gateway's own tabs, never replay the previous hash.
  const switching = createStore(false)
  const role = bridge.boot.window
  const detached = role.kind === 'session' ? role : null
  let generation: number | null = detached?.target?.generation ?? null
  if (detached && isId('SessionId', detached.sessionId)) {
    const owner =
      detached.target && detached.profile
        ? { connection: detached.target.gateway, profile: detached.profile }
        : null
    const path = formatRoute({ kind: 'session', session: detached.sessionId, owner })
    window.history.replaceState(null, '', '#' + path)
  }
  bridge.on('connections.changed', view => {
    if (generation !== null && view.generation !== generation) {
      if (detached) {
        bridge.send('window.control', { action: 'close' })
        return
      }
      if (bridge.boot.window.kind === 'hud') {
        // This pop-out was opened on the former machine. Do not hand its id to the new one.
        bridge.send('hud.session', {})
        bridge.send('hud.close')
        return
      }
      switching.set(true)
      window.history.replaceState(null, '', '#/')
      window.location.reload()
    }
  })
  const deps: AppDeps = {
    bridge,
    kv: browserKeyValue(window.localStorage, window),
    location: hashLocation(window),
    clock: () => Date.now(),
    dial: async (profile, options) => {
      if (profile !== null && !isProfileId(profile)) throw new Error(`not a profile name: ${profile}`)
      const selected = profile ?? detached?.profile
      const which = selected ? { profile: selected } : {}
      const result =
        options?.recycle === true
          ? await bridge.invoke('backend.recycle', which)
          : await bridge.invoke('backend.connect', { ...which, retry: options?.retry === true })
      if (!result.ok) throw new BackendUnavailable(result.failure)
      const { connection } = result
      generation ??= connection.generation
      if (
        generation !== connection.generation ||
        (detached?.target && detached.target.gateway !== connection.gateway)
      )
        throw new Error('The active gateway has changed.')
      try {
        return {
          connection: connection.gateway,
          terminal: {
            gateway: connection.gateway,
            generation: connection.generation,
            ssh: connection.ssh === true,
          },
          profile: connection.profile,
          screenSecure: secureScreenSocket(connection.wsUrl),
          transport: await dialWebSocket(connection.wsUrl, connection.token),
        }
      } catch (error) {
        if (connection.gateway === 'local') throw error
        throw new BackendUnavailable({
          kind: 'unreachable',
          message: 'Could not open the gateway socket. Check the URL and credentials.',
          retryable: true,
        })
      }
    },
  }
  void mount(root, deps, switching)
}
