/**
 * The keep-awake offer (notify/keep-awake-offer.ts), main's `offerKeepAwake`: a toast that stays until
 * dismissed, whose action sets keep-awake to 'while-working'; the window acknowledges each offer it
 * showed, which is what stores "offered" in main (an offer no window showed is made again).
 */

import { expect, test } from 'bun:test'
import type { Bridge } from '@hermes/desktop-ipc'

import { createStore } from '../../core/store'
import { loadTranslator } from '../../i18n/load'
import { offerKeepAwake, OFFER_ID } from '../../notify/keep-awake-offer'
import { createToasts } from '../../notify/toasts'

const t = await loadTranslator('en')

const setup = (settingsSet: (params: unknown) => Promise<unknown>) => {
  const sent: string[] = []
  const listeners = new Map<string, (payload: null) => void>()
  const bridge = {
    invoke: ((channel: string, params: unknown) =>
      channel === 'settings.set'
        ? settingsSet(params)
        : Promise.reject(new Error(channel))) as Bridge['invoke'],
    send: ((channel: string) => sent.push(channel)) as Bridge['send'],
    on: ((channel: string, listener: (payload: null) => void) => {
      listeners.set(channel, listener)
      return () => void listeners.delete(channel)
    }) as Bridge['on'],
  }
  const timers: (() => void)[] = []
  const toasts = createToasts({
    after: (_ms, run) => {
      timers.push(run)
      return () => {}
    },
  })
  const stop = offerKeepAwake(bridge, toasts, createStore(t))
  return { sent, toasts, timers, stop, offer: () => listeners.get('power.keepAwakeOffer')?.(null) }
}

test('the offer stays until dismissed, its action keeps the computer awake while working', async () => {
  const set: unknown[] = []
  const w = setup(async params => {
    set.push(params)
    return {}
  })
  expect(w.sent).toEqual([])
  w.offer()
  expect(w.sent).toEqual(['power.keepAwakeOffered'])
  for (const run of w.timers) run()
  const [toast] = w.toasts.state.get()
  expect(toast).toMatchObject({
    id: OFFER_ID,
    kind: 'info',
    title: 'Your computer slept while Hermes was working',
    action: { label: 'Keep awake while working' },
  })
  toast?.action?.run()
  await Promise.resolve()
  expect(set).toEqual([{ keepAwake: 'while-working' }])
  w.stop()
  w.offer()
  expect(w.sent).toEqual(['power.keepAwakeOffered'])
})

test('a refused setting says so in an error toast', async () => {
  const w = setup(() => Promise.reject(new Error('settings are read-only')))
  w.offer()
  w.toasts.state.get()[0]?.action?.run()
  await new Promise(resolve => setImmediate(resolve))
  expect(w.toasts.state.get()[0]).toMatchObject({ kind: 'error', message: 'settings are read-only' })
})
