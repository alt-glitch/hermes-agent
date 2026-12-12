/** A single desktop process owns all windows. Reserve the canonical paths
 * touched by an operation across its asynchronous checks and final write.
 * For a directory entry (rename, trash, export), resolve only its parent. */
import { resolve, sep } from 'node:path'

const active = new Set<readonly string[]>()
const key = (path: string) => {
  const normalized = resolve(path)
  return process.platform === 'win32' || process.platform === 'darwin'
    ? normalized.normalize('NFC').toLowerCase()
    : normalized
}
const prefix = (path: string) => (path.endsWith(sep) ? path : path + sep)
const overlaps = (a: string, b: string) => a === b || a.startsWith(prefix(b)) || b.startsWith(prefix(a))

export class PathBusy extends Error {}

export function reservePaths(...paths: string[]): () => void {
  const keys = paths.map(key)
  for (const other of active) {
    if (other.some(held => keys.some(request => overlaps(held, request))))
      throw new PathBusy('A file operation is already in progress here. Try again when it finishes.')
  }
  active.add(keys)
  return () => {
    active.delete(keys)
  }
}
