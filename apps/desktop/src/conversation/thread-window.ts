/**
 * The thread is windowed (main's list library, @tanstack/react-virtual, in its chat mode): only the
 * turns near the viewport own DOM, so a chat read back through thousands of messages keeps a few
 * dozen turns mounted. A turn (a prompt and everything that answers it) is the unit: it is what the
 * reader scrolls past, and a prompt pinned at the compact width stays over its own reply only.
 * The structure follows t3code's timeline: rows derived from the transcript, the list anchored at
 * its end so an older page prepended above keeps the reader's place, use-stick-to-bottom following
 * the newest reply, and a jump to a prompt or a stored message by index rather than by DOM lookup.
 */

import type { MessageId } from '@hermes/wire'
import { defaultRangeExtractor, useVirtualizer, type Virtualizer } from '@tanstack/react-virtual'
import { useCallback, useLayoutEffect, useMemo, useRef, useState, type RefObject } from 'react'

import { findQuery } from '../commands/find'
import { useStore } from '../core/react'
import type { Block, Item } from './project'

/** A prompt and everything after it up to the next prompt (or the blocks before the first prompt). */
export interface Turn {
  readonly key: string
  readonly blocks: readonly Block[]
  /** The prompt read while this turn is at the top: its index among the prompts, -1 before the first. */
  readonly prompt: number
}

export const turnsOf = (blocks: readonly Block[]): readonly Turn[] => {
  const turns: { key: string; blocks: Block[]; prompt: number }[] = []
  let prompt = -1
  for (const block of blocks) {
    const current = turns.at(-1)
    if (block.kind === 'prompt') prompt++
    if (current === undefined || block.kind === 'prompt')
      turns.push({ key: block.key, blocks: [block], prompt })
    else current.blocks.push(block)
  }
  return turns
}

/** Structural equality for the plain data a block is made of. The same object or string answers at
 * once, so comparing a thread whose rows were rebuilt around the same stored texts is cheap. */
const same = (a: unknown, b: unknown): boolean => {
  if (Object.is(a, b)) return true
  if (Array.isArray(a) || Array.isArray(b))
    return Array.isArray(a) && Array.isArray(b) && a.length === b.length && a.every((x, i) => same(x, b[i]))
  if (typeof a !== 'object' || typeof b !== 'object' || a === null || b === null) return false
  if (Object.getPrototypeOf(a) !== Object.prototype || Object.getPrototypeOf(b) !== Object.prototype)
    return false
  const left = Object.entries(a)
  const right = Object.entries(b)
  return (
    left.length === right.length &&
    left.every(([key, value], i) => right[i]?.[0] === key && same(value, right[i]?.[1]))
  )
}

/**
 * The turns of `next`, keeping each turn of `previous` that has not changed (t3code's incremental
 * timeline entries): the projection rebuilds every block on each update, and a mounted turn whose
 * object is kept is not drawn again. A page read in above, or a reply streaming below, redraws only
 * the turns it touches.
 */
export const shareTurns = (previous: readonly Turn[], next: readonly Turn[]): readonly Turn[] => {
  const before = new Map(previous.map(turn => [turn.key, turn]))
  return next.map(turn => {
    const old = before.get(turn.key)
    return old !== undefined && old.prompt === turn.prompt && same(old.blocks, turn.blocks) ? old : turn
  })
}

/** The words a turn shows: its prompt, its replies' text and its tools' names (what a find can match). */
const turnText = (turn: Turn): string =>
  turn.blocks
    .flatMap(block => {
      switch (block.kind) {
        case 'prompt':
          return [block.text]
        case 'response':
          return [...block.items, ...(block.fold?.work ?? [])].map(item =>
            item.kind === 'tool' ? item.tool.name : item.text,
          )
        case 'notice':
          return [block.text]
        default:
          return []
      }
    })
    .join('\n')

const itemMessages = (item: Item): readonly string[] => (item.kind === 'reasoning' ? [] : [item.message])

/** Every message id a block draws with `data-message-id`, where a search hit can land. */
const messagesOf = (block: Block): readonly string[] => {
  switch (block.kind) {
    case 'prompt':
      return block.stored === null ? [] : [block.stored]
    case 'response':
      return [
        ...block.items,
        ...(block.fold?.work ?? []),
        ...(block.fold?.answer ? [block.fold.answer] : []),
      ].flatMap(itemMessages)
    default:
      return []
  }
}

/** The turn draws `message` somewhere (a prompt, a reply, a tool line). */
export const turnHolds = (turn: Turn, message: string): boolean =>
  turn.blocks.some(block => messagesOf(block).includes(message))

/** A first guess at a turn's height before it is measured: its shown text at the thread's measure. */
const LINE_PX = 20
const CHARS_PER_LINE = 90
const textLines = (text: string): number => {
  let lines = 0
  let start = 0
  // Long replies are estimated from their length alone; reading every line of 200k characters for a guess costs more than a wrong guess.
  if (text.length > 20_000) return Math.ceil(text.length / CHARS_PER_LINE)
  while (start <= text.length) {
    const end = text.indexOf('\n', start)
    const stop = end === -1 ? text.length : end
    lines += Math.max(1, Math.ceil((stop - start) / CHARS_PER_LINE))
    start = stop + 1
  }
  return lines
}
const estimate = (turn: Turn): number =>
  turn.blocks.reduce((total, block) => {
    switch (block.kind) {
      case 'prompt':
        return total + 45 + (textLines(block.text) - 1) * 21
      case 'response': {
        const shown = block.fold === null ? block.items : block.fold.answer ? [block.fold.answer] : []
        const text = shown.reduce((sum, item) => sum + (item.kind === 'text' ? textLines(item.text) : 1), 0)
        return total + 64 + text * LINE_PX + (block.fold === null ? 0 : 28)
      }
      default:
        return total + 36
    }
  }, 0)

/** What the timeline rail and a search hit need from the windowed thread. */
export interface ThreadWindow {
  /** The index (among the prompts) of the prompt being read at the top of the viewport. */
  readonly reading: () => number
  /** Scroll prompt `index` to the top of the viewport. */
  readonly toPrompt: (index: number) => void
  /** The element drawing `message` when its turn is mounted; otherwise scroll its turn into view and
   * answer null (ask again on the next frame). `undefined`: no turn holds it. */
  readonly locate: (message: MessageId) => HTMLElement | null | undefined
}

/** A stable stand-in for the list's navigation, held by the thread around it (the timeline rail,
 * history paging and search hits). The list lives in its own component so a scroll redraws the list
 * alone; it attaches its navigation here once mounted. */
export interface ThreadBridge extends ThreadWindow {
  readonly attach: (nav: ThreadWindow | null) => void
}

export const threadBridge = (): ThreadBridge => {
  let current: ThreadWindow | null = null
  return {
    attach: nav => {
      current = nav
    },
    reading: () => current?.reading() ?? 0,
    toPrompt: index => current?.toPrompt(index),
    locate: message => current?.locate(message),
  }
}

export interface WindowedThread {
  readonly list: Virtualizer<HTMLElement, Element>
  /** The element holding the turns (after the agent chip and "Show earlier"). */
  readonly listRef: RefObject<HTMLDivElement | null>
  /** Keep this turn mounted (it holds focus), or none. */
  readonly keep: (key: string | null) => void
}

/**
 * The windowed list for a thread's turns. A component calling this must opt out of the React
 * Compiler (`'use no memo'`): the virtualizer is one mutable object, so the compiler would keep the
 * first render's items for every later render (TanStack Virtual's known incompatibility).
 */
export const useThreadWindow = (
  turns: readonly Turn[],
  /** The thread's scroller, once mounted. Passed as a value: the list mounts inside it, so its own
   * layout effects run before the scroller's ref is attached. */
  scroller: HTMLElement | null,
  bridge: ThreadBridge,
): WindowedThread => {
  const listRef = useRef<HTMLDivElement | null>(null)
  const latest = useRef(turns)
  latest.current = turns
  const guesses = useRef(new Map<string, number>())
  const getItemKey = useCallback((index: number) => latest.current[index]?.key ?? index, [])
  const estimateSize = useCallback((index: number) => {
    const turn = latest.current[index]
    if (turn === undefined) return 120
    const known = guesses.current.get(turn.key)
    if (known !== undefined) return known
    const guess = estimate(turn)
    guesses.current.set(turn.key, guess)
    return guess
  }, [])
  // Content above the turns (the agent chip, "Show earlier") offsets every turn in the scroller.
  const [margin, setMargin] = useState(0)
  // A turn holding focus (a prompt being edited) stays mounted while it scrolls away, and while the
  // find bar searches this thread every turn whose text holds the query stays mounted, so the find
  // (which reads the document) counts and steps through the whole loaded thread, as main's does.
  const [keptKey, keep] = useState<string | null>(null)
  const finding = useStore(findQuery)
  const query =
    finding !== null && listRef.current !== null && finding.scope.contains(listRef.current)
      ? finding.query
      : ''
  const kept = useMemo(() => {
    const indexes = new Set<number>()
    if (keptKey !== null) indexes.add(turns.findIndex(turn => turn.key === keptKey))
    const needle = query.toLocaleLowerCase()
    if (needle !== '')
      turns.forEach((turn, i) => turnText(turn).toLocaleLowerCase().includes(needle) && indexes.add(i))
    indexes.delete(-1)
    return [...indexes]
  }, [turns, keptKey, query])
  const list = useVirtualizer<HTMLElement, Element>({
    count: turns.length,
    getScrollElement: () => scroller,
    estimateSize,
    getItemKey,
    overscan: 3,
    scrollMargin: margin,
    // A chat opens on its newest turns: the first range is drawn at the end, never at the top.
    initialOffset: () => Number.MAX_SAFE_INTEGER,
    // Chat mode: prepending an older page keeps the turn being read where it was.
    anchorTo: 'end',
    // use-stick-to-bottom follows the newest reply. The list's own follow (a reader within this many
    // pixels of the end) would write the same scroll a second time on every delta and read the
    // scroller's height before React drew the growth (a forced layout per update): never "at the end".
    scrollEndThreshold: Number.NEGATIVE_INFINITY,
    rangeExtractor: range => {
      const indexes = defaultRangeExtractor(range)
      const extra = kept.filter(index => index < range.count && !indexes.includes(index))
      return extra.length === 0 ? indexes : [...indexes, ...extra].toSorted((a, b) => a - b)
    },
  })
  // Read where the turns start only when something above them or the body changes size: reading
  // geometry in a layout effect after every scroll render forces a layout each frame.
  useLayoutEffect(() => {
    const viewport = scroller
    const element = listRef.current
    if (!viewport || !element) return
    const measure = () => {
      const next =
        element.getBoundingClientRect().top - viewport.getBoundingClientRect().top + viewport.scrollTop
      setMargin(current => (Math.abs(next - current) > 0.5 ? next : current))
    }
    const observer = new ResizeObserver(measure)
    for (const child of viewport.children) observer.observe(child)
    if (element.parentElement) observer.observe(element.parentElement)
    return () => observer.disconnect()
  }, [scroller])
  const nav = useMemo<ThreadWindow>(
    () => ({
      reading: () => {
        // The list's own record of the offset: reading scrollTop here, right after a scroll render
        // changed the DOM, would force a layout on every scroll event.
        const offset = list.scrollOffset ?? scroller?.scrollTop ?? 0
        const item = list.getVirtualItemForOffset(offset + 8)
        return Math.max(0, item === undefined ? 0 : (latest.current[item.index]?.prompt ?? 0))
      },
      toPrompt: index => {
        const at = latest.current.findIndex(
          turn => turn.prompt === index && turn.blocks[0]?.kind === 'prompt',
        )
        if (at >= 0) list.scrollToIndex(at, { align: 'start' })
      },
      locate: message => {
        const found = listRef.current?.querySelector<HTMLElement>(
          `[data-message-id="${CSS.escape(message)}"]`,
        )
        // The caller places the row itself: the list stops steering toward the turn it scrolled to,
        // or it pulls the reader back there as later turns are measured.
        if (found) {
          list.cancelScroll()
          return found
        }
        const at = latest.current.findIndex(turn => turnHolds(turn, message))
        if (at < 0) return undefined
        list.scrollToIndex(at, { align: 'center' })
        return null
      },
    }),
    [list, scroller],
  )
  useLayoutEffect(() => {
    bridge.attach(nav)
    return () => bridge.attach(null)
  }, [bridge, nav])
  return { list, listRef, keep }
}
