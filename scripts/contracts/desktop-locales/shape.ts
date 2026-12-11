// How a translation's arguments must match English's (check.ts; extract.ts records `main`'s own
// exceptions in _untranslated.json so translators can find them).
//
// A translation reads the arguments English reads, and no others. It may leave out an argument
// English only chooses words by (a plural or select it never prints), where its language does not
// make that distinction. An argument English selects on stays a select, on English's cases. Plain
// text and plural are interchangeable: a language with more plural forms adds a plural, one with
// none drops it.

import { messageArguments } from '../../../apps/desktop/src/i18n/format.ts'

export type Leaf = string | readonly string[]
type Use = { kinds: Set<string>; keys: Set<string> }

function uses(v: Leaf): Map<string, Use> {
  const merged = new Map<string, Use>()
  for (const m of Array.isArray(v) ? v : [v]) {
    for (const [name, use] of messageArguments(m)) {
      const entry = merged.get(name) ?? { kinds: new Set<string>(), keys: new Set<string>() }
      use.kinds.forEach(k => entry.kinds.add(k))
      use.keys.forEach(k => entry.keys.add(k))
      merged.set(name, entry)
    }
  }
  return merged
}

/** Why `v` does not read English's arguments the way `en` does (empty when it does). Throws on
 *  a message that does not parse. */
export function argumentProblems(en: Leaf, v: Leaf): string[] {
  const list = Array.isArray(en)
  // An empty English list says nothing about arguments.
  if (list && en.length === 0) return []
  const base = uses(en)
  const own = uses(v)
  const out: string[] = []
  for (const [name, use] of base) {
    if (own.has(name)) continue
    // List items rotate, so one item may skip an argument; a selector-only argument may go.
    if (!list && use.kinds.has('text')) out.push(`leaves out {${name}}`)
  }
  for (const [name, use] of own) {
    const b = base.get(name)
    if (!b) {
      out.push(`reads {${name}}, which English does not`)
      continue
    }
    if (b.kinds.has('select') && !use.kinds.has('select')) out.push(`{${name}} is not a select as in English`)
    if (b.kinds.has('select') && use.kinds.has('select')) {
      const keys = [...use.keys].filter(k => !b.keys.has(k) && k !== '=empty' && k !== 'other')
      if (keys.length) out.push(`{${name}} selects on ${keys.join(', ')}, which English does not`)
    }
  }
  return out
}
