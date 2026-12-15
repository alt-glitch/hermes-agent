/**
 * desktop.log's newest lines in memory (main/log.ts `recent`, main's `hermesLog`): the boot failure
 * screen's "Show recent logs" reads them through `log.recent`. The 300 newest lines written, oldest
 * first, the same text as the file holds.
 */

import { afterAll, expect, test } from 'bun:test'
import { mkdtempSync, readFileSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import fc from 'fast-check'

import { FileLogger } from '../../main/log.ts'

const dir = mkdtempSync(join(process.env['DESKTOP_TEST_TMP'] ?? tmpdir(), 'log-recent-'))
afterAll(() => rmSync(dir, { recursive: true, force: true }))

test('recent holds the newest 300 lines written, oldest first, as the file has them', () => {
  let run = 0
  fc.assert(
    fc.property(fc.integer({ min: 0, max: 700 }), count => {
      run += 1
      const path = join(dir, `desktop-${run}.log`)
      const log = new FileLogger(path)
      for (let i = 0; i < count; i += 1) log.info('test', `line ${i}`)
      log.flush()
      const recent = log.recent()
      expect(recent).toHaveLength(Math.min(count, 300))
      expect(recent.map(line => line.slice(line.indexOf('test: ')))).toEqual(
        Array.from(
          { length: Math.min(count, 300) },
          (_, i) => `test: line ${count - Math.min(count, 300) + i}`,
        ),
      )
      if (count > 0)
        expect(readFileSync(path, 'utf8').trim().split('\n').slice(-recent.length)).toEqual([...recent])
    }),
    { numRuns: 40 },
  )
})
