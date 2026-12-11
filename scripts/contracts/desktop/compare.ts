// Comparing two captures: structure (aria snapshot text) and pixels (pixelmatch).

import pixelmatch from 'pixelmatch'
import { PNG } from 'pngjs'

/** pixelmatch's per-pixel color threshold (0 = exact, 1 = anything). */
export const PIXEL_THRESHOLD = 0.1

export interface PixelResult {
  /** Percent of pixels that differ, 0 to 100. 100 when the sizes differ. */
  percent: number
  diffPng: Buffer | null
}

export function comparePixels(expected: Buffer, actual: Buffer): PixelResult {
  const a = PNG.sync.read(expected)
  const b = PNG.sync.read(actual)

  if (a.width !== b.width || a.height !== b.height) {
    return { diffPng: null, percent: 100 }
  }

  const diff = new PNG({ height: a.height, width: a.width })
  const count = pixelmatch(a.data, b.data, diff.data, a.width, a.height, { threshold: PIXEL_THRESHOLD })

  return { diffPng: count ? PNG.sync.write(diff) : null, percent: (count / (a.width * a.height)) * 100 }
}

/** A line diff of two texts (longest common subsequence), `-` expected, `+` actual, `  ` same. */
export function lineDiff(expected: string, actual: string): string {
  const a = expected.split('\n')
  const b = actual.split('\n')
  const rows = a.length + 1
  const cols = b.length + 1
  const table = new Uint32Array(rows * cols)

  for (let i = a.length - 1; i >= 0; i -= 1) {
    for (let j = b.length - 1; j >= 0; j -= 1) {
      table[i * cols + j] =
        a[i] === b[j] ? table[(i + 1) * cols + j + 1] + 1 : Math.max(table[(i + 1) * cols + j], table[i * cols + j + 1])
    }
  }

  const out: string[] = []
  let i = 0
  let j = 0

  while (i < a.length || j < b.length) {
    if (i < a.length && j < b.length && a[i] === b[j]) {
      out.push(`  ${a[i]}`)
      i += 1
      j += 1
    } else if (j < b.length && (i === a.length || table[i * cols + j + 1] >= table[(i + 1) * cols + j])) {
      out.push(`+ ${b[j]}`)
      j += 1
    } else {
      out.push(`- ${a[i]}`)
      i += 1
    }
  }

  return `${out.join('\n')}\n`
}
