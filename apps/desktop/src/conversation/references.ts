import { isProfileId } from '@hermes/desktop-ipc'
import { isId } from '@hermes/wire'
import { pathLabel } from '../composer/at'

export const sessionTarget = (value: string) => {
  const slash = value.indexOf('/')
  const profile = slash < 0 ? null : value.slice(0, slash)
  if (profile !== null && !isProfileId(profile)) return null
  const session = value.slice(slash + 1)
  if (!isId('SessionId', session) || /[\s/\\]/.test(session)) return null
  return { profile, session, fallback: session.length > 10 ? session.slice(0, 8) + '…' : session }
}

export const referenceTarget = (href: string) => {
  if (!href.startsWith('#session/')) return null
  try {
    return sessionTarget(decodeURIComponent(href.slice(9)))
  } catch {
    return null
  }
}

export type PromptPart =
  | { readonly kind: 'text'; readonly text: string }
  | { readonly kind: 'code'; readonly code: string; readonly language: string | null }
  | { readonly kind: 'reference'; readonly type: string; readonly value: string; readonly label: string }

// Backticks belonging to an @path are delimiters, not Markdown code. Consume
// the whole token before considering its contents. Legacy assistant-ui turns
// can also contain :tool[label]{name=...}. An unrecognized @name stays prose.
const tokens =
  /(?<![\w/])@(file|folder|image|url|tool|line|terminal|session|git):(`[^`\n]+`|"(?:\\.|[^"\\\n])+"|'[^'\n]+'|[^\s`"']+)|:([\w-]{1,64})\[([^\]\n]{1,1024})\](?:\{name=([^}\n]{1,1024})\})?|(?<!\S)\/([a-zA-Z][\w-]*)(?![\w/-])|(?<!\S)@(diff|staged)\b|(`+)/g

const unquote = (value: string, session: boolean) => {
  if (value.startsWith('"') && value.includes('\\"')) {
    try {
      const decoded: unknown = JSON.parse(value)
      if (typeof decoded === 'string') return decoded
    } catch {
      return ''
    }
  }
  if (/^["'`]/.test(value)) return value.slice(1, -1)
  return value.replace(session ? /[,.;:!?)\]}]+$/ : /[,.;!?]+$/, '')
}

const referenceLabel = (type: string, value: string) => {
  if (type === 'session') return sessionTarget(value)?.fallback ?? value
  if (type === 'url') {
    const url = URL.parse(value)
    if (url && !url.username && !url.password)
      return url.host.replace(/^www\./i, '') + (url.pathname + url.search).replace(/\/$/, '')
  }
  return pathLabel(value)
}

export const promptParts = (source: string): readonly PromptPart[] => {
  const parts: PromptPart[] = []
  let offset = 0
  const re = new RegExp(tokens)
  let match: RegExpExecArray | null
  while ((match = re.exec(source))) {
    const [word, typed, raw, canonical, label, id, skill, simple, ticks] = match
    const start = match.index
    let part: PromptPart
    if (ticks) {
      const close = source.indexOf(ticks, re.lastIndex)
      if (close < 0) break
      const content = source.slice(re.lastIndex, close)
      const newline = ticks.length >= 3 ? content.indexOf('\n') : -1
      const language = newline >= 0 ? (content.slice(0, newline).trim().split(/\s/)[0] ?? '') : null
      const code = newline >= 0 ? content.slice(newline + 1).replace(/\n$/, '') : content
      re.lastIndex = close + ticks.length
      part = { kind: 'code', code, language }
    } else if (typed && raw) {
      const value = unquote(raw, typed === 'session')
      if (!value) continue
      if (!/^["'`]/.test(raw)) re.lastIndex -= raw.length - value.length
      part = { kind: 'reference', type: typed, value, label: referenceLabel(typed, value) }
    } else if (canonical && label) {
      part = { kind: 'reference', type: canonical, value: id ?? label, label }
    } else if (skill || simple) {
      part = { kind: 'reference', type: simple ?? 'skill', value: word, label: word }
    } else continue
    if (start > offset) parts.push({ kind: 'text', text: source.slice(offset, start) })
    parts.push(part)
    offset = re.lastIndex
  }
  if (offset < source.length) parts.push({ kind: 'text', text: source.slice(offset) })
  return parts
}

// Build fragment links only in Markdown text nodes, never inside an existing
// link, code span, fence, image or HTML. The renderer checks the fragment again.
interface Node {
  type: string
  children?: Node[]
  value?: string
  url?: string
}

const sessionTokens = /(?<![\w/])@session:("[^"\n]+"|'[^'\n]+'|\S+)/g
const asLink = (value: string): Node | null => {
  const target = sessionTarget(value)
  return (
    target && {
      type: 'link',
      url: '#session/' + encodeURIComponent(value),
      children: [{ type: 'text', value: target.fallback }],
    }
  )
}

export const sessionReferences = () => (root: Node) => {
  const pending = [root]
  while (pending.length) {
    const node = pending.pop()
    if (!node?.children || node.type === 'link' || node.type === 'linkReference') continue
    const next: Node[] = []
    for (let index = 0; index < node.children.length; index++) {
      const child = node.children[index]
      if (!child) continue
      if (child.type !== 'text' || !child.value?.includes('@session:')) {
        if (child.children) pending.push(child)
        next.push(child)
        continue
      }
      let offset = 0
      const text = child.value
      for (const match of text.matchAll(sessionTokens)) {
        const raw = match[1] ?? ''
        const value = unquote(raw, true)
        const link = asLink(value)
        if (!link) continue
        if (match.index > offset) next.push({ type: 'text', value: text.slice(offset, match.index) })
        next.push(link)
        offset = match.index + match[0].length - (/^["']/.test(raw) ? 0 : raw.length - value.length)
      }
      let rest = text.slice(offset)
      // A backtick-quoted id is already a sibling code span at this point.
      const sibling = node.children[index + 1]
      if (/(?<![\w/])@session:$/.test(rest) && sibling?.type === 'inlineCode' && sibling.value) {
        const link = asLink(sibling.value)
        if (link) {
          rest = rest.slice(0, -9)
          if (rest) next.push({ type: 'text', value: rest })
          next.push(link)
          index++
          continue
        }
      }
      if (rest) next.push({ type: 'text', value: rest })
    }
    node.children = next
  }
}
