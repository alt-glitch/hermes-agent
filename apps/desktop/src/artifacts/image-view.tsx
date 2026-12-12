import {
  useEffect,
  useEffectEvent,
  useLayoutEffect,
  useRef,
  useState,
  type PointerEvent,
  type ReactNode,
} from 'react'
import { useServices } from '../app/services'

interface Point {
  readonly x: number
  readonly y: number
}

interface View extends Point {
  readonly scale: number
}

const initial = { x: 0, y: 0, scale: 1 }
const distance = (a: Point, b: Point) => Math.hypot(a.x - b.x, a.y - b.y)
const centre = (a: Point, b: Point) => ({ x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 })

/** Map the image point under the original cursor to its new position.
 * Both are relative to the fixed stage centre, independent of image transforms. */
export const moveImage = (view: View, scale: number, from: Point, to: Point): View => {
  const bounded = Math.max(0.25, Math.min(8, scale))
  const ratio = bounded / view.scale
  return { x: to.x + (view.x - from.x) * ratio, y: to.y + (view.y - from.y) * ratio, scale: bounded }
}

const offset = (stage: HTMLElement, pointer: { clientX: number; clientY: number }) => {
  const box = stage.getBoundingClientRect()
  return { x: pointer.clientX - box.x - box.width / 2, y: pointer.clientY - box.y - box.height / 2 }
}

export const useImageView = (key: string, close: () => void, change?: (by: number) => void) => {
  const { t } = useServices()
  const [stage, mount] = useState<HTMLButtonElement | null>(null)
  const [view, update] = useState<View>(initial)
  const fingers = useRef(new Map<number, Point>())
  const moved = useRef(false)
  const swipe = useRef({ time: 0, distance: 0, changed: false })
  useLayoutEffect(() => {
    fingers.current.clear()
    update(initial)
  }, [key, stage])

  const wheel = useEffectEvent((event: WheelEvent) => {
    if (!stage) return
    event.preventDefault()
    const { deltaX, deltaY, ctrlKey, timeStamp } = event
    if (!ctrlKey && Math.abs(deltaX) > Math.abs(deltaY)) {
      // Momentum events continue after the new photo arrives. Step only once per swipe.
      const gesture = swipe.current
      if (timeStamp - gesture.time > 250) {
        gesture.distance = 0
        gesture.changed = false
      }
      gesture.time = timeStamp
      gesture.distance += deltaX
      if (change && !gesture.changed && Math.abs(gesture.distance) >= 80) {
        gesture.changed = true
        const step = Math.sign(gesture.distance)
        change(getComputedStyle(stage).direction === 'rtl' ? -step : step)
      }
      return
    }
    if (ctrlKey && !deltaX && !deltaY) return update(initial)
    const point = offset(stage, event)
    const factor = (deltaY || deltaX) < 0 ? 1.1 : 1 / 1.1
    update(current => moveImage(current, current.scale * factor, point, point))
  })
  useEffect(() => {
    if (!stage) return
    const listener = (event: WheelEvent) => wheel(event)
    stage.addEventListener('wheel', listener, { passive: false })
    return () => stage.removeEventListener('wheel', listener)
  }, [stage])

  const down = (event: PointerEvent<HTMLButtonElement>) => {
    const pointers = fingers.current
    if (event.button !== 0 || pointers.size >= 2) return
    moved.current = pointers.size !== 0
    if (event.isTrusted) event.currentTarget.setPointerCapture(event.pointerId)
    pointers.set(event.pointerId, offset(event.currentTarget, event))
  }
  const move = (event: PointerEvent<HTMLButtonElement>) => {
    const pointers = fingers.current
    const old = pointers.get(event.pointerId)
    if (!old) return
    const next = offset(event.currentTarget, event)
    if (!moved.current && distance(old, next) <= 4) return
    moved.current = true
    pointers.set(event.pointerId, next)
    const other = [...pointers.values()].find(p => p !== next)
    const ratio = other && distance(old, other) > 0 ? distance(next, other) / distance(old, other) : 1
    const from = other ? centre(old, other) : old
    const to = other ? centre(next, other) : next
    update(current => moveImage(current, current.scale * ratio, from, to))
  }
  const release = (event: PointerEvent<HTMLButtonElement>) => {
    if (fingers.current.delete(event.pointerId) && event.type !== 'pointerup') moved.current = true
  }
  return {
    zoom: {
      scale: view.scale,
      setScale: (scale: number) => update(current => moveImage(current, scale, initial, initial)),
      reset: () => update(initial),
    },
    stage: (image: ReactNode) => (
      <button
        className="library-image-view image-viewport"
        type="button"
        aria-label={t.t('common.close')}
        ref={mount}
        data-zoomed={view.scale > 1}
        onPointerDown={down}
        onPointerMove={move}
        onPointerUp={release}
        onPointerCancel={release}
        onLostPointerCapture={release}
        onClick={event => {
          if (!moved.current || event.detail === 0) close()
        }}
      >
        <span style={{ transform: 'translate(' + view.x + 'px,' + view.y + 'px) scale(' + view.scale + ')' }}>
          {image}
        </span>
      </button>
    ),
  }
}
