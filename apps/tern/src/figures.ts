// Fence detection adapted from hermes-tern 36190fd, © 2025 Nous Research (MIT,
// plugins/hermes-tern/LICENSE). The SDK renders Markdown. Only finished figures need checks.
import { createHash } from 'node:crypto'
import { field, isJsonArray, type Json, type SessionId, type WireClient } from '@hermes/wire'
export type FigureLang = 'mermaid' | 'svg'

/** A figure fence: its language, source, and its number among the reply's figures of that language. */
export interface Figure {
  lang: FigureLang
  source: string
  n: number
}

const OPEN = /^ {0,3}(`{3,}|~{3,})\s*([^\s`]*)/

/** The reply's ```mermaid and ```svg fences, outside any other fence; a fence left open is no figure. */
export function figures(text: string): Figure[] {
  const out: Figure[] = []
  const counts: Record<FigureLang, number> = { mermaid: 0, svg: 0 }
  let open: { mark: string; lang: string; lines: string[] } | undefined

  for (const line of text.split('\n')) {
    if (open) {
      const close = line.trim()

      if (close.length >= open.mark.length && close === open.mark.charAt(0).repeat(close.length)) {
        if (open.lang === 'mermaid' || open.lang === 'svg') {
          out.push({ lang: open.lang, n: ++counts[open.lang], source: open.lines.join('\n') })
        }

        open = undefined
      } else {
        open.lines.push(line)
      }

      continue
    }

    const m = OPEN.exec(line)

    if (m?.[1]) {
      open = { lang: (m[2] ?? '').toLowerCase(), lines: [], mark: m[1] }
    }
  }

  return out
}

export function checkFigures(client: WireClient, session: SessionId, text: string) {
  const entries = figures(text)
    .filter(f => f.source.length <= 65536)
    .slice(0, 16)
  if (!entries.length) return null
  const reply = createHash('sha256').update(text).digest('hex')
  return client.call('plugin.call', {
    plugin: 'hermes-tern',
    session,
    method: 'figures.check',
    params: {
      reply,
      figures: entries.map(({ lang, source }) => ({ lang, source })),
    },
  })
}

export function problems(payload: Json) {
  const results = field(payload, 'results')
  if (!isJsonArray(results)) return []
  return results.flatMap((result, index) => {
    if (field(result, 'ok') !== false) return []
    const error = field(result, 'error')
    const line = field(result, 'line')
    return [
      'Figure ' +
        (index + 1) +
        (typeof line === 'number' ? ', line ' + line : '') +
        ' · ' +
        (typeof error === 'string' ? error : 'Invalid figure'),
    ]
  })
}
