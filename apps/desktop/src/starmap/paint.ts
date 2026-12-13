/**
 * Painting the Star Map. `paintScene` draws everything that only changes when an input does (bands,
 * ring outlines, links, glyphs, dates, the focused node's tooltip and its neighbours' labels) and eases
 * each element's opacity and birth toward its target, one step per frame; it reports whether any ease
 * is still moving. `paintCore` draws the one layer that always moves: the glyph field in the empty core.
 */

import type { StarCard } from './graph'
import {
  clamp,
  NODE_SHAPE,
  nodeRadius,
  RING_INNER,
  recencyInk,
  restingScale,
  shapePath,
  TILT,
  type Viewport,
} from './geometry'
import { countLabel, ellipsize, metaBadges, wrapText } from './labels'
import type { PlacedLink, PlacedNode, Ring } from './layout'
import { darken, luminance, mixRgb, type Palette, type Rgb, rgba, WHITE } from './palette'

/** Eased values per element, kept between frames. `appear` is birth progress (position grows out). */
export interface Fades {
  readonly appear: Map<string, number>
  readonly labels: Map<string, number>
  readonly links: Map<string, number>
  readonly nodes: Map<string, number>
  readonly rings: Map<string, number>
}

export const emptyFades = (): Fades => ({
  appear: new Map(),
  labels: new Map(),
  links: new Map(),
  nodes: new Map(),
  rings: new Map(),
})

/** Drop every ease, so the next frame lands on its targets. */
export const clearFades = (fades: Fades): void => {
  for (const bucket of [fades.appear, fades.labels, fades.links, fades.nodes, fades.rings]) bucket.clear()
}

export interface Rect {
  readonly x: number
  readonly y: number
  readonly w: number
  readonly h: number
}

/** A ring date's hit box, for hovering and selecting it. */
export interface RingLabel extends Rect {
  readonly ring: number
}

export interface Scene {
  readonly ctx: CanvasRenderingContext2D
  readonly dpr: number
  readonly size: { readonly w: number; readonly h: number }
  readonly vp: Viewport
  readonly palette: Palette
  readonly nodes: readonly PlacedNode[]
  readonly links: readonly PlacedLink[]
  readonly byId: ReadonlyMap<string, PlacedNode>
  readonly rings: readonly Ring[]
  readonly neighbours: ReadonlyMap<string, ReadonlySet<string>>
  readonly cards: ReadonlyMap<string, StarCard>
  readonly fades: Fades
  /** The selected node, else the hovered one. */
  readonly focusId: string | null
  readonly hoverId: string | null
  readonly hoverLink: string | null
  readonly hoverRing: number | null
  readonly selectedRing: number | null
  /** The playhead: only what has been reached shows. 1 is the whole map. */
  readonly reveal: number
  /** A scrub jumps every ease to its target this frame. */
  readonly snap: boolean
}

export interface Painted {
  readonly animating: boolean
  readonly ringLabels: readonly RingLabel[]
}

interface Rates {
  readonly up: number
  readonly down: number
}

const DEFAULT_RATES: Rates = { up: 0.22, down: 0.32 }
/** Births ease slower than focus: rings grandly in the back, stars quicker up front. */
const RING_BIRTH: Rates = { up: 0.032, down: 0.055 }
const NODE_BIRTH: Rates = { up: 0.075, down: 0.11 }
/** Flat wash on a lit date's band; the selected ring's outline is twice it. */
const LIT_BAND_ALPHA = 0.04
/** The orb body darkens so a bright primary keeps its sheen; a near-white ink gets a near-white core. */
const ORB_DARKEN = 0.3
const WHITEISH_SHEEN = 0.95
/** How deep toward the core a newborn star launches before it drops onto its ring. */
const WARP_FROM = 0.32

const smoothstep = (t: number): number => {
  const u = clamp(t, 0, 1)
  return u * u * (3 - 2 * u)
}

/** Fast out, hard brake: a star dropping out of warp. */
const warp = (t: number): number => {
  const u = clamp(t, 0, 1)
  return u >= 1 ? 1 : 1 - 2 ** (-9 * u)
}

// A lit orb looks the same at every size, so each look is drawn once at a reference radius and scaled.
const SPRITE_R = 96
const sprites = new Map<string, HTMLCanvasElement>()

const orb = (doc: Document, ink: Rgb, sheen: number, bodyDarken: number): HTMLCanvasElement => {
  const key = `${ink.r},${ink.g},${ink.b}|${sheen}|${bodyDarken}`
  const cached = sprites.get(key)
  if (cached) return cached
  const pad = Math.ceil(SPRITE_R * 0.15) + 1
  const centre = SPRITE_R + pad
  const canvas = doc.createElement('canvas')
  canvas.width = centre * 2
  canvas.height = centre * 2
  const g = canvas.getContext('2d')
  if (g) {
    const max = Math.max(ink.r, ink.g, ink.b)
    const sat = max ? (max - Math.min(ink.r, ink.g, ink.b)) / max : 0
    const whiteness = clamp((luminance(ink) - 0.7) / 0.3, 0, 1) * (1 - sat)
    const strength = sheen + (WHITEISH_SHEEN - sheen) * whiteness
    const hot = mixRgb(ink, WHITE, 0.7 * strength)
    const body = darken(ink, bodyDarken * (1 - whiteness))
    const grad = g.createRadialGradient(
      centre - SPRITE_R * 0.35,
      centre - SPRITE_R * 0.4,
      SPRITE_R * 0.05,
      centre,
      centre,
      SPRITE_R * 1.15,
    )
    grad.addColorStop(0, rgba(hot, 1))
    grad.addColorStop(0.5, rgba(body, 1))
    grad.addColorStop(1, rgba(body, 0.85))
    g.fillStyle = grad
    g.beginPath()
    g.arc(centre, centre, SPRITE_R, 0, Math.PI * 2)
    g.fill()
  }
  sprites.set(key, canvas)
  return canvas
}

const overlaps = (a: Rect, b: Rect): boolean =>
  a.x < b.x + b.w && a.x + a.w > b.x && a.y < b.y + b.h && a.y + a.h > b.y

const endpoint = (end: PlacedNode | string, byId: ReadonlyMap<string, PlacedNode>): PlacedNode | undefined =>
  typeof end === 'object' ? end : byId.get(end)

export const linkKey = (s: PlacedNode, t: PlacedNode): string => `${s.id}->${t.id}`

export const paintScene = (scene: Scene): Painted => {
  const { ctx, dpr, size, vp, palette, nodes, links, byId, rings, neighbours, cards, fades } = scene
  const { focusId, hoverId, hoverLink, hoverRing, selectedRing, reveal, snap } = scene
  const { w, h } = size
  const { base, bg, bandInk, chipBg, dark, inkInv, memoryInk, skillInk, line, ring: ringStyle } = palette
  let animating = false
  const ringLabels: RingLabel[] = []

  const reached = (rec: number): boolean => rec <= reveal + 1e-3
  // Recency for styling is relative to the newest revealed node (the present), so a lone frontier node
  // reads fresh even with empty time between it and the playhead.
  const frontier = nodes.reduce((most, n) => (reached(n.rec) && n.rec > most ? n.rec : most), 0)
  const age = (rec: number): number => (frontier > 0 ? clamp(rec / frontier, 0, 1) : 1)

  /** Ease `bucket[key]` toward `target`; a rise on highlight (`snapUp`) and a scrub land at once. */
  const ease = (
    bucket: Map<string, number>,
    key: string,
    target: number,
    snapUp = false,
    rates = DEFAULT_RATES,
  ) => {
    const goal = clamp(target, 0, 1)
    const previous = bucket.get(key)
    if (snap || previous === undefined || (snapUp && goal > previous)) {
      bucket.set(key, goal)
      return goal
    }
    const next = previous + (goal - previous) * (goal > previous ? rates.up : rates.down)
    if (Math.abs(next - goal) < 0.01) {
      bucket.set(key, goal)
      return goal
    }
    animating = true
    bucket.set(key, next)
    return next
  }

  const ink = (a: number): string => rgba(base, a)
  const sx = (wx: number): number => wx * vp.k + vp.x
  const sy = (wy: number): number => wy * vp.k * TILT + vp.y
  const scale = restingScale(w, h, rings.at(-1)?.r)
  const around = focusId ? (neighbours.get(focusId) ?? new Set<string>()) : null
  const chosen = selectedRing !== null ? (rings[selectedRing] ?? null) : null
  // A selected ring owns the band it caps: from the ring inside it to itself.
  const bandLo = chosen && selectedRing !== null ? (rings[selectedRing - 1]?.ratio ?? 0) - 1e-3 : 0
  const bandHi = chosen ? chosen.ratio + 1e-3 : 1

  ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
  ctx.clearRect(0, 0, w, h)
  ctx.globalAlpha = 1
  ctx.setTransform(vp.k * dpr, 0, 0, vp.k * TILT * dpr, vp.x * dpr, vp.y * dpr)

  const litRing = hoverRing ?? selectedRing
  // A ring is laid one band ahead of the playhead, so a band's date line shows before any star in it;
  // the first shell still waits for the playback to start, so a replay opens empty.
  const ringLaid = (i: number): boolean => {
    const threshold = rings[i - 1]?.ratio ?? 0
    return i === 0 || (threshold <= 0 ? reveal > 1e-3 : reveal + 1e-3 >= threshold)
  }
  const ringBirth = rings.map((_, i) =>
    smoothstep(ease(fades.appear, `ring:${i}`, ringLaid(i) ? 1 : 0, false, RING_BIRTH)),
  )
  // A ring growing in expands from the ring inside it; one fading out collapses into the core.
  const ringR = rings.map((r, i) => {
    const from = ringLaid(i) ? (rings[i - 1]?.r ?? r.r) : RING_INNER
    return from + (r.r - from) * (ringBirth[i] ?? 1)
  })
  // Near full through most of the travel, fading only at its end, so the movement shows.
  const ringShown = ringBirth.map(b => clamp(b / 0.55, 0, 1))

  if (ringStyle.bandAlpha > 0 || litRing !== null) {
    for (let i = 0; i < rings.length - 1; i += 1) {
      const lit = litRing !== null && i + 1 === litRing
      if ((!lit && ringStyle.bandAlpha <= 0) || (ringBirth[i + 1] ?? 1) <= 0.01) continue
      const inner = ringR[i] ?? 0
      const outer = ringR[i + 1] ?? 0
      if (lit) ctx.fillStyle = rgba(bandInk, LIT_BAND_ALPHA)
      else {
        const grad = ctx.createRadialGradient(0, 0, inner, 0, 0, outer)
        if (dark) {
          // Light catching each band's raised outer rim.
          grad.addColorStop(0, rgba(bandInk, 0))
          grad.addColorStop(clamp(1 - ringStyle.lightSize, 0.01, 0.99), rgba(bandInk, 0))
          grad.addColorStop(1, rgba(bandInk, ringStyle.bandAlpha))
        } else {
          // A darker wash on the inner edge: each shell recedes toward the core.
          grad.addColorStop(0, rgba(bandInk, ringStyle.bandAlpha))
          grad.addColorStop(clamp(ringStyle.lightSize, 0.01, 0.99), rgba(bandInk, 0))
          grad.addColorStop(1, rgba(bandInk, 0))
        }
        ctx.fillStyle = grad
      }
      ctx.beginPath()
      ctx.arc(0, 0, outer, 0, Math.PI * 2)
      ctx.arc(0, 0, inner, 0, Math.PI * 2, true)
      ctx.fill()
    }
  }

  ctx.lineWidth = line.ringWidth / vp.k
  ctx.setLineDash(line.ringDashed ? [line.ringDash / vp.k, line.ringDash / vp.k] : [])
  rings.forEach((r, i) => {
    const emphasized = selectedRing !== null && (i === selectedRing || i === selectedRing - 1)
    // The core outline fades in from the playback's start, so the orb begins unenclosed.
    const coreFade = i === 0 ? clamp(reveal / 0.08, 0, 1) : 1
    const alpha =
      ease(fades.rings, String(i), emphasized ? LIT_BAND_ALPHA * 2 : ringStyle.ringAlpha, emphasized) *
      (ringShown[i] ?? 1) *
      coreFade
    if (alpha < 0.004) return
    ctx.strokeStyle = ink(alpha)
    ctx.beginPath()
    ctx.arc(0, 0, ringR[i] ?? r.r, 0, Math.PI * 2)
    ctx.stroke()
  })
  ctx.setLineDash([])

  ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
  // A focused node's links stop at its selection ring.
  const focused = focusId ? (byId.get(focusId) ?? null) : null
  const focusRing = focused ? nodeRadius(focused) * scale + 4 : 0
  for (const link of links) {
    const s = endpoint(link.source, byId)
    const t = endpoint(link.target, byId)
    if (!s || !t) continue
    // A link exists once both its ends have ignited.
    const revealed = reached(s.rec) && reached(t.rec)
    const lit =
      revealed &&
      !!focusId &&
      (s.id === focusId || t.id === focusId || (!!around && around.has(s.id) && around.has(t.id)))
    let [x1, y1, x2, y2] = [sx(s.x), sy(s.y), sx(t.x), sy(t.y)]
    if (s.id === focusId) {
      const d = Math.hypot(x2 - x1, y2 - y1) || 1
      x1 += ((x2 - x1) / d) * focusRing
      y1 += ((y2 - y1) / d) * focusRing
    }
    if (t.id === focusId) {
      const d = Math.hypot(x1 - x2, y1 - y2) || 1
      x2 += ((x1 - x2) / d) * focusRing
      y2 += ((y1 - y2) / d) * focusRing
    }
    const key = linkKey(s, t)
    const ambient = recencyInk(age((s.rec + t.rec) / 2)) * line.lineAlpha
    const target = !revealed
      ? 0
      : lit
        ? 1
        : key === hoverLink
          ? clamp(ambient * 2, 0, 0.7)
          : focusId || chosen
            ? 0.025
            : ambient
    const alpha = ease(fades.links, key, target, lit)
    if (alpha < 0.004) continue
    ctx.strokeStyle = ink(alpha)
    ctx.setLineDash(lit || !line.lineDashed ? [] : [line.lineDash, line.lineDash])
    ctx.lineWidth = lit ? 1.5 : line.lineWidth
    ctx.beginPath()
    ctx.moveTo(x1, y1)
    ctx.lineTo(x2, y2)
    ctx.stroke()
  }
  ctx.setLineDash([])

  // Which rings hold a revealed node: a ring's date shows only once it has content.
  const peopled = new Set<number>()
  const doc = ctx.canvas.ownerDocument
  for (const n of nodes) {
    // A node waits for the ring capping its band to grow in before it ignites.
    const revealed = reached(n.rec) && (ringBirth[n.ring] ?? 1) >= 0.5
    if (revealed) peopled.add(n.ring)
    const isFocus = revealed && n.id === focusId
    const high = isFocus || (revealed && !!around && around.has(n.id))
    const inBand = !!chosen && n.rec >= bandLo && n.rec < bandHi
    const nodeAge = age(n.rec)
    const r = nodeRadius(n) * scale * (high || inBand ? 1 : 0.34 + Math.min(1, nodeAge / 0.4) * 0.66)
    const baseAlpha = high
      ? 1
      : chosen
        ? inBand
          ? focusId
            ? 0.55
            : 1
          : 0.16
        : focusId
          ? 0.16
          : recencyInk(nodeAge)
    const alpha = ease(fades.nodes, n.id, revealed ? baseAlpha : 0, high || inBand)
    const born = ease(fades.appear, n.id, revealed ? 1 : 0, high || inBand, NODE_BIRTH)
    const shown = alpha * smoothstep(born)
    if (shown < 0.004) continue
    const lift = WARP_FROM + (1 - WARP_FROM) * warp(born)
    const x = sx(n.x * lift)
    const y = sy(n.y * lift)
    ctx.globalAlpha = shown
    const glyphInk = high ? base : n.kind === 'memory' ? memoryInk : skillInk
    const shape = NODE_SHAPE[n.kind]
    if (shape === 'circle') {
      const sprite = orb(doc, glyphInk, ringStyle.sheen, high ? 0 : ORB_DARKEN)
      const drawn = sprite.width * (r / SPRITE_R)
      ctx.drawImage(sprite, x - drawn / 2, y - drawn / 2, drawn, drawn)
    } else {
      shapePath(ctx, shape, x, y, r)
      ctx.fillStyle = rgba(glyphInk, 1)
      ctx.fill()
    }
    if (isFocus) {
      ctx.globalAlpha = 1
      ctx.strokeStyle = rgba(glyphInk, 1)
      ctx.lineWidth = 1.4
      shapePath(ctx, shape, x, y, r + 4)
      ctx.stroke()
    }
  }
  ctx.globalAlpha = 1
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0)

  // Ring dates along the top of each ellipse, thinned so none lands within 15px of the last drawn.
  ctx.font = '10px ui-sans-serif, system-ui, sans-serif'
  ctx.textAlign = 'center'
  let lastY = Number.POSITIVE_INFINITY
  rings.forEach((r, i) => {
    if (!r.label || !peopled.has(i)) return
    const x = sx(0)
    const y = sy(-(ringR[i] ?? r.r))
    if (y < 8 || y > h - 8 || lastY - y < 15) return
    lastY = y
    const boxW = ctx.measureText(r.label).width + 6
    const isThis = selectedRing === i || hoverRing === i
    const dimmed = (focusId !== null || selectedRing !== null) && !isThis
    const alpha = ease(fades.labels, String(i), dimmed ? 0.33 : 1, isThis) * (ringShown[i] ?? 1)
    if (alpha < 0.01) return
    ctx.globalAlpha = alpha
    ctx.fillStyle = rgba(bg, 1)
    ctx.fillRect(x - boxW / 2, y - 6, boxW, 13)
    ctx.fillStyle = ink(isThis ? 1 : 0.2)
    ctx.fillText(r.label, x, y + 3)
    ctx.globalAlpha = 1
    ringLabels.push({ ring: i, x: x - boxW / 2 - 3, y: y - 10, w: boxW + 6, h: 18 })
  })

  // The focused node's tooltip, measured first so the neighbours' labels route around it.
  const tip = focused && reached(focused.rec) ? focused : null
  let tipRect: Rect | null = null
  if (tip) {
    const PADX = 6
    const PADY = 4
    const BADGE_H = 14
    const ROW_GAP = 3
    const LINE_H = 16
    const GAP = 8
    const sans = '9px ui-sans-serif, system-ui, sans-serif'
    const mono = '9px ui-monospace, SFMono-Regular, Menlo, monospace'
    const titleFont = '600 11px ui-sans-serif, system-ui, sans-serif'
    // The date stays sans; the other tags are monospace.
    const badgeFont = (i: number): string => (i === 0 ? sans : mono)
    const badges = metaBadges(tip)
    const uses = countLabel(tip)
    const title =
      tip.kind === 'memory' ? cards.get(tip.id)?.body.split('\n')[0]?.trim() || tip.label : tip.label
    const widths = badges.map((badge, i) => {
      ctx.font = badgeFont(i)
      return ctx.measureText(badge).width
    })
    ctx.font = mono
    const usesW = uses ? ctx.measureText(uses).width : 0
    const metaW =
      widths.reduce((a, b) => a + b, 0) + GAP * Math.max(0, badges.length - 1) + (uses ? GAP + usesW : 0)
    ctx.font = titleFont
    const lines = wrapText(ctx, title, Math.min(380, w - 16) - PADX * 2)
    const titleW = Math.max(0, ...lines.map(l => ctx.measureText(l).width)) + PADX * 2
    const titleH = lines.length * LINE_H + PADY * 2
    const totalW = Math.max(metaW, titleW)
    const totalH = BADGE_H + ROW_GAP + titleH
    const bx = clamp(sx(tip.x) - totalW / 2, 4, Math.max(4, w - totalW - 4))
    const by = clamp(sy(tip.y) - (nodeRadius(tip) * scale + 8) - totalH, 4, Math.max(4, h - totalH - 4))
    tipRect = { x: bx, y: by, w: totalW, h: totalH }
    ctx.textAlign = 'left'
    ctx.textBaseline = 'middle'
    ctx.fillStyle = ink(0.7)
    let cx = bx
    badges.forEach((badge, i) => {
      ctx.font = badgeFont(i)
      ctx.fillText(badge, cx, by + BADGE_H / 2)
      cx += (widths[i] ?? 0) + GAP
    })
    if (uses) {
      ctx.font = mono
      ctx.fillStyle = ink(0.5)
      ctx.fillText(uses, cx, by + BADGE_H / 2)
    }
    // The title inverted, so the tooltip stands out.
    const ty = by + BADGE_H + ROW_GAP
    ctx.fillStyle = ink(1)
    ctx.fillRect(bx, ty, titleW, titleH)
    ctx.font = titleFont
    ctx.fillStyle = inkInv
    lines.forEach((text, i) => ctx.fillText(text, bx + PADX, ty + PADY + LINE_H * i + LINE_H / 2))
    ctx.textBaseline = 'alphabetic'
  }

  // The neighbours' names: above each node if clear, else fanned out, else left out.
  ctx.font = '11px ui-sans-serif, system-ui, sans-serif'
  ctx.textAlign = 'center'
  const MARGIN = 6
  const LABEL_H = 15
  const placed: Rect[] = [...ringLabels, ...(tipRect ? [tipRect] : [])]
  for (const id of around ?? []) {
    if (id === hoverId) continue
    const n = byId.get(id)
    if (!n || !reached(n.rec)) continue
    const text = ellipsize(ctx, n.label, Math.min(180, w * 0.32))
    const bw = ctx.measureText(text).width + 8
    const x = clamp(sx(n.x) - bw / 2, MARGIN, Math.max(MARGIN, w - bw - MARGIN))
    const top = sy(n.y) - (nodeRadius(n) * scale + 7) - LABEL_H + 4
    const fit = (v: number): number => clamp(v, MARGIN, Math.max(MARGIN, h - LABEL_H - MARGIN))
    let y: number | null = null
    for (let k = 0; k <= 7 && y === null; k += 1) {
      for (const dy of k === 0 ? [0] : [-k * (LABEL_H + 3), k * (LABEL_H + 3)]) {
        const box = { x, y: fit(top + dy), w: bw, h: LABEL_H }
        if (!placed.some(p => overlaps(box, p))) {
          y = box.y
          break
        }
      }
    }
    if (y === null) continue
    placed.push({ x, y, w: bw, h: LABEL_H })
    ctx.fillStyle = chipBg
    ctx.fillRect(x, y, bw, LABEL_H)
    ctx.fillStyle = ink(0.85)
    ctx.fillText(text, x + bw / 2, y + 11)
  }

  return { animating, ringLabels }
}

/** Katakana with a few digits and symbols: a field that reads as decoding. */
const GLYPHS = 'ﾊﾋﾌﾍﾎﾏﾐﾑﾒﾓﾔﾕﾖﾗﾘﾙﾚﾜﾝｦｱｳｴｵｶｷｹｺｻｼｽｾﾀﾁﾂﾃﾅﾆﾇﾈ0123456789:.=*+<>Ξ╳'
/** About this many glyph cells from the core's centre to its rim; glyphs stay within 5–13px. */
const CORE_CELLS = 6
const CELL_MIN = 5
const CELL_MAX = 13

/**
 * The empty core: a field of drifting glyphs on the tilted plane, clipped to the core's ellipse, rows
 * sliding left or right at their own speeds, a travelling glow rippling across. Decorative only: the
 * glyphs come from a seeded sequence, never from the user's data. `now` is milliseconds.
 */
export const paintCore = (
  ctx: CanvasRenderingContext2D,
  dpr: number,
  palette: Palette,
  rings: readonly Ring[],
  vp: Viewport,
  now: number,
): void => {
  const { bg, dark, primary } = palette
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
  const cx = vp.x
  const cy = vp.y
  const rx = (rings[0]?.r ?? RING_INNER) * vp.k * 1.25
  if (rx <= 0) return
  // A background wash dims whatever crowds the centre behind the orb; over empty ground it is invisible.
  const washR = rx * 1.15
  ctx.save()
  ctx.translate(cx, cy)
  ctx.scale(1, TILT)
  const wash = ctx.createRadialGradient(0, 0, 0, 0, 0, washR)
  wash.addColorStop(0, rgba(bg, dark ? 0.9 : 0.93))
  wash.addColorStop(0.62, rgba(bg, dark ? 0.84 : 0.88))
  wash.addColorStop(1, rgba(bg, 0))
  ctx.fillStyle = wash
  ctx.beginPath()
  ctx.arc(0, 0, washR, 0, Math.PI * 2)
  ctx.fill()
  ctx.restore()

  const cell = clamp(rx / CORE_CELLS, CELL_MIN, CELL_MAX)
  const ry = rx * TILT
  const half = Math.max(3, Math.round(rx / cell))
  const seconds = now / 1000
  ctx.save()
  ctx.font = `${cell}px "JetBrains Mono", "Hiragino Sans", "Noto Sans JP", ui-monospace, monospace`
  ctx.textAlign = 'center'
  ctx.textBaseline = 'middle'
  for (let row = -half; row <= half; row += 1) {
    const rowSeed = (row * 19349663) >>> 0 || 1
    // Each glyph belongs to its slot, and the row scrolls: characters slide rather than flicker.
    const scroll = seconds * (8 + (rowSeed % 16)) * (rowSeed & 1 ? 1 : -1)
    const ny = (row * cell) / ry
    const latitude = 1 - 0.5 * Math.min(1, Math.abs(ny))
    const first = Math.floor((-rx - scroll) / cell) - 1
    const last = Math.ceil((rx - scroll) / cell) + 1
    for (let slot = first; slot <= last; slot += 1) {
      const dx = slot * cell + scroll
      const nx = dx / rx
      const d2 = nx * nx + ny * ny
      if (d2 > 1) continue
      const seed = (rowSeed ^ ((slot >>> 0) * 73856093)) >>> 0
      const glyph = GLYPHS[seed % GLYPHS.length] ?? '0'
      const edge = clamp((1 - Math.sqrt(d2)) / 0.4, 0, 1)
      const flicker = 0.7 + 0.3 * (((seed >>> 5) % 100) / 100)
      const phase = (seed & 7) * 0.35
      const glow = Math.sin(nx * 4.5 + seconds * 1.3 + phase) * Math.sin(ny * 4.5 - seconds * 0.9 + phase)
      const pop = 1 + clamp((glow - 0.25) / 0.75, 0, 1) * 2.6
      const alpha = clamp((dark ? 0.22 : 0.3) * edge * flicker * latitude * pop, 0, 0.9)
      if (alpha < 0.02) continue
      ctx.fillStyle = rgba(primary, alpha)
      ctx.fillText(glyph, cx + dx, cy + row * cell)
    }
  }
  ctx.restore()
  ctx.globalAlpha = 1
}
