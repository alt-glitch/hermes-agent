#!/usr/bin/env bun
// What `main` renders for every desktop copy leaf: one row per (key, locale, shell, arguments),
//   key \t locale \t shell \t args-json \t rendered-json
// sorted. Reads `main`'s own modules (base catalog with the redesign overlay, every feature-local
// table, the plugin bundles) and calls every function with sample arguments built from its
// declared parameter types. Keys are the new catalog's keys: a labeled tuple (`[title,
// description]`) is two rows `<key>.title` / `<key>.description`, and composed.ts lists the few
// entries whose value takes a new shape.
//
//   bun scripts/contracts/desktop-locales/dump-main.ts [out.tsv] [main-desktop-root]

import { gzipSync } from 'node:zlib'

import { COMPOSED } from './composed.ts'
import { lookup, type Param, readSignatures } from './main-signatures.ts'
import { BUNDLED, leafPaths, loadMain, segs, SHELLS } from './main-sources.ts'
import { argSets, EXTRA_LOCALES, MAIN_ROOT, newKey, positional, tupleLabels } from './shared.ts'

const out = process.argv[2] ?? '/dev/stdout'
const root = process.argv[3] ?? MAIN_ROOT

// `count.toLocaleString()` with no locale formats with the operating system's locale. Each row is
// rendered as `main` renders on a system whose locale is the row's UI locale (the new catalog
// formats numbers with the message's locale).
let systemLocale = 'en'
const toLocaleString = Number.prototype.toLocaleString
Number.prototype.toLocaleString = function (this: number, locales?: Intl.LocalesArgument, options?: Intl.NumberFormatOptions) {
  return toLocaleString.call(this, locales ?? systemLocale, options)
}

const sources = await loadMain(root)
const sigs = readSignatures(root)
const rows: string[] = []
const stats = { keys: 0, functionKeys: 0, functionEntries: 0 }

const isFn = (v: unknown) => typeof v === 'function'
const callable = (v: unknown) => isFn(v) || (Array.isArray(v) && v.some(isFn))

/** String literals any locale's function compares an argument with (`kind === "search"`). */
function comparedLiterals(fns: unknown[]): string[] {
  const found = new Set<string>()
  for (const f of fns) {
    if (!isFn(f)) continue
    for (const m of String(f).matchAll(/!?===?\s*"([^"]*)"|"([^"]*)"\s*!?===?/g)) found.add(m[1] ?? m[2])
  }
  return [...found]
}

function row(key: string, locale: string, shell: string, args: string, rendered: unknown) {
  rows.push(`${key}\t${locale}\t${shell}\t${args}\t${JSON.stringify(rendered)}`)
}

for (const s of sources) {
  const nsSegs = s.ns ? s.ns.split('.') : []
  for (const p of leafPaths(s.template())) {
    const key = newKey(s.ns, p)
    const sigKey = [...nsSegs, ...segs(p)].join('\u0000')
    const labels = tupleLabels(sigs.tuples, sigKey)
    const values = BUNDLED.flatMap(l => SHELLS.map(sh => s.value(l, sh, p)))
    const composed = COMPOSED[key]
    stats.keys += labels ? labels.length : 1

    if (!values.some(callable)) {
      for (const l of BUNDLED) {
        for (const sh of SHELLS) {
          const v = s.render(l, sh, p, null)
          if (labels) labels.forEach((label, i) => row(`${key}.${label}`, l, sh, '-', (v as string[])[i]))
          else row(key, l, sh, '-', v)
        }
      }
      continue
    }

    stats.functionKeys++
    stats.functionEntries += BUNDLED.filter(l => SHELLS.some(sh => callable(s.value(l, sh, p)))).length
    const element = values.find(v => Array.isArray(v))
    const params: Param[] | undefined = lookup(sigs.params, element ? `${sigKey}\u0000*` : sigKey)
    if (!params) throw new Error(`no signature for ${key}`)
    const literals = comparedLiterals(values.flatMap(v => (Array.isArray(v) ? v : [v])))
    for (const args of argSets(params, () => literals)) {
      const argsJson = JSON.stringify(args)
      const call = positional(params, args)
      for (const l of BUNDLED) {
        systemLocale = l
        for (const sh of SHELLS) {
          const v = s.value(l, sh, p)
          let rendered = Array.isArray(v)
            ? v.map(item => (isFn(item) ? (item as (...a: unknown[]) => unknown)(...call) : item))
            : s.render(l, sh, p, call)
          if (composed?.mainValue) rendered = composed.mainValue(rendered)
          row(key, l, sh, argsJson, rendered)
        }
      }
    }
  }
}

// The model picker's Korean and Portuguese strips (shared.ts EXTRA_LOCALES).
for (const [l, { ns, read }] of Object.entries(EXTRA_LOCALES)) {
  const table = (await read(root)) as Record<string, unknown>
  for (const [k, v] of Object.entries(table)) for (const sh of SHELLS) row(`${ns}.${k}`, l, sh, '-', v)
}

rows.sort((a, b) => (a < b ? -1 : a > b ? 1 : 0))
const text = `${rows.join('\n')}\n`
await Bun.write(out, out.endsWith('.gz') ? gzipSync(text, { level: 9 }) : text)
console.error(
  `main: ${stats.keys} keys (${stats.functionKeys} function-valued, ${stats.functionEntries} locale functions), ` +
    `${BUNDLED.length} locales + ${Object.keys(EXTRA_LOCALES).length} partial, ${SHELLS.length} shells, ${rows.length} rows`
)
process.exit(0)
