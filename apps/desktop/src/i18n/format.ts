// Formats a message from apps/desktop/locales/*.json with named arguments.
//
// The syntax is a subset of ICU MessageFormat:
//   {name}                              the argument as text (String(value))
//   {name, number}                      Intl.NumberFormat for the locale
//   {name, number, ::currency/USD}      the same, as a currency
//   {name, lower} / {name, capital}     lower-cased / first letter upper-cased
//   {name, plural, =0 {…} one {…} other {…}}   exact `=N` first, then the locale's CLDR category
//   {name, select, done {…} =empty {…} other {…}}   `=empty` matches '', null and undefined
//   #                                   inside a plural branch: the plural's number, locale-formatted
// Quoting follows ICU: `''` is one apostrophe; an apostrophe before `{`, `}` (or `#` in a plural)
// starts literal text up to the next lone apostrophe. Any other apostrophe is literal.
// A placeholder whose argument is absent from `args` renders as written (`{name}`), so a message
// read without arguments shows its template.

export type MessageValue = string | number | boolean | null | undefined
export type MessageArgs = Readonly<Record<string, MessageValue>>

type Node = string | Arg | Cases | Pound
interface Arg {
  readonly kind: 'arg'
  readonly name: string
  readonly style: 'text' | 'number' | 'currency' | 'lower' | 'capital'
  readonly currency?: string
}
interface Cases {
  readonly kind: 'plural' | 'select'
  readonly name: string
  readonly cases: ReadonlyMap<string, readonly Node[]>
}
interface Pound {
  readonly kind: 'pound'
}

export class MessageSyntaxError extends Error {
  constructor(message: string, source: string, at: number) {
    super(`${message} at ${at} in ${JSON.stringify(source)}`)
  }
}

const parsed = new Map<string, readonly Node[]>()

/** The parsed form of `message` (cached). Throws MessageSyntaxError. */
export function parseMessage(message: string): readonly Node[] {
  let nodes = parsed.get(message)
  if (!nodes) {
    nodes = new Parser(message).parse()
    parsed.set(message, nodes)
  }
  return nodes
}

class Parser {
  private i = 0
  constructor(private readonly src: string) {}

  parse(): Node[] {
    const nodes = this.body(false, false)
    if (this.i < this.src.length) this.fail('unexpected }')
    return nodes
  }

  private fail(why: string): never {
    throw new MessageSyntaxError(why, this.src, this.i)
  }

  private body(inPlural: boolean, inBranch: boolean): Node[] {
    const out: Node[] = []
    let text = ''
    const special = (c: string | undefined) => c === '{' || c === '}' || (inPlural && c === '#')
    while (this.i < this.src.length) {
      const c = this.src[this.i]
      if (c === "'") {
        const next = this.src[this.i + 1]
        if (next === "'") {
          text += "'"
          this.i += 2
        } else if (special(next)) {
          this.i++
          for (;;) {
            if (this.i >= this.src.length) this.fail('unterminated quote')
            if (this.src[this.i] === "'") {
              if (this.src[this.i + 1] === "'") {
                text += "'"
                this.i += 2
                continue
              }
              this.i++
              break
            }
            text += this.src[this.i++]
          }
        } else {
          text += "'"
          this.i++
        }
      } else if (c === '{') {
        if (text) out.push(text)
        text = ''
        out.push(this.placeholder(inPlural))
      } else if (c === '}') {
        if (!inBranch) this.fail('unexpected }')
        break
      } else if (c === '#' && inPlural) {
        if (text) out.push(text)
        text = ''
        out.push({ kind: 'pound' })
        this.i++
      } else {
        text += c
        this.i++
      }
    }
    if (text) out.push(text)
    return out
  }

  private ws() {
    while (/\s/.test(this.src[this.i] ?? '')) this.i++
  }

  private word(): string {
    const m = /^[^\s{},]+/.exec(this.src.slice(this.i))
    if (!m) this.fail('expected a name')
    this.i += m[0].length
    return m[0]
  }

  private expect(c: string) {
    this.ws()
    if (this.src[this.i] !== c) this.fail(`expected ${c}`)
    this.i++
  }

  private placeholder(inPlural: boolean): Node {
    this.i++ // {
    this.ws()
    const name = this.word()
    if (!/^\w+$/.test(name)) this.fail(`bad argument name ${name}`)
    this.ws()
    if (this.src[this.i] === '}') {
      this.i++
      return { kind: 'arg', name, style: 'text' }
    }
    this.expect(',')
    this.ws()
    const type = this.word()
    this.ws()
    if (type === 'plural' || type === 'select') {
      this.expect(',')
      const cases = new Map<string, Node[]>()
      for (;;) {
        this.ws()
        if (this.src[this.i] === '}') break
        const key = this.word()
        if (cases.has(key)) this.fail(`duplicate case ${key}`)
        this.expect('{')
        cases.set(key, this.body(inPlural || type === 'plural', true))
        this.expect('}')
      }
      this.i++
      if (!cases.has('other')) this.fail('missing other case')
      return { kind: type, name, cases }
    }
    let node: Arg
    if (type === 'number') {
      if (this.src[this.i] === ',') {
        this.i++
        this.ws()
        const style = this.word()
        const currency = /^::currency\/([A-Z]{3})$/.exec(style)?.[1]
        if (!currency) this.fail(`unknown number style ${style}`)
        node = { kind: 'arg', name, style: 'currency', currency }
      } else node = { kind: 'arg', name, style: 'number' }
    } else if (type === 'lower' || type === 'capital') {
      node = { kind: 'arg', name, style: type }
    } else this.fail(`unknown type ${type}`)
    this.expect('}')
    return node
  }
}

const numberFormats = new Map<string, Intl.NumberFormat>()
const pluralRules = new Map<string, Intl.PluralRules>()

function numberFormat(locale: string, currency?: string): Intl.NumberFormat {
  const key = `${locale}\u0000${currency ?? ''}`
  let f = numberFormats.get(key)
  if (!f) {
    f = new Intl.NumberFormat(locale, currency ? { style: 'currency', currency } : undefined)
    numberFormats.set(key, f)
  }
  return f
}

function category(locale: string, n: number): string {
  if (!Number.isFinite(n)) return 'other'
  let r = pluralRules.get(locale)
  if (!r) {
    r = new Intl.PluralRules(locale)
    pluralRules.set(locale, r)
  }
  return r.select(n)
}

/** Render `message` for `locale` with `args`. */
export function formatMessage(message: string, args: MessageArgs | undefined, locale: string): string {
  return render(parseMessage(message), args ?? {}, locale, undefined)
}

/** A formatted message split where a top-level placeholder's argument is absent: the caller
 *  renders its own element in each `{ slot }`. */
export type MessagePart = string | { readonly slot: string }

export function formatMessageParts(
  message: string,
  args: MessageArgs | undefined,
  locale: string,
): MessagePart[] {
  const given = args ?? {}
  const out: MessagePart[] = []
  for (const node of parseMessage(message)) {
    if (typeof node !== 'string' && node.kind === 'arg' && !Object.hasOwn(given, node.name)) {
      out.push({ slot: node.name })
      continue
    }
    const text = render([node], given, locale, undefined)
    if (typeof out[out.length - 1] === 'string') out[out.length - 1] += text
    else out.push(text)
  }
  return out
}

function render(
  nodes: readonly Node[],
  args: MessageArgs,
  locale: string,
  pound: number | undefined,
): string {
  let out = ''
  for (const node of nodes) {
    if (typeof node === 'string') {
      out += node
      continue
    }
    if (node.kind === 'pound') {
      out += pound === undefined ? '#' : numberFormat(locale).format(pound)
      continue
    }
    const present = Object.hasOwn(args, node.name)
    const value = args[node.name]
    if (node.kind === 'arg') {
      if (!present) {
        out += `{${node.name}}`
        continue
      }
      const s = String(value)
      switch (node.style) {
        case 'text':
          out += s
          break
        case 'number':
          out += typeof value === 'number' ? numberFormat(locale).format(value) : s
          break
        case 'currency':
          out += numberFormat(locale, node.currency).format(Number(value))
          break
        case 'lower':
          out += s.toLowerCase()
          break
        case 'capital':
          out += s.charAt(0).toUpperCase() + s.slice(1)
          break
      }
      continue
    }
    if (node.kind === 'plural') {
      const n = Number(value)
      let branch: readonly Node[] | undefined
      for (const [key, exact] of node.cases) {
        if (key.startsWith('=') && Number(key.slice(1)) === n) {
          branch = exact
          break
        }
      }
      branch ??= node.cases.get(category(locale, n)) ?? node.cases.get('other') ?? []
      out += render(branch, args, locale, n)
      continue
    }
    const key = value === '' || value === null || value === undefined ? '=empty' : String(value)
    out += render(node.cases.get(key) ?? node.cases.get('other') ?? [], args, locale, pound)
  }
  return out
}

/** The arguments a message reads and how: 'text' for a plain placeholder (and number/lower/
 *  capital/currency), 'plural' or 'select' for a case argument, with its case keys. */
export function messageArguments(message: string): Map<string, { kinds: Set<string>; keys: Set<string> }> {
  const found = new Map<string, { kinds: Set<string>; keys: Set<string> }>()
  const visit = (nodes: readonly Node[]) => {
    for (const node of nodes) {
      if (typeof node === 'string' || node.kind === 'pound') continue
      const entry = found.get(node.name) ?? { kinds: new Set<string>(), keys: new Set<string>() }
      found.set(node.name, entry)
      if (node.kind === 'arg') entry.kinds.add('text')
      else {
        entry.kinds.add(node.kind)
        for (const [key, branch] of node.cases) {
          entry.keys.add(key)
          visit(branch)
        }
      }
    }
  }
  visit(parseMessage(message))
  return found
}
