// Comparing two layouts (layout.ts): elements matched by role and accessible name, then by own
// text, then by path, each in document order; per matched pair only what differs.

import { existsSync, readdirSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'

import { type ElementLayout, type Layout, type PseudoLayout, STYLE_DEFAULTS } from './layout'

type Pair = [a: string | undefined, b: string | undefined]

export interface ElementChange {
  a: string
  b: string
  /** How the pair was matched: role+name, text, or path. */
  by: 'name' | 'path' | 'text'
  box?: { dx: number; dy: number; dw: number; dh: number; a: ElementLayout['box']; b: ElementLayout['box'] }
  /** role, name, text, scroll. */
  fields?: Record<string, Pair>
  style?: Record<string, Pair>
  before?: Record<string, Pair>
  after?: Record<string, Pair>
}

export interface CaptureDiff {
  a: string
  b: string
  summary: {
    elementsA: number
    elementsB: number
    matched: number
    differing: number
    onlyA: number
    onlyB: number
    varsDiffering: number
    fontsDiffering: number
  }
  vars: Record<string, Pair>
  fonts: Record<string, Pair>
  changed: ElementChange[]
  onlyA: string[]
  onlyB: string[]
}

export function label(el: ElementLayout): string {
  const what = el.role ? `${el.role}${el.name ? ` "${el.name}"` : ''}` : el.text ? `"${el.text}"` : ''

  return what ? `${what} @ ${el.path}` : el.path
}

const KEYS: [ElementChange['by'], (el: ElementLayout) => string | null][] = [
  ['name', el => (el.role && el.name ? `${el.role}\u0000${el.name}` : null)],
  ['text', el => el.text ?? null],
  ['path', el => el.path]
]

/** Pairs of indexes into a and b, matched by the first key that pairs them, in document order. */
function match(a: ElementLayout[], b: ElementLayout[]): { i: number; j: number; by: ElementChange['by'] }[] {
  const takenA = new Set<number>()
  const takenB = new Set<number>()
  const pairs: { i: number; j: number; by: ElementChange['by'] }[] = []

  for (const [by, key] of KEYS) {
    const groups = new Map<string, number[]>()

    b.forEach((el, j) => {
      const k = takenB.has(j) ? null : key(el)
      if (k !== null) groups.set(k, [...(groups.get(k) ?? []), j])
    })
    a.forEach((el, i) => {
      const k = takenA.has(i) ? null : key(el)
      const queue = k === null ? undefined : groups.get(k)
      const j = queue?.shift()

      if (j !== undefined) {
        takenA.add(i)
        takenB.add(j)
        pairs.push({ by, i, j })
      }
    })
  }

  return pairs.sort((x, y) => x.i - y.i)
}

function styleValue(style: Record<string, string>, prop: string): string {
  return style[prop] ?? STYLE_DEFAULTS[prop] ?? ''
}

function diffStyle(a: Record<string, string>, b: Record<string, string>): Record<string, Pair> | undefined {
  const out: Record<string, Pair> = {}

  for (const prop of new Set([...Object.keys(a), ...Object.keys(b)])) {
    const left = styleValue(a, prop)
    const right = styleValue(b, prop)
    if (left !== right) out[prop] = [left || undefined, right || undefined]
  }

  return Object.keys(out).length ? out : undefined
}

function diffPseudo(a: PseudoLayout | undefined, b: PseudoLayout | undefined): Record<string, Pair> | undefined {
  if (!a && !b) return undefined
  if (!a || !b) return { present: [a ? 'yes' : undefined, b ? 'yes' : undefined], ...diffStyle(a?.style ?? {}, b?.style ?? {}) }

  return diffStyle(a.style, b.style)
}

function diffRecords(a: Record<string, string>, b: Record<string, string>): Record<string, Pair> {
  const out: Record<string, Pair> = {}

  for (const key of [...new Set([...Object.keys(a), ...Object.keys(b)])].sort()) {
    if (a[key] !== b[key]) out[key] = [a[key], b[key]]
  }

  return out
}

const round = (value: number) => Math.round(value * 100) / 100

export function diffLayouts(a: Layout, b: Layout): CaptureDiff {
  const changed: ElementChange[] = []
  const pairs = match(a.elements, b.elements)

  for (const { by, i, j } of pairs) {
    const x = a.elements[i]
    const y = b.elements[j]
    const change: ElementChange = { a: label(x), b: label(y), by }
    const [dx, dy, dw, dh] = y.box.map((value, k) => round(value - x.box[k]))
    const fields: Record<string, Pair> = {}

    if (dx || dy || dw || dh) change.box = { a: x.box, b: y.box, dh, dw, dx, dy }

    for (const field of ['role', 'name', 'text'] as const) {
      if (x[field] !== y[field]) fields[field] = [x[field], y[field]]
    }

    if (String(x.scroll) !== String(y.scroll)) fields.scroll = [x.scroll?.join(','), y.scroll?.join(',')]
    if (Object.keys(fields).length) change.fields = fields

    const style = diffStyle(x.style, y.style)
    const before = diffPseudo(x.before, y.before)
    const after = diffPseudo(x.after, y.after)

    if (style) change.style = style
    if (before) change.before = before
    if (after) change.after = after
    if (change.box || change.fields || style || before || after) changed.push(change)
  }

  const matchedA = new Set(pairs.map(pair => pair.i))
  const matchedB = new Set(pairs.map(pair => pair.j))
  const onlyA = a.elements.filter((_, i) => !matchedA.has(i)).map(label)
  const onlyB = b.elements.filter((_, j) => !matchedB.has(j)).map(label)
  const vars = diffRecords(a.rootVars, b.rootVars)
  const fontRecord = (layout: Layout) => Object.fromEntries(layout.fonts.map(font => [font.face, font.status]))
  const fonts = diffRecords(fontRecord(a), fontRecord(b))

  return {
    a: `${a.target}:${a.scenario}/${a.capture}`,
    b: `${b.target}:${b.scenario}/${b.capture}`,
    changed,
    fonts,
    onlyA,
    onlyB,
    summary: {
      differing: changed.length,
      elementsA: a.elements.length,
      elementsB: b.elements.length,
      fontsDiffering: Object.keys(fonts).length,
      matched: pairs.length,
      onlyA: onlyA.length,
      onlyB: onlyB.length,
      varsDiffering: Object.keys(vars).length
    },
    vars
  }
}

export function summaryLine(diff: CaptureDiff): string {
  const s = diff.summary

  return `${diff.a} vs ${diff.b}: ${s.elementsA} vs ${s.elementsB} elements, ${s.matched} matched (${s.differing} differ), ${s.onlyA} only in a, ${s.onlyB} only in b, ${s.varsDiffering} vars differ, ${s.fontsDiffering} fonts differ`
}

const fmt = (value: number) => (value > 0 ? `+${value}` : `${value}`)
const pair = ([a, b]: Pair) => `${a ?? '(none)'} | ${b ?? '(none)'}`

export function report(diff: CaptureDiff): string {
  const lines = [summaryLine(diff)]

  for (const [name, values] of Object.entries(diff.vars)) lines.push(`  var ${name}: ${pair(values)}`)
  for (const [face, values] of Object.entries(diff.fonts)) lines.push(`  font ${face}: ${pair(values)}`)

  for (const change of diff.changed) {
    lines.push(`  ~ ${change.a}${change.b !== change.a ? `  =>  ${change.b}` : ''}  [by ${change.by}]`)

    if (change.box) {
      const { a, b, dh, dw, dx, dy } = change.box
      lines.push(`      box: x ${fmt(dx)} y ${fmt(dy)} w ${fmt(dw)} h ${fmt(dh)}  (${a.join(' ')} | ${b.join(' ')})`)
    }

    for (const [group, values] of [
      ['', change.fields],
      ['', change.style],
      ['::before ', change.before],
      ['::after ', change.after]
    ] as const) {
      for (const [prop, both] of Object.entries(values ?? {})) lines.push(`      ${group}${prop}: ${pair(both)}`)
    }
  }

  if (diff.onlyA.length) lines.push(`  only in a (${diff.onlyA.length}):`, ...diff.onlyA.map(item => `    - ${item}`))
  if (diff.onlyB.length) lines.push(`  only in b (${diff.onlyB.length}):`, ...diff.onlyB.map(item => `    + ${item}`))

  return `${lines.join('\n')}\n`
}

/** `<rel path>` -> file, for every *.layout.json under a directory (or the one file given). */
function layoutFiles(path: string): Map<string, string> {
  if (!existsSync(path)) throw new Error(`no such file or directory: ${path}`)
  if (!statSync(path).isDirectory()) return new Map([['', path]])

  const out = new Map<string, string>()
  const walk = (dir: string) => {
    for (const name of readdirSync(dir).sort()) {
      const full = join(dir, name)
      if (statSync(full).isDirectory()) walk(full)
      else if (name.endsWith('.layout.json')) out.set(relative(path, full), full)
    }
  }

  walk(path)

  return out
}

/**
 * Diff two layout files, or every capture two directories share. Writes layout-diff.json and
 * layout-diff.txt into `out`; prints the full report for one capture, the summary lines for several.
 */
export async function diffLayoutPaths(a: string, b: string, out: string): Promise<void> {
  const left = layoutFiles(a)
  const right = layoutFiles(b)
  const single = left.size === 1 && right.size === 1 && left.has('') && right.has('')
  const keys = single ? [''] : [...left.keys()].filter(key => right.has(key))
  const diffs: CaptureDiff[] = []
  const texts: string[] = []

  for (const key of keys) {
    const diff = diffLayouts(
      (await Bun.file(left.get(key)!).json()) as Layout,
      (await Bun.file(right.get(key)!).json()) as Layout
    )
    diffs.push(diff)
    texts.push(report(diff))
  }

  const missing = single
    ? []
    : [
        ...[...left.keys()].filter(key => !right.has(key)).map(key => `only in a: ${key}`),
        ...[...right.keys()].filter(key => !left.has(key)).map(key => `only in b: ${key}`)
      ]

  await Bun.write(join(out, 'layout-diff.json'), `${JSON.stringify({ captures: diffs, missing }, null, 1)}\n`)
  await Bun.write(join(out, 'layout-diff.txt'), [...texts, ...missing.map(line => `${line}\n`)].join('\n'))

  if (diffs.length === 1) {
    process.stdout.write(texts[0])
  } else {
    for (const diff of diffs) console.log(summaryLine(diff))
  }

  for (const line of missing) console.log(line)

  const clean = diffs.filter(diff => !diff.changed.length && !diff.onlyA.length && !diff.onlyB.length && !diff.summary.varsDiffering && !diff.summary.fontsDiffering).length
  console.log(`LAYOUT EQUAL: ${clean} of ${diffs.length}`)
  console.log(`report in ${join(out, 'layout-diff.txt')}, json in ${join(out, 'layout-diff.json')}`)
}
