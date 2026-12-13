/**
 * The Star Map's colours, read from the theme. Theme tokens arrive as `color-mix()`/oklch strings that
 * no string parser turns into sRGB reliably, so each is painted into a 1×1 canvas and read back. The
 * palette is resolved once per theme change, never per frame.
 */

import { clamp } from './geometry'

export interface Rgb {
  readonly r: number
  readonly g: number
  readonly b: number
}

/** Lines and ring outlines per mode. Dark-mode lines are 0.24 (main c6ba4b229e lifted them from 0.12). */
export interface LineStyle {
  readonly lineAlpha: number
  readonly lineDash: number
  readonly lineDashed: boolean
  readonly lineWidth: number
  readonly ringDash: number
  readonly ringDashed: boolean
  readonly ringWidth: number
}

/** The band wash, its lit sliver, the ring outline (dark 0.06, c6ba4b229e) and the orb sheen. */
export interface RingStyle {
  readonly bandAlpha: number
  readonly lightSize: number
  readonly ringAlpha: number
  readonly sheen: number
}

export interface Palette {
  readonly dark: boolean
  readonly base: Rgb
  readonly bg: Rgb
  readonly primary: Rgb
  readonly bandInk: Rgb
  readonly skillInk: Rgb
  readonly memoryInk: Rgb
  readonly chipBg: string
  readonly inkInv: string
  readonly line: LineStyle
  readonly ring: RingStyle
}

export const WHITE: Rgb = { r: 255, g: 255, b: 255 }
const BLACK: Rgb = { r: 0, g: 0, b: 0 }

const LINES: Readonly<Record<'dark' | 'light', LineStyle>> = {
  dark: {
    lineAlpha: 0.24,
    lineDash: 1.5,
    lineDashed: true,
    lineWidth: 0.5,
    ringDash: 4,
    ringDashed: false,
    ringWidth: 1.5,
  },
  light: {
    lineAlpha: 0.18,
    lineDash: 1.5,
    lineDashed: true,
    lineWidth: 0.5,
    ringDash: 4,
    ringDashed: false,
    ringWidth: 2,
  },
}

const RINGS: Readonly<Record<'dark' | 'light', RingStyle>> = {
  dark: { bandAlpha: 0.01, lightSize: 0.64, ringAlpha: 0.06, sheen: 0.12 },
  light: { bandAlpha: 0.03, lightSize: 0.27, ringAlpha: 0.028, sheen: 0.1 },
}

const probes = new WeakMap<Document, CanvasRenderingContext2D | null>()

/** A CSS colour as sRGB bytes, rasterized by the document's own canvas. */
export const resolveRgb = (color: string, doc: Document = document): Rgb => {
  if (!probes.has(doc)) {
    const canvas = doc.createElement('canvas')
    canvas.width = 1
    canvas.height = 1
    probes.set(doc, canvas.getContext('2d', { willReadFrequently: true }))
  }
  const probe = probes.get(doc)
  if (!probe) return { r: 148, g: 163, b: 184 }
  probe.clearRect(0, 0, 1, 1)
  probe.fillStyle = '#888888'
  probe.fillStyle = color
  probe.fillRect(0, 0, 1, 1)
  const [r = 0, g = 0, b = 0] = probe.getImageData(0, 0, 1, 1).data
  return { r, g, b }
}

export const rgba = (c: Rgb, a: number): string => `rgba(${c.r},${c.g},${c.b},${a})`

export const mixRgb = (a: Rgb, b: Rgb, t: number): Rgb => {
  const p = clamp(t, 0, 1)
  return {
    r: Math.round(a.r + (b.r - a.r) * p),
    g: Math.round(a.g + (b.g - a.g) * p),
    b: Math.round(a.b + (b.b - a.b) * p),
  }
}

export const darken = (c: Rgb, amount: number): Rgb => mixRgb(c, BLACK, amount)

export const luminance = (c: Rgb): number => (0.2126 * c.r + 0.7152 * c.g + 0.114 * c.b) / 255

const toHsl = ({ r, g, b }: Rgb): readonly [number, number, number] => {
  const [rr, gg, bb] = [r / 255, g / 255, b / 255]
  const max = Math.max(rr, gg, bb)
  const min = Math.min(rr, gg, bb)
  const l = (max + min) / 2
  const d = max - min
  if (!d) return [0, 0, l]
  const s = l > 0.5 ? d / (2 - max - min) : d / (max + min)
  const h =
    max === rr ? (gg - bb) / d + (gg < bb ? 6 : 0) : max === gg ? (bb - rr) / d + 2 : (rr - gg) / d + 4
  return [h * 60, s, l]
}

const fromHsl = (h: number, s: number, l: number): Rgb => {
  const hue = ((h % 360) + 360) % 360
  const c = (1 - Math.abs(2 * l - 1)) * s
  const x = c * (1 - Math.abs(((hue / 60) % 2) - 1))
  const m = l - c / 2
  const sectors: readonly (readonly [number, number, number])[] = [
    [c, x, 0],
    [x, c, 0],
    [0, c, x],
    [0, x, c],
    [x, 0, c],
    [c, 0, x],
  ]
  const [r, g, b] = sectors[Math.floor(hue / 60)] ?? [c, 0, x]
  return { r: Math.round((r + m) * 255), g: Math.round((g + m) * 255), b: Math.round((b + m) * 255) }
}

/**
 * A memory's ink: the primary's hue turned 165°, kept vivid, then muted 45% toward the background so
 * memories read as their own colour without shouting.
 */
export const memoryInkFor = (primary: Rgb, bg: Rgb): Rgb => {
  const [h, s, l] = toHsl(primary)
  return mixRgb(fromHsl(h + 165, Math.max(s, 0.5), clamp(l, 0.5, 0.7)), bg, 0.45)
}

/** The background a canvas paints over (`--background`, else `--dt-background`). */
export const backgroundOf = (style: CSSStyleDeclaration, dark: boolean): string =>
  style.getPropertyValue('--background').trim() ||
  style.getPropertyValue('--dt-background').trim() ||
  (dark ? '#000' : '#fff')

/** The palette for a canvas whose `color` is the theme's foreground. */
export const paletteFor = (canvas: HTMLCanvasElement): Palette => {
  const style = getComputedStyle(canvas)
  const doc = canvas.ownerDocument
  const fg = resolveRgb(style.color, doc)
  const dark = luminance(fg) > 0.55
  const base = dark ? WHITE : BLACK
  const primary = resolveRgb(style.getPropertyValue('--theme-primary').trim() || style.color, doc)
  const bg = resolveRgb(backgroundOf(style, dark), doc)
  const mode = dark ? 'dark' : 'light'
  return {
    dark,
    base,
    bg,
    primary,
    // Bands take the primary's tint, so rings read alike in both modes.
    bandInk: mixRgb(primary, base, dark ? 0.3 : 0),
    skillInk: mixRgb(primary, base, dark ? 0.12 : 0.18),
    memoryInk: memoryInkFor(primary, bg),
    chipBg: dark ? 'rgba(0,0,0,0.72)' : 'rgba(255,255,255,0.85)',
    inkInv: dark ? 'rgba(0,0,0,1)' : 'rgba(255,255,255,1)',
    line: LINES[mode],
    ring: RINGS[mode],
  }
}
