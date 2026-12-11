// Turns one of `main`'s function-valued copy entries into a message string in the ICU subset the
// new formatter reads (apps/desktop/src/i18n/format.ts). Migration tool, read-only over `main`.
//
// Text structure comes from the function's syntax tree (template literals, `+`, `||`, nested
// conditionals). Every branch decision is classified by running the condition, or the plural
// helper, over a value domain and matching the outcome to exact (`=N`) or CLDR plural cases (or
// select cases), so the message reproduces the function on that domain. The dump diff then proves
// the result on the sample arguments.

import type { Desc, Param } from './main-signatures.ts'

type TS = typeof import('typescript')
type Node = import('typescript').Node
type Expr = import('typescript').Expression

export type IR = Part[]
export type Part =
  | { t: 'text'; v: string }
  | { t: 'arg'; name: string; fmt?: 'number' | 'currency' | 'lower' | 'capital' }
  | { t: 'cases'; name: string; kind: 'plural' | 'select'; cases: [string, IR][] }

export class Unconvertible extends Error {}

/** Numbers the decisions are classified over: every count a UI shows, plus a fraction. */
const NUMBER_DOMAIN: number[] = [...Array.from({ length: 1001 }, (_, i) => i), 1.5]
const PLAIN_STRINGS = ['Alpha', 'beta gamma']

/** Helpers `main`'s copy calls with a count and word forms, loaded from `main`'s own source. */
export type Helpers = Record<string, (...args: unknown[]) => unknown>

export interface ConvertInput {
  src: string
  locale: string
  /** Declared parameters, in order: their names become the message's argument names. */
  params: Param[]
}

export function makeConverter(ts: TS, helpers: Helpers) {
  const cache = new Map<string, string | string[]>()

  function convert(input: ConvertInput): string | string[] {
    const key = `${input.locale}\u0000${input.params.map(p => p.name).join(',')}\u0000${input.src}`
    const hit = cache.get(key)
    if (hit !== undefined) return hit
    const out = convertUncached(input)
    cache.set(key, out)
    return out
  }

  function convertUncached({ src, locale, params }: ConvertInput): string | string[] {
    const sf = ts.createSourceFile('fn.js', `(${src})`, ts.ScriptTarget.Latest, true, ts.ScriptKind.JS)
    const stmt = sf.statements[0]
    if (!stmt || !ts.isExpressionStatement(stmt)) throw new Unconvertible('not an expression')
    let fn: Expr = stmt.expression
    while (ts.isParenthesizedExpression(fn)) fn = fn.expression
    if (!ts.isArrowFunction(fn) && !ts.isFunctionExpression(fn)) throw new Unconvertible('not a function')

    // Implementation parameter → declared name (by position) and type.
    const scope = new Map<string, { name: string; desc: Desc; optional: boolean }>()
    fn.parameters.forEach((p, i) => {
      if (!ts.isIdentifier(p.name)) throw new Unconvertible('destructured parameter')
      const declared = params[i]
      if (!declared) throw new Unconvertible(`parameter ${p.name.text} has no declared type`)
      scope.set(p.name.text, {
        name: declared.name.replace(/^_+/, ''),
        desc: declared.type,
        optional: declared.optional || Boolean(p.initializer)
      })
    })
    const paramList = fn.parameters.map(p => p.getText()).join(', ')
    const locals = new Map<string, Expr>()

    const body = normalizeBody(fn.body, locals)
    const ctx: Ctx = { ts, scope, locals, paramList, locale, helpers }
    if (ts.isArrayLiteralExpression(body)) {
      return body.elements.map(e => serialize(compile(e as Expr, ctx)))
    }
    return serialize(compile(body, ctx))
  }

  /** `{ const a = …; if (c) return x; return y }` → one expression (`c ? x : y`). */
  function normalizeBody(body: import('typescript').ConciseBody, locals: Map<string, Expr>): Expr {
    if (!ts.isBlock(body)) return body
    const stmts = [...body.statements]
    const build = (i: number): Expr => {
      const s = stmts[i]
      if (!s) throw new Unconvertible('block without return')
      if (ts.isVariableStatement(s)) {
        for (const d of s.declarationList.declarations) {
          if (!ts.isIdentifier(d.name) || !d.initializer) throw new Unconvertible('complex local')
          locals.set(d.name.text, d.initializer)
        }
        return build(i + 1)
      }
      if (ts.isReturnStatement(s) && s.expression) return s.expression
      if (ts.isIfStatement(s) && !s.elseStatement) {
        const then = ts.isBlock(s.thenStatement) ? s.thenStatement.statements[0] : s.thenStatement
        if (!then || !ts.isReturnStatement(then) || !then.expression) throw new Unconvertible('if without return')
        return ts.factory.createConditionalExpression(
          s.expression,
          undefined,
          then.expression,
          undefined,
          build(i + 1)
        ) as Expr
      }
      throw new Unconvertible(`statement ${ts.SyntaxKind[s.kind]}`)
    }
    return build(0)
  }

  interface Ctx {
    ts: TS
    scope: Map<string, { name: string; desc: Desc; optional: boolean }>
    locals: Map<string, Expr>
    paramList: string
    locale: string
    helpers: Helpers
  }

  const text = (v: string): Part => ({ t: 'text', v })

  function compile(e: Expr, ctx: Ctx): IR {
    while (ts.isParenthesizedExpression(e)) e = e.expression
    if (ts.isStringLiteral(e) || ts.isNoSubstitutionTemplateLiteral(e)) return [text(e.text)]
    if (ts.isTemplateExpression(e)) {
      const out: IR = [text(e.head.text)]
      const spans = e.templateSpans
      for (let i = 0; i < spans.length; i++) {
        const span = spans[i]
        // `${x.charAt(0).toUpperCase()}${x.slice(1)}`: x with its first letter capitalized.
        const cap = capitalized(span.expression, spans[i + 1]?.expression, span.literal.text)
        if (cap) {
          out.push({ t: 'arg', name: param(cap, ctx).name, fmt: 'capital' })
          out.push(text(spans[i + 1].literal.text))
          i++
          continue
        }
        out.push(...compile(span.expression, ctx), text(span.literal.text))
      }
      return out
    }
    if (ts.isIdentifier(e)) {
      const local = ctx.locals.get(e.text)
      if (local) return compile(local, ctx)
      return [{ t: 'arg', name: param(e.text, ctx).name }]
    }
    if (ts.isBinaryExpression(e)) {
      const op = e.operatorToken.kind
      if (op === ts.SyntaxKind.PlusToken) return [...compile(e.left, ctx), ...compile(e.right, ctx)]
      if (op === ts.SyntaxKind.BarBarToken || op === ts.SyntaxKind.QuestionQuestionToken) {
        // `x || 'fallback'`: x when truthy (non-nullish for ??), else the fallback.
        const test = op === ts.SyntaxKind.BarBarToken ? `!!(${e.left.getText()})` : `(${e.left.getText()}) != null`
        return decide([[test, e.left], [null, e.right]], selectorOf(e.left, ctx), ctx)
      }
    }
    if (ts.isConditionalExpression(e)) return compileConditional(e, ctx)
    // `{ all: 'items', file: 'files' }[tab]`: a select on tab.
    if (ts.isElementAccessExpression(e) && ts.isObjectLiteralExpression(e.expression) && ts.isIdentifier(e.argumentExpression)) {
      const sel = e.argumentExpression.text
      const props = e.expression.properties.map(pr => {
        if (!ts.isPropertyAssignment(pr) || !(ts.isIdentifier(pr.name) || ts.isStringLiteral(pr.name))) {
          throw new Unconvertible('lookup table shape')
        }
        return [pr.name.text, pr.initializer] as const
      })
      const chain: [string | null, Expr][] = props.map(([k, v], i) => [i < props.length - 1 ? `${sel} === ${JSON.stringify(k)}` : null, v])
      return decide(chain, sel, ctx)
    }
    if (ts.isCallExpression(e)) return compileCall(e, ctx)
    throw new Unconvertible(`expression ${ts.SyntaxKind[e.kind]}: ${e.getText().slice(0, 60)}`)
  }

  function capitalized(a: Expr, b: Expr | undefined, between: string): string | null {
    if (!b || between !== '') return null
    const m1 = /^(\w+)\.charAt\(0\)\.toUpperCase\(\)$/.exec(a.getText())
    const m2 = /^(\w+)\.slice\(1\)$/.exec(b.getText())
    return m1 && m2 && m1[1] === m2[1] ? m1[1] : null
  }

  function param(name: string, ctx: Ctx) {
    const p = ctx.scope.get(name)
    if (!p) throw new Unconvertible(`free identifier ${name}`)
    return p
  }

  function compileCall(e: import('typescript').CallExpression, ctx: Ctx): IR {
    const callee = e.expression
    if (ts.isPropertyAccessExpression(callee) && ts.isIdentifier(callee.expression)) {
      const method = callee.name.text
      const target = callee.expression.text
      if (ctx.scope.has(target)) {
        if (method === 'toLowerCase' && e.arguments.length === 0) {
          return [{ t: 'arg', name: param(target, ctx).name, fmt: 'lower' }]
        }
        if (method === 'toLocaleString') {
          const arg = e.arguments[0]
          if (arg && !(ts.isStringLiteral(arg) && sameLocale(arg.text, ctx.locale))) {
            throw new Unconvertible(`toLocaleString(${arg.getText()}) in ${ctx.locale}`)
          }
          return [{ t: 'arg', name: param(target, ctx).name, fmt: 'number' }]
        }
      }
    }
    // `[a, ...(c ? [b] : [])].join(sep)`: the first item always shows; each optional one adds `sep + item`.
    if (
      ts.isPropertyAccessExpression(callee) &&
      callee.name.text === 'join' &&
      ts.isArrayLiteralExpression(callee.expression) &&
      e.arguments.length === 1 &&
      ts.isStringLiteral(e.arguments[0])
    ) {
      return compileJoin(callee.expression, e.arguments[0].text, ctx)
    }
    if (ts.isIdentifier(callee)) {
      const name = callee.text
      if (name === 'usd') {
        const [loc, amount] = e.arguments
        if (!loc || !ts.isStringLiteral(loc) || !sameLocale(loc.text, ctx.locale) || !amount || !ts.isIdentifier(amount)) {
          throw new Unconvertible('usd() shape')
        }
        return [{ t: 'arg', name: param(amount.text, ctx).name, fmt: 'currency' }]
      }
      const helper = ctx.helpers[name]
      if (helper) return compileHelper(helper, e, ctx)
    }
    throw new Unconvertible(`call ${callee.getText().slice(0, 40)}`)
  }

  function compileJoin(arr: import('typescript').ArrayLiteralExpression, sep: string, ctx: Ctx): IR {
    const [first, ...rest] = arr.elements
    if (!first || ts.isSpreadElement(first)) throw new Unconvertible('join: optional first item')
    const out: IR = compile(first as Expr, ctx)
    for (const el of rest) {
      if (!ts.isSpreadElement(el)) {
        out.push(text(sep), ...compile(el as Expr, ctx))
        continue
      }
      let inner = el.expression
      while (ts.isParenthesizedExpression(inner)) inner = inner.expression
      if (
        !ts.isConditionalExpression(inner) ||
        !ts.isArrayLiteralExpression(inner.whenTrue) ||
        inner.whenTrue.elements.length !== 1 ||
        !ts.isArrayLiteralExpression(inner.whenFalse) ||
        inner.whenFalse.elements.length !== 0
      ) {
        throw new Unconvertible('join: spread shape')
      }
      const item = inner.whenTrue.elements[0] as Expr
      out.push(
        ...decide(
          [
            [inner.condition.getText(), { ir: [text(sep), ...compile(item, ctx)] }],
            [null, { ir: [] }]
          ],
          selectorOf(inner.condition, ctx),
          ctx
        )
      )
    }
    return out
  }

  function compileConditional(e: import('typescript').ConditionalExpression, ctx: Ctx): IR {
    const selector = selectorOf(e.condition, ctx)
    const chain: [string | null, Expr | { ir: IR }][] = []
    let cur: Expr = e
    for (;;) {
      while (ts.isParenthesizedExpression(cur)) cur = cur.expression
      if (!ts.isConditionalExpression(cur)) break
      let s: string
      try {
        s = selectorOf(cur.condition, ctx)
      } catch {
        break
      }
      if (s !== selector) break
      chain.push([cur.condition.getText(), cur.whenTrue])
      cur = cur.whenFalse
    }
    chain.push([null, cur])
    return decide(chain, selector, ctx)
  }

  /** The one parameter a condition reads (through locals). */
  function selectorOf(cond: Node, ctx: Ctx): string {
    const seen = new Set<string>()
    const visit = (n: Node) => {
      if (ts.isIdentifier(n) && !(ts.isPropertyAccessExpression(n.parent) && n.parent.name === n)) {
        if (ctx.scope.has(n.text)) seen.add(n.text)
        else if (ctx.locals.has(n.text)) throw new Unconvertible(`condition reads local ${n.text}`)
        else if (!['undefined', 'null', 'NaN'].includes(n.text)) throw new Unconvertible(`condition reads ${n.text}`)
      }
      if (ts.isPropertyAccessExpression(n) && n.name.text === 'length') throw new Unconvertible('condition on .length')
      ts.forEachChild(n, visit)
    }
    visit(cond)
    if (seen.size !== 1) throw new Unconvertible(`condition on ${seen.size} parameters: ${cond.getText().slice(0, 60)}`)
    return [...seen][0]
  }

  /** A helper call `H(x, 'form', …)`: run H over the domain of x with markers in place of the forms. */
  function compileHelper(helper: (...a: unknown[]) => unknown, e: import('typescript').CallExpression, ctx: Ctx): IR {
    const [sel, ...forms] = e.arguments
    if (!sel || !ts.isIdentifier(sel)) throw new Unconvertible('helper selector')
    const p = param(sel.text, ctx)
    const markers = forms.map((_, i) => `${i}`)
    const leaves: IR[] = []
    const ids = new Map<string, number>()
    const f = (v: unknown): number => {
      const out = String(helper(v, ...markers))
      const marker = markers.indexOf(out)
      const id = marker >= 0 ? `m${marker}` : `t${out.split(String(v)).join('')}`
      let leaf = ids.get(id)
      if (leaf === undefined) {
        leaf = leaves.length
        ids.set(id, leaf)
        if (marker >= 0) leaves.push(compile(forms[marker] as Expr, ctx))
        else {
          const ir: IR = []
          out.split(String(v)).forEach((chunk, i) => {
            if (i) ir.push({ t: 'arg', name: p.name })
            ir.push(text(chunk))
          })
          if (//.test(out)) throw new Unconvertible('helper mixes forms and text')
          leaves.push(ir)
        }
      }
      return leaf
    }
    return buildCases(p.name, numericDomain(p), f, () => leaves, ctx.locale, true)
  }

  function numericDomain(p: { desc: Desc; optional: boolean }): unknown[] {
    const extra: unknown[] = []
    if (has(p.desc, 'null')) extra.push(null)
    if (p.optional || has(p.desc, 'undefined')) extra.push(undefined)
    return [...NUMBER_DOMAIN, ...extra]
  }

  /** Classify a decision chain over the selector's domain and emit plural or select cases. */
  function decide(chain: [string | null, Expr | { ir: IR }][], selector: string, ctx: Ctx): IR {
    const p = param(selector, ctx)
    const tests = chain.map(([cond]) =>
      cond === null ? () => true : (new Function(`return (${ctx.paramList}) => (${cond})`)() as (...a: unknown[]) => unknown)
    )
    const pos = [...ctx.scope.keys()].indexOf(selector)
    const f = (v: unknown) => {
      const args: unknown[] = []
      args[pos] = v
      return tests.findIndex(t => Boolean(t(...args)))
    }
    const literals = new Set<string | number | boolean>()
    for (const [cond] of chain) {
      if (!cond) continue
      for (const m of cond.matchAll(/===?\s*"([^"]*)"|"([^"]*)"\s*===?/g)) literals.add(m[1] ?? m[2])
    }
    const numeric = has(p.desc, 'number') && ![...literals].some(l => typeof l === 'string')
    const domain = numeric ? numericDomain(p) : selectDomain(p, literals)
    let leaves: IR[] | undefined
    const getLeaves = () =>
      (leaves ??= chain.map(([, leaf]) => ('ir' in leaf ? leaf.ir : compile(leaf as Expr, ctx))))
    return buildCases(p.name, domain, f, getLeaves, ctx.locale, numeric)
  }

  function selectDomain(p: { desc: Desc; optional: boolean }, literals: Set<string | number | boolean>): unknown[] {
    const d: unknown[] = []
    if (has(p.desc, 'string')) d.push(...PLAIN_STRINGS, '')
    if (has(p.desc, 'boolean')) d.push(true, false)
    for (const v of litValues(p.desc)) d.push(v)
    if (has(p.desc, 'null')) d.push(null)
    if (p.optional || has(p.desc, 'undefined')) d.push(undefined)
    if (has(p.desc, 'number')) d.push(...NUMBER_DOMAIN)
    for (const l of literals) if (!d.includes(l)) d.push(l)
    return d
  }

  function buildCases(
    name: string,
    domain: unknown[],
    f: (v: unknown) => number,
    getLeaves: () => IR[],
    locale: string,
    numeric: boolean
  ): IR {
    const outcome = new Map<unknown, number>()
    for (const v of domain) outcome.set(v, f(v))
    const distinct = new Set(outcome.values())
    if (distinct.size === 1) return getLeaves()[[...distinct][0]]
    const leaves = getLeaves()

    if (numeric) {
      const nums = domain.filter((v): v is number => typeof v === 'number')
      const specials = domain.filter(v => typeof v !== 'number')
      const plural = pluralCases(nums, v => outcome.get(v)!, locale)
      if (!plural) throw new Unconvertible(`no plural form for ${name}`)
      // Numbers that all read alike need no plural, only the select below.
      const pluralIR: IR =
        plural.length === 1 ? leaves[plural[0][1]] : [{ t: 'cases', name, kind: 'plural', cases: plural.map(([k, i]) => [k, leaves[i]]) }]
      // A null/undefined value: the formatter's plural reads it as Number(v); where that disagrees,
      // a select on `=empty` wraps the plural.
      const pick = (v: unknown) => choosePlural(plural, Number(v), locale)
      const off = specials.filter(v => pick(v) !== outcome.get(v))
      if (!off.length) return pluralIR
      const emptyLeaf = outcome.get(off[0])!
      if (specials.some(v => outcome.get(v) !== emptyLeaf)) throw new Unconvertible(`null and undefined differ for ${name}`)
      return [{ t: 'cases', name, kind: 'select', cases: [['=empty', leaves[emptyLeaf]], ['other', pluralIR]] }]
    }

    // select: literal keys, `=empty` for '' / null / undefined, `other` for every free-form value.
    const isEmpty = (v: unknown) => v === '' || v === null || v === undefined
    const isFree = (v: unknown) => typeof v === 'number' || (typeof v === 'string' && PLAIN_STRINGS.includes(v))
    const free = domain.filter(isFree)
    const keyed = domain.filter(v => !isEmpty(v) && !isFree(v))
    const empties = domain.filter(isEmpty)
    const freeOutcomes = new Set(free.map(v => outcome.get(v)!))
    if (freeOutcomes.size > 1) throw new Unconvertible(`plain values differ for ${name}`)
    const emptyOutcomes = new Set(empties.map(v => outcome.get(v)!))
    if (emptyOutcomes.size > 1) throw new Unconvertible(`empty values differ for ${name}`)
    let other = freeOutcomes.size ? [...freeOutcomes][0] : undefined
    if (other === undefined) {
      // No free-form value (a boolean or a literal union): `other` takes the false/last outcome.
      const fallback = domain.includes(false) ? false : (keyed[keyed.length - 1] ?? empties[0])
      other = outcome.get(fallback)!
    }
    const cases: [string, IR][] = []
    for (const v of keyed) {
      const k = String(v)
      if (!/^[\w-]+$/.test(k)) throw new Unconvertible(`select key ${JSON.stringify(k)}`)
      if (outcome.get(v) !== other && !cases.some(([c]) => c === k)) cases.push([k, leaves[outcome.get(v)!]])
    }
    if (emptyOutcomes.size && [...emptyOutcomes][0] !== other) cases.push(['=empty', leaves[[...emptyOutcomes][0]]])
    cases.push(['other', leaves[other]])
    return [{ t: 'cases', name, kind: 'select', cases }]
  }

  return { convert, compileText: (s: string) => serialize(plainTemplate(s)) }
}

const CATEGORY_ORDER = ['zero', 'one', 'two', 'few', 'many', 'other']

/** `[key, leaf]` cases reproducing `f` on `nums`: exact `=N` keys when few values differ from the
 *  common outcome, else CLDR categories of `locale` plus exact exceptions. */
function pluralCases(nums: number[], f: (v: number) => number, locale: string): [string, number][] | null {
  const majority = (vs: number[]) => {
    const counts = new Map<number, number>()
    for (const v of vs) counts.set(f(v), (counts.get(f(v)) ?? 0) + 1)
    return [...counts].sort((a, b) => b[1] - a[1])[0][0]
  }
  const other = majority(nums)
  const exceptions = nums.filter(v => f(v) !== other)
  if (exceptions.length <= 4) {
    return [...exceptions.sort((a, b) => a - b).map(v => [`=${v}`, f(v)] as [string, number]), ['other', other]]
  }
  const rules = new Intl.PluralRules(locale)
  const byCat = new Map<string, number[]>()
  for (const v of nums) {
    const c = rules.select(v)
    byCat.set(c, [...(byCat.get(c) ?? []), v])
  }
  const catLeaf = new Map([...byCat].map(([c, vs]) => [c, majority(vs)] as const))
  const otherLeaf = catLeaf.get('other') ?? other
  const exact = nums.filter(v => f(v) !== catLeaf.get(rules.select(v)))
  if (exact.length > 4) return null
  const cases: [string, number][] = exact.sort((a, b) => a - b).map(v => [`=${v}`, f(v)])
  for (const c of CATEGORY_ORDER) {
    if (c !== 'other' && catLeaf.has(c) && catLeaf.get(c) !== otherLeaf) cases.push([c, catLeaf.get(c)!])
  }
  cases.push(['other', otherLeaf])
  return cases
}

/** The case the formatter picks for `n` (mirrors format.ts). */
function choosePlural(cases: [string, number][], n: number, locale: string): number {
  const exact = cases.find(([k]) => k.startsWith('=') && Number(k.slice(1)) === n)
  if (exact) return exact[1]
  const cat = Number.isFinite(n) ? new Intl.PluralRules(locale).select(n) : 'other'
  return (cases.find(([k]) => k === cat) ?? cases.find(([k]) => k === 'other'))![1]
}

function has(d: Desc, k: Desc['k']): boolean {
  if (d.k === k) return true
  if (d.k === 'union') return d.of.some(x => has(x, k))
  if (k === 'boolean' && d.k === 'lit' && typeof d.v === 'boolean') return true
  if (k === 'number' && d.k === 'lit' && typeof d.v === 'number') return true
  return false
}

function litValues(d: Desc): (string | number | boolean)[] {
  if (d.k === 'lit') return [d.v]
  if (d.k === 'union') return d.of.flatMap(litValues)
  return []
}

function sameLocale(tag: string, locale: string): boolean {
  return tag.toLowerCase() === locale.toLowerCase()
}

/** A plain `main` string: `{word}` runs are placeholders the UI fills; everything else is text. */
export function plainTemplate(s: string): IR {
  const out: IR = []
  let last = 0
  for (const m of s.matchAll(/\{(\w+)\}/g)) {
    out.push({ t: 'text', v: s.slice(last, m.index) }, { t: 'arg', name: m[1] })
    last = m.index! + m[0].length
  }
  out.push({ t: 'text', v: s.slice(last) })
  return out
}

/** IR → message string, with ICU apostrophe quoting for literal `{`, `}` and `#` (in plural). */
export function serialize(ir: IR, inPlural = false, inBranch = false): string {
  const parts: IR = []
  for (const p of ir) {
    const prev = parts[parts.length - 1]
    if (p.t === 'text' && prev?.t === 'text') parts[parts.length - 1] = { t: 'text', v: prev.v + p.v }
    else if (p.t !== 'text' || p.v) parts.push(p)
  }
  let out = ''
  parts.forEach((p, i) => {
    if (p.t === 'text') {
      // What follows this text: a placeholder, the branch's closing brace, or nothing.
      out += escapeText(p.v, inPlural, i < parts.length - 1 ? '{' : inBranch ? '}' : '')
    } else if (p.t === 'arg') {
      out += p.fmt ? `{${p.name}, ${p.fmt === 'currency' ? 'number, ::currency/USD' : p.fmt}}` : `{${p.name}}`
    } else {
      const nested = inPlural || p.kind === 'plural'
      const body = p.cases.map(([k, leaf]) => `${k} {${serialize(leaf, nested, true)}}`).join(' ')
      out += `{${p.name}, ${p.kind}, ${body}}`
    }
  })
  return out
}

/** Quote what the parser would read as syntax. `after` is the character that follows this text
 *  in the message ('' at the end of a message or branch is handled as "nothing special"). */
export function escapeText(s: string, inPlural: boolean, after: string): string {
  const special = (c: string) => c === '{' || c === '}' || (inPlural && c === '#')
  let out = ''
  for (let i = 0; i < s.length; i++) {
    const c = s[i]
    if (special(c)) out += `'${c}'`
    else if (c === "'") {
      const next = i + 1 < s.length ? s[i + 1] : after
      out += next === "'" || special(next) ? "''" : "'"
    } else out += c
  }
  return out
}
