import { expect, test } from 'bun:test'
import { petScale, publishedSprite } from '../../windows/pet'

test('a malformed pet scale always yields a finite size', () => {
  for (const scale of [undefined, 'big', Number.NaN, Infinity, -Infinity]) expect(petScale(scale)).toBe(0.33)
  expect(petScale(-1)).toBe(0.1)
  expect(petScale(4)).toBe(3)
})

test('the detached pet ignores damaged state and waits for the next valid owner, scale and sprite', () => {
  const valid = { profile: 'work', slug: 'Test Pet', scale: 0.33, mood: 'idle' } as const
  for (const raw of ['broken', 'null', '[]', '{"scale":1e500}']) expect(publishedSprite(raw)).toBeNull()
  for (const patch of [
    { scale: 0 },
    { scale: 3.1 },
    { profile: 'bad path' },
    { slug: '../pet' },
    { slug: 'pet/child' },
    { slug: 'pet\\child' },
    { mood: 'constructor' },
  ]) {
    expect(publishedSprite(JSON.stringify({ ...valid, ...patch }))).toBeNull()
  }
  expect(publishedSprite(JSON.stringify(valid))).toEqual(valid)
})
