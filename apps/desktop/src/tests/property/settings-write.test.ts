import { expect, spyOn, test } from 'bun:test'
import { WireClient } from '@hermes/wire'

import { createSettingsStore, pendingKey } from '../../settings/store'

test('wake switches in different profiles report their own failure when writes finish in reverse order', async () => {
  const a = Promise.withResolvers<WireClient>()
  const b = Promise.withResolvers<WireClient>()
  const settings = createSettingsStore({
    home: 'alpha',
    client: profile => (profile === 'alpha' ? a.promise : b.promise),
  })
  const first = settings.write('alpha', 'wake_word.enabled', true)
  const second = settings.write('beta', 'wake_word.enabled', true)
  expect(settings.pending.get().size).toBe(2)
  b.reject(new Error('beta offline'))
  a.reject(new Error('alpha offline'))
  expect(await Promise.all([first, second])).toEqual([
    { status: 'failed', message: 'alpha offline' },
    { status: 'failed', message: 'beta offline' },
  ])
  expect(settings.pending.get().size).toBe(0)
})

test('closing the menu during a write leaves the saved profile visible on the next open', async () => {
  const opening = Promise.withResolvers<WireClient>()
  const client = new WireClient({ client: 'settings-test' })
  const settings = createSettingsStore({ home: 'alpha', client: () => opening.promise })
  const config = settings.config('alpha')
  const snapshot = {
    revision: 'next',
    auxiliary_pins: {},
    values: { wake_word: { enabled: true } },
    explicit: ['wake_word.enabled'],
  }
  const request = spyOn(client, 'call')
  request.mockResolvedValueOnce(snapshot).mockResolvedValueOnce(snapshot)
  let seen = 0
  const unsubscribe = config.state.subscribe(() => {
    seen++
  })
  const writing = settings.write('alpha', 'wake_word.enabled', true)
  expect(settings.pending.get().get(pendingKey('alpha', 'wake_word.enabled'))).toBe(true)
  expect(config.state.get().value).toBeNull()
  unsubscribe()
  settings.scope.set('beta')
  opening.resolve(client)
  expect(await writing).toEqual({ status: 'saved' })
  expect(seen).toBe(0)
  expect(settings.pending.get().size).toBe(0)
  expect(settings.config('beta').state.get().value).toBeNull()
  expect(config.state.get().value).toEqual({ values: snapshot.values, revision: 'next', auxiliaryPins: {} })
})

test('archive period and enabled state are one revision-checked write and roll back together', async () => {
  const client = new WireClient({ client: 'settings-test' })
  const settings = createSettingsStore({ home: 'alpha', client: async () => client })
  settings.config('alpha').push('alpha', { revision: 'before', values: {}, auxiliaryPins: {} })
  const call = spyOn(client, 'call')
  call.mockRejectedValueOnce(new Error('blocked'))
  const changes = { 'sessions.auto_archive': true, 'sessions.auto_archive_days': 19 }
  const writing = settings.writeBatch('alpha', changes)
  expect(settings.pending.get().size).toBe(2)
  expect(await writing).toEqual({ status: 'failed', message: 'blocked' })
  expect(call).toHaveBeenCalledTimes(1)
  expect(call).toHaveBeenCalledWith('config.set', { changes, revision: 'before' })
  expect(settings.pending.get().size).toBe(0)
})
