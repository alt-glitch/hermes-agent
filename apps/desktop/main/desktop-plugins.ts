/** Uninstall belongs to the local app. Keep the standalone folder's identity
 * and module digest stable across the native prompt, including across windows. */
import { createHash } from 'node:crypto'
import { createReadStream } from 'node:fs'
import { lstat, realpath, stat } from 'node:fs/promises'
import { join } from 'node:path'
import { finished } from 'node:stream/promises'

import type { HandlersOf } from '@hermes/desktop-ipc'
import { PLUGIN_ID, type desktopPluginChannels } from '../ipc/features/plugins.ts'

interface Removal {
  readonly root: string
  confirm(windowId: number, id: string, folder: string): Promise<boolean>
  trash(folder: string): Promise<void>
  forget(id: string): Promise<void>
}

const changed = () => new Error('The desktop plugin changed. Reload plugins and try again.')

async function inspect(root: string, id: string, digest: string) {
  if (!PLUGIN_ID.test(id)) throw new Error('Invalid desktop plugin ID.')
  const folder = join(await realpath(root), id)
  const info = await lstat(folder, { bigint: true })
  if (!info.isDirectory() && !info.isSymbolicLink()) throw changed()
  if (info.isDirectory()) {
    const marker = await lstat(join(folder, '.hermes-package.json')).catch((error: unknown) => {
      if (error instanceof Error && 'code' in error && error.code === 'ENOENT') return null
      throw error
    })
    if (marker) throw new Error('Uninstall the agent package that owns this desktop plugin.')
  }
  const module = join(folder, 'plugin.js')
  if (!(await stat(module)).isFile()) throw changed()
  const hash = createHash('sha256')
  const stream = createReadStream(module)
  stream.on('data', chunk => hash.update(chunk))
  await finished(stream)
  if (hash.digest('hex') !== digest) throw changed()
  const current = await lstat(folder, { bigint: true })
  if (current.dev !== info.dev || current.ino !== info.ino || current.ctimeNs !== info.ctimeNs)
    throw changed()
  return { folder, info }
}

export function desktopPluginHandlers(deps: Removal): HandlersOf<typeof desktopPluginChannels> {
  const pending = new Set<string>()
  return {
    'desktopPlugins.remove': async ({ id, digest }, caller) => {
      if (pending.has(id)) throw new Error('Another window is already removing this desktop plugin.')
      pending.add(id)
      try {
        const before = await inspect(deps.root, id, digest)
        if (!(await deps.confirm(caller.windowId, id, before.folder))) return false
        const { folder, info } = await inspect(deps.root, id, digest)
        if (
          before.folder !== folder ||
          before.info.dev !== info.dev ||
          before.info.ino !== info.ino ||
          before.info.ctimeNs !== info.ctimeNs
        )
          throw changed()
        // Keep the last path segment lexical. A linked checkout loses its link
        // in desktop-plugins, never the source folder it points to.
        await deps.trash(folder)
        try {
          await deps.forget(id)
        } catch (error) {
          throw new Error('Plugin removed, but its approval could not be cleared.', { cause: error })
        }
        return true
      } finally {
        pending.delete(id)
      }
    },
  }
}
