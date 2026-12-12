import { useEffect } from 'react'
import type { Bridge, FsResult } from '@hermes/desktop-ipc'

/** Subscribe before the initial read so an edit while that read is in flight
 * wins. The host watches replacement saves and coalesces bursts. */
export const watchPath = (bridge: Bridge, path: string, refresh: () => void): (() => void) => {
  let disposed = false
  let id: string | null = null
  const stop = bridge.on('watch.changed', event => {
    if (event.id === id) refresh()
  })
  void bridge.invoke('watch.start', { path }).then(
    result => {
      if (disposed) {
        if (result.ok) bridge.send('watch.stop', { id: result.value })
        return undefined
      }
      if (result.ok) id = result.value
      return refresh()
    },
    () => {
      if (!disposed) refresh()
    },
  )
  return () => {
    disposed = true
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
