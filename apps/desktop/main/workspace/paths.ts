/**
 * Paths the renderer names, made canonical before anything touches them.
 *
 * The desktop opens any folder, as `main` does: there is no per-folder grant. What stays is
 * hardening the user never sees:
 *
 * - every path is made canonical once (`~` expanded, made absolute, `.` and `..` removed, every
 *   symlink in the part that exists resolved), and the operation runs on that canonical string,
 *   so the path a caller sees in a result and the file that was touched are the same thing;
 * - only the app's own pages reach these channels at all (`ipc.ts` refuses any other sender, and
 *   web content in the browser window and the sign-in windows has no bridge).
 */

import { realpath } from 'node:fs/promises'
import { basename, dirname, join, resolve } from 'node:path'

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

/** A path to operate on (`path`, canonical) and the path as the user named it (`shown`). */
export interface Resolved {
  readonly path: string
  readonly shown: string
}

/** `input` made canonical, for reading, writing and watching what it points at. */
export async function resolvePath(input: string, home: string): Promise<Resolved> {
  return { path: await canonical(input, home), shown: lexical(input, home) }
}

/**
 * The entry `input` names itself (a symlink, not what it points at), for rename and trash: its
 * folder made canonical and its own name kept.
 */
export async function entryPath(input: string, home: string): Promise<Resolved> {
  const shown = lexical(input, home)
  return { path: join(await canonical(dirname(shown), home), basename(shown)), shown }
}
