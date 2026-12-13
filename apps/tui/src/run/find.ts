/**
 * Find inside the open conversation (Ctrl+F, `/find TEXT`): each keystroke asks the store (`sessions.find`, every
 * compression segment, pages not loaded included), the newest match first with its words lit; Enter opens the
 * transcript at the chosen message. Neither of `main`'s terminal UIs had this: their only search was the
 * terminal's own scrollback.
 */

import type { FoundMessages, MessageId, SessionId, Span, WireClient } from '@hermes/wire'
import type { Picker } from '../views/screen'
import { ago } from '../views/switcher'
import type { Key } from './key'

interface Item {
  readonly label: string
  readonly detail: string
  readonly lit: readonly Span[]
  readonly message: MessageId
}

const ROLE = { user: '❯', assistant: '●', tool: '⎿' } as const

export class Find implements Picker {
  readonly style = 'panel'
  index = 0
  items: readonly Item[] = []
  title = 'find in this chat'
  private asked = 0

  constructor(
    public filter: string,
    private readonly client: WireClient,
    private readonly session: SessionId,
    private readonly jump: (message: MessageId) => void,
    private readonly render: () => void,
  ) {
    void this.search()
  }

  /** False when dismissed or chosen. */
  key(k: Key): boolean {
    const n = this.items.length
    if (k.name === 'escape' || (k.ctrl && k.name === 'c')) return false
    if (k.name === 'return' || k.name === 'enter') {
      const item = this.items[this.index]
      if (item === undefined) return true
      this.jump(item.message)
      return false
    }
    if (k.name === 'up') this.index = (this.index + n - 1) % Math.max(1, n)
    else if (k.name === 'down') this.index = (this.index + 1) % Math.max(1, n)
    else if (k.name === 'backspace') this.filter = this.filter.slice(0, -1)
    else if (k.text !== '' && !k.ctrl && !k.alt && k.text >= ' ') this.filter += k.text
    else return true
    if (k.name !== 'up' && k.name !== 'down') void this.search()
    return true
  }

  private async search(): Promise<void> {
    const asked = ++this.asked
    const text = this.filter.trim()
    if (text === '') {
      this.items = []
      this.title = 'find in this chat  ·  type to search every message'
      return this.render()
    }
    this.title = 'find in this chat  ·  searching…'
    this.render()
    let found: FoundMessages
    try {
      found = await this.client.call('sessions.find', { session: this.session, text, limit: 100 })
    } catch (error) {
      if (asked !== this.asked) return
      this.items = []
      this.title = `find in this chat  ·  ${error instanceof Error ? error.message : String(error)}`
      return this.render()
    }
    if (asked !== this.asked) return
    const now = Date.now() / 1000
    this.items = found.hits.map(hit => ({
      label: `${ROLE[hit.role]} ${hit.snippet}`,
      lit: hit.ranges.map(r => ({ start: r.start + 2, end: r.end + 2 })),
      detail: ago(hit.at, now),
      message: hit.message,
    }))
    this.index = 0
    const n = found.hits.length
    this.title =
      n === 0
        ? 'find in this chat  ·  no message matches'
        : `find in this chat  ·  ${n}${found.more ? '+' : ''} match${n === 1 && !found.more ? '' : 'es'}  ·  enter opens it`
    this.render()
  }
}
