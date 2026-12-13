/**
 * Muted text stays readable in both themes (designer SPEC §0.1, round 2 #16: the light theme's muted
 * #8a8a8a measured 3.3:1 on white and its rails 1.6:1). WCAG relative luminance contrast.
 */
import { expect, test } from 'bun:test'
import { DAY, NIGHT } from '../../src/views/palette'

const lin = (c: number): number => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4)

function luminance(hex: string): number {
  const [r, g, b] = [1, 3, 5].map(i => Number.parseInt(hex.slice(i, i + 2), 16) / 255)
  return 0.2126 * lin(r ?? 0) + 0.7152 * lin(g ?? 0) + 0.0722 * lin(b ?? 0)
}

function contrast(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].toSorted((x, y) => y - x)
  return ((hi ?? 0) + 0.05) / ((lo ?? 0) + 0.05)
}

test('muted text reads at 4.5:1 and rails at 2.5:1 on the light background; muted at 3:1 on the dark', () => {
  expect(contrast(DAY.muted, '#ffffff')).toBeGreaterThanOrEqual(4.5)
  expect(contrast(DAY.border, '#ffffff')).toBeGreaterThanOrEqual(2.5)
  expect(contrast(NIGHT.muted, '#000000')).toBeGreaterThanOrEqual(3)
})
