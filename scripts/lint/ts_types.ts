// Re-measures the TypeScript tree against the type rules (the rules page in
// notes/plans/types-ts.md, mirrored in docs at the top of this file's README section in the plan)
// and keeps a baseline that may only shrink.
//
//   bun scripts/lint/ts_types.ts            print the tables, fail if a counted problem grew
//   bun scripts/lint/ts_types.ts update     lower the baseline to today's counts (never raises it)
//   bun scripts/lint/ts_types.ts list [cause] [area]   every cast with its place and cause
//
// The casts and `Record<string, unknown>` come from oxlint's own parser (the rules in
// ts_types.oxlintrc.json), so a cast is a real `as` or `<T>` node, never a word in a string or JSX
// text. The other counts are read from the source with comments and string contents blanked.
// Tests, the judges' fakes and the generated `contract.ts` are not counted.

import { spawnSync } from 'node:child_process'
import { readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

const ROOT = join(import.meta.dir, '../..')
const BASELINE = join(import.meta.dir, 'ts_types.baseline.json')

const AREAS = [
  ['wire', /^packages\/wire\/src\//],
  ['ipc', /^apps\/desktop\/ipc\//],
  ['desktop-main', /^apps\/desktop\/(main|preload|packaging|scripts)\//],
  ['tui', /^apps\/tui\/(src|scripts)\//],
  ['renderer', /^apps\/desktop\/src\//],
] as const
type Area = (typeof AREAS)[number][0]
const AREA_NAMES: readonly Area[] = AREAS.map(([name]) => name)

const NOT_COUNTED = [
  /(^|\/)tests?\//,
  /\.test\.tsx?$/,
  /\.d\.ts$/,
  /^apps\/desktop\/src\/judge\//,
  /^packages\/wire\/src\/contract\.ts$/,
]

/**
 * The entrances of rule 2: the one function per kind of outside data that parses it. `JSON.parse`
 * is counted everywhere else.
 */
const ENTRANCES: ReadonlySet<string> = new Set([
  'packages/wire/src/client.ts', // the WebSocket and stdio wire
  'packages/wire/src/json.ts', // any other JSON text: parseJson
  'apps/desktop/ipc/boot.ts', // the boot facts in argv
  'apps/desktop/ipc/schema.ts', // parseJsonText: the desktop app's files, child output, stored values
  'apps/tui/src/launch.ts', // the terminal UI's argv and environment
])

/** Problems: the baseline holds each area's count and a count may only go down. */
const RATCHETED = [
  'casts',
  'asUnknownAs',
  'record',
  'jsonParse', // outside ENTRANCES
  'any',
  'nonNull',
  'tsIgnore',
  'lintDisable',
  'consoleLog',
  'filesOver800',
] as const
/** Reported for the reader; more is usually better (satisfies, never checks, brands). */
const REPORTED = ['justifiedCasts', 'files', 'lines', 'satisfies', 'neverChecks', 'brands', 'optionalFields'] as const
type Metric = (typeof RATCHETED)[number] | (typeof REPORTED)[number]

const CAUSES = [
  'brand',
  'union-narrowing',
  'parsed-json',
  'untyped-input',
  'caught-error',
  'upstream-or-generic',
  'platform-edge',
  'other',
] as const
type Cause = (typeof CAUSES)[number]

interface Cast {
  readonly file: string
  readonly line: number
  readonly text: string
  readonly cause: Cause
}

type Counts = Record<Metric, number>
type Baseline = Readonly<Record<string, Partial<Record<string, number>> | undefined>>

// ---------------------------------------------------------------------------------------------
// Files

function trackedFiles(): string[] {
  const listed = spawnSync('git', ['ls-files', '--', 'apps', 'packages'], { cwd: ROOT, encoding: 'utf8' })
  if (listed.status !== 0) throw new Error(`git ls-files failed: ${listed.stderr}`)
  return listed.stdout.split('\n').filter(file => /\.tsx?$/.test(file))
}

function areaOf(file: string): Area | null {
  if (NOT_COUNTED.some(pattern => pattern.test(file))) return null
  for (const [name, pattern] of AREAS) if (pattern.test(file)) return name
  return null
}

// ---------------------------------------------------------------------------------------------
// Source with comments and string contents blanked (lengths and newlines kept)

function blank(text: string, from: number, to: number, out: string[]): void {
  for (let i = from; i < to; i += 1) out[i] = text[i] === '\n' ? '\n' : ' '
}

function codeOnly(text: string): string {
  const out = text.split('')
  const templates: number[] = [] // brace depth at each open `${`
  let depth = 0
  let last = '' // last significant character, to tell a regex from a division
  let i = 0
  const scanString = (quote: string): void => {
    const start = i
    i += 1
    while (i < text.length && text[i] !== quote && text[i] !== '\n') i += text[i] === '\\' ? 2 : 1
    blank(text, start + 1, i, out)
    i += 1
  }
  const scanTemplate = (): void => {
    // From just after ` or }, to the closing ` or the next ${.
    const start = i
    while (i < text.length) {
      if (text[i] === '\\') i += 2
      else if (text[i] === '`') {
        blank(text, start, i, out)
        i += 1
        return
      } else if (text[i] === '$' && text[i + 1] === '{') {
        blank(text, start, i, out)
        templates.push(depth)
        i += 2
        return
      } else i += 1
    }
    blank(text, start, i, out)
  }
  while (i < text.length) {
    const c = text[i] ?? ''
    const next = text[i + 1] ?? ''
    if (c === '/' && next === '/') {
      const end = text.indexOf('\n', i)
      const stop = end < 0 ? text.length : end
      blank(text, i, stop, out)
      i = stop
    } else if (c === '/' && next === '*') {
      const end = text.indexOf('*/', i + 2)
      const stop = end < 0 ? text.length : end + 2
      blank(text, i, stop, out)
      i = stop
    } else if (c === "'" || c === '"') {
      scanString(c)
      last = 'x'
    } else if (c === '`') {
      i += 1
      scanTemplate()
      last = 'x'
    } else if (c === '/' && (last === '' || '(,=:[!&|?{};+-*%<>~^'.includes(last))) {
      const start = i
      i += 1
      let inClass = false
      while (i < text.length && text[i] !== '\n') {
        if (text[i] === '\\') i += 2
        else if (text[i] === '[') (inClass = true), (i += 1)
        else if (text[i] === ']') (inClass = false), (i += 1)
        else if (text[i] === '/' && !inClass) break
        else i += 1
      }
      blank(text, start + 1, i, out)
      i += 1
      last = 'x'
    } else {
      if (c === '{') depth += 1
      else if (c === '}') {
        if (templates.length > 0 && templates[templates.length - 1] === depth) {
          templates.pop()
          i += 1
          scanTemplate()
          last = 'x'
          continue
        }
        depth -= 1
      }
      if (!/\s/.test(c)) last = /[\w$]/.test(c) ? 'x' : c
      i += 1
    }
  }
  return out.join('')
}

const count = (text: string, pattern: RegExp): number => text.match(pattern)?.length ?? 0

// ---------------------------------------------------------------------------------------------
// Names declared anywhere in the tree: brands and unions of literals

function declaredNames(sources: ReadonlyMap<string, string>): { brands: Set<string>; literalUnions: Set<string> } {
  const brands = new Set<string>()
  const literalUnions = new Set<string>()
  for (const text of sources.values()) {
    for (const match of text.matchAll(/type\s+(\w+)\s*=\s*(?:string|number)\s*&\s*\{\s*readonly\s+__brand/g)) {
      if (match[1] !== undefined) brands.add(match[1])
    }
    for (const match of text.matchAll(/type\s+(\w+)\s*=\s*Brand<.+?>/g)) if (match[1] !== undefined) brands.add(match[1])
    for (const match of text.matchAll(/type\s+(\w+)\s*=\s*((?:\s*\|?\s*(?:'[^']*'|"[^"]*"|-?\d+|true|false))+)\s*(?:\n|;)/g)) {
      if (match[1] !== undefined) literalUnions.add(match[1])
    }
  }
  return { brands, literalUnions }
}

// ---------------------------------------------------------------------------------------------
// Cast causes

const PLATFORM_TARGET =
  /^(HTML\w*|SVG\w*|Element|Node|Text|Document|Window|ShadowRoot|\w*Event|EventTarget|DOMRect|CSSStyleDeclaration|File|Blob|ReadableStream|WebContents\b.*|BrowserWindow|NodeJS\.\w+|IpcRendererEvent|ReturnType<typeof (setTimeout|setInterval)>|Electron\.\w+|Buffer|MessagePort\w*|Worker|Range|Selection|DataTransfer\w*|ClipboardItem|MediaStream\w*|AudioContext|CanvasRenderingContext2D|NodePty)$/
const PLATFORM_SUBJECT = /^(\(?window\b|\(?process\b|\(?globalThis\b|\(?document\b|new Intl\.|createRequire\(|Readable\.)/
const UNION_TARGET =
  /^(V\[number\]|\(typeof \w+\)\[number\]|\w+\['(kind|status|type|mode)'\]|\w*(Name|Key|Tab|Mode|Decision|Kind))$/
const GENERIC_TARGET = /^(never|unknown|T|S|K|P|R|InferShape<\w+>|Result<\w+>|Parsed<\w+>|\(.*\) => .*)$/
const DATA_TARGET =
  /^(Readonly<)?Record<.*>>?$|^Json$|^\{.*\}(\[\])?$|^(readonly )?\w+(<.*>)?\[\]$|^(Raw|Doc|Shape|Leaf|MessageTree|LocaleFile|ToHost|EventFrame|Receipt|BootFacts)$/

/**
 * Why a cast is there, from its subject (`x` in `x as T`), its target (`T`) and the text just
 * before it. The causes decide the order of the work: a cause upstream (a brand made at the wire, a
 * decoder at a boundary) removes many casts with one change.
 */
function classify(
  subject: string,
  target: string,
  names: { brands: Set<string>; literalUnions: Set<string> },
  context: string,
): Cause {
  const bare = target.replace(/\s*\|\s*(null|undefined)$/, '').trim()
  const plainSubject = subject.trim().replace(/^\(|\)$/g, '')
  if (/^(error|err|cause|e|failure|reason)$/.test(plainSubject) && /Error|ErrnoException|\bcode\b/.test(target)) {
    return 'caught-error'
  }
  const schemaOf = /^\w+\.Schema<(\w+)>$/.exec(bare)?.[1]
  if (names.brands.has(bare) || (schemaOf !== undefined && names.brands.has(schemaOf)) || /\['epoch'\]$/.test(bare)) {
    return 'brand'
  }
  if (/JSON\.parse\(|\.json\(\)\)?$|\.default$/.test(subject)) return 'parsed-json'
  if (PLATFORM_SUBJECT.test(subject) || PLATFORM_TARGET.test(bare)) return 'platform-edge'
  if (/\.includes\($/.test(context)) return 'union-narrowing'
  if (/^'[^']*'$/.test(bare) || /^("[^"]*"|'[^']*')(\s*\|\s*("[^"]*"|'[^']*'))+$/.test(bare)) return 'union-narrowing'
  if (names.literalUnions.has(bare) || UNION_TARGET.test(bare)) return 'union-narrowing'
  if (/^[A-Z][A-Z0-9_]+$/.test(plainSubject) && /^(readonly )?string\[\]$/.test(bare)) return 'union-narrowing'
  if (GENERIC_TARGET.test(bare) || /^\(?\{|^\[\]$/.test(subject)) return 'upstream-or-generic'
  if (DATA_TARGET.test(bare) || /^(number|string|boolean)$/.test(bare)) return 'untyped-input'
  return 'other'
}

interface OxlintDiagnostic {
  readonly code: string
  readonly filename: string
  readonly labels: readonly { readonly span: { readonly offset: number; readonly length: number; readonly line: number } }[]
}

function isDiagnosticList(value: unknown): value is { diagnostics: OxlintDiagnostic[] } {
  return typeof value === 'object' && value !== null && 'diagnostics' in value && Array.isArray(value.diagnostics)
}

function lintFindings(files: readonly string[]): OxlintDiagnostic[] {
  const ran = spawnSync(
    join(ROOT, 'node_modules/.bin/oxlint'),
    ['-c', join(import.meta.dir, 'ts_types.oxlintrc.json'), '--disable-nested-config', '--format', 'json', ...files],
    { cwd: ROOT, encoding: 'utf8', maxBuffer: 256 * 1024 * 1024 },
  )
  const parsed: unknown = JSON.parse(ran.stdout)
  if (!isDiagnosticList(parsed)) throw new Error(`oxlint printed no diagnostics list: ${ran.stderr}`)
  return parsed.diagnostics
}

/** Split `subject as Target` at its last top-level ` as `. */
function splitAssertion(text: string): { subject: string; target: string } {
  let depth = 0
  for (let i = text.length - 1; i >= 0; i -= 1) {
    const c = text[i]
    if (c === ')' || c === ']' || c === '}' || (c === '>' && text[i - 1] !== '=')) depth += 1
    else if (c === '(' || c === '[' || c === '{' || c === '<') depth -= 1
    else if (depth === 0 && text.startsWith(' as ', i - 1) && c === 'a') {
      return { subject: text.slice(0, i - 1).trim(), target: text.slice(i + 2).trim() }
    }
  }
  return { subject: text, target: '' }
}

// ---------------------------------------------------------------------------------------------
// Measure

function measure(): { counts: Record<Area, Counts>; casts: Cast[] } {
  const all = trackedFiles()
  const sources = new Map(all.map(file => [file, readFileSync(join(ROOT, file), 'utf8')]))
  const names = declaredNames(sources)
  const counted = all.filter(file => areaOf(file) !== null)
  const zero = (): Counts => ({
    casts: 0,
    asUnknownAs: 0,
    record: 0,
    jsonParse: 0,
    any: 0,
    nonNull: 0,
    tsIgnore: 0,
    lintDisable: 0,
    consoleLog: 0,
    filesOver800: 0,
    justifiedCasts: 0,
    files: 0,
    lines: 0,
    satisfies: 0,
    neverChecks: 0,
    brands: 0,
    optionalFields: 0,
  })
  const counts: Record<Area, Counts> = {
    wire: zero(),
    ipc: zero(),
    'desktop-main': zero(),
    tui: zero(),
    renderer: zero(),
  }
  const casts: Cast[] = []

  for (const file of counted) {
    const area = areaOf(file)
    const text = sources.get(file)
    if (area === null || text === undefined) continue
    const code = codeOnly(text)
    const c = counts[area]
    const lines = text.split('\n').length
    c.files += 1
    c.lines += lines
    if (lines > 800) c.filesOver800 += 1
    if (!ENTRANCES.has(file)) c.jsonParse += count(code, /\bJSON\.parse\(/g)
    c.record += count(code, /\{\s*(?:readonly\s+)?\[\s*\w+\s*:\s*string\s*\]\s*:\s*unknown\s*;?\s*\}/g)
    c.tsIgnore += count(text, /@ts-(ignore|expect-error|nocheck)/g)
    // A cast kept on purpose sits under a disable with a SAFETY reason: still a cast, not another disable.
    const justified = count(text, /oxlint-disable-next-line typescript\/consistent-type-assertions -- SAFETY:/g)
    c.casts += justified
    c.justifiedCasts += justified
    c.lintDisable += count(text, /(oxlint|eslint)-disable/g) - justified
    c.consoleLog += count(code, /\bconsole\.log\(/g)
    c.satisfies += count(code, /\bsatisfies\b/g)
    c.neverChecks += count(code, /:\s*never\s*=/g)
    c.brands += count(code, /__brand\b|\bBrand</g)
    c.optionalFields += count(code, /[\w$]\?:/g)
  }

  for (const finding of lintFindings(counted)) {
    const area = areaOf(finding.filename)
    const span = finding.labels[0]?.span
    const raw = sources.get(finding.filename)
    if (area === null || span === undefined || raw === undefined) continue
    // oxlint's offsets count UTF-8 bytes.
    const bytes = Buffer.from(raw)
    const slice = (from: number, to: number): string => bytes.subarray(Math.max(0, from), to).toString('utf8')
    const c = counts[area]
    if (finding.code === 'typescript(no-explicit-any)') c.any += 1
    else if (finding.code === 'typescript(no-non-null-assertion)') c.nonNull += 1
    else if (finding.code === 'typescript(no-restricted-types)') c.record += 1
    else if (finding.code === 'typescript(consistent-type-assertions)') {
      const source = slice(span.offset, span.offset + span.length)
      const after = slice(span.offset + span.length, span.offset + span.length + 4)
      const { subject, target } = splitAssertion(source.replace(/\s+/g, ' '))
      // The inner half of `x as unknown as T` is counted once, with the outer half.
      if (target === 'unknown' && after.startsWith(' as')) {
        c.asUnknownAs += 1
        continue
      }
      c.casts += 1
      const context = slice(span.offset - 12, span.offset)
      casts.push({
        file: finding.filename,
        line: span.line,
        text: source.replace(/\s+/g, ' ').slice(0, 140),
        cause: classify(subject, target, names, context),
      })
    }
  }
  return { counts, casts }
}

// ---------------------------------------------------------------------------------------------
// Report

function table(header: readonly string[], rows: readonly (readonly (string | number)[])[]): string {
  const lines = [`| ${header.join(' | ')} |`, `|${header.map(() => '---').join('|')}|`]
  for (const row of rows) lines.push(`| ${row.join(' | ')} |`)
  return lines.join('\n')
}

function report(counts: Record<Area, Counts>, casts: readonly Cast[]): string {
  const total = (metric: Metric): number => AREA_NAMES.reduce((sum, area) => sum + counts[area][metric], 0)
  const metrics = [...RATCHETED, ...REPORTED]
  const byMetric = table(
    ['metric', ...AREA_NAMES, 'total'],
    metrics.map(metric => [metric, ...AREA_NAMES.map(area => counts[area][metric]), total(metric)]),
  )
  const byCause = table(
    ['cast cause', ...AREA_NAMES, 'total'],
    CAUSES.map(cause => {
      const of = (area: Area): number => casts.filter(cast => cast.cause === cause && areaOf(cast.file) === area).length
      return [cause, ...AREA_NAMES.map(of), casts.filter(cast => cast.cause === cause).length]
    }),
  )
  return `${byMetric}\n\n${byCause}\n`
}

function readBaseline(): Baseline {
  try {
    const parsed: unknown = JSON.parse(readFileSync(BASELINE, 'utf8'))
    if (typeof parsed !== 'object' || parsed === null) return {}
    const baseline: Record<string, Partial<Record<string, number>>> = {}
    for (const [area, metrics] of Object.entries(parsed)) {
      if (typeof metrics !== 'object' || metrics === null) continue
      const kept: Record<string, number> = {}
      for (const [metric, n] of Object.entries(metrics)) if (typeof n === 'number') kept[metric] = n
      baseline[area] = kept
    }
    return baseline
  } catch {
    return {}
  }
}

function main(argv: readonly string[]): number {
  const [command = 'check', ...rest] = argv
  const { counts, casts } = measure()
  if (command === 'list') {
    const [cause, area] = rest
    for (const cast of casts) {
      if (cause !== undefined && cause !== 'all' && cast.cause !== cause) continue
      if (area !== undefined && areaOf(cast.file) !== area) continue
      process.stdout.write(`${cast.file}:${cast.line}\t${cast.cause}\t${cast.text}\n`)
    }
    return 0
  }
  process.stdout.write(report(counts, casts))
  const baseline = readBaseline()
  if (command === 'update') {
    const next: Record<string, Record<string, number>> = {}
    for (const area of AREA_NAMES) {
      next[area] = {}
      for (const metric of RATCHETED) {
        const before = baseline[area]?.[metric]
        next[area][metric] = before === undefined ? counts[area][metric] : Math.min(before, counts[area][metric])
      }
    }
    writeFileSync(BASELINE, `${JSON.stringify(next, null, 2)}\n`)
    process.stdout.write(`baseline written: ${BASELINE}\n`)
    return 0
  }
  if (command !== 'check') {
    process.stderr.write(`unknown command ${command}; use check, update or list\n`)
    return 2
  }
  const grown: string[] = []
  const shrunk: string[] = []
  for (const area of AREA_NAMES) {
    for (const metric of RATCHETED) {
      const allowed = baseline[area]?.[metric]
      const now = counts[area][metric]
      if (allowed === undefined) grown.push(`${area} ${metric}: ${now} (no baseline)`)
      else if (now > allowed) grown.push(`${area} ${metric}: ${now}, baseline ${allowed}`)
      else if (now < allowed) shrunk.push(`${area} ${metric}: ${now}, baseline ${allowed}`)
    }
  }
  if (shrunk.length > 0) {
    process.stdout.write(`\nbelow the baseline (run \`bun scripts/lint/ts_types.ts update\` to keep it): ${shrunk.join('; ')}\n`)
  }
  if (grown.length > 0) {
    process.stderr.write(`\nabove the baseline, see the rules in notes/plans/types-ts.md:\n  ${grown.join('\n  ')}\n`)
    return 1
  }
  process.stdout.write('\nts types: no count above its baseline\n')
  return 0
}

process.exit(main(process.argv.slice(2)))
