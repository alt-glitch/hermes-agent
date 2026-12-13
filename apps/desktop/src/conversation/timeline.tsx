/** History navigation belongs to one rendered pane. Two panes may share a live session and
 * receive the same older page, but only the pane that asked for a jump should move. */

import { IconArrowDown } from '@tabler/icons-react'
import { useVirtualizer } from '@tanstack/react-virtual'
import { useLayoutEffect, useRef, useState, type KeyboardEvent } from 'react'
import type { StickToBottomInstance } from 'use-stick-to-bottom'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { historyBefore, type LiveSession } from '../session/live'
import type { PromptBlock } from './project'
import { useSearchTarget } from './search-target'
import './timeline.css'

/** Scrolling back keeps the reader's place. Clicking "Show earlier" reveals the new page. */
export const useHistoryNavigation = (live: LiveSession, scroll: StickToBottomInstance) => {
  const { t } = useServices()
  const before = useStore(live.transcript, historyBefore)
  const search = useSearchTarget(live, scroll)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const jump = useRef(false)
  const busy = useRef(false)
  const { scrollRef, stopScroll } = scroll
  const cancelJump = () => {
    jump.current = false
    search.cancel()
  }

  useLayoutEffect(() => {
    if (jump.current && scrollRef.current) scrollRef.current.scrollTop = 0
    jump.current = false
    setError(null)
  }, [before, scrollRef])

  const earlier = async (reveal: boolean) => {
    if (before === null || busy.current) return
    busy.current = true
    search.cancel()
    stopScroll()
    jump.current = reveal
    setError(null)
    setLoading(true)
    try {
      await live.older()
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason))
    } finally {
      if (historyBefore(live.transcript.get()) === before) cancelJump()
      busy.current = false
      setLoading(false)
    }
  }

  const showEarlier = before === null ? null : () => void earlier(true)
  const label = t.t('assistant.thread.showEarlier')
  return {
    target: search.target,
    showEarlier,
    loading,
    cancelJump,
    wheel: (dy: number) => {
      cancelJump()
      if (dy < 0 && (scrollRef.current?.scrollTop ?? Infinity) < 64) void earlier(false)
    },
    button: showEarlier && (
      <div className="thread-earlier">
        <button aria-busy={loading} disabled={loading} onClick={showEarlier} type="button">
          {label}
        </button>
        {error && <div role="alert">{error}</div>}
      </div>
    ),
  }
}

/** Outer prompt rows are in document order. Read just the log(n) positions needed at this
 * instant, so resized images and expanding tool results cannot invalidate cached offsets. */
const readingAt = (viewport: HTMLElement, prompts: HTMLCollectionOf<Element>): number => {
  const top = viewport.getBoundingClientRect().top + 8
  let low = 0
  let high = prompts.length
  while (low < high) {
    const mid = (low + high) >>> 1
    if ((prompts.item(mid)?.getBoundingClientRect().top ?? Infinity) <= top) low = mid + 1
    else high = mid
  }
  return Math.max(0, low - 1)
}

const preview = (prompt: PromptBlock): string => {
  const text = prompt.text.trim().replace(/\s+/g, ' ') || prompt.attachments.map(file => file.name).join(', ')
  return text.length > 120 ? text.slice(0, 119) + '…' : text
}

type Navigation = ReturnType<typeof useHistoryNavigation>

/** One tick's pitch before the rail is measured (0.4375rem at the default 16 px root, main's rail). */
const TICK_PX = 7

export const Timeline = ({
  scroll,
  prompts,
  history,
}: {
  readonly scroll: StickToBottomInstance
  readonly prompts: readonly PromptBlock[]
  readonly history: Navigation
}) => {
  const { t } = useServices()
  const { scrollRef, contentRef, stopScroll } = scroll
  const [current, setCurrent] = useState(0)
  const ticks = useRef<HTMLDivElement>(null)
  const count = prompts.length
  const earlierTick = history.showEarlier !== null
  // Only the ticks in the rail's own viewport own DOM (main's timeline-rail on @tanstack/react-virtual):
  // a chat with thousands of prompts draws a few dozen buttons. The "Show earlier" tick is row 0.
  const offset = earlierTick ? 1 : 0
  const [pitch, setPitch] = useState(TICK_PX)
  const rail = useVirtualizer({
    count: count + offset,
    estimateSize: () => pitch,
    getItemKey: index => (index < offset ? 'earlier' : (prompts[index - offset]?.key ?? index)),
    getScrollElement: () => ticks.current,
    initialRect: { height: 300, width: 48 },
    overscan: 4,
  })
  useLayoutEffect(() => {
    const element = ticks.current
    if (!element) return
    const rem = parseFloat(getComputedStyle(document.documentElement).fontSize) || 16
    const next = rem * 0.4375
    if (Math.abs(next - pitch) > 0.01) {
      setPitch(next)
      rail.measure()
    }
  }, [pitch, rail])
  useLayoutEffect(() => {
    const viewport = scrollRef.current
    const body = contentRef.current
    const strip = ticks.current
    if (!viewport || !body || !strip) return
    const rows = body.getElementsByClassName('prompt-row')
    const read = () => setCurrent(readingAt(viewport, rows))
    let timer = 0
    const reveal = () => {
      strip.dataset['scrolling'] = ''
      window.clearTimeout(timer)
      timer = window.setTimeout(() => delete strip.dataset['scrolling'], 900)
    }
    const size = new ResizeObserver(read)
    size.observe(body)
    size.observe(viewport)
    viewport.addEventListener('scroll', read)
    viewport.addEventListener('wheel', reveal, { passive: true })
    viewport.addEventListener('touchmove', reveal, { passive: true })
    read()
    return () => {
      window.clearTimeout(timer)
      delete strip.dataset['scrolling']
      size.disconnect()
      viewport.removeEventListener('scroll', read)
      viewport.removeEventListener('wheel', reveal)
      viewport.removeEventListener('touchmove', reveal)
    }
  }, [scrollRef, contentRef, count])

  // Keep a long rail following the transcript, except while choosing another prompt.
  useLayoutEffect(() => {
    const element = ticks.current
    if (!element || element.matches(':hover, :focus-within') || count === 0) return
    rail.scrollToIndex(Math.min(current, count - 1) + offset, { align: 'auto' })
  }, [current, count, offset, rail])

  const jump = (index: number) => {
    const viewport = scrollRef.current
    const row = contentRef.current?.getElementsByClassName('prompt-row')[index]
    if (!viewport || !row) return
    history.cancelJump()
    stopScroll()
    viewport.scrollTop += row.getBoundingClientRect().top - viewport.getBoundingClientRect().top
  }
  // Arrow keys move along every tick, mounted or not: scroll the target into the rail, then focus it.
  const navigate = (event: KeyboardEvent) => {
    const element = ticks.current
    if (!element || !(event.target instanceof HTMLButtonElement)) return
    const at = Number(event.target.closest<HTMLElement>('[data-index]')?.dataset['index'] ?? -1)
    const last = count + offset - 1
    const next = { ArrowUp: at - 1, ArrowDown: at + 1, Home: 0, End: last }[event.key]
    if (next === undefined || at < 0) return
    event.preventDefault()
    const target = Math.max(0, Math.min(last, next))
    const tick = () => element.querySelector<HTMLButtonElement>(`[data-index="${target}"] button`)
    rail.scrollToIndex(target, { align: 'auto' })
    // A neighbour is mounted already: focus it now, so a key pressed right after lands on it.
    const mounted = tick()
    if (mounted) mounted.focus()
    else requestAnimationFrame(() => tick()?.focus())
  }
  const items = rail.getVirtualItems()
  const label = t.t('assistant.thread.showEarlier')
  return (
    <nav aria-label="Conversation timeline" className="thread-timeline" onKeyDown={navigate}>
      <div className="timeline-ticks" ref={ticks}>
        <div style={{ height: rail.getTotalSize(), position: 'relative', width: '3rem' }}>
          {items.map(item => {
            const place = {
              position: 'absolute',
              top: 0,
              left: 0,
              transform: `translateY(${item.start}px)`,
            } as const
            if (item.index < offset)
              return (
                <div data-index={item.index} key={item.key} style={place}>
                  <button
                    aria-busy={history.loading}
                    aria-label={label}
                    className="timeline-tick"
                    onClick={history.showEarlier ?? undefined}
                    tabIndex={count ? -1 : 0}
                    title={label}
                    type="button"
                  >
                    <span />
                  </button>
                </div>
              )
            const index = item.index - offset
            const prompt = prompts[index]
            if (!prompt) return null
            const title = preview(prompt)
            return (
              <div data-index={item.index} key={item.key} style={place}>
                <button
                  aria-current={index === current ? 'location' : undefined}
                  aria-label={title}
                  className="timeline-tick"
                  onClick={() => jump(index)}
                  tabIndex={index === current ? 0 : -1}
                  title={title}
                  type="button"
                >
                  <span />
                </button>
              </div>
            )
          })}
        </div>
      </div>
    </nav>
  )
}

export const JumpToBottom = ({
  scroll,
  history,
}: {
  readonly scroll: StickToBottomInstance
  readonly history: Navigation
}) => {
  const { t } = useServices()
  if (scroll.isAtBottom || scroll.isNearBottom) return null
  const label = t.t('assistant.thread.scrollToBottom')
  return (
    <button
      aria-label={label}
      className="thread-jump-bottom"
      onClick={() => {
        history.cancelJump()
        void scroll.scrollToBottom('instant')
      }}
      title={label}
      type="button"
    >
      <IconArrowDown size={16} />
    </button>
  )
}
