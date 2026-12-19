/**
 * The pending-input journal: `$HERMES_HOME/tui-pending-inputs/<request>.json`, one file per input
 * this client accepted from the composer and the server has not confirmed (`INVENTORY.md` §12).
 * A record is written (0600 in a 0700 directory, fsync, rename, fsync of the directory) before the
 * composer clears, and removed once the server's receipt arrives, so a crash between the two
 * leaves the input on disk. The server's request ledger makes a resend under the same request id
 * safe: a known request returns its first receipt (`duplicate: true`), never a second turn.
 *
 * The file format is main's (`ui-tui/src/lib/pendingInputs.ts`), so inputs a crashed main left
 * behind come back too: `submissionId`, `destination {sid, storedSid, profileHome}`, `display`,
 * `text`, `preparedText`, `createdAt`, `attempted`. `replaces` is ours: the request an edited
 * input stands in for.
 */

import { randomUUID } from 'node:crypto'
import {
  closeSync,
  fsyncSync,
  lstatSync,
  statSync,
  mkdirSync,
  openSync,
  readdirSync,
  readFileSync,
  renameSync,
  rmSync,
  writeFileSync,
} from 'node:fs'
import { join, resolve } from 'node:path'
import {
  field,
  isId,
  parseId,
  parseJson,
  type AttachmentId,
  type Json,
  type RequestId,
  type SessionId,
} from '@hermes/wire'
import { errnoCode } from '../errors'

export interface PendingInput {
  readonly request: RequestId
  readonly session: SessionId
  /** What the user typed (with `{!cmd}` still in it), shown in the strip. */
  readonly text: string
  readonly display: string
  /** The text sent, once its `{!cmd}`s ran: a resend under the same request must carry the same text. */
  readonly prepared: string | null
  readonly createdAt: number
  /** A queued input edited in place: the request it replaces (see `app.ts` reload). */
  readonly replaces: RequestId | null
  readonly attachments?: readonly AttachmentId[]
  /** A spoken message's note to the model (`turn.send` guidance); kept in memory only, not in the journal. */
  readonly guidance?: string
}

const NAME = /^[0-9a-f-]{36}\.json$/

export class Journal {
  readonly dir: string
  private lastCreated = 0
  private owner: string | undefined
  private directory: string | undefined

  constructor(
    readonly home: string,
    private readonly now: () => number = Date.now,
    private readonly profile?: () => string | undefined,
  ) {
    this.dir = join(home, 'tui-pending-inputs')
    try {
      this.check()
    } catch {
      // An unavailable home still allows startup. Recheck before any operation.
    }
  }

  /** A late reply must never remove another profile's pending request after a handoff. */
  private check(create = false): void {
    if (create && !this.owner) mkdirSync(this.home, { recursive: true, mode: 0o700 })
    const root = statSync(this.home, { bigint: true })
    const owner = root.dev + ':' + root.ino
    if (!root.isDirectory() || (this.owner && this.owner !== owner))
      throw new Error('Profile directory changed')
    this.owner = owner
    if (create && !this.directory) mkdirSync(this.dir, { recursive: true, mode: 0o700 })
    const dir = lstatSync(this.dir, { bigint: true })
    const directory = dir.dev + ':' + dir.ino
    if (!dir.isDirectory() || (this.directory && this.directory !== directory))
      throw new Error('Unsafe pending input directory')
    this.directory = directory
  }

  /** A strictly increasing stamp: records load in the order they were made. */
  stamp(): number {
    this.lastCreated = Math.max(this.now(), this.lastCreated + 1)
    return this.lastCreated
  }

  /** Durable before it returns; throws when it could not be written (the caller keeps the draft). */
  save(input: PendingInput, home: string): void {
    if (home !== this.home) throw new Error('Wrong profile for pending input')
    this.check(true)
    const path = join(this.dir, `${input.request}.json`)
    const temporary = `${path}.${randomUUID()}.tmp`
    const record = {
      submissionId: input.request,
      destination: {
        sid: input.session,
        storedSid: input.session,
        profileHome: home,
        profile: this.profile?.(),
      },
      display: input.display,
      text: input.text,
      preparedText: input.prepared ?? undefined,
      createdAt: input.createdAt,
      attempted: true,
      replaces: input.replaces,
      attachments: input.attachments,
    }
    const fd = openSync(temporary, 'wx', 0o600)
    try {
      try {
        writeFileSync(fd, JSON.stringify(record))
        fsyncSync(fd)
      } finally {
        closeSync(fd)
      }
      this.check()
      renameSync(temporary, path)
    } catch (error) {
      try {
        this.check()
        rmSync(temporary, { force: true })
      } catch {
        // Leave cleanup to the original owner if the profile changed.
      }
      throw error
    }
    this.sync()
  }

  remove(request: RequestId): void {
    try {
      this.check()
      rmSync(join(this.dir, `${request}.json`), { force: true })
      this.sync()
    } catch {
      // A record left behind is confirmed again at the next start; nothing is sent twice.
    }
  }

  /** This session's records, oldest first, and the names of files that are not records. */
  load(session: SessionId): { inputs: PendingInput[]; invalid: string[] } {
    let names: string[]
    try {
      this.check()
      names = readdirSync(this.dir)
    } catch {
      return { inputs: [], invalid: [] }
    }
    const inputs: PendingInput[] = []
    const invalid: string[] = []
    for (const name of names.filter(n => NAME.test(n))) {
      let text: string
      try {
        const path = join(this.dir, name)
        const info = lstatSync(path)
        if (!info.isFile() || info.nlink !== 1) {
          invalid.push(name)
          continue
        }
        text = readFileSync(path, 'utf8')
      } catch (error) {
        // Gone meanwhile: another client confirmed it.
        if (errnoCode(error) !== 'ENOENT') invalid.push(name)
        continue
      }
      const input = parseRecord(parseJson(text), name, this.home, this.profile?.())
      if (input === null) invalid.push(name)
      else if (input.session === session) inputs.push(input)
    }
    return { inputs: inputs.toSorted((a, b) => a.createdAt - b.createdAt), invalid }
  }

  private sync(): void {
    if (process.platform === 'win32') return
    const fd = openSync(this.dir, 'r')
    try {
      fsyncSync(fd)
    } finally {
      closeSync(fd)
    }
  }
}

/** A record as main or this client wrote it; null when it is not one. */
export function parseRecord(
  raw: Json | undefined,
  name: string,
  home: string,
  profile?: string,
): PendingInput | null {
  const request = field(raw, 'submissionId')
  const text = field(raw, 'text')
  const display = field(raw, 'display')
  const owner = field(raw, 'ownerDestination') ?? field(raw, 'destination')
  const session = field(owner, 'storedSid') ?? field(owner, 'sid')
  const root = field(owner, 'profileHome')
  if (typeof root !== 'string' || !root || resolve(root) !== resolve(home)) return null
  const declared = field(owner, 'profile')
  if (declared !== undefined && declared !== profile) return null
  // An attempted legacy operation has no canonical delivery receipt. Never turn
  // a control action or an ambiguous submission into a fresh user message.
  if (field(raw, 'legacyAttempted') || field(raw, 'controlMethod')) return null
  const ids = field(raw, 'attachments')
  const attachments: AttachmentId[] = []
  if (ids !== undefined) {
    if (!Array.isArray(ids)) return null
    for (const id of ids) {
      if (typeof id !== 'string' || !isId('AttachmentId', id)) return null
      attachments.push(id)
    }
  }
  const createdAt = field(raw, 'createdAt')
  const replaces = field(raw, 'replaces')
  const prepared = field(raw, 'preparedText')
  if (
    replaces !== undefined &&
    replaces !== null &&
    (typeof replaces !== 'string' || !isId('RequestId', replaces))
  )
    return null
  if (prepared !== undefined && prepared !== null && typeof prepared !== 'string') return null
  if (typeof request !== 'string' || `${request}.json` !== name || !isId('RequestId', request)) return null
  if (typeof text !== 'string' || typeof display !== 'string' || typeof session !== 'string') return null
  if (!isId('SessionId', session)) return null
  return {
    request,
    session,
    ...(attachments.length ? { attachments } : {}),
    text,
    display,
    prepared: typeof prepared === 'string' ? prepared : null,
    createdAt: typeof createdAt === 'number' ? createdAt : 0,
    replaces: typeof replaces === 'string' ? parseId('RequestId', replaces) : null,
  }
}

/** The steps of accepting one input, in the order that keeps it safe. */
export interface Delivery {
  /** Empty the composer: only after the record is on disk is the composer not the only copy. */
  readonly clear: () => void
  readonly send: () => Promise<void>
  readonly confirmed: () => void
  readonly failed: (error: unknown) => void
}

/**
 * Journal `input`, clear the composer, send; on the receipt drop the record, on a failure keep it
 * (the input shows as unconfirmed and Alt+K resends it under the same request id). Throws, before
 * anything else happens, when the journal could not be written: the composer keeps the draft.
 */
export async function deliver(
  journal: Journal,
  home: string,
  input: PendingInput,
  steps: Delivery,
): Promise<void> {
  journal.save(input, home)
  steps.clear()
  try {
    await steps.send()
  } catch (error) {
    steps.failed(error)
    return
  }
  journal.remove(input.request)
  steps.confirmed()
}

/**
 * Records found at start, sorted by what the server knows (`known`: the request is in the stored
 * transcript or waits in the session's queue). A known request was delivered: its record goes. An
 * edit whose original is still known never took effect (the crash came before the original was
 * taken out): it goes too. The rest were never confirmed: they show as unconfirmed rows.
 */
export function triage(
  inputs: readonly PendingInput[],
  known: (request: RequestId) => boolean,
): { settled: PendingInput[]; pending: PendingInput[] } {
  const settled: PendingInput[] = []
  const pending: PendingInput[] = []
  for (const input of inputs) {
    if (known(input.request) || (input.replaces !== null && known(input.replaces))) settled.push(input)
    else pending.push(input)
  }
  return { settled, pending }
}
