/** The app window's entry: the real bridge, and the backend main hands out. */

import type { Bridge } from '@hermes/desktop-ipc'
import { dialWebSocket } from '@hermes/wire'

import { BackendUnavailable } from '../boot/driver'
import { browserKeyValue } from '../core/kv'
import { hashLocation, mount } from './root'

/** Main's preload puts the bridge here (`@hermes/desktop-ipc/window`). */
const bridge = (window as unknown as { readonly hermes: Bridge }).hermes

const root = document.getElementById('root')
if (root !== null) {
  void mount(root, {
    bridge,
    kv: browserKeyValue(window.localStorage, window),
    location: hashLocation(window),
    clock: () => Date.now(),
    dial: async profile => {
      const result = await bridge.invoke(
        'backend.connect',
        profile === null ? {} : { profile: profile as never },
      )
      if (!result.ok) throw new BackendUnavailable(result.failure)
      const { connection } = result
      return {
        profile: connection.profile,
        transport: await dialWebSocket(connection.wsUrl, connection.token),
      }
    },
  })
}
