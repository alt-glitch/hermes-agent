/**
 * The `@` reference list: the kinds of reference a prompt can name, and files and folders from the
 * chat's folder (`files.complete`).
 *
 * A bare `@` lists the kinds (main's starters). `@file:` and `@folder:` list that kind of entry
 * from the folder the path typed so far names; a bare `@word` lists entries starting with it, or
 * the kinds starting with it when none does. A picked kind becomes its text (`@file:`) and the list
 * stays open on it; a picked entry becomes a reference chip standing for `@file:path` or
 * `@folder:path/`.
 */

import type { Profile } from '@hermes/wire'
import type { RefScope } from './trigger'

export type StarterKind = 'file' | 'folder' | 'url' | 'image' | 'tool' | 'git'

/**
 * Main's starter rows with its words for them. Main keeps these in code, not in its catalog
 * (`use-at-completions.ts` STARTER_META), so they are carried here as its content.
 */
const STARTERS: readonly { readonly kind: StarterKind; readonly description: string }[] = [
  { kind: 'file', description: 'Attach a file reference' },
  { kind: 'folder', description: 'Attach a folder reference' },
  { kind: 'url', description: 'Attach a URL reference' },
  { kind: 'image', description: 'Attach an image reference' },
  { kind: 'tool', description: 'Attach a tool reference' },
  { kind: 'git', description: 'Attach git context' },
]

export type AtRow =
  | {
      readonly kind: 'starter'
      readonly ref: StarterKind
      readonly text: string
      readonly description: string
    }
  | { readonly kind: 'handle'; readonly text: string; readonly description: string }
  | { readonly kind: 'path'; readonly ref: RefScope; readonly path: string; readonly label: string }

export const starterRows = (query: string): AtRow[] =>
  STARTERS.filter(s => s.kind.startsWith(query.toLowerCase())).map(s => ({
    kind: 'starter',
    ref: s.kind,
    text: `@${s.kind}:`,
    description: s.description,
  }))

/** A path as the list and the chip show it: without the `./` the completer may put in front. */
export const pathLabel = (path: string): string => path.replace(/^\.\//, '') || path

/** Rows for completed entries (`files.complete` spells a folder with a trailing `/`). */
export const pathRows = (items: readonly string[], scope: RefScope | null): AtRow[] =>
  items.flatMap(path => {
    const ref: RefScope = path.endsWith('/') ? 'folder' : 'file'
    return scope !== null && scope !== ref
      ? []
      : [{ kind: 'path', ref, path, label: pathLabel(path) } as const]
  })

/** Whitespace and directive punctuation must stay inside the reference.
 * Try the delimiters understood by the transcript before escaping quotes. */
const quoted = (value: string): string => {
  if (!/[\s()[\]{}<>"'`]/.test(value) && !/[,.;!?]$/.test(value)) return value
  const delimiter = ['`', '"', "'"].find(mark => !value.includes(mark))
  if (delimiter === '"' && value.endsWith('\\')) return JSON.stringify(value)
  return delimiter ? delimiter + value + delimiter : JSON.stringify(value)
}

export const refText = (row: Extract<AtRow, { kind: 'path' }>): string =>
  `@${row.ref}:${quoted(pathLabel(row.path))}`

// Colonless handles stay plain text. In particular they must never be
// serialized as a newly invented reference type, or confused with a path.
const handles = (profiles: readonly Profile[], query: string): AtRow[] => {
  if (!/^[\w-]+$/.test(query)) return []
  const lower = query.toLowerCase()
  const rows: AtRow[] = []
  for (const profile of profiles) {
    if (!profile.name.startsWith(lower)) continue
    rows.push({
      kind: 'handle',
      text: '@' + profile.name,
      description: profile.description || profile.display_name || 'Agent profile',
    })
  }
  if (
    'hermes'.startsWith(lower) &&
    profiles.some(p => p.name === 'default') &&
    !profiles.some(p => p.name === 'hermes')
  )
    rows.push({ kind: 'handle', text: '@hermes', description: 'Agent profile (primary)' })
  return rows
}

/** Continue completing an unfinished path after Tab, even inside a folder with spaces. */
export const enterFolder = (path: string, scope: RefScope | null) => {
  const prefix = scope ? '@' + scope + ':' : '@'
  const value = quoted(path)
  return prefix + (value === path ? path : value.slice(0, -1))
}

/**
 * The rows for an `@` trigger: `paths` are the completions for `query` (null while they load or
 * when none was asked).
 */
export const atRows = (
  scope: RefScope | null,
  query: string,
  paths: readonly string[] | null,
  profiles: readonly Profile[] = [],
): AtRow[] => {
  if (scope !== null) return pathRows(paths ?? [], scope)
  if (query === '') return starterRows('')
  const found = pathRows(paths ?? [], null)
  return [...handles(profiles, query), ...(found.length > 0 ? found : starterRows(query))]
}

/** Whether an `@` trigger asks the folder for entries. */
export const asksPaths = (scope: RefScope | null, query: string): boolean =>
  scope !== null || (query !== '' && !/^[a-z][a-z-]+:/i.test(query))
