/**
 * How many terminal cells text takes. Text is cut into grapheme clusters (what a user sees as one
 * character), and a cluster is 0, 1 or 2 cells wide, as Unicode 11 terminals (xterm.js with its
 * unicode11 addon, VTE, kitty) draw it: East Asian wide and fullwidth characters and emoji
 * presentation take 2; combining marks, format characters and controls take 0.
 */

const segmenter = new Intl.Segmenter('en', { granularity: 'grapheme' })

export function graphemes(text: string): string[] {
  if (isAscii(text)) return text.split('')
  return Array.from(segmenter.segment(text), s => s.segment)
}

function isAscii(text: string): boolean {
  for (let i = 0; i < text.length; i++) if (text.charCodeAt(i) > 0x7e) return false
  return true
}

/** Code point ranges two cells wide (East Asian Wide/Fullwidth, Unicode 11). */
const WIDE: readonly (readonly [number, number])[] = [
  [0x1100, 0x115f],
  [0x231a, 0x231b],
  [0x2329, 0x232a],
  [0x23e9, 0x23ec],
  [0x23f0, 0x23f0],
  [0x23f3, 0x23f3],
  [0x25fd, 0x25fe],
  [0x2614, 0x2615],
  [0x2648, 0x2653],
  [0x267f, 0x267f],
  [0x2693, 0x2693],
  [0x26a1, 0x26a1],
  [0x26aa, 0x26ab],
  [0x26bd, 0x26be],
  [0x26c4, 0x26c5],
  [0x26ce, 0x26ce],
  [0x26d4, 0x26d4],
  [0x26ea, 0x26ea],
  [0x26f2, 0x26f3],
  [0x26f5, 0x26f5],
  [0x26fa, 0x26fa],
  [0x26fd, 0x26fd],
  [0x2705, 0x2705],
  [0x270a, 0x270b],
  [0x2728, 0x2728],
  [0x274c, 0x274c],
  [0x274e, 0x274e],
  [0x2753, 0x2755],
  [0x2757, 0x2757],
  [0x2795, 0x2797],
  [0x27b0, 0x27b0],
  [0x27bf, 0x27bf],
  [0x2b1b, 0x2b1c],
  [0x2b50, 0x2b50],
  [0x2b55, 0x2b55],
  [0x2e80, 0x303e],
  [0x3041, 0x33ff],
  [0x3400, 0x4dbf],
  [0x4e00, 0x9fff],
  [0xa000, 0xa4cf],
  [0xa960, 0xa97f],
  [0xac00, 0xd7a3],
  [0xf900, 0xfaff],
  [0xfe10, 0xfe19],
  [0xfe30, 0xfe6f],
  [0xff00, 0xff60],
  [0xffe0, 0xffe6],
  [0x16fe0, 0x16fe4],
  [0x17000, 0x18aff],
  [0x1b000, 0x1b2ff],
  [0x1f004, 0x1f004],
  [0x1f0cf, 0x1f0cf],
  [0x1f18e, 0x1f18e],
  [0x1f191, 0x1f19a],
  [0x1f200, 0x1f251],
  [0x1f260, 0x1f265],
  [0x1f300, 0x1f320],
  [0x1f32d, 0x1f335],
  [0x1f337, 0x1f37c],
  [0x1f37e, 0x1f393],
  [0x1f3a0, 0x1f3ca],
  [0x1f3cf, 0x1f3d3],
  [0x1f3e0, 0x1f3f0],
  [0x1f3f4, 0x1f3f4],
  [0x1f3f8, 0x1f43e],
  [0x1f440, 0x1f440],
  [0x1f442, 0x1f4fc],
  [0x1f4ff, 0x1f53d],
  [0x1f54b, 0x1f54e],
  [0x1f550, 0x1f567],
  [0x1f57a, 0x1f57a],
  [0x1f595, 0x1f596],
  [0x1f5a4, 0x1f5a4],
  [0x1f5fb, 0x1f64f],
  [0x1f680, 0x1f6c5],
  [0x1f6cc, 0x1f6cc],
  [0x1f6d0, 0x1f6d2],
  [0x1f6eb, 0x1f6ec],
  [0x1f6f4, 0x1f6f9],
  [0x1f910, 0x1f93e],
  [0x1f940, 0x1f970],
  [0x1f973, 0x1f976],
  [0x1f97a, 0x1f97a],
  [0x1f97c, 0x1f9a2],
  [0x1f9b0, 0x1f9b9],
  [0x1f9c0, 0x1f9c2],
  [0x1f9d0, 0x1f9ff],
  [0x20000, 0x2fffd],
  [0x30000, 0x3fffd],
]

function wide(code: number): boolean {
  let lo = 0
  let hi = WIDE.length - 1
  while (lo <= hi) {
    const mid = (lo + hi) >> 1
    const range = WIDE[mid]
    if (range === undefined) return false
    if (code < range[0]) hi = mid - 1
    else if (code > range[1]) lo = mid + 1
    else return true
  }
  return false
}

const ZERO = /^[\p{Mn}\p{Me}\p{Cf}\p{Cc}]$/u
const cache = new Map<string, number>()

/** Cells one grapheme cluster takes. */
export function clusterWidth(cluster: string): number {
  const code = cluster.charCodeAt(0)
  if (cluster.length === 1 && code >= 0x20 && code < 0x7f) return 1
  const known = cache.get(cluster)
  if (known !== undefined) return known
  const first = cluster.codePointAt(0) ?? 0
  let width: number
  if (ZERO.test(String.fromCodePoint(first)) || first === 0x200b) width = 0
  else if (wide(first)) width = 2
  else if (cluster.includes('️') && /\p{Extended_Pictographic}/u.test(cluster)) width = 2
  else width = 1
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
