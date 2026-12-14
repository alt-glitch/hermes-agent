/** Search contiguous inline text as the reader sees it. Ranges leave the
 * rendered transcript intact, including nodes React updates during a reply. */

import { createStore } from '../core/store'

export interface FindRequest {
  readonly action: 'focus' | 'next' | 'previous'
}

/**
 * What the find bar is searching, and where. A windowed list (the chat thread) draws only what is
 * near its viewport; it keeps every part holding the query drawn while this names a scope around it,
 * so the document the find reads holds every match.
 */
export const findQuery = createStore<{ readonly scope: HTMLElement; readonly query: string } | null>(null)

export const findKey = (
  event: Pick<
    KeyboardEvent,
    'key' | 'altKey' | 'shiftKey' | 'ctrlKey' | 'metaKey' | 'isComposing' | 'keyCode'
  >,
  field: boolean,
) => {
  if (event.altKey || event.isComposing || event.keyCode === 229) return null
  if (event.key === 'Escape') return 'close'
  const mod = event.metaKey || event.ctrlKey
  const step = mod ? event.key.toLowerCase() === 'g' : field && event.key === 'Enter'
  return step ? (event.shiftKey ? 'previous' : 'next') : null
}

export const matchesIn = (text: string, query: string) => {
  if (!query) return []
  const literal = query.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  // Offsets must index the original UTF-16 string. Lowercasing can change its length.
  return Array.from(text.matchAll(new RegExp(literal, 'igu')), match => ({
    start: match.index,
    end: match.index + match[0].length,
  }))
}

const RICH_TEXT = 'p,li,pre,td,th,h1,h2,h3,h4,h5,h6,div,summary,label,button,figcaption,blockquote'
const SKIP =
  'script,style,textarea,input,select,option,[hidden],[aria-hidden="true"],[role="search"],[contenteditable]'

const rangesIn = (root: HTMLElement, query: string): Range[] => {
  const ranges: Range[] = []
  const nodes: Text[] = []
  const starts: number[] = []
  let block: Element | null = null
  let text = ''
  const flush = () => {
    let first = 0
    for (const { start, end } of matchesIn(text, query)) {
      while ((starts[first + 1] ?? Infinity) <= start) first++
      let last = first
      while ((starts[last + 1] ?? Infinity) < end) last++
      const a = nodes[first]
      const b = nodes[last]
      const startAt = starts[first]
      const endAt = starts[last]
      if (!a || !b || startAt === undefined || endAt === undefined) continue
      const range = document.createRange()
      range.setStart(a, start - startAt)
      range.setEnd(b, end - endAt)
      ranges.push(range)
    }
    text = ''
    nodes.length = 0
    starts.length = 0
  }
  const walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT)
  let node: Node | null
  while ((node = walk.nextNode())) {
    const el = node.parentElement
    if (
      !(node instanceof Text) ||
      !el ||
      el.closest(SKIP) ||
      !el.checkVisibility({ visibilityProperty: true })
    )
      continue
    const group = el.closest(RICH_TEXT)
    if (group !== block) {
      flush()
      block = group
    }
    starts.push(text.length)
    nodes.push(node)
    text += node.data
  }
  flush()
  return ranges
}

const reveal = (range: Range) => {
  const element = range.startContainer.parentElement
  if (!element) return
  element.scrollIntoView({ block: 'nearest', inline: 'nearest' })
  // A single preformatted block can span several screens.
  for (let parent: HTMLElement | null = element; parent; parent = parent.parentElement) {
    if (parent.scrollHeight <= parent.clientHeight || !/auto|scroll/.test(getComputedStyle(parent).overflowY))
      continue
    const box = parent.getBoundingClientRect()
    const match = range.getBoundingClientRect()
    if (match.top < box.top || match.bottom > box.bottom)
      parent.scrollTop += match.top - box.top - box.height / 2
  }
}

const ALL = 'page-find-all'
const ACTIVE = 'page-find-active'

export const watchMatches = (
  root: HTMLElement,
  query: string,
  report: (ordinal: number, total: number) => void,
) => {
  let ranges: Range[] = []
  let index = 0
  let frame = 0
  const highlight = (scroll: boolean) => {
    const chosen = ranges[index]
    const active = new Highlight()
    active.priority = 1
    if (chosen) active.add(chosen)
    CSS.highlights.set(ACTIVE, active)
    report(chosen ? index + 1 : 0, ranges.length)
    if (scroll && chosen) reveal(chosen)
  }
  const scan = (scroll: boolean) => {
    ranges = rangesIn(root, query)
    index = Math.max(0, Math.min(index, ranges.length - 1))
    const all = new Highlight()
    for (const range of ranges) all.add(range)
    CSS.highlights.set(ALL, all)
    highlight(scroll)
  }
  scan(true)
  const observer = new MutationObserver(() => {
    if (!frame)
      frame = requestAnimationFrame(() => {
        frame = 0
        scan(false)
      })
  })
  observer.observe(root, {
    subtree: true,
    childList: true,
    characterData: true,
    attributes: true,
    attributeFilter: ['hidden', 'open', 'aria-hidden'],
  })
  return {
    step(direction: 'next' | 'previous') {
      if (!ranges.length) return
      index = (index + ranges.length + (direction === 'next' ? 1 : -1)) % ranges.length
      highlight(true)
    },
    stop() {
      observer.disconnect()
      cancelAnimationFrame(frame)
      CSS.highlights.delete(ALL)
      CSS.highlights.delete(ACTIVE)
    },
  }
}
