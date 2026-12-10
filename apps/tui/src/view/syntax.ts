/**
 * Code colouring inside fences, as main shows it: per language, keywords in the border colour,
 * quoted strings (', ", `) in the accent colour, numbers in the text colour, and a line that starts
 * with the language's comment marker in the muted colour. Everything else keeps the default.
 * The text of a line is never changed: the spans concatenate to the input.
 */

import type { Span } from '../text/styled'
import type { Theme } from './theme'

interface Language {
  readonly comment: string | null
  readonly keywords: ReadonlySet<string>
}

const words = (list: string): ReadonlySet<string> => new Set(list.split(/\s+/).filter(Boolean))

const LANGUAGES: Readonly<Record<string, Language>> = {
  ts: {
    comment: '//',
    keywords:
      words(`abstract as async await break case catch class const continue debugger default delete do else
      enum export extends false finally for from function get if implements import in instanceof interface is let new
      null of package private protected public readonly return set static super switch this throw true try type typeof
      undefined var void while with yield`),
  },
  py: {
    comment: '#',
    keywords:
      words(`False None True and as assert async await break class continue def del elif else except finally
      for from global if import in is lambda nonlocal not or pass raise return try while with yield`),
  },
  sh: {
    comment: '#',
    keywords:
      words(`if then else elif fi for in do done while until case esac function return break continue local
      export readonly declare typeset`),
  },
  go: {
    comment: '//',
    keywords: words(`break case chan const continue default defer else fallthrough for func go goto if import
      interface map package range return select struct switch type var nil true false`),
  },
  rust: {
    comment: '//',
    keywords:
      words(`as async await break const continue crate dyn else enum extern false fn for if impl in let loop
      match mod move mut pub ref return self Self static struct super trait true type unsafe use where while yield`),
  },
  sql: {
    comment: '--',
    keywords:
      words(`select from where and or not in is null as by group order limit offset insert into values update
      set delete create table drop alter add column primary key foreign references join left right inner outer on`),
  },
  json: { comment: null, keywords: words('true false null') },
  yaml: { comment: '#', keywords: words('true false null yes no on off') },
}

const ALIASES: Readonly<Record<string, string>> = {
  bash: 'sh',
  shell: 'sh',
  zsh: 'sh',
  javascript: 'ts',
  js: 'ts',
  jsx: 'ts',
  tsx: 'ts',
  typescript: 'ts',
  python: 'py',
  rs: 'rust',
  yml: 'yaml',
}

function language(name: string): Language | undefined {
  return LANGUAGES[ALIASES[name] ?? name]
}

const TOKEN = /'(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*"|`(?:[^`\\]|\\.)*`|\b\d+(?:\.\d+)?\b|[A-Za-z_$][\w$]*/g

export function highlight(line: string, lang: string, theme: Theme): Span[] {
  const spec = language(lang.toLowerCase())
  if (spec === undefined) return [{ text: line, style: { code: true } }]
  if (spec.comment !== null && line.trimStart().startsWith(spec.comment)) {
    return [{ text: line, style: { fg: theme.muted, code: true } }]
  }
  const out: Span[] = []
  let last = 0
  for (const match of line.matchAll(TOKEN)) {
    const start = match.index
    const token = match[0]
    if (start > last) out.push({ text: line.slice(last, start), style: { code: true } })
    const first = token[0] ?? ''
    let fg: string | null = null
    if (first === '"' || first === "'" || first === '`') fg = theme.accent
    else if (first >= '0' && first <= '9') fg = theme.text
    else if (spec.keywords.has(token)) fg = theme.border
    out.push({ text: token, style: fg === null ? { code: true } : { fg, code: true } })
    last = start + token.length
  }
  if (last < line.length) out.push({ text: line.slice(last), style: { code: true } })
  return out
}
