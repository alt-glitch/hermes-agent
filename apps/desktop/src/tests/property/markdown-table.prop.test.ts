import { expect, test } from 'bun:test'
import fc from 'fast-check'
import { columnKey, moveBoundary, readColumns, saveColumns } from '../../conversation/table-columns'
import { memoryKeyValue } from '../../core/kv'
import { holds } from './support/holds'

test('a table drag preserves total size and all other columns with room to grab the boundary again', () => {
  holds(
    fc.property(
      fc.array(fc.integer({ min: 1, max: 600 }), { minLength: 2, maxLength: 20 }),
      fc.nat(),
      fc.integer({ min: -2000, max: 2000 }),
      (pixels, seed, change) => {
        const index = seed % (pixels.length - 1)
        const total = pixels.reduce((sum, width) => sum + width, 0)
        const next = moveBoundary(pixels, index, change)
        if (!next) throw new Error('No boundary')
        const pair = (pixels[index] ?? 0) + (pixels[index + 1] ?? 0)
        expect(next.reduce((sum, width) => sum + width, 0)).toBeCloseTo(100, 10)
        for (const [position, share] of next.entries()) {
          const width = (total * share) / 100
          if (position === index || position === index + 1)
            expect(width).toBeGreaterThanOrEqual(Math.min(48, pair / 2) - 1e-8)
          else expect(width).toBeCloseTo(pixels[position] ?? 0, 10)
        }
      },
    ),
    150,
  )
  expect(moveBoundary([100], 0, 10)).toBeNull()
  expect(moveBoundary([0, 0], 0, 3)).toBeNull()
})

test('a main table entry is readable by header, ignores malformed widths and expires after a week', () => {
  const kv = memoryKeyValue()
  const record = 'hermes.desktop.mdTableColumns.v1'
  const key = columnKey(['Task', 'Progress', 'Owner'])
  expect(key).toBe('1ankct')
  kv.set(
    record,
    JSON.stringify({
      v: 1,
      e: {
        '1ankct': { t: 100, w: [20, 50, 30] },
        wrong: { t: 100, w: [0, 50, 50] },
        bad: { t: 100, w: ['60', 40] },
      },
    }),
  )
  expect(readColumns(kv, 200, key, 3)).toEqual([20, 50, 30])
  expect(readColumns(kv, 200, key, 2)).toBeNull()
  expect(readColumns(kv, 200, 'wrong', 3)).toBeNull()
  expect(readColumns(kv, 200, 'bad', 2)).toBeNull()
  expect(readColumns(kv, 200 + 7 * 86400000, key, 3)).toBeNull()
  saveColumns(kv, 300, key, null)
  expect(kv.get(record)).toBeNull()
  for (let index = 0; index < 65; index++) saveColumns(kv, 400 + index, String(index), [30, 70])
  expect(readColumns(kv, 500, '0', 2)).toBeNull()
  expect(readColumns(kv, 500, '1', 2)).toEqual([30, 70])
})
