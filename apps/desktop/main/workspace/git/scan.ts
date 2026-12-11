/**
 * Finding repositories for the project picker: a bounded walk of the given folders that names
 * every folder holding a `.git` with a readable HEAD. It reads folder names only, so it needs no
 * grant; opening one of them is a grant of its own. It skips hidden folders, dependency trees,
 * and on macOS the media folders and libraries whose access prompts the user.
 */

import { access, readdir } from 'node:fs/promises'
import { basename, join } from 'node:path'
import type { FoundRepo } from '@hermes/desktop-ipc'
import { lexical } from '../grants.ts'

const SKIP = new Set(['Applications', 'Library', 'node_modules', 'site-packages', 'vendor', 'venv'])
const MEDIA = new Set(['Movies', 'Music', 'Pictures', 'Public'])
const LIBRARY = /\.(photos|music|tv|ap)library$/i
const MAX_FOUND = 1000
const CONCURRENCY = 32

export async function scanRepos(
  roots: readonly string[],
  depth: number,
  home: string,
  platform: NodeJS.Platform,
): Promise<readonly FoundRepo[]> {
  const found = new Map<string, FoundRepo>()
  const queue: [string, number][] = [...new Set(roots.map(r => lexical(r, home)))].map(r => [r, 0])
  const visit = async (dir: string, level: number): Promise<void> => {
    const entries = await readdir(dir, { withFileTypes: true }).catch(() => null)
    if (entries === null) return
    if (entries.some(e => e.name === '.git' && e.isDirectory())) {
      const readable = await access(join(dir, '.git', 'HEAD')).then(
        () => true,
        () => false,
      )
      if (readable) found.set(dir, { root: dir, label: basename(dir) || dir })
      return
    }
    if (level >= depth) return
    for (const entry of entries) {
      if (!entry.isDirectory() || entry.name.startsWith('.') || SKIP.has(entry.name)) continue
      if (platform === 'darwin' && ((level === 0 && MEDIA.has(entry.name)) || LIBRARY.test(entry.name)))
        continue
      queue.push([join(dir, entry.name), level + 1])
    }
  }
  while (queue.length > 0 && found.size < MAX_FOUND) {
    const batch = queue.splice(0, CONCURRENCY)
    // oxlint-disable-next-line no-await-in-loop -- breadth first, a bounded batch at a time
    await Promise.all(batch.map(([dir, level]) => visit(dir, level)))
  }
  return [...found.values()].slice(0, MAX_FOUND)
}
