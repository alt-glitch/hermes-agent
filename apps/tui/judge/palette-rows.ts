/**
 * The rows main's slash palette offers, as data: `bun apps/tui/judge/palette-rows.ts` drives main's
 * terminal UI, types `/` (and `/mo`), walks the palette with Down to its end and writes every row
 * (`/name<TAB>description`, in the order shown) to `contracts/tui/palette-rows/`.
 *
 * The palette's rows are decided by main's backend and its TUI together (registry order, the
 * shared/terminal-only split, the commands the TUI cannot run), so the list is captured rather than
 * derived. It is the contract for what `commands.list` serves the terminal UI (plan, "needs from rpc").
 * A wide terminal keeps every description on one line.
 */

/* oxlint-disable no-await-in-loop -- one program, one key at a time */

import { mkdirSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { launchFor } from './targets'
import { Pty } from './terminal'
import { makeWorld, REPO } from './world'

const OUT = join(REPO, 'contracts', 'tui', 'palette-rows')
const QUERIES: Readonly<Record<string, string>> = { slash: '/', 'slash-mo': '/mo' }
const ROW = /^ *║ {1,2}(\/\S+) +(.*?) *║/

async function waitFor(pty: Pty, pattern: RegExp): Promise<void> {
  const deadline = Date.now() + 60_000
  while (!pattern.test((await pty.screen()).text.join('\n'))) {
    if (Date.now() > deadline) throw new Error(`timed out waiting for ${String(pattern)}`)
    await Bun.sleep(100)
  }
}

async function walk(query: string): Promise<string[]> {
  const world = await makeWorld('palette-rows', [], '')
  const pty = new Pty(launchFor('main', world, [], [400, 60]))
  try {
    await waitFor(pty, /ready/)
    await Bun.sleep(1500)
    for (const ch of query) {
      pty.write(ch)
      await Bun.sleep(60)
    }
    await Bun.sleep(1500)
    const order: string[] = []
    const description = new Map<string, string>()
    let lastNew = 0
    for (let step = 0; step < 400; step += 1) {
      const screen = await pty.screen()
      for (const row of screen.text) {
        const match = ROW.exec(row)
        if (match === null || description.has(match[1] ?? '')) continue
        description.set(match[1] ?? '', match[2] ?? '')
        order.push(match[1] ?? '')
        lastNew = step
      }
      // Down wraps at the end; a long stretch with no new row means every row was seen.
      if (step - lastNew > 20) break
      pty.write('\x1b[B')
      await Bun.sleep(120)
    }
    return order.map(name => `${name}\t${description.get(name) ?? ''}`)
  } finally {
    await pty.stop()
    await world.close()
  }
}

if (import.meta.main) {
  mkdirSync(OUT, { recursive: true })
  for (const [name, query] of Object.entries(QUERIES)) {
    const rows = await walk(query)
    writeFileSync(join(OUT, `${name}.tsv`), `${rows.join('\n')}\n`)
    process.stdout.write(`${name}: ${rows.length} rows\n`)
  }
}
