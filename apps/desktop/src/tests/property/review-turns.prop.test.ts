import { expect, test } from 'bun:test'
import fc from 'fast-check'
import { createReviewTurns } from '../../workspace/review-turns'
import { holds } from './support/holds'

test('a later turn owns its folder even if earlier Git reads and stop notifications arrive last', async () => {
  const pending = Array.from({ length: 3 }, () => Promise.withResolvers<string | null>())
  const responses = pending.map(item => item.promise)
  const turns = createReviewTurns(async () => responses.shift() ?? null)
  const older = turns.started('alpha', '/repo')
  const newer = turns.started('alpha', '/repo')
  const other = turns.started('beta', '/repo')
  pending[1]?.resolve('new')
  pending[2]?.resolve('other')
  await Promise.all([pending[1]?.promise, pending[2]?.promise])
  older?.()
  other?.()
  pending[0]?.resolve('stale')
  await pending[0]?.promise
  await Promise.resolve()
  expect(turns.state.get().get(turns.keyOf('alpha', '/repo'))).toMatchObject({ base: 'new', running: true })
  expect(turns.state.get().get(turns.keyOf('beta', '/repo'))).toMatchObject({ base: 'other', running: false })
  newer?.()
  expect(turns.state.get().get(turns.keyOf('alpha', '/repo'))?.running).toBe(false)
})

test('missing and failed HEAD reads clear stale baselines and remote folders never start local reads', async () => {
  const remote = createReviewTurns(null)
  expect(remote.started('alpha', '/repo')).toBeUndefined()
  expect(remote.state.get().size).toBe(0)
  let available = true
  const turns = createReviewTurns(async () => {
    if (!available) throw new Error('no checkout')
    return 'first'
  })
  turns.started('alpha', '/repo')?.()
  await Promise.resolve()
  available = false
  turns.started('alpha', '/repo')?.()
  const current = () => turns.state.get().get(turns.keyOf('alpha', '/repo'))
  expect(current()?.base).toBeUndefined()
  await Promise.resolve()
  expect(current()).toMatchObject({ base: null, running: false })
})

test('only the eight most recently active folders survive after outstanding probes settle', async () => {
  await holds(
    fc.asyncProperty(
      fc.array(fc.integer({ min: 0, max: 17 }), { minLength: 1, maxLength: 50 }),
      async order => {
        const turns = createReviewTurns(async cwd => cwd)
        for (const n of order) turns.started('default', '/' + n)?.()
        await Promise.resolve()
        const last = [...new Set(order.toReversed())]
          .slice(0, 8)
          .toReversed()
          .map(n => '/' + n)
        expect([...turns.state.get().values()].map(item => item.base)).toEqual(last)
      },
    ),
    300,
  )
})

test('opening a guest edit never requests host review, even at the same absolute path', () => {
  const local = createReviewTurns(async () => 'HEAD')
  const remote = createReviewTurns(null)
  const host = { path: '/work/test.py', host_path: true, added: 1, removed: 1 }
  const guest = { ...host, host_path: false }
  expect(remote.request('other', '/work', host)).toBe(false)
  expect(remote.reveal.get()).toBeNull()
  expect(local.request('guest', '/work', guest)).toBe(false)
  expect(local.reveal.get()).toBeNull()
  expect(local.request('owner', '/work', host)).toBe(true)
  expect(local.request('guest', '/work', guest)).toBe(false)
  expect(local.reveal.get()).toEqual({ tab: 'owner', cwd: '/work', path: host.path })
})
