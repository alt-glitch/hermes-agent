/**
 * The machine-root JSON files shared with the Python writers (`gateway-connections.json`, its
 * tokens file, `ui-preferences.json`), and the lock protocol both languages keep:
 *
 * - The lock is the directory `<file>.lock` (mkdir is atomic everywhere) holding an `owner` file
 *   with a token. A writer waits up to 3 s for it and breaks a lock older than 10 s.
 * - Before replacing the file the writer checks the lock is still its own: a lock broken as stale
 *   and taken by another writer means replacing now could drop that writer's save.
 * - The file is replaced by a temporary file renamed over it, mode 0600.
 * - Only ENOENT means "no file". A file that will not parse is kept aside as `<file>.corrupt-<ms>`
 *   before the next write; any other read error refuses the write.
 */

import { randomBytes } from 'node:crypto'
import { copyFileSync, readFileSync, renameSync, rmSync, statSync, writeFileSync } from 'node:fs'
import { mkdir, rm, writeFile } from 'node:fs/promises'
import { basename, dirname, join } from 'node:path'
import { s } from '@hermes/desktop-ipc'
import type { JsonRecord } from '@hermes/desktop-ipc'
import { errnoCode, errorMessage } from './errors.ts'

/** A shared file's top-level object (or one object inside it), before a decoder has read it. */
export type Doc = JsonRecord

export interface DocRead {
  /** The parsed object, or null when there is no file or it does not parse. */
  readonly doc: Doc | null
  readonly corrupt: boolean
}

export interface LockTiming {
  readonly waitMs: number
  readonly staleMs: number
  readonly pollMs: number
}

export const LOCK_TIMING: LockTiming = { waitMs: 3000, staleMs: 10_000, pollMs: 20 }

export class StoreBusy extends Error {
  constructor(file: string) {
    super(`${basename(file)} is busy; another Hermes is writing it`)
  }
}

const isObject = (value: unknown): value is Doc => s.isRecord(value)

const DOC = s.record(s.unknown)

/** Reads a JSON object file; throws on any read error but a missing file. */
export function readDoc(file: string): DocRead {
  let raw: string
  try {
    raw = readFileSync(file, 'utf8')
  } catch (error) {
    if (errnoCode(error) === 'ENOENT') return { doc: null, corrupt: false }
    throw new Error(`${basename(file)} is unreadable: ${errorMessage(error)}`, { cause: error })
  }
  // Unparseable is "no document", kept aside on the next write.
  const parsed = s.parseJsonText(DOC, raw.replace(/^﻿/, ''))
  return parsed.ok ? { doc: parsed.value, corrupt: false } : { doc: null, corrupt: true }
}

/** Reads a JSON object file for import only: anything but an object reads as null. */
export function readLoose(file: string): Doc | null {
  try {
    return readDoc(file).doc
  } catch {
    return null
  }
}

const sleep = (ms: number): Promise<void> => new Promise(resolve => setTimeout(resolve, ms))

/**
 * Runs `body` holding the file's lock. `body` gets `stillOurs`, true while no other writer has
 * broken and taken the lock; `replaceDoc` checks it right before the rename.
 */
export async function withLock<T>(
  file: string,
  body: (stillOurs: () => boolean) => Promise<T> | T,
  timing: LockTiming = LOCK_TIMING,
  now: () => number = Date.now,
): Promise<T> {
  const lock = `${file}.lock`
  const owner = join(lock, 'owner')
  const token = `${process.pid}-${randomBytes(8).toString('hex')}`
  await mkdir(dirname(file), { recursive: true })
  const deadline = now() + timing.waitMs
  for (;;) {
    try {
      // oxlint-disable-next-line no-await-in-loop -- polling for the lock
      await mkdir(lock)
      break
    } catch (error) {
      if (errnoCode(error) !== 'EEXIST') throw error
      breakIfStale(lock, timing.staleMs, now)
      if (now() > deadline) throw new StoreBusy(file)
      // oxlint-disable-next-line no-await-in-loop
      await sleep(timing.pollMs)
    }
  }
  const stillOurs = (): boolean => {
    try {
      return readFileSync(owner, 'utf8') === token
    } catch {
      return false
    }
  }
  try {
    try {
      await writeFile(owner, token, 'utf8')
    } catch (error) {
      // Broken as stale before we could sign it: it is someone else's now.
      if (errnoCode(error) === 'ENOENT') throw new StoreBusy(file)
      throw error
    }
    return await body(stillOurs)
  } finally {
    if (stillOurs()) await rm(lock, { recursive: true, force: true })
  }
}

function breakIfStale(lock: string, staleMs: number, now: () => number): void {
  try {
    if (now() - statSync(lock).mtimeMs > staleMs) rmSync(lock, { recursive: true, force: true })
  } catch {
    // Gone already, or taken again: the next mkdir decides.
  }
}

/**
 * Replaces the file with `doc`. The ownership check runs after the temporary file is written,
 * right before the rename, and nothing of this process runs in between.
 */
export function replaceDoc(file: string, doc: Doc, corrupt: boolean, stillOurs: () => boolean): void {
  if (corrupt) copyFileSync(file, `${file}.corrupt-${Date.now()}`)
  const temporary = join(
    dirname(file),
    `.${basename(file)}.${process.pid}.${randomBytes(4).toString('hex')}.tmp`,
  )
  try {
    writeFileSync(temporary, `${JSON.stringify(doc, null, 2)}\n`, { encoding: 'utf8', mode: 0o600 })
    if (!stillOurs()) throw new StoreBusy(file)
    renameSync(temporary, file)
  } catch (error) {
    rmSync(temporary, { force: true })
    throw error
  }
}

/** The file's identity right now, to tell whether another writer replaced it. */
export function stampOf(file: string): string {
  try {
    const stat = statSync(file)
    return `${stat.mtimeMs}:${stat.size}:${stat.ino}`
  } catch {
    return 'missing'
  }
}

export const revisionOf = (doc: Doc | null): number => {
  const revision = doc?.['revision']
  return typeof revision === 'number' && Number.isInteger(revision) ? revision : 0
}

export { isObject }
