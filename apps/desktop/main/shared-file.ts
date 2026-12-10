/**
 * A JSON document other programs write too (the Python side of Hermes writes the machine-root
 * stores, `ui-preferences.json` and `gateway-connections.json`), changed only under the lock
 * protocol every writer keeps:
 *
 * - the lock is the directory `<file>.lock` (mkdir is atomic everywhere, Python included) holding
 *   an `owner` file with the holder's token; a lock older than 10 s is stale and broken; a writer
 *   waits at most 3 s;
 * - the holder re-reads the file under the lock, changes it, re-checks it still owns the lock,
 *   writes a temporary sibling and renames it over the file;
 * - only a missing file means "no document"; an unparseable one is kept aside as
 *   `<file>.corrupt-<ms>` and the change starts a new document; any other read error refuses
 *   the change, since writing over a file we could not read would drop what it holds.
 *
 * Every step awaits, so concurrent changes from this process interleave exactly as changes from
 * two processes do, and the lock is what keeps them apart.
 */

import { randomBytes } from 'node:crypto'
import { mkdir, readFile, rename, rm, stat, writeFile } from 'node:fs/promises'
import { join } from 'node:path'

const WAIT_MS = 3000
const STALE_MS = 10_000
const POLL_MS = 20

export class LockTimeout extends Error {}

export type Document = Readonly<Record<string, unknown>>

/** What the file holds: a document, nothing yet, or something that is not a document. */
export type Read =
  | { readonly kind: 'document'; readonly document: Document }
  | { readonly kind: 'missing' }
  | { readonly kind: 'corrupt' }

const isErrno = (error: unknown, code: string): boolean =>
  typeof error === 'object' && error !== null && (error as { code?: unknown }).code === code

export async function readShared(path: string): Promise<Read> {
  let text: string
  try {
    text = await readFile(path, 'utf8')
  } catch (error) {
    if (isErrno(error, 'ENOENT')) return { kind: 'missing' }
    throw error
  }
  try {
    const value: unknown = JSON.parse(text.replace(/^﻿/, ''))
    return typeof value === 'object' && value !== null && !Array.isArray(value)
      ? { kind: 'document', document: value as Document }
      : { kind: 'corrupt' }
  } catch {
    return { kind: 'corrupt' }
  }
}

export interface SharedFileOptions {
  /** File mode for new files (0o600 for files holding secrets). */
  readonly mode?: number
  readonly now?: () => number
}

/**
 * Runs `change` on the current document under the lock and writes what it returns; `null` leaves
 * the file as it is. Resolves with `change`'s result alongside.
 */
export async function changeShared<R>(
  path: string,
  change: (current: Read) => { readonly write: Document | null; readonly result: R },
  options: SharedFileOptions = {},
): Promise<R> {
  const now = options.now ?? Date.now
  const lock = `${path}.lock`
  const token = randomBytes(12).toString('hex')
  await acquire(lock, token, now)
  try {
    const current = await readShared(path)
    const { write, result } = change(current)
    if (write === null) return result
    if (current.kind === 'corrupt') await rename(path, `${path}.corrupt-${now()}`).catch(() => undefined)
    const temporary = `${path}.${token}.tmp`
    await writeFile(temporary, `${JSON.stringify(write, null, 2)}\n`, { mode: options.mode ?? 0o644 })
    if (!(await owns(lock, token))) {
      await rm(temporary, { force: true })
      throw new LockTimeout(`${path}: the lock was taken over while writing`)
    }
    await rename(temporary, path)
    return result
  } finally {
    if (await owns(lock, token)) await rm(lock, { recursive: true, force: true })
  }
}

async function acquire(lock: string, token: string, now: () => number): Promise<void> {
  const deadline = now() + WAIT_MS
  for (;;) {
    try {
      // oxlint-disable-next-line no-await-in-loop -- polling a lock
      await mkdir(lock)
      // oxlint-disable-next-line no-await-in-loop
      await writeFile(join(lock, 'owner'), token)
      return
    } catch (error) {
      if (!isErrno(error, 'EEXIST')) throw error
    }
    // oxlint-disable-next-line no-await-in-loop
    const age = await stat(lock).then(
      info => now() - info.mtimeMs,
      () => 0,
    )
    // oxlint-disable-next-line no-await-in-loop
    if (age > STALE_MS) await rm(lock, { recursive: true, force: true })
    else if (now() > deadline) throw new LockTimeout(`${lock} is held by another writer`)
    // oxlint-disable-next-line no-await-in-loop
    else await new Promise(resolve => setTimeout(resolve, POLL_MS))
  }
}

async function owns(lock: string, token: string): Promise<boolean> {
  try {
    return (await readFile(join(lock, 'owner'), 'utf8')) === token
  } catch {
    return false
  }
}
