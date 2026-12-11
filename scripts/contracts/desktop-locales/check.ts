#!/usr/bin/env bun
// Checks the desktop locale files against English; prints every problem and exits 1 on any:
//  - every bundled locale file has exactly English's keys, each a message or a list as in English,
//    and no two paths flatten to the same dotted key; a partial file has only English keys;
//  - a portal map holds only English keys of the same kind, and has every key English's portal
//    map has unless _untranslated.json lists it as a portal gap;
//  - every message parses and reads English's arguments the same way (shape.ts), unless
//    _untranslated.json lists the key under `arguments` (`main`'s own exceptions); a listed key
//    that matches English is reported too, so the list only shrinks;
//  - _untranslated.json names only English keys;
//  - free-tier copy never says guest, anonymous or claim.
//
//   bun scripts/contracts/desktop-locales/check.ts [locales-dir]

import { parseMessage } from '../../../apps/desktop/src/i18n/format.ts'
import type { LocaleFile, MessageTree } from '../../../apps/desktop/src/i18n/load.ts'
import { argumentProblems, type Leaf } from './shape.ts'

const dir = process.argv[2] ?? `${import.meta.dir}/../../../apps/desktop/locales`
const BUNDLED = ['en', 'zh', 'zh-hant', 'ja', 'ar', 'ru', 'fr', 'de', 'es']
const problems: string[] = []
const problem = (s: string) => problems.push(s)

function flat(tree: MessageTree, where: string): Map<string, Leaf> {
  const out = new Map<string, Leaf>()
  const walk = (node: MessageTree, prefix: string) => {
    for (const [k, v] of Object.entries(node)) {
      const key = prefix + k
      if (typeof v === 'string' || (Array.isArray(v) && v.every(x => typeof x === 'string'))) {
        if (out.has(key)) problem(`${where}: two paths flatten to ${key}`)
        out.set(key, v as Leaf)
      } else if (typeof v === 'object' && v !== null && !Array.isArray(v)) walk(v as MessageTree, `${key}.`)
      else problem(`${where}: ${key} is neither a message, a list of messages nor a group`)
    }
  }
  walk(tree, '')
  return out
}

const kind = (v: Leaf) => (Array.isArray(v) ? 'list' : 'message')
const parses = (v: Leaf, where: string) => {
  for (const m of Array.isArray(v) ? v : [v]) {
    try {
      parseMessage(m)
    } catch (e) {
      problem(`${where}: ${(e as Error).message}`)
      return false
    }
  }
  return true
}

const read = async (name: string) => (await Bun.file(`${dir}/${name}.json`).json()) as LocaleFile
const en = await read('en')
const enFlat = flat(en.messages, 'en')
const enPortal = new Map(Object.entries(en.portal ?? {})) as Map<string, Leaf>
type Lists = { messages: string[]; portal: string[]; arguments: string[] }
const untranslated = (await Bun.file(`${dir}/_untranslated.json`).json()) as Record<string, Lists>
const excused = new Set<string>()

/** `v` stands where English has `base` (`key` in `locale`, shown as `where`). */
function compare(locale: string, key: string, base: Leaf | undefined, v: Leaf, where: string) {
  if (base === undefined) return problem(`${where}: ${key} is not an English key`)
  if (kind(base) !== kind(v)) return problem(`${where}: ${key} is a ${kind(v)}, English has a ${kind(base)}`)
  if (!parses(v, `${where} ${key}`) || !parses(base, `en ${key}`)) return
  const why = argumentProblems(base, v)
  const listed = untranslated[locale]?.arguments.includes(key)
  if (why.length && !listed) problem(`${where} ${key}: ${why.join('; ')}`)
  if (listed && why.length) excused.add(`${locale}\u0000${key}`)
}

const files = (await Array.fromAsync(new Bun.Glob('*.json').scan(dir))).filter(f => !f.startsWith('_')).map(f => f.slice(0, -5))
for (const b of BUNDLED) if (!files.includes(b)) problem(`missing locale file ${b}.json`)
let messages = 0
for (const l of files.sort()) {
  const file = await read(l)
  if (file.locale !== l) problem(`${l}.json: locale is ${JSON.stringify(file.locale)}`)
  if (file.partial && BUNDLED.includes(l)) problem(`${l}: a bundled locale cannot be partial`)
  const own = l === 'en' ? enFlat : flat(file.messages, l)
  if (!file.partial) for (const k of enFlat.keys()) if (!own.has(k)) problem(`${l}: missing ${k}`)
  for (const [k, v] of own) {
    if (l === 'en') parses(v, `en ${k}`)
    else compare(l, k, enFlat.get(k), v, l)
  }
  const portal = Object.entries(file.portal ?? {}) as [string, Leaf][]
  for (const [k, v] of portal) {
    // The portal wording answers to English's portal wording where there is one.
    if (l === 'en') {
      if (!enFlat.has(k)) problem(`en portal: ${k} is not an English key`)
      else if (kind(enFlat.get(k)!) !== kind(v)) problem(`en portal: ${k} changes kind`)
      else parses(v, `en portal ${k}`)
    } else compare(l, k, enPortal.get(k) ?? enFlat.get(k), v, `${l} portal`)
  }
  if (!file.partial && l !== 'en') {
    const gaps = new Set(untranslated[l]?.portal ?? [])
    for (const k of enPortal.keys()) {
      if (!Object.hasOwn(file.portal ?? {}, k) && !gaps.has(k)) problem(`${l}: portal wording for ${k} is missing and not listed as a gap`)
    }
  }
  messages += own.size + portal.length
}

for (const [l, lists] of Object.entries(untranslated)) {
  if (!BUNDLED.includes(l) || l === 'en') problem(`_untranslated.json: ${l} is not a translated bundled locale`)
  for (const k of [...lists.messages, ...lists.portal, ...lists.arguments]) {
    if (!enFlat.has(k)) problem(`_untranslated.json ${l}: ${k} is not a key`)
  }
  for (const k of lists.arguments) {
    if (!excused.has(`${l}\u0000${k}`)) problem(`_untranslated.json ${l}: ${k} now reads English's arguments; drop it from the list`)
  }
}

// Free-tier copy is ruled: never "guest", "anonymous" or "claim" (`main`: apps/desktop/src/AGENTS.md).
for (const l of files) {
  const file = await read(l)
  const all = [...flat(file.messages, l), ...(Object.entries(file.portal ?? {}) as [string, Leaf][])]
  for (const [k, v] of all) {
    if (/free/i.test(k) && /\b(guest|anonymous|claim\w*)\b/i.test(JSON.stringify(v))) {
      problem(`${l} ${k}: free-tier copy says ${JSON.stringify(v)}`)
    }
  }
}

if (problems.length) {
  console.error(problems.slice(0, 200).join('\n'))
  if (problems.length > 200) console.error(`… and ${problems.length - 200} more`)
  console.error(`FAIL: ${problems.length} problems in ${dir}`)
  process.exit(1)
}
console.log(`ok: ${files.length} locale files, ${enFlat.size} keys, ${messages} messages, ${excused.size} listed argument exceptions`)
