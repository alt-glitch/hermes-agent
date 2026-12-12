import { expect, test } from 'bun:test'
import { fallbackCount, fallbackRows, fallbackEdits } from '../../settings/fallbacks'

test('partial fallback changes never remove an existing route, including when another row is saved', () => {
  const saved = fallbackRows([
    { provider: 'local', model: 'm', api_key: 'should never appear in writes' },
    'local/m',
  ])
  const [first, second] = saved
  if (!first || !second) throw new Error('missing fixture')
  const pending = { ...first, provider: 'new', model: '' }
  const empty = { original: null, id: -1, provider: '', model: '' }
  const draft = [pending, second, empty]
  expect(fallbackEdits(saved, draft).changed).toBe(false)
  const reordered = fallbackEdits(saved, [second, empty, pending])
  expect(reordered.entries).toEqual([{ original: 1 }, { original: 0 }])
  expect(reordered.saved.map(row => row.original)).toEqual([0, null, 1])
  const complete = { ...pending, original: 1, model: 'next' }
  const finished = fallbackEdits(saved, [{ ...second, original: 0 }, empty, complete])
  expect(finished.entries).toEqual([
    { original: 0 },
    { original: 1, choice: { provider: 'new', model: 'next' } },
  ])
  expect(fallbackEdits(saved, [second]).entries).toEqual([{ original: 1 }])
})

test('legacy single mappings, incomplete rows and names containing slashes keep their positions', () => {
  expect(fallbackCount({ provider: 'a', model: 'b' })).toBe(1)
  const raw = [null, 'broken', 'provider/org/model', { provider: 'x', model: ' ' }]
  const rows = fallbackRows(raw)
  expect(fallbackCount(raw)).toBe(1)
  expect(rows[2]).toMatchObject({ provider: 'provider', model: 'org/model' })
  expect(fallbackEdits(rows, rows).changed).toBe(false)
})
