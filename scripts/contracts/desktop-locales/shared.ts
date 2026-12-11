// Pieces the extract, dump and check scripts share: where `main` lives, how `main`'s paths map to
// the new keys, and the sample arguments each function-valued entry is called with.

import type { Desc, Param } from './main-signatures.ts'
import { lookup } from './main-signatures.ts'
import { dotted } from './main-sources.ts'

/** `main`'s desktop app in a copy with dependencies installed (`main`'s own checkout stays clean). */
export const MAIN_ROOT = '/home/dev/workspaces/_refs/tmp/desktop-ui/main-copy/apps/desktop'

/** The new dotted key for a source namespace and a NUL-joined path inside it. */
export const newKey = (ns: string, path: string) => (ns ? `${ns}.${dotted(path)}` : dotted(path))

/** Labels of a labeled tuple leaf (`[title: string, description: string]`): the new catalog
 *  stores it as an object with these keys. */
export function tupleLabels(tuples: Record<string, (string | null)[]>, sigKey: string): string[] | undefined {
  const labels = lookup(tuples, sigKey)
  return labels?.every(l => typeof l === 'string') ? (labels as string[]) : undefined
}

/** Locales `main` has copy for in one surface only: the model picker's filter strip ships Korean
 *  and Portuguese (`app/shell/model-picker/copy.ts`), shown when a language pack selects them. */
export const EXTRA_LOCALES: Record<string, { ns: string; read: (root: string) => Promise<unknown> }> = {
  ko: { ns: 'features.modelPicker', read: async root => (await import(`${root}/src/app/shell/model-picker/copy.ts`)).modelPickerCopy('ko') },
  pt: { ns: 'features.modelPicker', read: async root => (await import(`${root}/src/app/shell/model-picker/copy.ts`)).modelPickerCopy('pt') }
}

const NUMBERS = [0, 1, 2, 3, 4, 5, 11, 21, 22, 25, 101, 1.5]
const FEW_NUMBERS = [0, 1, 2, 5, 22, 1.5]
const STRINGS = ['Alpha', '']

/** Sample values for one parameter: every number class a plural can tell apart, a word and the
 *  empty string, both booleans, every literal of a union, null/undefined where the type allows. */
export function samples(d: Desc, optional: boolean, literals: readonly string[], few = false): unknown[] {
  const out: unknown[] = []
  const add = (v: unknown) => {
    if (!out.some(x => Object.is(x, v) || JSON.stringify(x) === JSON.stringify(v))) out.push(v)
  }
  const walk = (d: Desc) => {
    switch (d.k) {
      case 'number':
        for (const n of few ? FEW_NUMBERS : NUMBERS) add(n)
        break
      case 'string':
        for (const s of STRINGS) add(s)
        for (const s of literals) add(s)
        break
      case 'boolean':
        add(true)
        add(false)
        break
      case 'lit':
        add(d.v)
        break
      case 'null':
        add(null)
        break
      case 'undefined':
        add(undefined)
        break
      case 'union':
        d.of.forEach(walk)
        break
      case 'array':
        add([])
        add(['Alpha'])
        add(['Alpha', 'Beta'])
        break
      default:
        throw new Error(`no samples for parameter type ${JSON.stringify(d)}`)
    }
  }
  walk(d)
  if (optional) add(undefined)
  return out
}

/** Named argument sets for one function-valued entry: the product of every parameter's samples
 *  (the parameters past the second use a smaller number set when the product grows past 2000). */
export function argSets(params: Param[], literalsFor: (i: number) => readonly string[]): Record<string, unknown>[] {
  const build = (few: boolean) => params.map((p, i) => samples(p.type, p.optional, literalsFor(i), few && i >= 2))
  let lists = build(false)
  if (lists.reduce((n, l) => n * l.length, 1) > 2000) lists = build(true)
  let combos: unknown[][] = [[]]
  for (const list of lists) combos = combos.flatMap(c => list.map(v => [...c, v]))
  return combos.map(values => {
    const args: Record<string, unknown> = {}
    params.forEach((p, i) => {
      if (values[i] !== undefined) args[argName(p)] = values[i]
    })
    return args
  })
}

/** The message argument name for a declared parameter (`_provider` → `provider`). */
export const argName = (p: Param) => p.name.replace(/^_+/, '')

/** Positional arguments for `main`'s function from named ones. */
export const positional = (params: Param[], args: Record<string, unknown>) => params.map(p => args[argName(p)])
