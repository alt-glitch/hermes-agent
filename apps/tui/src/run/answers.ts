/**
 * Pure pieces of the loop: what a key answers to an open prompt, the transcript's text for the
 * normal screen after exit and for `/copy`, a new conversation's id, and whether a paste is a
 * dropped image file.
 */

import { writeFileSync } from 'node:fs'
import { parseId, type Answer, type Prompt, type SessionId } from '@hermes/wire'
import { sanitize } from '../text/sanitize'
import type { TranscriptStore } from '../transcript/store'
import type { Key } from './key'

/** y/n/1-4 answer an approval; 1-9 pick a clarify choice; Esc declines. Null: the key is not an answer. */
export function answerKey(prompt: Prompt, k: Key): Answer | null {
  if (k.ctrl) return null
  switch (prompt.kind) {
    case 'approval': {
      const choice =
        k.text === 'y'
          ? 'once'
          : k.text === 'n' || k.name === 'escape'
            ? 'deny'
            : prompt.choices[Number(k.text) - 1]
      return choice === undefined ? null : { kind: 'approval', decision: choice }
    }
    case 'clarify': {
      const q = prompt.questions[0]
      const pick = q?.choices[Number(k.text) - 1]
      if (q === undefined || pick === undefined)
        return k.name === 'escape' ? { kind: 'clarify', answers: {} } : null
      return { kind: 'clarify', answers: { [q.id]: pick } }
    }
    case 'secret':
      return k.name === 'escape' ? { kind: 'secret', value: null } : null
    default: {
      const _exhaustive: never = prompt
      return _exhaustive
    }
  }
}

function textOf(
  store: TranscriptStore,
  i: number,
  source: 'screen' | 'history',
): { role: string; text: string } | null {
  const id = store.idAt(i)
  if (id === undefined) return null
  // A reply can already be on screen before message.committed. Match the viewport's text.
  const live = source === 'screen' ? store.liveOf(id) : undefined
  if (live !== undefined) return { role: 'assistant', text: live.text }
  const m = store.body(id)
  return m === undefined
    ? null
    : { role: m.role, text: m.parts.map(p => (p.kind === 'text' ? p.text : '')).join('') }
}

/**
 * The last exchange as plain lines, for the normal screen after exit (the alternate screen takes the
 * conversation with it; the prompt kept it in scrollback): your last message and the replies after
 * it, the reply's end kept when it is long.
 */
export function epilogue(store: TranscriptStore, maxLines = 40): string {
  const said: string[] = []
  for (let i = store.count - 1; i >= 0; i--) {
    const m = textOf(store, i, 'screen')
    if (m === null || (m.role !== 'user' && m.role !== 'assistant')) continue
    const text = sanitize(m.text).trim()
    if (text === '') continue
    said.unshift(m.role === 'user' ? `❯ ${text}` : text)
    if (m.role === 'user') break
  }
  if (said.length === 0) return ''
  const lines = said.join('\n\n').split('\n')
  const kept = lines.length > maxLines ? [lines[0] ?? '', '…', ...lines.slice(-(maxLines - 2))] : lines
  return `${kept.join('\n')}\n`
}

/** The text of the n-th newest assistant reply held in the transcript. */
export function nthReply(store: TranscriptStore, n: number): string | null {
  let seen = 0
  for (let i = store.count - 1; i >= 0; i--) {
    const m = textOf(store, i, 'history')
    if (m !== null && m.role === 'assistant' && m.text !== '' && ++seen === n) return m.text
  }
  return null
}

/**
 * A new conversation's id as `main` names a chat at this terminal: `local-` and 64 hex digits. With
 * `source: cli` the server files it as `main`'s prompt did (`local` / `cli`, its chat columns).
 */
export function newLocalSessionId(): SessionId {
  const hex = Array.from(crypto.getRandomValues(new Uint8Array(32)), b =>
    b.toString(16).padStart(2, '0'),
  ).join('')
  const id = parseId('SessionId', `local-${hex}`)
  if (id === null) throw new Error('a local session id did not parse')
  return id
}

const IMAGE = /\.(png|jpe?g|gif|webp|bmp|heic)$/i

/** A paste that is one path to an image file (a drop from a file manager), unquoted; else null. */
export function imagePath(text: string): string | null {
  const t = text.trim().replace(/^file:\/\//, '')
  const unquoted = /^(['"]).*\1$/.test(t) ? t.slice(1, -1) : t.replace(/\\ /g, ' ')
  return unquoted.includes('\n') || !unquoted.startsWith('/') || !IMAGE.test(unquoted) ? null : unquoted
}

/** The conversation on screen, for the launcher's resume epilogue after exit (best effort). */
export function recordActive(file: string | null, id: SessionId): void {
  if (file === null) return
  try {
    writeFileSync(file, JSON.stringify({ session_id: id }), { mode: 0o600 })
  } catch {
    // the launcher's epilogue is best effort
  }
}
