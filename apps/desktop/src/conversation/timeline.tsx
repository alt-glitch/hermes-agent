/** History navigation belongs to one rendered pane. Two panes may share a live session and
 * receive the same older page, but only the pane that asked for a jump should move. */

import { IconArrowDown } from '@tabler/icons-react'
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
  useLayoutEffect(() => {
    const viewport = scrollRef.current
    const body = contentRef.current
    const rail = ticks.current
    if (!viewport || !body || !rail) return
    const rows = body.getElementsByClassName('prompt-row')
    const read = () => setCurrent(readingAt(viewport, rows))
    let timer = 0
    const reveal = () => {
      rail.dataset['scrolling'] = ''
      window.clearTimeout(timer)
      timer = window.setTimeout(() => delete rail.dataset['scrolling'], 900)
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
      delete rail.dataset['scrolling']
      size.disconnect()
      viewport.removeEventListener('scroll', read)
      viewport.removeEventListener('wheel', reveal)
      viewport.removeEventListener('touchmove', reveal)
    }
  }, [scrollRef, contentRef, count])

  // Keep a long rail following the transcript, except while choosing another prompt.
  useLayoutEffect(() => {
    const rail = ticks.current
    if (!rail || rail.matches(':hover, :focus-within')) return
    const active = rail.querySelector<HTMLElement>('[aria-current]')
    if (!active) return
    const top = active.offsetTop
    const bottom = top + active.offsetHeight
    if (top < rail.scrollTop) rail.scrollTop = top
    else if (bottom > rail.scrollTop + rail.clientHeight) rail.scrollTop = bottom - rail.clientHeight
  }, [current, count, history.showEarlier !== null])

  const jump = (index: number) => {
    const viewport = scrollRef.current
    const row = contentRef.current?.getElementsByClassName('prompt-row')[index]
    if (!viewport || !row) return
    history.cancelJump()
    stopScroll()
    viewport.scrollTop += row.getBoundingClientRect().top - viewport.getBoundingClientRect().top
  }
  const navigate = (event: KeyboardEvent) => {
    const rail = ticks.current
    if (!rail || !(event.target instanceof HTMLButtonElement)) return
    const buttons = rail.querySelectorAll<HTMLButtonElement>('button')
    const at = Array.from(buttons).indexOf(event.target)
    const last = buttons.length - 1
    const next = { ArrowUp: at - 1, ArrowDown: at + 1, Home: 0, End: last }[event.key]
    if (next === undefined) return
    event.preventDefault()
    buttons[Math.max(0, Math.min(last, next))]?.focus()
  }
  const label = t.t('assistant.thread.showEarlier')
  return (
    <nav aria-label="Conversation timeline" className="thread-timeline" onKeyDown={navigate}>
      <div className="timeline-ticks" ref={ticks}>
        {history.showEarlier && (
          <button
            aria-busy={history.loading}
            aria-label={label}
            className="timeline-tick"
            onClick={history.showEarlier}
            tabIndex={count ? -1 : 0}
            title={label}
            type="button"
          >
            <span />
          </button>
        )}
        {prompts.map((prompt, index) => {
          const title = preview(prompt)
          return (
            <button
              aria-current={index === current ? 'location' : undefined}
              aria-label={title}
              className="timeline-tick"
              key={prompt.key}
              onClick={() => jump(index)}
              tabIndex={index === current ? 0 : -1}
              title={title}
              type="button"
            >
              <span />
            </button>
          )
        })}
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
