/**
 * What the HUD does with its own window: dragged by its bar, resized from its edges, and letting
 * clicks fall through to the app behind wherever it draws nothing.
 *
 * - Drag: where main places windows (`windowing.drag === 'main'`), a press on the bar outside its
 *   controls runs `overlay.move` start/move/end and main keeps the window under the cursor; where
 *   the compositor owns moves (Wayland), the bar is a CSS drag region (hud.css).
 * - Resize: the window is created non-resizable, so the edges are invisible handles that send the
 *   new rectangle (`overlay.place`); where the page cannot place the window (Wayland) only the
 *   right and bottom edges, which keep its origin (main's `hudResizeDirections`).
 * - Click-through (`windowing.clickThrough`): the window lets the mouse through while the pointer
 *   is over nothing the HUD drew and the composer is not in use (`overlay.surface`); main forwards
 *   moves meanwhile, or pushes the cursor (`hud.cursor`) where it cannot.
 */

import type { WindowRole } from '@hermes/desktop-ipc'
import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type PointerEvent as ReactPointerEvent,
  type RefObject,
} from 'react'

import { useServices } from '../app/services'

type Role = Extract<WindowRole, { kind: 'hud' }>

/** Controls inside the bar take their own clicks; the rest of the bar is the handle. */
const INTERACTIVE =
  'button, a[href], input, textarea, select, [contenteditable], [role="textbox"], [role="menu"]'

export const useBarDrag = (role: Role): { onPointerDown?: (event: ReactPointerEvent) => void } => {
  const { bridge } = useServices()
  return useMemo(() => {
    if (role.windowing.drag !== 'main') return {}
    return {
      onPointerDown: (event: ReactPointerEvent) => {
        if (event.button !== 0 || !(event.target instanceof Element)) return
        if (event.target.closest('[data-hud-bar]') === null || event.target.closest(INTERACTIVE) !== null)
          return
        event.preventDefault()
        const target = event.currentTarget
        target.setPointerCapture(event.pointerId)
        bridge.send('overlay.move', { phase: 'start' })
        const move = (): void => bridge.send('overlay.move', { phase: 'move' })
        const end = (): void => {
          bridge.send('overlay.move', { phase: 'end' })
          target.removeEventListener('pointermove', move)
          target.removeEventListener('pointerup', end)
          target.removeEventListener('pointercancel', end)
        }
        target.addEventListener('pointermove', move)
        target.addEventListener('pointerup', end)
        target.addEventListener('pointercancel', end)
      },
    }
  }, [role, bridge])
}

type Edge = 'n' | 'ne' | 'e' | 'se' | 's' | 'sw' | 'w' | 'nw'

const ALL_EDGES: readonly Edge[] = ['n', 'ne', 'e', 'se', 's', 'sw', 'w', 'nw']
const ORIGIN_KEEPING: readonly Edge[] = ['e', 'se', 's']

interface Grab {
  readonly edge: Edge
  readonly x: number
  readonly y: number
  readonly left: number
  readonly top: number
  readonly width: number
  readonly height: number
}

/** The window's rectangle after dragging `edge` by (dx, dy) from where the grab began. */
const resized = (grab: Grab, dx: number, dy: number) => {
  const west = grab.edge.includes('w')
  const north = grab.edge.startsWith('n')
  const east = grab.edge.includes('e')
  const south = grab.edge.startsWith('s')
  const width = Math.max(1, Math.round(grab.width + (east ? dx : west ? -dx : 0)))
  const height = Math.max(1, Math.round(grab.height + (south ? dy : north ? -dy : 0)))
  return {
    x: Math.round(west ? grab.left + grab.width - width : grab.left),
    y: Math.round(north ? grab.top + grab.height - height : grab.top),
    width,
    height,
  }
}

export const ResizeFrame = ({ role }: { readonly role: Role }) => {
  const { bridge } = useServices()
  const [resizing, setResizing] = useState(false)
  const edges = role.windowing.drag === 'main' ? ALL_EDGES : ORIGIN_KEEPING
  const begin = (event: ReactPointerEvent<HTMLDivElement>, edge: Edge): void => {
    if (event.button !== 0) return
    event.preventDefault()
    const handle = event.currentTarget
    handle.setPointerCapture(event.pointerId)
    const grab: Grab = {
      edge,
      x: event.screenX,
      y: event.screenY,
      left: window.screenX,
      top: window.screenY,
      width: window.outerWidth,
      height: window.outerHeight,
    }
    setResizing(true)
    let frame: number | null = null
    let latest = { dx: 0, dy: 0 }
    const move = (next: PointerEvent): void => {
      latest = { dx: next.screenX - grab.x, dy: next.screenY - grab.y }
      if (frame !== null) return
      frame = requestAnimationFrame(() => {
        frame = null
        void bridge.invoke('overlay.place', resized(grab, latest.dx, latest.dy)).catch(() => undefined)
      })
    }
    const end = (): void => {
      setResizing(false)
      handle.removeEventListener('pointermove', move)
      handle.removeEventListener('pointerup', end)
      handle.removeEventListener('pointercancel', end)
    }
    handle.addEventListener('pointermove', move)
    handle.addEventListener('pointerup', end)
    handle.addEventListener('pointercancel', end)
  }
  return edges.map(edge => (
    <div
      aria-hidden
      className="hud-resize"
      data-edge={edge}
      data-grabbing={resizing || undefined}
      key={edge}
      onPointerDown={event => begin(event, edge)}
    />
  ))
}

/** Whether the point is over something the HUD drew (anything that takes the pointer). */
const overSomething = (root: HTMLElement, x: number, y: number): boolean => {
  const hit = document.elementFromPoint(x, y)
  return hit !== null && hit !== document.documentElement && hit !== document.body && hit !== root
}

export const useClickThrough = (root: RefObject<HTMLElement | null>, role: Role, typing: boolean): void => {
  const { bridge } = useServices()
  const passing = useRef<boolean | null>(null)
  const pointer = useRef<{ x: number; y: number } | null>(null)
  useEffect(() => {
    const element = root.current
    if (element === null || !role.windowing.clickThrough) return
    const decide = (x: number | null, y: number | null): void => {
      pointer.current = x === null || y === null ? null : { x, y }
      const grabbing = element.querySelector('[data-grabbing]') !== null
      const over = x !== null && y !== null && overSomething(element, x, y)
      const next = !typing && !grabbing && !over
      if (passing.current === next) return
      passing.current = next
      bridge.send('overlay.surface', { clickThrough: next })
    }
    const onMove = (event: MouseEvent): void => decide(event.clientX, event.clientY)
    const onLeave = (): void => decide(null, null)
    document.addEventListener('mousemove', onMove)
    document.addEventListener('mouseleave', onLeave)
    // Typing starting or stopping decides again where the pointer was last seen.
    if (pointer.current !== null) decide(pointer.current.x, pointer.current.y)
    else if (typing) decide(null, null)
    const offCursor = role.windowing.cursorFeed
      ? bridge.on('hud.cursor', point => (point === null ? onLeave() : decide(point.x, point.y)))
      : () => undefined
    return () => {
      document.removeEventListener('mousemove', onMove)
      document.removeEventListener('mouseleave', onLeave)
      offCursor()
    }
  }, [root, role, typing, bridge])
  // Leaving the HUD solid when it goes, so a reopened window never starts see-through by mistake.
  useEffect(
    () => () => {
      if (passing.current === true) bridge.send('overlay.surface', { clickThrough: false })
    },
    [bridge],
  )
}
