/**
 * The session switcher's state and moves (Ctrl+X, `/resume`): the list from `sessions.list`, a
 * full-text search from three letters on (`sessions.search`), a preview of the selected
 * conversation's last exchange on wide terminals, and delete on a second Ctrl+D. Drawn by
 * `views/switcher.ts` from the catalogue's `ConversationRow`.
 */

import type { Session, SessionId, WireClient } from '@hermes/wire'
import type { Line } from '../text/styled'
import type { Theme } from '../view/theme'
import { markedMatch, switcher } from '../views/switcher'
import type { ConversationRow, Match } from '../views/values'
import type { Key } from './key'

type Preview = readonly (readonly ['user' | 'assistant', string])[]

export interface SwitcherHost {
  readonly client: WireClient
  /** The open conversation, and whether a turn runs in it. */
  readonly current: () => { readonly id: SessionId; readonly running: boolean }
  readonly cols: () => number
  readonly theme: () => Theme
  readonly note: (level: 'info' | 'warning' | 'error', text: string) => void
  readonly render: () => void
  readonly open: (id: SessionId) => Promise<void>
}

export class Switcher {
  private filter = ''
  private index = 0
  private hits: readonly { session: Session; match: Match }[] | null = null
  private deleting: string | null = null
  private closed = false
  private readonly previews = new Map<string, Preview | null>()

  private constructor(
    private readonly host: SwitcherHost,
    private all: readonly Session[],
    private tookMs: number | null,
  ) {}

  static async open(host: SwitcherHost): Promise<Switcher | null> {
    const t0 = performance.now()
    const page = await host.client.call('sessions.list', { limit: 200 }).catch(() => null)
    if (page === null) return null
    const s = new Switcher(host, page.sessions, performance.now() - t0)
    void s.preview()
    return s
  }

  /** A key; `false` when the switcher closed (Esc, or a conversation was opened). */
  key(k: Key): boolean {
    if (k.ctrl && k.name === 'd') {
      void this.remove()
      return true
    }
    this.deleting = null
    const n = this.shown().length
    if (k.name === 'escape' || (k.ctrl && k.name === 'c')) this.closed = true
    else if (k.name === 'up') this.index = (this.index + n - 1) % Math.max(1, n)
    else if (k.name === 'down') this.index = (this.index + 1) % Math.max(1, n)
    else if (k.name === 'backspace') this.filter = this.filter.slice(0, -1)
    else if (k.name === 'return' || k.name === 'enter') {
      const pick = this.shown()[this.index]
      this.closed = true
      if (pick !== undefined) void this.host.open(pick.session.id)
    } else if (k.text !== '' && !k.ctrl && k.text >= ' ') {
      this.filter += k.text
      this.index = 0
    }
    if (this.closed) return false
    void this.search()
    void this.preview()
    return true
  }

  /** Three letters or more: search every message of every session (the store's full-text index). */
  private async search(): Promise<void> {
    const query = this.filter
    if (query.length < 3) {
      this.hits = null
      return
    }
    const t0 = performance.now()
    const result = await this.host.client.call('sessions.search', { query, limit: 50 }).catch(() => null)
    if (result === null || this.closed || this.filter !== query) return
    const seen = new Set<string>()
    const hits: { session: Session; match: Match }[] = []
    for (const h of result.hits) {
      if (seen.has(h.session.id)) continue
      seen.add(h.session.id)
      hits.push({ session: h.session, match: markedMatch(h.snippet, h.message, h.role, h.at) })
    }
    this.hits = hits
    this.tookMs = performance.now() - t0
    this.host.render()
    void this.preview()
  }

  /** Titles and first messages that contain the filter, then sessions found by full-text search. */
  private shown(): { session: Session; match: Match | null }[] {
    const f = this.filter.toLowerCase()
    const titled = this.all
      .filter(x => `${x.title ?? ''} ${x.preview}`.toLowerCase().includes(f))
      .map(x => ({ session: x, match: this.hits?.find(h => h.session.id === x.id)?.match ?? null }))
    if (this.hits === null) return titled
    const ids = new Set(titled.map(x => x.session.id))
    return [...titled, ...this.hits.filter(h => !ids.has(h.session.id))]
  }

  /** A wire session as the switcher's row (the catalogue's `ConversationRow`, from what the wire has today). */
  private row(x: Session, match: Match | null): ConversationRow {
    const current = this.host.current()
    return {
      root: x.id,
      tip: x.id,
      title: x.title,
      title_source: 'derived',
      source: x.source,
      profile: '',
      model: x.model ?? '',
      started_at: x.started_at,
      last_active_at: x.last_active_at,
      counts: { messages: x.message_count, user_turns: 0, tool_calls: 0, segments: 1 },
      cost_usd: x.usage.cost_usd,
      pinned: x.pinned,
      parent: x.parent,
      cwd: x.cwd,
      preview: x.preview,
      match,
      live: x.id === current.id && current.running,
    }
  }

  /** Ctrl+D on a conversation asks; a second Ctrl+D deletes it (`sessions.delete`). The open one is refused. */
  private async remove(): Promise<void> {
    const target = this.shown()[this.index]?.session
    if (target === undefined) return
    if (target.id === this.host.current().id) {
      this.host.note('warning', 'this is the open conversation: /new first, then delete it')
      this.host.render()
      return
    }
    if (this.deleting !== target.id) {
      this.deleting = target.id
      this.host.render()
      return
    }
    this.deleting = null
    const done = await this.host.client.call('sessions.delete', { session: target.id }).catch(() => null)
    if (done === null) this.host.note('warning', 'could not delete that conversation')
    else {
      this.all = this.all.filter(x => x.id !== target.id)
      this.hits = this.hits?.filter(h => h.session.id !== target.id) ?? null
      this.index = Math.max(0, this.index - 1)
    }
    this.host.render()
  }

  /** Fetch the selected conversation's last exchange for the preview pane (wide terminals only). */
  private async preview(): Promise<void> {
    if (this.host.cols() < 110) return
    const id = this.shown()[this.index]?.session.id
    if (id === undefined || this.previews.has(id)) return
    this.previews.set(id, null)
    const page = await this.host.client
      .call('sessions.messages', { session: id, limit: 12 })
      .catch(() => null)
    if (page === null) return
    const said: ['user' | 'assistant', string][] = []
    for (const m of page.messages) {
      const text = m.parts.map(p => (p.kind === 'text' ? p.text : '')).join('')
      if ((m.role === 'user' || m.role === 'assistant') && text.trim() !== '') said.push([m.role, text])
    }
    const lastUser = said.findLastIndex(([role]) => role === 'user')
    this.previews.set(id, lastUser < 0 ? said.slice(-2) : said.slice(lastUser, lastUser + 2))
    if (!this.closed) this.host.render()
  }

  /** The panel's rows for `height` rows of the screen. */
  panel(height: number): readonly Line[] {
    const shown = this.shown()
    const selected = shown[this.index]?.session.id
    return switcher({
      rows: shown.map(x => this.row(x.session, x.match)),
      total: this.all.length,
      query: this.filter,
      filters: [],
      selected: this.index,
      now: Date.now() / 1000,
      theme: this.host.theme(),
      width: this.host.cols() - 1,
      height,
      layout: 'split',
      preview: selected === undefined ? null : (this.previews.get(selected) ?? null),
      tookMs: this.tookMs,
      keys:
        this.deleting === null
          ? '↑↓ select · enter open · ctrl+d delete · esc'
          : 'ctrl+d again to delete it · any key keeps it',
    })
  }
}
