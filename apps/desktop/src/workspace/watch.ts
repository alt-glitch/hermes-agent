import { useEffect } from 'react'
import type { Bridge, FsResult } from '@hermes/desktop-ipc'

/** Subscribe before the initial read so an edit while that read is in flight
 * wins. The host watches replacement saves and coalesces bursts. */
export const watchPath = (
  bridge: Bridge,
  path: string,
  refresh: () => void,
  retryMissing = false,
): (() => void) => {
  let disposed = false
  let id: string | null = null
  let retry: ReturnType<typeof setTimeout> | undefined
  const unavailable = () => {
    if (disposed) return
    if (!retryMissing) {
      refresh()
      return
    }
    // Some paths are optional until a first install. Reattach if a watched
    // directory disappears too, since the original handle may be stale.
    retry = setTimeout(start, 5000)
  }
  const stop = bridge.on('watch.changed', event => {
    if (event.id !== id) return
    if (retryMissing && !event.exists) {
      bridge.send('watch.stop', { id })
      id = null
      unavailable()
    }
    refresh()
  })
  function start() {
    void bridge.invoke('watch.start', { path }).then(result => {
      if (disposed) {
        if (result.ok) bridge.send('watch.stop', { id: result.value })
        return undefined
      }
      if (!result.ok) return unavailable()
      id = result.value
      return refresh()
    }, unavailable)
  }
  start()
  return () => {
    disposed = true
    clearTimeout(retry)
    stop()
    if (id) bridge.send('watch.stop', { id })
  }
}

export const useWatch = (bridge: Bridge, path: string, refresh: () => void): void => {
  useEffect(() => watchPath(bridge, path, refresh), [bridge, path, refresh])
}

export const unwrap = <T>(result: FsResult<T>): T => {
  if (!result.ok) throw new Error(result.error.message)
  return result.value
}
