/** The frame owns all timers and listeners for the lifetime of one module.
 * A cancelled resource leaves no callback behind for the next reload. */
import type { PluginContext } from './sdk'

type Resources = Pick<PluginContext, 'setTimeout' | 'setInterval' | 'addEventListener' | 'onDispose'>

export function createLifetime(report: (error: unknown) => void) {
  const pending = new Set<() => void>()
  let closed = false
  function track(release: () => void) {
    const cancel = () => {
      if (pending.delete(cancel)) release()
    }
    if (closed) release()
    else pending.add(cancel)
    return cancel
  }
  const resources: Resources = {
    setTimeout(callback, ms) {
      const timer = globalThis.setTimeout(() => {
        pending.delete(cancel)
        callback()
      }, ms)
      const cancel = track(() => globalThis.clearTimeout(timer))
      return cancel
    },
    setInterval(callback, ms) {
      const timer = globalThis.setInterval(callback, ms)
      return track(() => globalThis.clearInterval(timer))
    },
    addEventListener(...args) {
      const [target, type, listener, options] = args.length === 2 ? ([window, ...args] as const) : args
      target.addEventListener(type, listener, options)
      return track(() => target.removeEventListener(type, listener, options))
    },
    onDispose(callback) {
      track(callback)
    },
  }
  return {
    resources,
    dispose() {
      if (closed) return
      closed = true
      for (const cancel of [...pending].toReversed()) {
        try {
          cancel()
        } catch (error) {
          report(error)
        }
      }
    },
  }
}
