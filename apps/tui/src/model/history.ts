/**
 * Prompt history in `$HERMES_HOME/.hermes_history`, the classic CLI's file (shared with it): each
 * entry is a blank line, `# YYYY-MM-DD HH:MM:SS.mmm`, then every line of the entry prefixed `+`.
 * Up and Down walk it; the draft being typed is kept and comes back past the newest entry.
 */

import { appendFileSync, readFileSync } from 'node:fs'

const KEEP = 1000

export function parseHistory(text: string): string[] {
  const entries: string[] = []
  let current: string[] | null = null
  for (const line of text.split('\n')) {
    if (line.startsWith('+')) {
      ;(current ??= []).push(line.slice(1))
      continue
    }
    if (current !== null) entries.push(current.join('\n'))
    current = null
  }
  if (current !== null) entries.push(current.join('\n'))
  return entries.slice(-KEEP)
}

function pad(n: number, w = 2): string {
  return String(n).padStart(w, '0')
}

export function formatEntry(text: string, at: Date): string {
  const stamp = `${at.getFullYear()}-${pad(at.getMonth() + 1)}-${pad(at.getDate())} ${pad(at.getHours())}:${pad(at.getMinutes())}:${pad(at.getSeconds())}.${pad(at.getMilliseconds(), 3)}`
  return `\n# ${stamp}\n${text
    .split('\n')
    .map(line => `+${line}`)
    .join('\n')}\n`
}

export class History {
  private readonly entries: string[]
  /** Position while walking: entries.length means "the draft". */
  private at: number
  private draft = ''

  constructor(private readonly file: string | null) {
    let text = ''
    if (file !== null) {
      try {
        text = readFileSync(file, 'utf8')
      } catch {
        // no history yet
      }
    }
    this.entries = parseHistory(text)
    this.at = this.entries.length
  }

  add(text: string): void {
    this.at = this.entries.length
    if (text.trim() === '' || this.entries[this.entries.length - 1] === text) return
    this.entries.push(text)
    this.at = this.entries.length
    if (this.file === null) return
    try {
      appendFileSync(this.file, formatEntry(text, new Date()), { mode: 0o600 })
    } catch {
      // history is best effort: a read-only home still lets the user chat
    }
  }

  /** The entry before (`-1`) or after (`1`) the current one; `null` when there is none. */
  step(direction: -1 | 1, current: string): string | null {
    if (this.at === this.entries.length) this.draft = current
    const next = this.at + direction
    if (next < 0 || next > this.entries.length) return null
    this.at = next
    return next === this.entries.length ? this.draft : (this.entries[next] ?? '')
  }

  /** Entries containing *query* (any case), newest first, each once. */
  search(query: string, limit = 200): string[] {
    const q = query.toLowerCase()
    const seen = new Set<string>()
    const out: string[] = []
    for (let i = this.entries.length - 1; i >= 0 && out.length < limit; i--) {
      const e = this.entries[i] ?? ''
      if (seen.has(e) || !e.toLowerCase().includes(q)) continue
      seen.add(e)
      out.push(e)
    }
    return out
  }

  reset(): void {
    this.at = this.entries.length
  }
}
