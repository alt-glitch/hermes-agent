/**
 * A long chat list in the sidebar mounts only the rows near the sidebar's viewport, as main's
 * `chat/sidebar/windowed-rows.tsx` does with `@tanstack/react-virtual`. The rows stay in normal flow
 * inside the sidebar's one shared scroller: padding stands in for the rows above and below, so row
 * styles, hover, the column gap and drag targets behave as for a short list.
 *
 * Kept from main's fixes: the scroller's offset is read when the list attaches, so a list that
 * crosses the threshold never resets the sidebar to the top (1e78fb8e4c); a scroll write to where
 * the scroller already is gets skipped, so attaching never interrupts a scroll in progress; and
 * the browser's scroll anchoring is off for the list, which otherwise fights the virtualizer near
 * the end of a long open project and jitters every frame (21d41abf87).
 */
import {
  elementScroll,
  observeElementOffset,
  useVirtualizer,
  type VirtualizerOptions,
} from '@tanstack/react-virtual'
import { useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react'

/** Lists up to this many rows mount every row (main's `WINDOW_ROWS_AT`). */
export const WINDOW_ROWS_AT = 60
const OVERSCAN = 12
const ROW_ESTIMATE = 40

type Options = VirtualizerOptions<HTMLElement, Element>

/** The sidebar's own scroller (main's portal-sidebar-content); outside it, the nearest scrolling ancestor.
 * The sections column between them is overflow:auto too but never scrolls, so it cannot be the one. */
const nearestScroller = (node: HTMLElement | null): HTMLElement | null => {
  const sidebar = node?.closest<HTMLElement>('[data-slot=sidebar-content]')
  if (sidebar) return sidebar
  for (let at = node?.parentElement ?? null; at !== null; at = at.parentElement) {
    const { overflowY } = getComputedStyle(at)
    if (overflowY === 'auto' || overflowY === 'scroll') return at
  }
  return null
}

const startAtScrollTop: Options['observeElementOffset'] = (instance, report) => {
  if (instance.scrollElement) report(instance.scrollElement.scrollTop, false)
  return observeElementOffset(instance, report)
}

const scrollUnlessThere: Options['scrollToFn'] = (offset, options, instance) => {
  const target = offset + (options.adjustments ?? 0)
  if (instance.scrollElement && Math.abs(instance.scrollElement.scrollTop - target) < 0.5) return
  elementScroll(offset, options, instance)
}

/** The same getter while the keys keep their order: a new getter re-measures every row, and the
 * list redraws (status dots, the minute clock) far more often than its chats change. */
const useKeyGetter = (keys: readonly string[]): ((index: number) => string) => {
  const held = useRef<{ keys: readonly string[]; get: (index: number) => string } | null>(null)
  const prior = held.current
  if (prior !== null && prior.keys.length === keys.length && prior.keys.every((key, i) => key === keys[i]))
    return prior.get
  const next = { keys, get: (index: number) => keys[index] ?? String(index) }
  held.current = next
  return next.get
}

const insideWindowedRows = (record: MutationRecord): boolean => {
  const node = record.target instanceof Element ? record.target : record.target.parentElement
  return !!node?.closest('[data-slot="windowed-rows"]')
}

/** Every row when the list is short; otherwise the rows near the viewport of the sidebar's scroller. */
export const ChatRows = <T,>({
  items,
  keyOf,
  row,
}: {
  readonly items: readonly T[]
  readonly keyOf: (item: T) => string
  readonly row: (item: T) => ReactNode
}) =>
  items.length > WINDOW_ROWS_AT ? (
    <WindowedRows items={items} keyOf={keyOf} row={row} />
  ) : (
    <>{items.map(row)}</>
  )

const WindowedRows = <T,>({
  items,
  keyOf,
  row,
}: {
  readonly items: readonly T[]
  readonly keyOf: (item: T) => string
  readonly row: (item: T) => ReactNode
}) => {
  // The virtualizer is one mutable object: the React Compiler would keep its first items.
  'use no memo'
  const keys = useMemo(() => items.map(keyOf), [items, keyOf])
  const list = useRef<HTMLDivElement>(null)
  const [scroller, setScroller] = useState<HTMLElement | null>(null)
  const [margin, setMargin] = useState(0)
  const [gap, setGap] = useState(0)
  const getItemKey = useKeyGetter(keys)

  // Where the list starts in its scroller moves whenever anything above it opens, closes or moves:
  // re-read it when a section resizes or the scroller's children change (not for this list's own
  // rows mounting as it scrolls).
  useLayoutEffect(() => {
    const own = list.current
    const parent = scroller ?? nearestScroller(own)
    if (own === null || parent === null) return
    const measure = () => {
      const offset = own.getBoundingClientRect().top - parent.getBoundingClientRect().top + parent.scrollTop
      setMargin(current => (Math.abs(current - offset) > 0.5 ? offset : current))
    }
    setGap(parseFloat(getComputedStyle(own).rowGap) || 0)
    measure()
    if (parent !== scroller) {
      setScroller(parent)
      return
    }
    const sizes = new ResizeObserver(measure)
    const watchSections = () => {
      sizes.disconnect()
      for (const child of parent.children) sizes.observe(child)
    }
    const moves = new MutationObserver(records => {
      if (records.every(insideWindowedRows)) return
      watchSections()
      measure()
    })
    watchSections()
    moves.observe(parent, { childList: true, subtree: true })
    return () => {
      moves.disconnect()
      sizes.disconnect()
    }
  }, [scroller])

  const virtualizer = useVirtualizer({
    count: keys.length,
    estimateSize: () => ROW_ESTIMATE,
    gap,
    getItemKey,
    getScrollElement: () => scroller,
    initialRect: { height: 800, width: 300 },
    observeElementOffset: startAtScrollTop,
    overscan: OVERSCAN,
    scrollMargin: margin,
    scrollToFn: scrollUnlessThere,
  })
  const shown = virtualizer.getVirtualItems()
  const first = shown[0]
  const last = shown.at(-1)
  return (
    <div
      data-slot="windowed-rows"
      data-clipped-start={first !== undefined && first.index > 0 ? '' : undefined}
      data-clipped-end={last !== undefined && last.index < keys.length - 1 ? '' : undefined}
      ref={list}
      style={{
        display: 'flex',
        flexDirection: 'column',
        gap: 'inherit',
        overflowAnchor: 'none',
        paddingTop: first === undefined ? 0 : first.start - margin,
        paddingBottom: last === undefined ? 0 : Math.max(0, virtualizer.getTotalSize() - (last.end - margin)),
      }}
    >
      {shown.map(slot => {
        const item = items[slot.index]
        return item === undefined ? null : (
          <div data-index={slot.index} key={slot.key} ref={virtualizer.measureElement}>
            {row(item)}
          </div>
        )
      })}
    </div>
  )
}
