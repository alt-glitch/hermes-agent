/** The app window's entry: the real bridge, and the backend main hands out. */

import { isProfileId } from '@hermes/desktop-ipc'
import { dialWebSocket } from '@hermes/wire'

import { BackendUnavailable } from '../boot/driver'
import { browserKeyValue } from '../core/kv'
import { hashLocation, mount } from './root'

/** Main's preload puts the bridge here (typed by `@hermes/desktop-ipc/window`, in this package's tsconfig). */
const bridge = window.hermes

const root = document.getElementById('root')
if (root !== null) {
  void mount(root, {
    bridge,
    kv: browserKeyValue(window.localStorage, window),
    location: hashLocation(window),
    clock: () => Date.now(),
    dial: async (profile, options) => {
      if (profile !== null && !isProfileId(profile)) throw new Error(`not a profile name: ${profile}`)
      const which = profile === null ? {} : { profile }
      const result = await bridge.invoke(
        options?.recycle === true ? 'backend.recycle' : 'backend.connect',
        which,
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
