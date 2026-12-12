import type { ChangedFile } from '@hermes/desktop-ipc'
import { samePath } from './project'

interface Folder {
  readonly path: string
  readonly children: Map<string, Folder>
  readonly files: ChangedFile[]
  added: number
  removed: number
}

export type ReviewRow =
  | { kind: 'file'; name: string; depth: number; change: ChangedFile }
  | { kind: 'folder'; name: string; depth: number; path: string; added: number; removed: number }

// Keep directory keys distinct from file keys. Git can report "doc" deleted
// and "doc/intro" added together in one change set.
const folder = (path: string): Folder => ({ path, children: new Map(), files: [], added: 0, removed: 0 })

export const reviewRows = (
  files: readonly ChangedFile[],
  tree: boolean,
  folded: ReadonlySet<string>,
): readonly ReviewRow[] => {
  const sorted = files.toSorted((a, b) => a.path.localeCompare(b.path))
  if (!tree) return sorted.map(change => ({ kind: 'file', change, depth: 0, name: change.path }))
  const root = folder('')
  for (const change of sorted) {
    let dir = root
    for (const segment of change.path.split('/').slice(0, -1)) {
      let next = dir.children.get(segment)
      if (!next) {
        next = folder(dir.path + segment + '/')
        dir.children.set(segment, next)
      }
      dir = next
      dir.added += change.added
      dir.removed += change.removed
    }
    dir.files.push(change)
  }
  const rows: ReviewRow[] = []
  const append = (dir: Folder, depth: number) => {
    for (let child of dir.children.values()) {
      while (!child.files.length && child.children.size === 1) {
        const only = child.children.values().next().value
        if (!only) break
        child = only
      }
      const { path, added, removed } = child
      rows.push({ kind: 'folder', depth, path, name: path.slice(dir.path.length, -1), added, removed })
      if (!folded.has(path)) append(child, depth + 1)
    }
    for (const change of dir.files)
      rows.push({ kind: 'file', change, depth, name: change.path.slice(dir.path.length) })
  }
  append(root, 0)
  return rows
}

/** Git reports slash-separated paths on every platform. Resolve only
 * nonempty, repository-relative entries, preserving literal POSIX names. */
export const workingFile = (repo: string, relative: string): string | null => {
  const parts = relative.split('/')
  if (!repo || parts.some(part => !part || part === '.' || part === '..')) return null
  if (/^[a-z]:[\\/]|^\\\\/i.test(repo)) {
    if (/[\\:]/.test(relative)) return null
    return repo.replace(/[\\/]+$/, '') + '\\' + parts.join('\\')
  }
  return repo.replace(/\/+$/, '') + '/' + relative
}

/** Resolve the tool's path against its working folder. Only Git's own
 * repository-relative name may cross the diff bridge. */
export const reviewFile = (
  repo: string,
  cwd: string,
  files: readonly ChangedFile[],
  path: string,
): string | null => {
  const windows = /^[a-z]:[\\/]|^\\\\/i.test(cwd)
  const name = windows ? path.replaceAll('\\', '/') : path
  const target = /^(?:\/|[a-z]:\/)/i.test(name) ? name : workingFile(cwd, name.replace(/^\.\//, ''))
  return files.find(file => samePath(workingFile(repo, file.path), target))?.path ?? null
}
