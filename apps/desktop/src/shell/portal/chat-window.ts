/** Measure the sidebar's scroller (main's agents portal-section-scroll) in its actual layout. Subtract the loose chat lists
 * themselves so showing more rows cannot make the next calculation shrink. */
import { useLayoutEffect, useRef, useState } from 'react'
import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import { NONE } from '../../core/store'
import {
  BASE_CHATS,
  CHAT_STEP,
  chatLimits,
  chatSelection,
  moreChats,
  visibleChats,
  visits,
  type Visits,
} from '../../sessions/chat-limit'
import { rowKey } from '../../sessions/every-profile'
import type { useDivisions } from '../../sessions/grouped'

/** Where the sidebar's content ends, in the scroller's own coordinates. main's sections column
 * grows to fill the scroller, so its own box says nothing: the boxes that end where their content
 * ends are the machine group, the pinned section and the agent groups. */
function contentBottom(panel: HTMLElement): number {
  const ends = Array.from(
    panel.querySelectorAll('[data-slot=gateway-group], [data-slot=pinned-section], [data-slot=agent-group]'),
    element => element.getBoundingClientRect().bottom,
  )
  const view = panel.getBoundingClientRect()
  return Math.max(view.top, ...ends) - view.top + panel.scrollTop
}

function measure(panel: HTMLElement, active: string, cards: boolean) {
  const style = getComputedStyle(panel)
  // The room left under the content, plus the rows the loose lists already hold (so showing more
  // rows cannot make the next calculation shrink).
  let space = panel.clientHeight - parseFloat(style.paddingBottom) - contentBottom(panel)
  const agents = Array.from(panel.querySelectorAll<HTMLElement>('[data-loose-chats]'), list => {
    space += list.getBoundingClientRect().height
    return {
      name: list.dataset['looseChats'] ?? '',
      count: Number(list.dataset['groups']),
      more: list.dataset['more'] === 'true',
    }
  })
  // Card previews occupy up to 84px. Ordinary rows are 40px.
  return chatLimits(Math.floor((space - 8) / (cards ? 84 : 40)), agents, active)
}

/** Rows mounted or dropped inside a loose chat list: they change the list's height and the content's
 * end by the same amount, which `measure` adds back, so they cannot change the limits. */
const withinLooseList = (record: MutationRecord): boolean =>
  record.type === 'childList' &&
  record.target instanceof Element &&
  record.target.closest('[data-loose-chats]') !== null

/** The chat lists' row limits from the sidebar's free space. While a search shows its results the
 * limits are not used: the panel is not measured until the search ends (each keystroke's results
 * would otherwise force a layout per commit). */
export const useChatLimits = (active: string, paused = false) => {
  const panel = useRef<HTMLDivElement>(null)
  const cards = useStore(useServices().sessionView, view => view.cards)
  const [limits, setLimits] = useState<ReadonlyMap<string, number>>(new Map())
  useLayoutEffect(() => {
    const element = panel.current
    if (!element || paused) return undefined
    const update = () => {
      const next = measure(element, active, cards)
      setLimits(last =>
        last.size === next.size && [...next].every(([name, count]) => last.get(name) === count) ? last : next,
      )
    }
    const resize = new ResizeObserver(update)
    const observe = () => {
      resize.disconnect()
      resize.observe(element)
      for (const child of element.children) resize.observe(child)
      update()
    }
    const changes = new MutationObserver(records => {
      if (records.some(record => record.target === element)) observe()
      else if (!records.every(withinLooseList)) update()
    })
    changes.observe(element, {
      childList: true,
      subtree: true,
      attributeFilter: ['data-groups', 'data-more', 'data-loose-chats'],
    })
    observe()
    return () => {
      changes.disconnect()
      resize.disconnect()
    }
  }, [active, cards, paused])
  return { panel, limits }
}

type Entries = ReturnType<typeof useDivisions>['entries']

export function useChatWindow(profile: string, entries: Entries, now: number, base = BASE_CHATS) {
  const { backends, route, conversations } = useServices()
  const selected = useStore(route, r =>
    r.kind === 'session' && (r.owner?.profile ?? backends.home()) === profile ? r.session : null,
  )
  const live = useStore(conversations.statuses(profile))
  const [extra, setExtra] = useState(0)
  const [past, setPast] = useState<Visits>({ held: null, recent: NONE })
  const rows = entries.filter(row => row.kind === 'row')
  const opened = rows.find(row => chatSelection(row, selected))?.item.session.id ?? null
  const limit = base + extra
  const beyond = new Set(rows.slice(limit).map(row => row.item.session.id))
  const remembered = visits(past, opened, beyond)
  if (
    remembered.held !== past.held ||
    remembered.recent.length !== past.recent.length ||
    remembered.recent.some((id, index) => id !== past.recent[index])
  )
    setPast(remembered)
  const shown = visibleChats(rows, limit, opened, remembered.recent, live, now)
  const collapsible = extra > 0 && visibleChats(rows, base, opened, [], live, now).size < rows.length
  const visible = []
  let heading
  for (const row of entries) {
    if (row.kind === 'divider') heading = row
    else if (shown.has(row.item.session.id)) {
      if (heading) visible.push(heading)
      heading = undefined
      visible.push(row)
    }
  }
  return {
    entries: visible,
    count: rows.length,
    shown: new Set(
      rows.filter(row => shown.has(row.item.session.id)).map(row => rowKey(backends.connection, row.item)),
    ),
    extra,
    more: shown.size < rows.length ? () => setExtra(extra + moreChats(rows.length - limit)) : null,
    page: () => setExtra(Math.max(extra, rows.length - base) + CHAT_STEP),
    less: collapsible
      ? () => {
          setPast({ held: opened, recent: [] })
          setExtra(0)
        }
      : null,
  }
}
