/**
 * Which folders the renderer may touch.
 *
 * The renderer is the less trusted side: it shows model output and web content, so a bug there
 * must not turn the file, git and watch channels into a way to read `~/.ssh` or write anywhere.
 * A path is allowed only inside a granted folder:
 *
 * - a folder the user picked in main's own folder chooser (`workspace.grant` without a path),
 * - a folder the user confirmed in main's own prompt (`workspace.grant` with a path, e.g. a
 *   session's project folder the renderer learnt from the backend),
 * - the default project folder from Settings (`project-dir.json` in the user-data dir, `dir`).
 *
 * Grants persist in `workspace-grants.json` (user-data dir), as a project the user opened stays
 * open across restarts. A path is checked after it is made canonical: `~` expanded, made absolute,
 * `.` and `..` removed, and every symlink in the part that exists resolved, so a symlink inside a
 * workspace that points out of it is outside. Containment compares path segments, never string
 * prefixes (`/work` does not hold `/work-other`). The canonical path is what the caller then
 * operates on, so the checked path and the touched path are the same string. What remains: a
 * folder swapped for a symlink between the check and the operation (a race a local attacker with
 * write access to the workspace could run), and case-insensitive volumes, where a differently
 * cased spelling of a granted path is refused, never wrongly allowed.
 *
 * The terminal is not fenced by this: a shell has the user's full rights by design.
 */

import { lstat, readFile, realpath } from 'node:fs/promises'
import { basename, dirname, isAbsolute, join, relative, resolve, sep } from 'node:path'
import type { JsonFile } from '../json-file.ts'

export class Outside extends Error {
  constructor(path: string) {
    super(`${path} is not in a folder you opened in Hermes.`)
  }
}

/** True when `target` is `root` or lies under it, by path segments. Both must be canonical. */
export function within(root: string, target: string): boolean {
  const rel = relative(root, target)
  return rel === '' || (rel !== '..' && !rel.startsWith(`..${sep}`) && !isAbsolute(rel))
}

/** `~` expanded and made absolute, with `.` and `..` removed; no filesystem access. */
export function lexical(input: string, home: string): string {
  const expanded =
    input === '~' || input.startsWith('~/') || input.startsWith('~\\') ? join(home, input.slice(1)) : input
  return resolve(expanded)
}

/**
 * The canonical form of `input`: the longest part that exists with every symlink resolved, and
 * the rest (which cannot hold `..` any more) appended as it is.
 */
export async function canonical(input: string, home: string): Promise<string> {
  const absolute = lexical(input, home)
  const rest: string[] = []
  let existing = absolute
  for (;;) {
    try {
      // oxlint-disable-next-line no-await-in-loop -- one level up per missing segment
      const real = await realpath(existing)
      return rest.length === 0 ? real : join(real, ...rest.toReversed())
    } catch {
      const parent = dirname(existing)
      if (parent === existing) return absolute
      rest.push(basename(existing))
      existing = parent
    }
  }
}

export interface GrantDeps {
  readonly saved: JsonFile<readonly string[]>
  /** `project-dir.json`: read on each check, as Settings may change it at any time. */
  readonly projectDirFile: string
  readonly home: string
}

/** A path inside a granted folder: `path` is canonical (operate on it), `shown` as the user named it. */
export interface Inside {
  readonly path: string
  readonly shown: string
  readonly root: string
}

export class Workspaces {
  readonly #deps: GrantDeps

  constructor(deps: GrantDeps) {
    this.#deps = deps
  }

  /** Every granted folder that still exists, canonical. */
  async roots(): Promise<readonly string[]> {
    const listed = [...this.#deps.saved.get()]
    const projectDir = await this.#projectDir()
    if (projectDir !== null) listed.push(projectDir)
    const found = await Promise.all(
      listed.map(async root => {
        const real = await canonical(root, this.#deps.home)
        const info = await lstat(real).catch(() => null)
        return info?.isDirectory() === true ? real : null
      }),
    )
    return [...new Set(found.filter(root => root !== null))]
  }

  /** The granted folder holding `input`, or null. */
  async covering(input: string): Promise<string | null> {
    const target = await canonical(input, this.#deps.home)
    return (await this.roots()).find(root => within(root, target)) ?? null
  }

  /** `input` made canonical, or `Outside` when no granted folder holds it. */
  async inside(input: string): Promise<Inside> {
    const path = await canonical(input, this.#deps.home)
    const root = (await this.roots()).find(candidate => within(candidate, path))
    if (root === undefined) throw new Outside(input)
    return { path, shown: lexical(input, this.#deps.home), root }
  }

  /**
   * The entry `input` names itself (a symlink, not what it points at): its folder made canonical
   * and its own name kept. Refuses a granted folder itself, which is never renamed or trashed.
   */
  async entry(input: string): Promise<Inside> {
    const shown = lexical(input, this.#deps.home)
    const path = join(await canonical(dirname(shown), this.#deps.home), basename(shown))
    const roots = await this.roots()
    const root = roots.find(candidate => within(candidate, path) && candidate !== path)
    if (root === undefined || roots.includes(path)) throw new Outside(input)
    return { path, shown, root }
  }

  /** Grants `folder` (an existing directory) and remembers it; resolves with its canonical form. */
  async grant(folder: string): Promise<string> {
    const real = await canonical(folder, this.#deps.home)
    const info = await lstat(real)
    if (!info.isDirectory()) throw new Error(`${folder} is not a folder.`)
    await this.#deps.saved.update(current => (current.includes(real) ? current : [...current, real]))
    return real
  }

  async #projectDir(): Promise<string | null> {
    try {
      const raw: unknown = JSON.parse(await readFile(this.#deps.projectDirFile, 'utf8'))
      const dir = typeof raw === 'object' && raw !== null ? (raw as { dir?: unknown }).dir : undefined
      return typeof dir === 'string' && dir.trim() !== '' ? dir.trim() : null
    } catch {
      return null
    }
  }
}

/** The codec of `workspace-grants.json`: `{"roots": [absolute paths]}`. */
export const grantsCodec = {
  decode: (raw: Readonly<Record<string, unknown>>): readonly string[] =>
    Array.isArray(raw['roots'])
      ? raw['roots'].filter((root): root is string => typeof root === 'string' && isAbsolute(root))
      : [],
  encode: (roots: readonly string[]) => ({ roots }),
}
