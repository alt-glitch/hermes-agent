#!/usr/bin/env bun
// What the new catalog renders, in dump-main.ts's row format: every key of every locale file,
// through the loader (apps/desktop/src/i18n/load.ts) and formatter, for both shells. A key `main`
// calls as a function is rendered with the same named arguments the golden file records for it
// (plus any argument composed.ts derives from them, as the UI will pass).
//
//   bun scripts/contracts/desktop-locales/dump-new.ts <golden.tsv[.gz]> [out.tsv]

import { gunzipSync } from 'node:zlib'

import { createTranslator, flatten, type LocaleFile, type Shell } from '../../../apps/desktop/src/i18n/load.ts'
import type { MessageArgs } from '../../../apps/desktop/src/i18n/format.ts'
import type { ListKey, MessageKey } from '../../../apps/desktop/src/i18n/types.ts'
import { COMPOSED } from './composed.ts'

const golden = process.argv[2]
const out = process.argv[3] ?? '/dev/stdout'
if (!golden) throw new Error('usage: dump-new.ts <golden.tsv[.gz]> [out.tsv]')

const localesDir = `${import.meta.dir}/../../../apps/desktop/locales`
const raw = new Uint8Array(await Bun.file(golden).arrayBuffer())
const goldenText = new TextDecoder().decode(golden.endsWith('.gz') ? gunzipSync(raw) : raw)

// key → the argument sets `main` was called with.
const argsByKey = new Map<string, Set<string>>()
for (const line of goldenText.split('\n')) {
  if (!line) continue
  const [key, , , args] = line.split('\t')
  if (args === '-') continue
  let set = argsByKey.get(key)
  if (!set) argsByKey.set(key, (set = new Set()))
  set.add(args)
}

const read = async (l: string) => (await Bun.file(`${localesDir}/${l}.json`).json()) as LocaleFile
const en = await read('en')
const shells: Shell[] = ['classic', 'portal']
const rows: string[] = []

const locales = (await Array.fromAsync(new Bun.Glob('*.json').scan(localesDir))).filter(f => !f.startsWith('_')).map(f => f.slice(0, -5))
for (const l of locales.sort()) {
  const own = await read(l)
  const files = own.partial ? [en, own] : [own]
  for (const shell of shells) {
    const tr = createTranslator(l, files, shell)
    for (const [key, leaf] of flatten(own.messages)) {
      const sets = argsByKey.get(key)
      const render = (args?: MessageArgs) =>
        Array.isArray(leaf) ? tr.list(key as ListKey, args) : tr.t(key as MessageKey, args)
      if (!sets) {
        rows.push(`${key}\t${l}\t${shell}\t-\t${JSON.stringify(render())}`)
        continue
      }
      for (const argsJson of sets) {
        const args = JSON.parse(argsJson) as Record<string, MessageArgs[string]>
        const derived = COMPOSED[key]?.args?.(args) ?? {}
        rows.push(`${key}\t${l}\t${shell}\t${argsJson}\t${JSON.stringify(render({ ...args, ...derived } as MessageArgs))}`)
      }
    }
  }
}

rows.sort((a, b) => (a < b ? -1 : a > b ? 1 : 0))
await Bun.write(out, `${rows.join('\n')}\n`)
console.error(`new: ${locales.length} locale files, ${rows.length} rows`)
process.exit(0)
