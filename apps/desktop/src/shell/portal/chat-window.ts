/** Measure the sidebar's scroller (main's portal-sidebar-content) in its actual layout. Subtract the loose chat lists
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

/** A child's own height: a child that grows to fill the scroller (main's portal-sidebar-sections
 * is flex: 1) counts only the content it holds, or the room it takes would read as used. */
function natural(child: Element): number {
  const box = child.getBoundingClientRect().height
  const css = getComputedStyle(child)
  if (!(parseFloat(css.flexGrow) > 0)) return box
  const rects = Array.from(child.children, item => item.getBoundingClientRect()).filter(r => r.height > 0)
  if (!rects.length) return 0
  const top = Math.min(...rects.map(r => r.top))
  const bottom = Math.max(...rects.map(r => r.bottom))
  return Math.min(box, bottom - top + parseFloat(css.paddingTop) + parseFloat(css.paddingBottom))
}

function measure(panel: HTMLElement, active: string, cards: boolean) {
  const style = getComputedStyle(panel)
  let space = panel.clientHeight - parseFloat(style.paddingTop) - parseFloat(style.paddingBottom)
  // The scroller lays its children out with a flex gap (main's portal-sidebar-content gap-2).
  const gap = parseFloat(style.rowGap) || 0
  const shown = Array.from(panel.children).filter(child => child.getBoundingClientRect().height > 0)
  space -= gap * Math.max(0, shown.length - 1)
  for (const child of shown) {
    const css = getComputedStyle(child)
    space -= natural(child) + parseFloat(css.marginTop) + parseFloat(css.marginBottom)
  }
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

export const useChatLimits = (active: string) => {
  const panel = useRef<HTMLDivElement>(null)
  const cards = useStore(useServices().sessionView, view => view.cards)
  const [limits, setLimits] = useState<ReadonlyMap<string, number>>(new Map())
  useLayoutEffect(() => {
    const element = panel.current
    if (!element) return undefined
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
      else update()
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
  }, [active, cards])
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
