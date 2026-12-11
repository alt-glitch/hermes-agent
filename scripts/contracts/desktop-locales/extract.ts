#!/usr/bin/env bun
// One-time migration: reads `main`'s desktop copy (base catalog, redesign overlay, feature-local
// tables, plugin bundles) and writes apps/desktop/locales/<locale>.json plus _untranslated.json.
// Rerunnable; the dump diff (dump-main.ts vs dump-new.ts) is what proves the output.
//
//   bun scripts/contracts/desktop-locales/extract.ts [main-desktop-root] [out-dir]

import { createRequire } from 'node:module'

import { COMPOSED } from './composed.ts'
import { makeConverter, Unconvertible } from './convert.ts'
import { loadHelpers } from './main-helpers.ts'
import { lookup, readSignatures } from './main-signatures.ts'
import { BUNDLED, dotted, leafPaths, loadMain, type Locale, segs, SHELLS } from './main-sources.ts'
import { argumentProblems, type Leaf } from './shape.ts'
import { EXTRA_LOCALES, MAIN_ROOT, newKey, tupleLabels } from './shared.ts'

const root = process.argv[2] ?? MAIN_ROOT
const outDir = process.argv[3] ?? `${import.meta.dir}/../../../apps/desktop/locales`

type Msg = string | string[] | { [k: string]: Msg }
type Tree = { [k: string]: Tree | Msg }

const sources = await loadMain(root)
const sigs = readSignatures(root)
const ts = createRequire(`${root}/package.json`)('typescript') as typeof import('typescript')
const conv = makeConverter(ts, await loadHelpers(root))

const messages = Object.fromEntries(BUNDLED.map(l => [l, {} as Tree])) as Record<Locale, Tree>
const portal = Object.fromEntries(BUNDLED.map(l => [l, {} as Record<string, Msg>])) as Record<Locale, Record<string, Msg>>
const failures: string[] = []
let converted = 0

function toMessage(value: unknown, sigKey: string, locale: string): Msg {
  const composed = COMPOSED[sigKey.replaceAll('\u0000', '.')]
  if (typeof value === 'string') return conv.compileText(value)
  if (typeof value === 'function') {
    const params = composed?.params ?? lookup(sigs.params, sigKey)
    if (!params) throw new Unconvertible('no declared signature')
    const src = composed ? composed.rewrite(value.toString()) : value.toString()
    return conv.convert({ src, locale, params })
  }
  if (Array.isArray(value)) {
    return value.map((el, i) => {
      const m = toMessage(el, typeof el === 'function' ? `${sigKey}\u0000*` : sigKey, locale)
      if (typeof m !== 'string') throw new Unconvertible(`list item ${i} is not a message`)
      return m
    })
  }
  throw new Unconvertible(`value is ${value === undefined ? 'missing' : typeof value}`)
}

function put(tree: Tree, path: string[], value: Msg) {
  let cur = tree
  for (const s of path.slice(0, -1)) cur = (cur[s] ??= {}) as Tree
  cur[path[path.length - 1]] = value
}

const untranslated: Record<string, { messages: string[]; portal: string[]; arguments: string[] }> = {}
for (const l of BUNDLED) if (l !== 'en') untranslated[l] = { messages: [], portal: [], arguments: [] }

for (const s of sources) {
  const nsSegs = s.ns ? s.ns.split('.') : []
  for (const p of leafPaths(s.template())) {
    const sigKey = [...nsSegs, ...segs(p)].join('\u0000')
    const labels = tupleLabels(sigs.tuples, sigKey)
    for (const locale of BUNDLED) {
      const per: Partial<Record<(typeof SHELLS)[number], Msg>> = {}
      for (const shell of SHELLS) {
        const value = s.value(locale, shell, p)
        try {
          let msg = toMessage(value, sigKey, locale)
          if (typeof value === 'function' || (Array.isArray(value) && value.some(v => typeof v === 'function'))) {
            converted += shell === 'classic' ? 1 : 0
          }
          if (labels && Array.isArray(msg)) msg = Object.fromEntries(labels.map((label, i) => [label, (msg as string[])[i]]))
          per[shell] = msg
        } catch (e) {
          if (!(e instanceof Unconvertible)) throw e
          failures.push(`${newKey(s.ns, p)}\t${locale}\t${shell}\t${e.message}\t${String(value).replace(/\s+/g, ' ').slice(0, 300)}`)
        }
      }
      if (per.classic === undefined || per.portal === undefined) continue
      put(messages[locale], [...nsSegs, ...segs(p)], per.classic)
      if (JSON.stringify(per.classic) !== JSON.stringify(per.portal)) {
        const key = newKey(s.ns, p)
        if (labels && !Array.isArray(per.portal) && typeof per.portal === 'object') {
          for (const label of labels) {
            const a = (per.classic as Record<string, Msg>)[label]
            const b = (per.portal as Record<string, Msg>)[label]
            if (JSON.stringify(a) !== JSON.stringify(b)) portal[locale][`${key}.${label}`] = b
          }
        } else portal[locale][key] = per.portal
      }
    }
    for (const l of BUNDLED) {
      if (l !== 'en' && s.untranslated(l).has(p)) {
        const key = newKey(s.ns, p)
        if (labels) untranslated[l].messages.push(...labels.map(label => `${key}.${label}`))
        else untranslated[l].messages.push(key)
      }
    }
  }
  for (const l of BUNDLED) if (l !== 'en') untranslated[l].portal.push(...s.portalGaps(l).map(p => newKey(s.ns, p)))
}

if (failures.length) {
  console.error(failures.join('\n'))
  console.error(`${failures.length} entries did not convert`)
  process.exit(1)
}

// Translations `main` ships that read other arguments than English (shape.ts): kept as `main`
// has them, listed for translators.
const flatTree = (t: Tree, prefix = ''): [string, Msg][] =>
  Object.entries(t).flatMap(([k, v]) =>
    typeof v === 'string' || Array.isArray(v) ? [[prefix + k, v] as [string, Msg]] : flatTree(v as Tree, `${prefix}${k}.`)
  )
const enFlat = new Map(flatTree(messages.en))
for (const l of BUNDLED) {
  if (l === 'en') continue
  const off = new Set<string>()
  for (const [k, v] of flatTree(messages[l])) if (argumentProblems(enFlat.get(k) as Leaf, v as Leaf).length) off.add(k)
  for (const [k, v] of Object.entries(portal[l])) {
    if (argumentProblems((portal.en[k] ?? enFlat.get(k)) as Leaf, v as Leaf).length) off.add(k)
  }
  untranslated[l].arguments = [...off]
}

const json = (v: unknown) => `${JSON.stringify(v, null, 2)}\n`
for (const l of BUNDLED) {
  const sortedPortal = Object.fromEntries(Object.entries(portal[l]).sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0)))
  await Bun.write(`${outDir}/${l}.json`, json({ locale: l, messages: messages[l], portal: sortedPortal }))
}
for (const l of Object.values(untranslated)) {
  l.messages.sort()
  l.portal.sort()
  l.arguments.sort()
}
await Bun.write(`${outDir}/_untranslated.json`, json(untranslated))

// Locales `main` ships copy for in one surface only (the model picker's filter strip): a partial
// file layered over English, reachable when a language pack selects that language.
for (const [l, { ns, read }] of Object.entries(EXTRA_LOCALES)) {
  const source = sources.find(s => s.ns === ns)!
  const tree: Tree = {}
  const table = (await read(root)) as Record<string, unknown>
  for (const p of leafPaths(source.template())) put(tree, [...ns.split('.'), ...segs(p)], toMessage(table[dotted(p)], '', l))
  await Bun.write(`${outDir}/${l}.json`, json({ locale: l, partial: true, messages: tree, portal: {} }))
}

console.log(`wrote ${BUNDLED.length} locales to ${outDir}; ${converted} function entries converted`)
process.exit(0)
