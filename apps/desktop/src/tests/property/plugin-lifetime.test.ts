import { expect, test } from 'bun:test'

import { createLifetime } from '../../plugins/lifetime'

test('a throwing disposer cannot keep other callbacks or scoped listeners alive', () => {
  const errors: unknown[] = []
  const { resources, dispose } = createLifetime(error => errors.push(error))
  const target = new EventTarget()
  const calls: string[] = []
  const boom = new Error('bad disposer')
  resources.onDispose(() => calls.push('cleaned'))
  resources.addEventListener(target, 'tick', () => calls.push('tick'))
  resources.addEventListener(target, 'tick', () => calls.push('once'), { once: true })
  resources.onDispose(() => {
    throw boom
  })
  target.dispatchEvent(new Event('tick'))
  target.dispatchEvent(new Event('tick'))
  dispose()
  dispose()
  target.dispatchEvent(new Event('tick'))
  expect(calls).toEqual(['tick', 'once', 'tick', 'cleaned'])
  expect(errors).toEqual([boom])
})

test('one-shot callbacks and listeners can cancel independently before unload', async () => {
  const failures: unknown[] = []
  const { resources, dispose } = createLifetime(error => failures.push(error))
  const target = new EventTarget()
  let count = 0
  const add = () => {
    count++
  }
  const off = resources.addEventListener(target, 'advance', add)
  target.dispatchEvent(new Event('advance'))
  off()
  off()
  target.dispatchEvent(new Event('advance'))
  const cancel = resources.setTimeout(add, 0)
  cancel()
  const called = Promise.withResolvers<void>()
  resources.setTimeout(() => {
    add()
    called.resolve()
  }, 0)
  await called.promise
  resources.setTimeout(add, 0)
  resources.setInterval(add, 0)
  dispose()
  await new Promise<void>(resolve => setTimeout(resolve, 10))
  expect(count).toBe(2)
  expect(failures).toEqual([])
})
