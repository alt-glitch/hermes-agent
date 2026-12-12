/** One local-root watch per window and one file watch per installed module.
 * Changes request fresh discovery. The watcher never supplies executable code. */
import type { Bridge } from '@hermes/desktop-ipc'

import type { ReadStore } from '../core/store'
import { watchPath } from '../workspace/watch'
import type { Candidate } from './discovery'

export function watchPlugins(
  bridge: Bridge,
  inventory: ReadStore<{ readonly plugins: readonly Candidate[] }>,
  refresh: () => void,
): () => void {
  const root = bridge.boot.desktopPlugins
  if (!root) return () => {}
  const files = new Map<string, () => void>()
  let timer: ReturnType<typeof setTimeout> | undefined
  const schedule = () => {
    timer ??= setTimeout(() => {
      timer = undefined
      refresh()
    }, 50)
  }
  const stopRoot = watchPath(bridge, root, schedule, true)
  const sync = () => {
    const paths = new Set(inventory.get().plugins.map(row => row.path))
    for (const [path, stop] of files) {
      if (paths.has(path)) continue
      stop()
      files.delete(path)
    }
    for (const path of paths) {
      if (!files.has(path)) files.set(path, watchPath(bridge, path, schedule, true))
    }
  }
  sync()
  const stopInventory = inventory.subscribe(sync)
  return () => {
    stopInventory()
    stopRoot()
    for (const stop of files.values()) stop()
    clearTimeout(timer)
  }
}
