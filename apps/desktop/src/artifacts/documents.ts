/** A long assistant fence is a document. The same title and language form
 * one series within a chat. The transcript remains the durable copy. */
import { createStore } from '../core/store'
import type { ChatTab } from '../panes/tabs'
import type { LiveSession } from '../session/live'

export interface DocumentSource {
  readonly kind: 'html' | 'svg' | 'code'
  readonly language: string
  readonly title: string
  readonly key: string
  readonly content: string
}

const inline = new Set([
  'console',
  'diff',
  'listing',
  'log',
  'logs',
  'markdown',
  'md',
  'mermaid',
  'output',
  'patch',
  'plain',
  'plaintext',
  'shell-session',
  'stdout',
  'text',
  'txt',
])
const documentTag = /<!doctype\s+html|<(?:html|head|body)[\s>]/i
const declaration =
  /^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:function|class|struct|interface|enum|trait|impl|def|fn)\s+([\w$]+)/m
const fileComment = /^(?:\/\/|#|--|<!--|\/\*)\s*([\w./-]+\.[a-z\d]{1,8})\b/i

/** Keep text extraction inert. A DOM parser may try to fetch a page's resources. */
const heading = (head: string, tag: 'title' | 'h1') => {
  const value = new RegExp('<' + tag + '\\b[^>]*>([\\s\\S]*?)</' + tag + '>', 'i').exec(head)?.[1]
  return value
    ?.replace(/<[^>]*>/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
    .slice(0, 80)
}

export const documentSource = (tag: string, code: string): DocumentSource | null => {
  const language = tag.toLowerCase()
  if (!/^[a-z0-9_+#.-]{1,16}$/.test(language) || inline.has(language)) return null
  const content = code.trim()
  const head = content.slice(0, 4096)
  let kind: DocumentSource['kind']
  let title: string
  if (language === 'html' || language === 'htm' || language === 'xhtml') {
    if (
      documentTag.test(content)
        ? content.length < 160
        : content.length < 1200 || !/<[a-z][\w-]*[\s>]/i.test(content)
    )
      return null
    kind = 'html'
    title = heading(head, 'title') || heading(head, 'h1') || 'HTML'
  } else if (language === 'svg') {
    if (content.length < 2000 || !/<svg[\s>]/i.test(content)) return null
    kind = 'svg'
    title = heading(head, 'title') || 'SVG'
  } else {
    if (content.length < 3000 && content.split('\n', 48).length < 48) return null
    if (/^\s*[-*+]\s+\*\*/m.test(head) && !/[;{}=]/.test(head)) return null
    kind = 'code'
    title = fileComment.exec(head)?.[1] || declaration.exec(head)?.[1] || language
  }
  const slug = title
    .toLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu, '-')
    .replace(/^-|-$/g, '')
    .slice(0, 48)
  return { kind, language, title, key: [kind, language, slug].join(':'), content }
}

const extensions: Readonly<Record<string, string>> = {
  javascript: 'js',
  typescript: 'ts',
  python: 'py',
  ruby: 'rb',
  rust: 'rs',
  bash: 'sh',
  csharp: 'cs',
  kotlin: 'kt',
}
const suffixes = new Set([
  'c',
  'cpp',
  'css',
  'go',
  'html',
  'java',
  'js',
  'json',
  'jsx',
  'php',
  'py',
  'rb',
  'rs',
  'sh',
  'sql',
  'svg',
  'swift',
  'toml',
  'ts',
  'tsx',
  'xml',
  'yaml',
  'yml',
])

export const fileName = (source: DocumentSource): string => {
  const { kind, language, title } = source
  const name =
    title
      .replace(/[^\p{L}\p{N}._ -]/gu, '')
      .trim()
      .replace(/^[.]+/, '')
      .replace(/\s+/g, '-')
      .slice(0, 60) || 'artifact'
  const ext =
    kind === 'code'
      ? suffixes.has(language)
        ? language
        : Object.hasOwn(extensions, language)
          ? extensions[language]
          : 'txt'
      : kind
  return name.toLowerCase().endsWith('.' + ext) ? name : name + '.' + ext
}

interface Version {
  readonly message: string
  readonly offset: number
  readonly source: DocumentSource
}

export interface Selection {
  readonly key: string
  /** Null follows the newest version. An explicit selection survives older history loading. */
  readonly content: string | null
}

export const series = (
  versions: readonly Version[],
  order: readonly string[],
): ReadonlyMap<string, readonly DocumentSource[]> => {
  const positions = new Map(order.map((id, i) => [id, i]))
  const rank = (version: Version) => positions.get(version.message) ?? order.length
  const byTitle = new Map<string, DocumentSource[]>()
  for (const { source } of versions.toSorted((a, b) => rank(a) - rank(b) || a.offset - b.offset)) {
    const related = byTitle.get(source.key) ?? []
    if (!related.some(found => found.content === source.content)) related.push(source)
    byTitle.set(source.key, related)
  }
  return byTitle
}

/** Registration follows the mounted, completed Markdown fences. A rewind
 * removes its versions. Older pages insert by transcript order, never by
 * the order in which network requests or React effects happened to finish. */
const shelf = (chat: LiveSession | ChatTab) => {
  const visible = new Set<Version>()
  const documents = createStore<ReadonlyMap<string, readonly DocumentSource[]>>(new Map())
  const selection = createStore<Selection | 'items' | null>(null)
  const publish = () =>
    documents.set(
      series([...visible], 'transcript' in chat ? chat.transcript.get().runs.flatMap(run => run.ids) : []),
    )
  return {
    documents,
    selection,
    register(version: Version) {
      visible.add(version)
      publish()
      return () => {
        visible.delete(version)
        publish()
      }
    },
    open(source: DocumentSource) {
      const latest = documents.get().get(source.key)?.at(-1)
      selection.set({ key: source.key, content: latest?.content === source.content ? null : source.content })
    },
  }
}

export type Shelf = ReturnType<typeof shelf>

export const createShelves = () => {
  const chats = new WeakMap<LiveSession | ChatTab, Shelf>()
  return (chat: LiveSession | ChatTab) => {
    let entry = chats.get(chat)
    if (!entry) {
      entry = shelf(chat)
      chats.set(chat, entry)
    }
    return entry
  }
}
