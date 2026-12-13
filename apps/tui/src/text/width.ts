/**
 * How many terminal cells text takes, measured as the renderer draws it. Text is cut into grapheme clusters
 * (what a user sees as one character); each cluster's cells come from OpenTUI's own measure under the
 * renderer's width method: `unicode` when the terminal says it joins clusters (mode 2027: a ZWJ emoji is 2
 * cells), `wcwidth` when it does not (each code point counted: 🏳️‍🌈 is 3). Layout that disagreed with the
 * renderer pushed a row's right column off the screen.
 */

/** How OpenTUI measures: `unicode` joins clusters, `wcwidth` counts code points (its `WidthMethod`). */
export type WidthMethod = 'wcwidth' | 'unicode' | 'unicode-wide'
/** The cells one cluster takes under a width method: the renderer's own measure, given by the entry point. */
export type Measure = (cluster: string, method: WidthMethod) => number

const segmenter = new Intl.Segmenter('en', { granularity: 'grapheme' })

export function graphemes(text: string): string[] {
  if (isAscii(text)) return text.split('')
  return Array.from(segmenter.segment(text), s => s.segment)
}

function isAscii(text: string): boolean {
  for (let i = 0; i < text.length; i++) if (text.charCodeAt(i) > 0x7e) return false
  return true
}

const CONTROL = /^\p{Cc}$/u
const cache = new Map<string, number>()
let method: WidthMethod = 'unicode'
let measure: Measure | null = null

/** Measure clusters with *m* from now on (`main.ts`: OpenTUI's `measureEditText`). Every entry point sets it. */
export function measureWith(m: Measure): void {
  measure = m
  cache.clear()
}

/**
 * Measure from now on as a renderer with *next* draws (its `widthMethod`, known once the terminal answered
 * its capability queries). True when it changed: whatever was laid out before must be laid out again.
 */
export function useWidthMethod(next: WidthMethod): boolean {
  if (next === method) return false
  method = next
  cache.clear()
  return true
}

/** The width method text is measured with (part of every layout cache key). */
export function widthMethod(): WidthMethod {
  return method
}

/** Cells one grapheme cluster takes. A control character takes none (it is never drawn: `sanitize`). */
export function clusterWidth(cluster: string): number {
  const code = cluster.charCodeAt(0)
  if (cluster.length === 1 && code >= 0x20 && code < 0x7f) return 1
  const known = cache.get(cluster)
  if (known !== undefined) return known
  if (measure === null) throw new Error('text/width: no measure (an entry point calls measureWith first)')
  const width = CONTROL.test(cluster) ? 0 : measure(cluster, method)
  if (cache.size < 10_000) cache.set(cluster, width)
  return width
}

export function textWidth(text: string): number {
  let width = 0
  if (isAscii(text)) {
    for (let i = 0; i < text.length; i++) if (text.charCodeAt(i) >= 0x20) width += 1
    return width
  }
  for (const cluster of graphemes(text)) width += clusterWidth(cluster)
  return width
}

/** The longest prefix of `text` that fits in `cells`, and its width. Never splits a cluster. */
export function fit(text: string, cells: number): { text: string; width: number } {
  let out = ''
  let width = 0
  for (const cluster of graphemes(text)) {
    const w = clusterWidth(cluster)
    if (width + w > cells) break
    out += cluster
    width += w
  }
  return { text: out, width }
}

/** `text` cut to `cells`, ending in `…` when it did not fit. */
export function truncate(text: string, cells: number): string {
  if (textWidth(text) <= cells) return text
  if (cells <= 0) return ''
  return `${fit(text, cells - 1).text}…`
}

/** `text` cut from the left to `cells`, starting with `…` when it did not fit. */
export function truncateStart(text: string, cells: number): string {
  if (textWidth(text) <= cells) return text
  if (cells <= 0) return ''
  const clusters = graphemes(text)
  let out = ''
  let width = 0
  for (let i = clusters.length - 1; i >= 0; i--) {
    const cluster = clusters[i] ?? ''
    const w = clusterWidth(cluster)
    if (width + w > cells - 1) break
    out = cluster + out
    width += w
  }
  return `…${out}`
}

export function padEnd(text: string, cells: number): string {
  const width = textWidth(text)
  return width >= cells ? text : text + ' '.repeat(cells - width)
}
