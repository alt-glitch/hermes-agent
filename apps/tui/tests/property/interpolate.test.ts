/**
 * `{!cmd}` splicing (`INVENTORY.md` §4.7; main's `useSubmission.ts` `interpolate`, dokterdok N22:
 * a `{!cmd}` that could not run sent the model a placeholder such as `(error)` in place of output
 * the user expected).
 *
 * Commands finish in any order, yet each output lands where its `{!…}` stood and the text between
 * is untouched. When any command fails the whole message is refused: nothing reaches the server
 * and the journal still holds the input as typed (so it is kept for an edit or Alt+K). The commands
 * run through a stand-in with random delays; the journal is real files.
 *
 * The broken variant (outputs spliced in the order they finished) fails; the log is
 * `_refs/tmp/tui/broken/interpolate-finish-order.log`.
 */

import { afterAll, describe, expect, test } from 'bun:test'
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import fc from 'fast-check'
import type { RequestId, SessionId } from '@hermes/wire'
import { deliver, Journal, type PendingInput } from '../../src/app/journal'
import { interpolate } from '../../src/app/shell'

const homes: string[] = []
afterAll(() => {
  for (const home of homes) rmSync(home, { recursive: true, force: true })
})

const SESSION = '20261210_120000_abcdef' as SessionId

/** Plain text that cannot open a `{!`. */
const plainArb = fc.string({ maxLength: 8 }).map(s => s.replaceAll('{', '(').replaceAll('}', ')'))
const commandArb = fc.record({
  name: fc.stringMatching(/^[a-z]{1,6}$/),
  output: fc.string({ maxLength: 6 }),
  delay: fc.nat({ max: 4 }),
  fails: fc.boolean(),
})

describe('{!cmd} splicing', () => {
  test('outputs land in order; one failure refuses the whole send and keeps the input', async () => {
    await fc.assert(
      fc.asyncProperty(
        fc.array(fc.tuple(plainArb, commandArb), { minLength: 1, maxLength: 5 }),
        plainArb,
        fc.boolean(),
        async (pieces, end, anyFails) => {
          const commands = pieces.map(([, c], i) => ({
            ...c,
            name: `${c.name}${i}`,
            fails: anyFails && c.fails,
          }))
          const text = pieces.map(([before], i) => `${before}{!${commands[i]?.name}}`).join('') + end
          const expected = pieces.map(([before], i) => `${before}${commands[i]?.output}`).join('') + end
          const failing = commands.some(c => c.fails)
          const run = (name: string): Promise<string> => {
            const command = commands.find(c => c.name === name)
            return new Promise((resolve, reject) =>
              setTimeout(
                () =>
                  command?.fails === true
                    ? reject(new Error(`${name} failed`))
                    : resolve(command?.output ?? ''),
                command?.delay ?? 0,
              ),
            )
          }

          const home = mkdtempSync(join(tmpdir(), 'hermes-interp-'))
          homes.push(home)
          const journal = new Journal(home)
          const sent: string[] = []
          let refused: unknown = null
          const input: PendingInput = {
            request: crypto.randomUUID() as RequestId,
            session: SESSION,
            text,
            display: text,
            prepared: null,
            createdAt: journal.stamp(),
            replaces: null,
          }
          await deliver(journal, home, input, {
            clear: () => undefined,
            send: async () => {
              sent.push(await interpolate(input.text, run))
            },
            confirmed: () => undefined,
            failed: error => {
              refused = error
            },
          })

          if (failing) {
            expect(sent).toEqual([])
            expect(refused).not.toBeNull()
            expect(journal.load(SESSION).inputs.map(i => i.text)).toEqual([text])
          } else {
            expect(sent).toEqual([expected])
            expect(journal.load(SESSION).inputs).toEqual([])
          }
        },
      ),
      { numRuns: 100 },
    )
  }, 60_000)
})
