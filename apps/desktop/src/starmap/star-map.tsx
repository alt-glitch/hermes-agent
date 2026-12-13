/**
 * The Star Map: a top-down, tilted disk of what the agent has learned, oldest at the core and newest
 * on the outer rings. This component owns the canvas, the pointer and the playback; `layout` places
 * the nodes and `paint` draws them.
 *
 * The static scene is painted into an offscreen layer and repainted only when something changed or an
 * ease is still moving; each frame (capped near 30 fps) blits it and draws the core's moving glyphs.
 * The loop sleeps while the window is hidden and keeps running without focus (main 9e8c1569b6).
 */

import type { WireClient } from '@hermes/wire'
import { type MouseEvent, type WheelEvent, useCallback, useEffect, useMemo, useRef, useState } from 'react'

import { useServices } from '../app/services'
import { createStore, type ReadStore } from '../core/store'
import { useStore } from '../core/react'
import { cardsById, neighbours, type StarGraph } from './graph'
import {
  clamp,
  fitViewport,
  nodeRadius,
  RING_OUTER,
  restingScale,
  segmentDistanceSq,
  TILT,
  type Viewport,
  ZOOM_MAX,
  ZOOM_MIN,
} from './geometry'
import { formatDate } from './labels'
import { type Layout, layOut, type PlacedNode } from './layout'
import { type MenuTarget, NodeMenu } from './node-menu'
import { clearFades, emptyFades, linkKey, paintCore, paintScene, type RingLabel } from './paint'
import { backgroundOf, luminance, memoryInkFor, type Palette, paletteFor, resolveRgb, rgba } from './palette'
import { doubleTaps, ease, ignoresSpace, isSmartZoom, SWEEP_MS, unease } from './playback'
import { decodeShareCode, encodeShareCode, ShareCodeError, type DecodedMap } from './share-code'
import { ShareControls } from './share-controls'
import { buildTimeAxis, dateAtReveal, type TimeAxis } from './time-axis'
import { Timeline } from './timeline'

const FRAME_MS = 1000 / 30

const revealText = (axis: TimeAxis, reveal: number): string => {
  const date = dateAtReveal(axis, reveal)
  return date !== null ? formatDate(date) : `${Math.round(reveal * axis.size)} / ${axis.size}`
}

const RevealLabel = ({ axis, reveal }: { readonly axis: TimeAxis; readonly reveal: ReadStore<number> }) => (
  <span className="tabular-nums text-foreground/75">{revealText(axis, useStore(reveal))}</span>
)

interface Drag {
  readonly id: string | null
  readonly ring: number | null
  readonly x: number
  readonly y: number
  readonly vp: Viewport
  moved: boolean
}

export const StarMap = ({
  graph,
  imported,
  client,
  onImport,
  onReset,
  onRemoving,
  onChanged,
}: {
  readonly graph: StarGraph
  /** The map shown came from a pasted code. */
  readonly imported: boolean
  readonly client: () => Promise<WireClient>
  readonly onImport: (map: DecodedMap) => void
  readonly onReset: () => void
  readonly onRemoving: (id: string) => () => void
  readonly onChanged: () => void
}) => {
  const { look } = useServices()
  const theme = useStore(look)
  const canvasRef = useRef<HTMLCanvasElement | null>(null)
  const wrapRef = useRef<HTMLDivElement | null>(null)
  const [size, setSize] = useState({ w: 0, h: 0 })
  const [selected, setSelected] = useState<string | null>(null)
  const [menu, setMenu] = useState<MenuTarget | null>(null)
  const [playing, setPlaying] = useState(false)
  const [ringStops, setRingStops] = useState<readonly number[]>([])
  const [memoryColor, setMemoryColor] = useState('var(--theme-secondary)')
  // The playhead feeds the canvas (ref), the timeline and the legend (store): playback re-renders nothing.
  const reveal = useMemo(() => createStore(1), [])

  const layout = useRef<Layout | null>(null)
  const view = useRef<Viewport>({ k: 1, x: 0, y: 0 })
  const sizeRef = useRef(size)
  const dpr = useRef(1)
  const fades = useRef(emptyFades())
  const ringLabels = useRef<readonly RingLabel[]>([])
  const palette = useRef<Palette | null>(null)
  const hover = useRef<{ node: string | null; link: string | null; ring: number | null }>({
    node: null,
    link: null,
    ring: null,
  })
  const selectedRing = useRef<number | null>(null)
  const selectedRef = useRef<string | null>(null)
  const revealRef = useRef(1)
  const snap = useRef(false)
  const dirty = useRef(true)
  const drag = useRef<Drag | null>(null)
  const tapped = useRef(doubleTaps())
  const wake = useRef<() => void>(() => {})
  // The playback camera fits the leading ring: it holds while a band fills, then eases out a step.
  const camera = useRef(RING_OUTER)

  const axis = useMemo(() => buildTimeAxis(graph, 72), [graph])
  const code = useMemo(() => encodeShareCode(graph), [graph])
  const cards = useMemo(() => cardsById(graph.memory), [graph.memory])
  const links = useMemo(() => neighbours(graph), [graph])
  const cardsRef = useRef(cards)
  const linksRef = useRef(links)

  const invalidate = useCallback(() => wake.current(), [])

  const setReveal = useCallback(
    (value: number) => {
      revealRef.current = clamp(value, 0, 1)
      reveal.set(revealRef.current)
      invalidate()
    },
    [invalidate, reveal],
  )

  const outermost = (): number => layout.current?.rings.at(-1)?.r ?? RING_OUTER

  /** The camera radius for a reveal: one ring past the leading shell, with a third of a band spare. */
  const targetRadius = useCallback((value: number): number => {
    const rings = layout.current?.rings ?? []
    if (!rings.length) return RING_OUTER
    const lead = rings.findIndex(r => r.ratio > value + 1e-3)
    const band = (rings[1]?.r ?? RING_OUTER) - (rings[0]?.r ?? 0)
    return (rings[lead === -1 ? rings.length - 1 : lead]?.r ?? RING_OUTER) + band * 0.35
  }, [])

  const fit = useCallback((radius: number) => {
    const { w, h } = sizeRef.current
    if (w > 0 && h > 0) view.current = fitViewport(w, h, radius)
  }, [])

  useEffect(() => {
    const el = wrapRef.current
    if (!el) return undefined
    const sync = () => setSize({ w: el.clientWidth, h: el.clientHeight })
    const observer = new ResizeObserver(sync)
    observer.observe(el)
    sync()
    return () => observer.disconnect()
  }, [])

  useEffect(() => {
    cardsRef.current = cards
    linksRef.current = links
    invalidate()
  }, [cards, links, invalidate])

  useEffect(() => {
    selectedRef.current = selected
    invalidate()
  }, [selected, invalidate])

  // A theme change re-reads the palette at the next frame, after the new tokens are applied.
  useEffect(() => {
    palette.current = null
    invalidate()
  }, [theme, invalidate])

  // The legend's memory swatch is the canvas's memory ink.
  useEffect(() => {
    const el = canvasRef.current ?? wrapRef.current
    if (!el) return
    const style = getComputedStyle(el)
    const primary = style.getPropertyValue('--theme-primary').trim()
    if (!primary) return
    const dark = luminance(resolveRgb(style.color, el.ownerDocument)) > 0.55
    setMemoryColor(
      rgba(
        memoryInkFor(
          resolveRgb(primary, el.ownerDocument),
          resolveRgb(backgroundOf(style, dark), el.ownerDocument),
        ),
        0.9,
      ),
    )
  }, [size, theme])

  // Canvas text does not reflow when a web font arrives: repaint once the core's face is ready.
  useEffect(() => {
    document.fonts?.load('1em "JetBrains Mono"').then(invalidate, () => undefined)
  }, [invalidate])

  // The backing store follows the box at the device's pixel ratio (at most 2).
  useEffect(() => {
    sizeRef.current = size
    dpr.current = Math.min(2, window.devicePixelRatio || 1)
    const canvas = canvasRef.current
    if (canvas && size.w > 0 && size.h > 0) {
      canvas.width = Math.round(size.w * dpr.current)
      canvas.height = Math.round(size.h * dpr.current)
      canvas.style.width = `${size.w}px`
      canvas.style.height = `${size.h}px`
    }
    invalidate()
  }, [size, invalidate])

  // A new graph (or size) lays the disk out again and frames the whole of it.
  useEffect(() => {
    if (size.w === 0 || size.h === 0) return undefined
    const placed = layOut(graph, invalidate)
    layout.current = placed
    // A ring's mark on the timeline sits where it appears: one band ahead (its inner neighbour's date).
    setRingStops(placed.rings.flatMap((r, i) => (r.label !== null ? [placed.rings[i - 1]?.ratio ?? 0] : [])))
    clearFades(fades.current)
    view.current = fitViewport(size.w, size.h, placed.rings.at(-1)?.r ?? RING_OUTER)
    if (selectedRef.current !== null && !placed.byId.has(selectedRef.current)) setSelected(null)
    invalidate()
    return () => {
      placed.simulation.stop()
      if (layout.current === placed) layout.current = null
    }
  }, [graph, size, invalidate])

  // A new graph opens fully built.
  useEffect(() => {
    camera.current = RING_OUTER
    snap.current = false
    setReveal(1)
    setPlaying(false)
  }, [graph, setReveal])

  // Playback: sweep 0 → 1 once, the camera easing out ring by ring; it ends when the camera settles.
  useEffect(() => {
    if (!playing) return undefined
    let frame = 0
    let start: number | null = null
    const step = (now: number) => {
      start ??= now - unease(revealRef.current) * SWEEP_MS
      const progress = Math.min(1, (now - start) / SWEEP_MS)
      const value = ease(progress)
      const target = targetRadius(value)
      camera.current += (target - camera.current) * 0.1
      fit(camera.current)
      setReveal(value)
      if (progress >= 1 && Math.abs(target - camera.current) < 0.5) {
        camera.current = target
        fit(target)
        setPlaying(false)
        return
      }
      frame = requestAnimationFrame(step)
    }
    frame = requestAnimationFrame(step)
    return () => cancelAnimationFrame(frame)
  }, [playing, fit, setReveal, targetRadius])

  const togglePlay = useCallback(() => {
    if (playing) {
      setPlaying(false)
      return
    }
    snap.current = false
    // Parked at the end: start over from an empty map.
    if (revealRef.current >= 1) {
      clearFades(fades.current)
      camera.current = targetRadius(0)
      fit(camera.current)
      setReveal(0)
    }
    setPlaying(true)
  }, [playing, fit, setReveal, targetRadius])

  const scrub = useCallback(
    (value: number) => {
      setPlaying(false)
      // Direct manipulation: the fades and the camera jump to the pointer.
      snap.current = true
      camera.current = targetRadius(clamp(value, 0, 1))
      fit(camera.current)
      setReveal(value)
    },
    [fit, setReveal, targetRadius],
  )

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const target = event.target instanceof Element ? event.target : null
      const active = document.activeElement instanceof HTMLElement ? document.activeElement : null
      if (
        ignoresSpace(
          { code: event.code, key: event.key, defaultPrevented: event.defaultPrevented, target },
          active,
        )
      )
        return
      event.preventDefault()
      togglePlay()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [togglePlay])

  // The paint loop.
  useEffect(() => {
    let frame = 0
    let last = 0
    let force = true
    let layer: HTMLCanvasElement | null = null
    const hidden = () => document.visibilityState === 'hidden'
    const schedule = () => {
      if (!hidden() && !frame) frame = requestAnimationFrame(tick)
    }
    const paint = () => {
      const canvas = canvasRef.current
      const ctx = canvas?.getContext('2d')
      const placed = layout.current
      if (!canvas || !ctx) return
      layer ??= canvas.ownerDocument.createElement('canvas')
      if (layer.width !== canvas.width || layer.height !== canvas.height) {
        layer.width = canvas.width
        layer.height = canvas.height
        dirty.current = true
      }
      const off = layer.getContext('2d')
      if (!off) return
      if (palette.current === null) {
        palette.current = paletteFor(canvas)
        dirty.current = true
      }
      const colours = palette.current
      const rings = placed?.rings ?? []
      const focus = selectedRef.current ?? hover.current.node
      if (dirty.current && placed) {
        const painted = paintScene({
          ctx: off,
          dpr: dpr.current,
          size: sizeRef.current,
          vp: view.current,
          palette: colours,
          nodes: placed.nodes,
          links: placed.links,
          byId: placed.byId,
          rings,
          neighbours: linksRef.current,
          cards: cardsRef.current,
          fades: fades.current,
          focusId: focus,
          hoverId: hover.current.node,
          hoverLink: hover.current.link,
          hoverRing: hover.current.ring,
          selectedRing: selectedRing.current,
          reveal: revealRef.current,
          snap: snap.current,
        })
        snap.current = false
        ringLabels.current = painted.ringLabels
        dirty.current = painted.animating
      }
      ctx.setTransform(1, 0, 0, 1, 0, 0)
      ctx.clearRect(0, 0, canvas.width, canvas.height)
      // Idle, the core's wash dims the busy centre over the scene; focused, the scene lifts above it
      // so the tooltip and lit lines are never covered.
      if (focus) {
        paintCore(ctx, dpr.current, colours, rings, view.current, performance.now())
        ctx.setTransform(1, 0, 0, 1, 0, 0)
        ctx.drawImage(layer, 0, 0)
      } else {
        ctx.drawImage(layer, 0, 0)
        paintCore(ctx, dpr.current, colours, rings, view.current, performance.now())
      }
    }
    const tick = (now: number) => {
      frame = 0
      if (!force && now - last < FRAME_MS) {
        schedule()
        return
      }
      force = false
      last = now
      paint()
      schedule()
    }
    wake.current = () => {
      dirty.current = true
      force = true
      schedule()
    }
    const onVisibility = () => {
      if (hidden()) {
        cancelAnimationFrame(frame)
        frame = 0
      } else wake.current()
    }
    document.addEventListener('visibilitychange', onVisibility)
    schedule()
    return () => {
      cancelAnimationFrame(frame)
      document.removeEventListener('visibilitychange', onVisibility)
      wake.current = () => {}
    }
  }, [])

  // Hit tests run in screen space, against glyphs at their resting size.
  const nodeAt = useCallback((x: number, y: number): PlacedNode | null => {
    const vp = view.current
    const scale = restingScale(sizeRef.current.w, sizeRef.current.h, layout.current?.rings.at(-1)?.r)
    let best: PlacedNode | null = null
    let bestD = Infinity
    for (const n of layout.current?.nodes ?? []) {
      const r = nodeRadius(n) * scale + 6
      const d = (n.x * vp.k + vp.x - x) ** 2 + (n.y * vp.k * TILT + vp.y - y) ** 2
      if (d < r * r && d < bestD) {
        bestD = d
        best = n
      }
    }
    return best
  }, [])

  const linkAt = (x: number, y: number): string | null => {
    const vp = view.current
    const placed = layout.current
    let best: string | null = null
    let bestD = 25
    for (const link of placed?.links ?? []) {
      const s = typeof link.source === 'object' ? link.source : placed?.byId.get(link.source)
      const t = typeof link.target === 'object' ? link.target : placed?.byId.get(link.target)
      if (!s || !t) continue
      const d = segmentDistanceSq(
        x,
        y,
        s.x * vp.k + vp.x,
        s.y * vp.k * TILT + vp.y,
        t.x * vp.k + vp.x,
        t.y * vp.k * TILT + vp.y,
      )
      if (d < bestD) {
        bestD = d
        best = linkKey(s, t)
      }
    }
    return best
  }

  const ringAt = (x: number, y: number): number | null =>
    ringLabels.current.find(r => x >= r.x && x <= r.x + r.w && y >= r.y && y <= r.y + r.h)?.ring ?? null

  const local = (event: MouseEvent): { x: number; y: number } => {
    const rect = canvasRef.current?.getBoundingClientRect()
    return { x: event.clientX - (rect?.left ?? 0), y: event.clientY - (rect?.top ?? 0) }
  }

  const resetView = () => {
    setPlaying(false)
    view.current = fitViewport(sizeRef.current.w, sizeRef.current.h, outermost())
    selectedRing.current = null
    setSelected(null)
    invalidate()
  }

  const down = (event: MouseEvent<HTMLCanvasElement>) => {
    if (event.button !== 0) return
    const { x, y } = local(event)
    const ring = ringAt(x, y)
    hover.current = { ...hover.current, ring: null }
    // Nodes do not drag: a press remembers what it hit, so a click selects it; any drag pans.
    drag.current = {
      id: ring === null ? (nodeAt(x, y)?.id ?? null) : null,
      ring,
      x: event.clientX,
      y: event.clientY,
      vp: view.current,
      moved: false,
    }
  }

  const move = (event: MouseEvent<HTMLCanvasElement>) => {
    const pressed = drag.current
    if (pressed === null) {
      const { x, y } = local(event)
      const ring = ringAt(x, y)
      const node = ring === null ? (nodeAt(x, y)?.id ?? null) : null
      const link = ring === null && node === null ? linkAt(x, y) : null
      const now = hover.current
      if (node !== now.node || ring !== now.ring || link !== now.link) {
        hover.current = { node, link, ring }
        invalidate()
      }
      return
    }
    const dx = event.clientX - pressed.x
    const dy = event.clientY - pressed.y
    if (Math.abs(dx) > 3 || Math.abs(dy) > 3) pressed.moved = true
    // Taking the camera ends an auto-fitted play-through.
    if (pressed.moved) setPlaying(false)
    view.current = { ...pressed.vp, x: pressed.vp.x + dx, y: pressed.vp.y + dy }
    invalidate()
  }

  const up = () => {
    const pressed = drag.current
    drag.current = null
    if (pressed === null || pressed.moved) return
    if (tapped.current(performance.now())) {
      resetView()
      return
    }
    // A date and a node toggle independently; a click on nothing clears both.
    if (pressed.ring !== null)
      selectedRing.current = selectedRing.current === pressed.ring ? null : pressed.ring
    else if (pressed.id !== null) setSelected(previous => (previous === pressed.id ? null : pressed.id))
    else {
      selectedRing.current = null
      setSelected(null)
    }
    invalidate()
  }

  const leave = () => {
    hover.current = { node: null, link: null, ring: null }
    invalidate()
    up()
  }

  const contextMenu = (event: MouseEvent<HTMLCanvasElement>) => {
    const { x, y } = local(event)
    const node = nodeAt(x, y)
    if (node === null) {
      setMenu(null)
      return
    }
    event.preventDefault()
    setSelected(node.id)
    setMenu({ id: node.id, kind: node.kind, label: node.label, x: event.clientX, y: event.clientY })
  }

  const wheel = (event: WheelEvent<HTMLCanvasElement>) => {
    const rect = canvasRef.current?.getBoundingClientRect()
    if (!rect) return
    if (isSmartZoom(event)) {
      resetView()
      return
    }
    setPlaying(false)
    const px = event.clientX - rect.left
    const py = event.clientY - rect.top
    const vp = view.current
    const k = clamp(vp.k * (event.deltaY > 0 ? 0.9 : 1.1), ZOOM_MIN, ZOOM_MAX)
    view.current = { k, x: px - ((px - vp.x) / vp.k) * k, y: py - ((py - vp.y) / vp.k) * k }
    invalidate()
  }

  const importCode = useCallback(
    (text: string): string | null => {
      try {
        onImport(decodeShareCode(text))
        return null
      } catch (error) {
        return error instanceof ShareCodeError ? error.message : 'Could not read that map code.'
      }
    },
    [onImport],
  )

  return (
    <div className="relative min-h-0 flex-1 overflow-hidden" ref={wrapRef}>
      <canvas
        className="block touch-none select-none text-foreground"
        onContextMenu={contextMenu}
        onDoubleClick={resetView}
        onMouseDown={down}
        onMouseLeave={leave}
        onMouseMove={move}
        onMouseUp={up}
        onWheel={wheel}
        ref={canvasRef}
      />
      <NodeMenu
        client={client}
        onChanged={onChanged}
        onClose={() => setMenu(null)}
        onRemoving={id => {
          setMenu(null)
          setSelected(null)
          return onRemoving(id)
        }}
        target={menu}
      />
      {/* Above the title bar's drag layer, so the scrubber takes the pointer. */}
      <div className="pointer-events-none absolute inset-x-0 top-6 z-20 flex justify-center px-12">
        <Timeline
          axis={axis}
          memoryColor={memoryColor}
          onScrub={scrub}
          onTogglePlay={togglePlay}
          playing={playing}
          reveal={reveal}
          ringStops={ringStops}
        />
      </div>
      <div className="pointer-events-auto absolute bottom-2 right-2 z-20 [-webkit-app-region:no-drag]">
        <ShareControls code={code} imported={imported} onImport={importCode} onReset={onReset} />
      </div>
      <div className="pointer-events-none absolute bottom-2 left-2 flex flex-col gap-1 text-[0.62rem] text-muted-foreground">
        <span className="flex items-center gap-1.5">
          <span className="inline-block size-2 rounded-full bg-[var(--theme-primary)]/80" /> skill
        </span>
        <span className="flex items-center gap-1.5">
          <span className="inline-block size-2 rotate-45" style={{ backgroundColor: memoryColor }} /> memory
        </span>
        <span className="text-[0.58rem] text-muted-foreground/65">core = oldest · outer = newer</span>
        <RevealLabel axis={axis} reveal={reveal} />
      </div>
    </div>
  )
}
