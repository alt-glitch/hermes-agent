/**
 * The session switcher's state and moves (Ctrl+X, `/resume`): the list from `sessions.list`, a
 * full-text search from three letters on (`sessions.query`), a preview of the selected
 * conversation's last exchange on wide terminals, and delete on a second Ctrl+D. Drawn by
 * `views/switcher.ts` from the server's conversation hits.
 */

import type { ConversationHit, Cursor, SessionId, SessionPage, WireClient } from '@hermes/wire'
import type { Line } from '../text/styled'
import type { Theme } from '../view/theme'
import { switcher } from '../views/switcher'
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

interface Search {
  readonly text: string
  readonly hits: Map<SessionId, ConversationHit>
  next: Cursor | null
  loading: boolean
}

export class Switcher {
  private filter = ''
  private index = 0
  private search: Search | null = null
  private loadingList = false
  private deleting: string | null = null
  private closed = false
  private readonly previews = new Map<string, Preview | null>()

  private constructor(
    private readonly host: SwitcherHost,
    private list: SessionPage,
    private tookMs: number | null,
  ) {}

  static async open(host: SwitcherHost): Promise<Switcher | null> {
    const t0 = performance.now()
    const page = await host.client.call('sessions.list', { limit: 200 }).catch(() => null)
    if (page === null) return null
    const s = new Switcher(host, page, performance.now() - t0)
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
    const before = this.filter
    const n = this.shown().length
    if (k.name === 'escape' || (k.ctrl && k.name === 'c')) this.closed = true
    else if (k.name === 'up') this.index = (this.index + n - 1) % Math.max(1, n)
    else if (k.name === 'down') {
      if (this.index + 1 >= n && this.hasMore()) void this.nextPage()
      else this.index = (this.index + 1) % Math.max(1, n)
    } else if (k.name === 'backspace') this.filter = Array.from(this.filter).slice(0, -1).join('')
    else if (k.name === 'return' || k.name === 'enter') {
      const pick = this.shown()[this.index]
      this.closed = true
      if (pick !== undefined) void this.host.open(pick.session.id)
    } else if (k.text !== '' && !k.ctrl && k.text >= ' ') {
      this.filter += k.text
    }
    if (this.closed) return false
    if (before !== this.filter) {
      this.index = 0
      const text = this.filter.trim()
      this.search = Array.from(text).length < 3 ? null : { text, hits: new Map(), next: null, loading: false }
      if (this.search) void this.fetchMatches(this.search)
    }
    void this.preview()
    return true
  }

  private hasMore(): boolean {
    return this.search ? this.search.next !== null : this.filter === '' && this.list.next !== null
  }

  /** Down at the end continues the current list. Repeated keys share the pending page. */
  private async nextPage(): Promise<void> {
    if (this.search) return this.fetchMatches(this.search)
    if (this.loadingList) return
    const position = this.index
    this.loadingList = true
    const page = await this.host.client
      .call('sessions.list', { limit: 200, before: this.list.next })
      .catch(() => null)
    this.loadingList = false
    if (this.closed || this.filter !== '') return
    if (!page) {
      this.host.note('warning', 'Could not load more sessions. Press ↓ to retry.')
      this.host.render()
      return
    }
    const rows = new Map(this.list.sessions.map(row => [row.id, row]))
    for (const row of page.sessions) rows.set(row.id, row)
    this.list = { sessions: [...rows.values()], next: page.next }
    this.pageArrived(position)
  }

  private async fetchMatches(search: Search): Promise<void> {
    if (search.loading) return
    const position = search.next === null ? null : this.index
    search.loading = true
    const result = await this.host.client
      .call('sessions.query', {
        text: search.text,
        after: search.next,
        limit: 50,
        filters: [
          { kind: 'archived', value: null },
          { kind: 'sources', names: [], exclude: true },
        ],
      })
      .catch(() => null)
    search.loading = false
    if (this.closed || this.search !== search) return
    if (!result) {
      this.host.note(
        'warning',
        search.next === null
          ? 'Search failed. Showing recent sessions only.'
          : 'Could not load more matches. Press ↓ to retry.',
      )
      this.host.render()
      return
    }
    for (const hit of result.rows) search.hits.set(hit.session.id, hit)
    search.next = result.next
    this.tookMs = result.took_ms
    this.pageArrived(position)
  }

  /** A page must not drag the cursor back if the reader moved away while waiting. */
  private pageArrived(position: number | null): void {
    if (position === this.index) {
      this.index = Math.max(0, Math.min(this.index + 1, this.shown().length - 1))
    }
    this.host.render()
    void this.preview()
  }

  /** Preserve the local selection when full-text hits arrive. */
  private shown(): ConversationHit[] {
    const f = this.filter.trim().toLowerCase()
    const current = this.host.current()
    const rows = new Map<SessionId, ConversationHit>()
    for (const session of this.list.sessions) {
      if (f && !`${session.title ?? ''} ${session.preview}`.toLowerCase().includes(f)) continue
      rows.set(session.id, { session, match: null, live: session.id === current.id && current.running })
    }
    if (this.search) for (const hit of this.search.hits.values()) rows.set(hit.session.id, hit)
    return [...rows.values()]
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
      this.list = { ...this.list, sessions: this.list.sessions.filter(x => x.id !== target.id) }
      this.search?.hits.delete(target.id)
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
      rows: shown,
      more: this.hasMore(),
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
