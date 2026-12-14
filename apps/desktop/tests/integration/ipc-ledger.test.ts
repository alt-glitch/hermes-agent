/**
 * The IPC ledger: every one of `main`'s preload channels has one row saying what became of it here.
 *
 * `contracts/desktop/seam.json` lists the 307 channels `main`'s preload bridged (generated from
 * `main`'s source by `scripts/contracts/desktop/seam.py`). `contracts/desktop/ipc-ledger.tsv` gives each
 * a verdict:
 * - `kept`: the same thing under this app's channel (or channels) named in `target`;
 * - `merged`: folded into another channel, a boot fact, a wire verb or a shared constant;
 * - `not-needed`: gone on purpose, which only an operator decision (`spec:6.N`) or a REASONS row
 *   (`reasons:<words of the row>`) can say;
 * - `missing`: not built yet. The set can only shrink (`MISSING_AT_MOST` goes down, never up).
 *
 * A target names something that must exist: `ipc:<channel>` in the channel table, `wire:<method>` in
 * the generated wire contract, `boot:<fact>` a boot fact, `file:<path>` a file of this repository.
 */

import { describe, expect, test } from 'bun:test'
import { existsSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { channels } from '@hermes/desktop-ipc'
import type { BootFacts } from '@hermes/desktop-ipc'

const ROOT = join(import.meta.dir, '../../../..')
/** Lowered each time a missing row is built; raising it is a scope cut and is not allowed. */
const MISSING_AT_MOST = 90

const bootKeys = {
  window: true,
  platform: true,
  arch: true,
  version: true,
  packaged: true,
  desktopPlugins: true,
  locale: true,
  dark: true,
  titleBar: true,
  flags: true,
  translucency: true,
} as const satisfies Record<keyof BootFacts, true>

const VERDICTS = ['kept', 'merged', 'not-needed', 'missing'] as const
type Verdict = (typeof VERDICTS)[number]

interface Row {
  readonly line: number
  readonly channel: string
  readonly verdict: Verdict
  readonly targets: readonly string[]
  readonly reason: string
}

const isVerdict = (value: string): value is Verdict => (VERDICTS as readonly string[]).includes(value)

function readLedger(): Row[] {
  const [header, ...lines] = readFileSync(join(ROOT, 'contracts/desktop/ipc-ledger.tsv'), 'utf8')
    .trimEnd()
    .split('\n')
  expect(header).toBe('main_channel\tverdict\ttarget\treason')
  return lines.map((text, index) => {
    const cells = text.split('\t')
    expect(cells, `ledger line ${index + 2}`).toHaveLength(4)
    const [channel = '', verdict = '', target = '', reason = ''] = cells
    if (!isVerdict(verdict))
      throw new Error(`ledger line ${index + 2}: unknown verdict ${JSON.stringify(verdict)}`)
    return { line: index + 2, channel, verdict, targets: target.split(' ').filter(Boolean), reason }
  })
}

function mainChannels(): string[] {
  const seam: unknown = JSON.parse(readFileSync(join(ROOT, 'contracts/desktop/seam.json'), 'utf8'))
  if (typeof seam !== 'object' || seam === null || !('ipc' in seam)) throw new Error('seam.json has no ipc')
  const ipc = seam.ipc
  if (typeof ipc !== 'object' || ipc === null || !('channels' in ipc) || !Array.isArray(ipc.channels)) {
    throw new Error('seam.json ipc has no channels')
  }
  return ipc.channels.map((row: unknown) => {
    if (typeof row !== 'object' || row === null || !('channel' in row) || typeof row.channel !== 'string') {
      throw new Error('seam.json ipc channel without a name')
    }
    return row.channel
  })
}

/** The method and event names of the generated wire contract (its `METHODS` and `EVENTS` tables). */
function wireNames(): Set<string> {
  const text = readFileSync(join(ROOT, 'packages/wire/src/contract.ts'), 'utf8')
  return new Set([...text.matchAll(/^ {2}"([a-z_]+(?:\.[a-z_]+)+)": \{/gm)].map(match => match[1] ?? ''))
}

const reasons = (): string => readFileSync(join(ROOT, 'contracts/intended/REASONS.md'), 'utf8')

function targetProblem(target: string, wire: Set<string>): string | null {
  const colon = target.indexOf(':')
  const kind = target.slice(0, colon)
  const name = target.slice(colon + 1)
  switch (kind) {
    case 'ipc':
      return Object.hasOwn(channels, name) ? null : `no channel ${name}`
    case 'wire':
      return wire.has(name) ? null : `no wire method ${name}`
    case 'boot':
      return Object.hasOwn(bootKeys, name) ? null : `no boot fact ${name}`
    case 'file':
      return existsSync(join(ROOT, name)) ? null : `no file ${name}`
    case 'spec':
      return /^6\.\d+$/.test(name) ? null : `not a SPEC section 6 item: ${name}`
    case 'reasons':
      return reasons().includes(name) ? null : `no REASONS row containing ${JSON.stringify(name)}`
    default:
      return `unknown target kind in ${JSON.stringify(target)}`
  }
}

describe('the IPC ledger of main’s 307 preload channels', () => {
  const rows = readLedger()
  const wire = wireNames()

  test('every channel of main has exactly one row, and no row names a channel main did not have', () => {
    const ledger = rows.map(row => row.channel)
    expect(new Set(ledger).size).toBe(ledger.length)
    expect(ledger.toSorted()).toEqual(mainChannels().toSorted())
  })

  test('every target exists in this tree', () => {
    const problems = rows.flatMap(row =>
      row.targets.flatMap(target => {
        const problem = targetProblem(target, wire)
        return problem === null ? [] : [`line ${row.line} ${row.channel}: ${problem}`]
      }),
    )
    expect(problems).toEqual([])
  })

  test('kept and merged rows name where the behaviour went; every row says why', () => {
    const bad = rows.filter(
      row =>
        row.reason.trim() === '' ||
        ((row.verdict === 'kept' || row.verdict === 'merged') && row.targets.length === 0) ||
        (row.verdict === 'missing' && row.targets.length > 0),
    )
    expect(bad.map(row => `line ${row.line} ${row.channel}`)).toEqual([])
  })

  test('a channel is not-needed only by an operator decision or a REASONS row', () => {
    const bad = rows.filter(
      row =>
        row.verdict === 'not-needed' &&
        !row.targets.some(target => target.startsWith('spec:') || target.startsWith('reasons:')),
    )
    expect(bad.map(row => `line ${row.line} ${row.channel}`)).toEqual([])
  })

  test('the missing set only shrinks', () => {
    const missing = rows.filter(row => row.verdict === 'missing')
    expect(missing.length).toBeLessThanOrEqual(MISSING_AT_MOST)
  })
})
