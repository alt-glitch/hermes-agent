/**
 * The pending-input journal (`INVENTORY.md` §12; main's `lib/pendingInputs.ts` and the useQueue
 * fixes for "a draft lost when the gateway restarted mid-submit": the composer is the only copy
 * of an input until the journal holds it, so the record is written before the composer clears).
 *
 * For any crash point and any failed or ambiguous send (the server admitted it but the reply was
 * lost), after restarting and resending what the journal still holds, every input whose composer
 * was cleared is admitted exactly once (never lost, never sent twice); an input that crashed
 * before its record was written was never taken from the composer and is admitted at most once.
 * The journal is empty at the end. Real files; the server is a stand-in for the backend's request
 * ledger (a known request returns its first receipt).
 *
 * The broken variant (the composer cleared before the record is written) loses an input; the log
 * is `_refs/tmp/tui/broken/journal-clear-first.log`.
 */

import { afterAll, describe, expect, test } from 'bun:test'
import { existsSync, mkdirSync, mkdtempSync, readdirSync, rmSync, statSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import fc from 'fast-check'
import type { RequestId, SessionId } from '@hermes/wire'
import { App } from '../../src/app/app'
import { parseLaunch } from '../../src/launch'
import { Terminal } from '../../src/term/terminal'
import { Backend } from '../../src/wire/backend'
import { deliver, Journal, triage, type PendingInput } from '../../src/app/journal'

const homes: string[] = []
afterAll(() => {
  for (const home of homes) rmSync(home, { recursive: true, force: true })
})

/** Where the process dies while accepting an input. */
type Crash = 'none' | 'beforeClear' | 'inClear' | 'beforeSend' | 'afterAdmit' | 'inConfirm'
/** How the send itself goes when the process lives. */
type Wire = 'ok' | 'refused' | 'lostReply'

class Died extends Error {}

const SESSION = '20261210_120000_abcdef' as SessionId

/** The backend's ledger: one admission per request id (a known one returns its first receipt). */
class Ledger {
  readonly admitted = new Map<RequestId, string>()
  has(request: RequestId): boolean {
    return this.admitted.has(request)
  }
  send(request: RequestId, text: string): void {
    if (!this.admitted.has(request)) this.admitted.set(request, text)
  }
  /** Turns that carry this text: more than one means the client sent it under two requests. */
  count(text: string): number {
    return [...this.admitted.values()].filter(t => t === text).length
  }
}

function steps(
  input: PendingInput,
  crash: Crash,
  wire: Wire,
  ledger: Ledger,
  cleared: Set<RequestId>,
  unconfirmed: PendingInput[],
) {
  return {
    clear: () => {
      if (crash === 'beforeClear') throw new Died()
      cleared.add(input.request)
      if (crash === 'inClear') throw new Died()
    },
    send: async () => {
      await Promise.resolve()
      if (crash === 'beforeSend') throw new Died()
      if (wire === 'refused') throw new Error('refused')
      ledger.send(input.request, input.prepared ?? input.text)
      if (crash === 'afterAdmit') throw new Died()
      if (wire === 'lostReply') throw new Error('connection lost')
    },
    confirmed: () => {
      if (crash === 'inConfirm') throw new Died()
    },
    failed: (error: unknown) => {
      if (error instanceof Died) throw error
      unconfirmed.push(input)
    },
  }
}

const caseArb = fc.record({
  crash: fc.constantFrom<Crash>(
    'none',
    'none',
    'none',
    'beforeClear',
    'inClear',
    'beforeSend',
    'afterAdmit',
    'inConfirm',
  ),
  wire: fc.constantFrom<Wire>('ok', 'ok', 'refused', 'lostReply'),
  crashBeforeRecord: fc.boolean(),
})

describe('pending-input journal', () => {
  test('after any crash and resend, a cleared input is admitted exactly once', async () => {
    await fc.assert(
      fc.asyncProperty(fc.array(caseArb, { minLength: 1, maxLength: 8 }), async cases => {
        const home = mkdtempSync(join(tmpdir(), 'hermes-journal-'))
        homes.push(home)
        const ledger = new Ledger()
        const cleared = new Set<RequestId>()
        const all: PendingInput[] = []
        let journal = new Journal(home)
        let unconfirmed: PendingInput[] = []
        let n = 0

        /** A new process: what the journal holds is triaged against the server and resent. */
        const restart = async (): Promise<void> => {
          journal = new Journal(home)
          unconfirmed = []
          const { inputs, invalid } = journal.load(SESSION)
          expect(invalid).toEqual([])
          const { settled, pending } = triage(inputs, r => ledger.has(r))
          for (const input of settled) journal.remove(input.request)
          for (const input of pending) {
            await deliver(journal, home, input, steps(input, 'none', 'ok', ledger, cleared, []))
          }
        }

        for (const c of cases) {
          const input: PendingInput = {
            request: crypto.randomUUID() as RequestId,
            session: SESSION,
            text: `input ${n}`,
            display: `input ${n}`,
            prepared: `input ${n}`,
            createdAt: journal.stamp(),
            replaces: null,
          }
          n += 1
          all.push(input)
          if (c.crashBeforeRecord && c.crash !== 'none') {
            // Died before Enter's record: the text was still only in the composer.
            await restart()
            continue
          }
          try {
            await deliver(journal, home, input, steps(input, c.crash, c.wire, ledger, cleared, unconfirmed))
            const mode = statSync(join(journal.dir, '.')).mode & 0o777
            expect(mode).toBe(0o700)
          } catch (error) {
            if (!(error instanceof Died)) throw error
            await restart()
            continue
          }
          // Alt+K on each unconfirmed row: the same request again.
          for (const failed of unconfirmed.splice(0)) {
            await deliver(journal, home, failed, steps(failed, 'none', 'ok', ledger, cleared, []))
          }
        }

        for (const input of all) {
          if (cleared.has(input.request)) expect(ledger.count(input.text)).toBe(1)
          else expect(ledger.count(input.text)).toBeLessThanOrEqual(1)
        }
        // No directory at all: every case died before a record was written.
        const left = existsSync(journal.dir) ? readdirSync(journal.dir) : []
        expect(left.filter(name => name.endsWith('.json'))).toEqual([])
      }),
      // Every record is fsynced: a run is file-system bound.
      { numRuns: 100 },
    )
  }, 60_000)

  test("a record is main's format: 0600, named by its request, read back whole", () => {
    const home = mkdtempSync(join(tmpdir(), 'hermes-journal-'))
    homes.push(home)
    const journal = new Journal(home)
    const input: PendingInput = {
      request: crypto.randomUUID() as RequestId,
      session: SESSION,
      text: 'the number is {!echo six}',
      display: 'the number is {!echo six}',
      prepared: 'the number is six',
      createdAt: journal.stamp(),
      replaces: null,
    }
    journal.save(input, home)
    expect(statSync(join(journal.dir, `${input.request}.json`)).mode & 0o777).toBe(0o600)
    expect(journal.load(SESSION).inputs).toEqual([input])
    expect(journal.load('other' as SessionId).inputs).toEqual([])
  })
})

test('Alt+K stays available if the retry cannot be journaled', async () => {
  const home = mkdtempSync(join(tmpdir(), 'hermes-journal-retry-'))
  homes.push(home)
  const launch = parseLaunch({ HERMES_HOME: home }, [], '/work', '1')
  const app = new App(
    launch,
    new Terminal({ stdin: process.stdin, stdout: process.stdout }),
    new Backend({ ...launch, argv: [], env: {} }, () => {}),
    () => {},
  )
  app.render = () => {}
  app.session = SESSION
  const journal = app.inputs.journal
  const request = crypto.randomUUID() as RequestId
  const input = {
    request,
    session: SESSION,
    text: 'waiting',
    display: 'waiting',
    prepared: 'waiting',
    createdAt: journal.stamp(),
    replaces: null,
  }
  journal.save(input, home)
  app.inputs.reload(() => false)
  const pending = [{ request, text: 'waiting' }]
  expect(app.inputs.queue.unconfirmed).toEqual(pending)
  journal.save = () => {
    throw new Error('no space left')
  }
  app.inputs.retry()
  await new Promise(resolve => setTimeout(resolve, 0))
  expect(app.inputs.queue.unconfirmed).toEqual(pending)
  expect(app.transcript.rows().some(row => row.kind === 'note' && row.text.includes('no space left'))).toBe(
    true,
  )
  expect(journal.load(SESSION).inputs).toEqual([input])
})

test('a failed publication does not leave an extra copy of the input on disk', () => {
  const home = mkdtempSync(join(tmpdir(), 'hermes-journal-publication-'))
  homes.push(home)
  const journal = new Journal(home)
  const request = crypto.randomUUID() as RequestId
  mkdirSync(join(journal.dir, request + '.json'), { recursive: true })
  expect(() =>
    journal.save(
      {
        request,
        session: SESSION,
        text: 'draft',
        display: 'draft',
        prepared: 'draft',
        createdAt: journal.stamp(),
        replaces: null,
      },
      home,
    ),
  ).toThrow()
  expect(readdirSync(journal.dir)).toEqual([request + '.json'])
})
