/**
 * The session switcher's state and moves (Ctrl+X, `/resume`; designer SPEC §3). Browse and search are
 * one `sessions.query` (sort `activity` without text, `relevance` with it), so the list keeps its shape:
 * the pinned conversations first, then the rest by activity, paged in as the cursor nears the end.
 * Typing filters the loaded rows at once and asks the server for every message's text shortly after the
 * last key, keeping what is shown until the answer arrives. Ctrl+D asks, a second Ctrl+D deletes. The
 * frame opens at once with the rows last listed (`Listed`: kept between openings and listed again while the UI
 * idles after a turn), and the list asked for at the opening replaces them only if it differs. Drawn by
 * `ui/switcher.tsx`.
 */

import type { ConversationHit, ConversationPage, Cursor, Filter, SessionId, WireClient } from '@hermes/wire'
import { errorMessage } from '../errors'
import type { Key } from './key'

type Preview = readonly (readonly ['user' | 'assistant', string])[]

export interface SwitcherHost {
  readonly client: WireClient
  /** The open conversation, and whether a turn runs in it. */
  readonly current: () => { readonly id: SessionId; readonly running: boolean }
  readonly cols: () => number
  readonly note: (level: 'info' | 'warning' | 'error', text: string) => void
  readonly render: () => void
  readonly open: (id: SessionId) => Promise<void>
  /** Run `f` after `ms` (the search waits for typing to pause); a test passes its own clock. */
  readonly later?: (f: () => void, ms: number) => void
}

/** How long typing must pause before the server is asked for full-text matches. */
export const SEARCH_PAUSE_MS = 120
/** The second Ctrl+D must come within this long of the first. */
export const DELETE_WINDOW_MS = 3000
const BROWSE_PAGE = 200
const SEARCH_PAGE = 50
/** The preview pane (the selected conversation's last exchange) shows from this width. */
export const PREVIEW_COLS = 160

const LISTED: readonly Filter[] = [{ kind: 'archived', value: false }]
const SEARCHED: readonly Filter[] = [
  { kind: 'archived', value: null },
  { kind: 'sources', names: [], exclude: true },
]

interface Page {
  readonly rows: ConversationHit[]
  next: Cursor | null
  loading: boolean
}

/** The browse list's first pages, as the server last gave them. */
export interface Listing {
  readonly pinned: { readonly rows: readonly ConversationHit[]; readonly next: Cursor | null }
  readonly recent: { readonly rows: readonly ConversationHit[]; readonly next: Cursor | null }
}

type Query = (filters: readonly Filter[], after: Cursor | null) => Promise<ConversationPage>

const firstPage = (r: PromiseSettledResult<ConversationPage>): Listing['recent'] =>
  r.status === 'fulfilled' ? { rows: r.value.rows, next: r.value.next } : { rows: [], next: null }

/** Both first pages; the pinned ones may fail alone (none shown), the rest failing is the error. */
async function browse(query: Query): Promise<{ readonly listing: Listing; readonly error: unknown }> {
  const [pinned, recent] = await Promise.allSettled([
    query([...LISTED, { kind: 'pinned', value: true }], null),
    query([...LISTED, { kind: 'pinned', value: false }], null),
  ])
  return {
    listing: { pinned: firstPage(pinned), recent: firstPage(recent) },
    error: recent.status === 'rejected' ? recent.reason : null,
  }
}

/**
 * The switcher's first pages between openings, so its first frame has rows (a store's list takes tens of ms):
 * listed again only once the open conversation changed (another one, a turn ended, a new title) and the UI idles.
 */
export class Listed {
  last: Listing | null = null
  private listedFor: string | null = null
  private pending = false

  /** List again if *state* (what the conversation on screen last did) is not what the last listing saw. */
  async refresh(client: WireClient, state: string): Promise<void> {
    if (this.pending || state === this.listedFor) return
    this.pending = true
    const query: Query = (filters, after) =>
      client.call('sessions.query', { sort: 'activity', filters, limit: BROWSE_PAGE, after })
    try {
      const { listing, error } = await browse(query)
      if (error !== null) return
      this.last = listing
      this.listedFor = state
    } finally {
      this.pending = false
    }
  }
}

const sameListing = (a: Listing, b: Listing): boolean => JSON.stringify(a) === JSON.stringify(b)

interface Search extends Page {
  readonly text: string
  done: boolean
  used: ConversationPage['used'] | null
}

/** What the switcher draws. */
export interface SwitcherView {
  readonly query: string
  readonly rows: readonly ConversationHit[]
  /** Index into `rows` of the first unpinned row (the day groups start there); rows before it are pinned. */
  readonly pinned: number
  readonly selected: number
  /** `loading` before the first page; `searching` while the server's answer for the text is pending. */
  readonly state: 'loading' | 'searching' | 'ready'
  /** Every row of the list is loaded (so a count is a count, not a page size). */
  readonly complete: boolean
  readonly tookMs: number | null
  readonly used: ConversationPage['used'] | null
  readonly error: string | null
  readonly deleting: SessionId | null
  readonly preview: Preview | null
}

export class Switcher {
  private filter = ''
  private index = 0
  private pinned: Page = { rows: [], next: null, loading: true }
  private recent: Page = { rows: [], next: null, loading: true }
  private search: Search | null = null
  /** The last search the server answered: its rows stay on screen while the next is pending. */
  private shownSearch: Search | null = null
  private timer = 0
  private tookMs: number | null = null
  private error: string | null = null
  private deleting: { id: SessionId; at: number } | null = null
  private closed = false
  private readonly previews = new Map<string, Preview | null>()

  private constructor(
    private readonly host: SwitcherHost,
    private readonly listed: Listed,
  ) {
    const last = (this.seeded = listed.last)
    if (last === null) return
    this.pinned = { rows: [...last.pinned.rows], next: last.pinned.next, loading: false }
    this.recent = { rows: [...last.recent.rows], next: last.recent.next, loading: false }
  }

  /** The listing the frame opened on (`Listed`), if any. */
  private readonly seeded: Listing | null

  /** Opens at once on the rows last listed, if any; the first pages asked for now replace them if they differ. */
  static open(host: SwitcherHost, listed: Listed): Switcher {
    const s = new Switcher(host, listed)
    void s.loadBrowse()
    return s
  }

  private async query(text: string, filters: readonly Filter[], limit: number, after: Cursor | null) {
    const t0 = performance.now()
    const page = await this.host.client.call('sessions.query', {
      ...(text === '' ? { sort: 'activity' as const } : { text, sort: 'relevance' as const }),
      filters,
      limit,
      after,
    })
    this.tookMs = page.took_ms > 0 ? page.took_ms : performance.now() - t0
    return page
  }

  private async loadBrowse(): Promise<void> {
    const { listing, error } = await browse((filters, after) => this.query('', filters, BROWSE_PAGE, after))
    if (error === null) this.listed.last = listing
    if (this.closed) return
    if (error !== null) {
      this.pinned.loading = false
      this.recent.loading = false
      this.error = `Could not list conversations: ${errorMessage(error)}`
      return this.host.render()
    }
    if (this.seeded !== null && sameListing(this.seeded, listing)) return // the frame already shows it: nothing to draw again
    const selected = this.filter.trim() === '' ? this.shown()[this.index]?.session.id : undefined
    this.pinned = { rows: [...listing.pinned.rows], next: listing.pinned.next, loading: false }
    this.recent = { rows: [...listing.recent.rows], next: listing.recent.next, loading: false }
    // A row picked on the earlier list stays picked where it is now.
    const at = selected === undefined ? -1 : this.shown().findIndex(r => r.session.id === selected)
    if (at >= 0) this.index = at
    this.arrived(null)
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
    const page = Math.max(1, Math.floor(this.host.cols() / 8))
    if (k.name === 'escape' || (k.ctrl && k.name === 'c')) this.closed = true
    else if (k.name === 'up' || (k.ctrl && k.name === 'p')) this.index = (this.index + n - 1) % Math.max(1, n)
    else if (k.name === 'down' || (k.ctrl && k.name === 'n')) {
      if (this.index + 1 >= n && this.hasMore()) void this.nextPage()
      else this.index = (this.index + 1) % Math.max(1, n)
    } else if (k.name === 'pageup') this.index = Math.max(0, this.index - page)
    else if (k.name === 'pagedown') this.index = Math.min(Math.max(0, n - 1), this.index + page)
    else if (k.name === 'home') this.index = 0
    else if (k.name === 'end') this.index = Math.max(0, n - 1)
    else if (k.name === 'backspace') this.filter = Array.from(this.filter).slice(0, -1).join('')
    else if (k.name === 'return' || k.name === 'enter') {
      const pick = this.shown()[this.index]
      this.closed = true
      if (pick !== undefined) void this.host.open(pick.session.id)
    } else if (k.text !== '' && !k.ctrl && !k.alt && k.text >= ' ') this.filter += k.text
    if (this.closed) return false
    if (before !== this.filter) this.typed()
    if (this.index + 5 >= this.shown().length && this.hasMore()) void this.nextPage(true)
    void this.preview()
    return true
  }

  /** The text changed: filter what is loaded now, ask the server once typing pauses. */
  private typed(): void {
    this.index = 0
    this.error = null
    const text = this.filter.trim()
    const mine = ++this.timer
    if (text === '') {
      this.search = null
      this.shownSearch = null
      return
    }
    const later = this.host.later ?? ((f: () => void, ms: number) => void setTimeout(f, ms))
    later(() => {
      if (mine !== this.timer || this.closed) return
      const search: Search = { text, rows: [], next: null, loading: false, done: false, used: null }
      this.search = search
      void this.fetchMatches(search)
    }, SEARCH_PAUSE_MS)
    this.host.render()
  }

  private hasMore(): boolean {
    if (this.filter.trim() !== '') return this.search?.done === true && this.search.next !== null
    return this.recent.next !== null
  }

  /** Down at the end continues the current list; `ahead`: fetched before the cursor reaches the end. */
  private async nextPage(ahead = false): Promise<void> {
    if (this.filter.trim() !== '') {
      if (this.search) await this.fetchMatches(this.search, ahead)
      return
    }
    const list = this.recent
    if (list.loading || list.next === null) return
    const position = ahead ? null : this.index
    list.loading = true
    const page = await this.query(
      '',
      [...LISTED, { kind: 'pinned', value: false }],
      BROWSE_PAGE,
      list.next,
    ).catch(() => null)
    list.loading = false
    if (this.closed || list !== this.recent) return
    if (page === null) {
      this.host.note('warning', 'Could not load more conversations. Press ↓ to retry.')
      this.host.render()
      return
    }
    const seen = new Set(list.rows.map(r => r.session.id))
    list.rows.push(...page.rows.filter(r => !seen.has(r.session.id)))
    list.next = page.next
    this.arrived(position)
  }

  private async fetchMatches(search: Search, ahead = false): Promise<void> {
    if (search.loading || (search.done && search.next === null)) return
    const position = search.done && !ahead ? this.index : null
    search.loading = true
    let page: ConversationPage
    try {
      page = await this.query(search.text, SEARCHED, SEARCH_PAGE, search.next)
    } catch (e) {
      search.loading = false
      if (this.closed || this.search !== search) return
      this.error = search.done
        ? 'Could not load more matches. Press ↓ to retry.'
        : `Search failed: ${e instanceof Error ? e.message : String(e)}. Showing recent conversations.`
      this.host.render()
      return
    }
    search.loading = false
    if (this.closed || this.search !== search) return
    const first = !search.done
    const seen = new Set(search.rows.map(r => r.session.id))
    search.rows.push(...page.rows.filter(r => !seen.has(r.session.id)))
    search.next = page.next
    search.used = page.used
    search.done = true
    this.shownSearch = search
    if (first) this.index = 0
    this.arrived(position)
  }

  /** A page must not drag the cursor back if the reader moved away while waiting. */
  private arrived(position: number | null): void {
    if (position !== null && position === this.index)
      this.index = Math.max(0, Math.min(this.index + 1, this.shown().length - 1))
    this.host.render()
    void this.preview()
  }

  private local(f: string): ConversationHit[] {
    const live = this.host.current()
    const out: ConversationHit[] = []
    for (const hit of [...this.pinned.rows, ...this.recent.rows]) {
      const s = hit.session
      if (f !== '' && !`${s.title ?? ''}\u0000${s.preview}\u0000${s.id}`.toLowerCase().includes(f)) continue
      out.push(s.id === live.id ? { ...hit, live: hit.live || live.running } : hit)
    }
    return out
  }

  /** The rows in the order drawn: browse is pinned then the rest; a text query is best match first. */
  private shown(): ConversationHit[] {
    const f = this.filter.trim().toLowerCase()
    if (f === '') return this.local('')
    const answered = this.shownSearch
    if (answered !== null && answered === this.search) return answered.rows
    // While the server's answer is pending: what it said last, then the loaded rows that match locally.
    const prior = answered?.rows ?? []
    const seen = new Set(prior.map(r => r.session.id))
    return [...prior, ...this.local(f).filter(r => !seen.has(r.session.id))]
  }

  /** Ctrl+D on a conversation asks; a second Ctrl+D within 3 s deletes it (`sessions.delete`). */
  private async remove(): Promise<void> {
    const target = this.shown()[this.index]
    if (target === undefined) return
    const current = this.host.current()
    if (target.session.id === current.id || target.live) {
      this.host.note(
        'warning',
        target.live && target.session.id !== current.id
          ? 'a turn is running in that conversation: stop it first, then delete it'
          : 'this is the open conversation: /new first, then delete it',
      )
      this.host.render()
      return
    }
    const now = Date.now()
    if (this.deleting?.id !== target.session.id || now - this.deleting.at > DELETE_WINDOW_MS) {
      this.deleting = { id: target.session.id, at: now }
      this.host.render()
      return
    }
    this.deleting = null
    const id = target.session.id
    const done = await this.host.client.call('sessions.delete', { session: id }).catch(() => null)
    if (done === null) this.host.note('warning', 'could not delete that conversation')
    else {
      const drop = (p: Page) => {
        const at = p.rows.findIndex(r => r.session.id === id)
        if (at >= 0) p.rows.splice(at, 1)
      }
      drop(this.pinned)
      drop(this.recent)
      if (this.search) drop(this.search)
      this.index = Math.max(0, Math.min(this.index, this.shown().length - 1))
    }
    this.host.render()
  }

  /** Fetch the selected conversation's last exchange for the preview pane (wide terminals only). */
  private async preview(): Promise<void> {
    if (this.host.cols() < PREVIEW_COLS) return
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

  view(): SwitcherView {
    const rows = this.shown()
    this.index = Math.max(0, Math.min(this.index, rows.length - 1))
    const text = this.filter.trim() !== ''
    const selected = rows[this.index]?.session.id
    const deleting =
      this.deleting !== null && Date.now() - this.deleting.at <= DELETE_WINDOW_MS ? this.deleting.id : null
    return {
      query: this.filter,
      rows,
      pinned: text ? 0 : rows.filter(r => r.session.pinned).length,
      selected: this.index,
      state:
        this.recent.loading && this.recent.rows.length === 0
          ? 'loading'
          : text && this.shownSearch !== this.search
            ? 'searching'
            : 'ready',
      complete: text ? this.search?.done === true && this.search.next === null : this.recent.next === null,
      tookMs: this.tookMs,
      used: text ? (this.shownSearch?.used ?? null) : null,
      error: this.error,
      deleting,
      preview: selected === undefined ? null : (this.previews.get(selected) ?? null),
    }
  }
}
