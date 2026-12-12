/** A window-local creation gesture. Nothing is added to the deck until
 * release. A composer is always a stack target, even near a pane edge. */
import type { PointerEvent as PointerDown } from 'react'
import { dropSide, type DropSide } from './split'
import type { ChatDeck, Group } from './tabs'

interface Placement {
  readonly group: Group
  readonly side: DropSide
  readonly index?: number
}

function hit(deck: ChatDeck, x: number, y: number) {
  const element = document.elementFromPoint(x, y)
  const stage = element?.closest<HTMLElement>('.portal-stage[data-pane-active]')
  if (!stage) return null
  const panes = Array.from(document.querySelectorAll('.portal-stage[data-pane-active]'))
  const group = deck.groups[panes.indexOf(stage)]
  if (!group || panes.length !== deck.groups.length) return null
  const rect = stage.getBoundingClientRect()
  const bar = element?.closest('.portal-stage-bar')
  const side = bar || element?.closest('.portal-composer') ? 'center' : dropSide(rect, x, y)
  const hint = { left: rect.left, top: rect.top, width: rect.width, height: rect.height }
  if (bar) {
    const tabs = Array.from(bar.querySelectorAll('.portal-tabs [role=tab]'), node =>
      node.getBoundingClientRect(),
    )
    const index = tabs.findIndex(tab => x < tab.left + tab.width / 2)
    const tab = tabs[index] ?? tabs.at(-1)
    if (tab)
      return {
        group,
        side,
        index: index < 0 ? group.tabs.length : index,
        hint: { left: index < 0 ? tab.right : tab.left, top: tab.top, width: 3, height: tab.height },
      }
  }
  if (side === 'right' || side === 'left') hint.width /= 2
  if (side === 'top' || side === 'bottom') hint.height /= 2
  if (side === 'right') hint.left += hint.width
  if (side === 'bottom') hint.top += hint.height
  return { group, side, hint }
}

export function dragNewChat(
  event: PointerDown<HTMLButtonElement>,
  deck: ChatDeck,
  label: string,
  finish: (consumeClick: boolean) => void,
  drop: (target: Placement) => void,
) {
  const { pointerId, currentTarget: button, clientX, clientY } = event
  const events = new AbortController()
  const options = { capture: true, signal: events.signal }
  let lifted = false
  let frame = 0
  const hint = document.createElement('div')
  const ghost = document.createElement('div')
  ghost.className = 'new-chat-ghost'
  ghost.textContent = label
  ghost.setAttribute('aria-hidden', 'true')
  hint.setAttribute('aria-hidden', 'true')
  const preview = (x: number, y: number) => {
    frame = 0
    const target = hit(deck, x, y)
    ghost.style.setProperty('--x', x + 12 + 'px')
    ghost.style.setProperty('--y', y + 10 + 'px')
    ghost.dataset['valid'] = String(!!target)
    if (!target) {
      hint.remove()
      return
    }
    hint.dataset['newChatDrop'] = target.side
    const { left, top, width, height } = target.hint
    Object.assign(hint.style, {
      left: left + 'px',
      top: top + 'px',
      width: width + 'px',
      height: height + 'px',
    })
    if (!hint.isConnected) document.body.append(hint)
  }
  const end = (consumeClick: boolean) => {
    if (events.signal.aborted) return
    events.abort()
    finish(consumeClick)
    cancelAnimationFrame(frame)
    ghost.remove()
    hint.remove()
    delete button.dataset['dragging']
    if (button.hasPointerCapture(pointerId)) button.releasePointerCapture(pointerId)
  }
  const cancel = () => end(true)
  window.addEventListener(
    'pointermove',
    next => {
      if (next.pointerId !== pointerId) return
      if (!button.isConnected || !(next.buttons & 1)) return cancel()
      const x = next.clientX,
        y = next.clientY
      if (!lifted) {
        if (Math.hypot(x - clientX, y - clientY) < 4) return
        lifted = true
        button.dataset['dragging'] = ''
        button.setPointerCapture(pointerId)
        document.body.append(ghost)
      }
      next.preventDefault()
      cancelAnimationFrame(frame)
      frame = requestAnimationFrame(() => preview(x, y))
    },
    options,
  )
  window.addEventListener(
    'pointerup',
    next => {
      if (next.pointerId !== pointerId) return
      if (!button.isConnected) return cancel()
      end(lifted)
      if (!lifted) return
      next.preventDefault()
      const placement = hit(deck, next.clientX, next.clientY)
      if (placement) drop(placement)
    },
    options,
  )
  const lost = (next: PointerEvent) => {
    if (next.pointerId === pointerId) cancel()
  }
  window.addEventListener('pointercancel', lost, options)
  button.addEventListener('lostpointercapture', lost, options)
  window.addEventListener('blur', cancel, { signal: events.signal })
  window.addEventListener(
    'keydown',
    key => {
      if (key.key !== 'Escape') return
      key.preventDefault()
      key.stopPropagation()
      cancel()
      button.focus()
    },
    options,
  )
  return cancel
}
