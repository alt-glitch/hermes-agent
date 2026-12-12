import { expect, test } from 'bun:test'
import fc from 'fast-check'
import { avatarFor, MASKS } from '../../profiles/avatar'
import { holds } from './support/holds'

test('every artwork and mask round-trips over the selected profile, ahead of old local overrides', () => {
  const stored = JSON.stringify({ default: { index: 92, inverted: true, color: '#c40d0d' } })
  holds(
    fc.property(
      fc.integer({ min: 0, max: 255 }),
      fc.boolean(),
      fc.constantFrom(...MASKS),
      (index, inverted, mask) => {
        const profile = { color: mask.hex, shape: `orb:${index}${inverted ? ':inv' : ''}` }
        expect(avatarFor('local', 'default', profile, stored, '#6d28d9')).toEqual({
          cell: index,
          inverted,
          mask: mask.id,
        })
      },
    ),
    256,
  )
})

test('local imports, same-named remote agents and old profile preferences keep separate masks and artwork', () => {
  const stored = JSON.stringify({
    default: { index: 137, inverted: true },
    'work:default': { index: 23, color: '#e11' },
  })
  expect(avatarFor('local', 'default', undefined, stored, '#007a3d')).toEqual({
    cell: 137,
    mask: 'green',
    inverted: true,
  })
  expect(avatarFor('work', 'default', undefined, stored, '#007a3d')).toEqual({
    cell: 23,
    mask: 'red',
    inverted: false,
  })
  expect(avatarFor('private', 'default', undefined, stored, '#007a3d')).toEqual({
    cell: 30,
    mask: 'blue',
    inverted: false,
  })
  for (const [color, mask] of [
    ['hsla(-23, 10%, 50%, 0.8)', 'pink'],
    ['#808080', 'blue'],
    ['#22c55e', 'green'],
    ['#7c3aed', 'violet'],
    ['#9e7400', 'yellow'],
    ['var(--accent)', 'blue'],
  ] as const) {
    expect(avatarFor('local', 'default', { shape: 'orb:256', color }, stored, null)).toEqual({
      cell: 137,
      mask,
      inverted: true,
    })
  }
})
