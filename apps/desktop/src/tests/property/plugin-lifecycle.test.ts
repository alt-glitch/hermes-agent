import { expect, test } from 'bun:test'

import { createStore } from '../../core/store'
import { reviewKey, type Candidate } from '../../plugins/discovery'
import { createRuntime } from '../../plugins/runtime'

const plugin: Candidate = { id: 'trail', path: '/local/trail/plugin.js', source: 'first', digest: 'sha-1' }
const key = reviewKey(plugin.id)

function fixture(other: readonly Candidate[] = []) {
  const prefs = createStore<Readonly<Record<string, string>>>({})
  const frames = new Set<symbol>()
  let resume: Promise<void> | null = null
  let current = plugin
  const read = async () => {
    const source = current
    const wait = resume
    resume = null
    if (wait) await wait
    return source
  }
  const make = () =>
    createRuntime({
      prefs,
      connected: createStore(true),
      scan: async () => [await read(), ...other],
      read,
      bundle: async () => 'isolated React bundle',
      launch: (_code, source, _values, receive) => {
        const frame = Symbol()
        frames.add(frame)
        queueMicrotask(() => {
          if (frames.has(frame)) receive({ kind: 'ready', name: source.id, slots: [] })
        })
        return {
          send: () => {},
          show: () => {},
          close: () => {
            frames.delete(frame)
          },
        }
      },
      save: async () => {},
      writePrefs: async (changes, expected) => {
        const next = { ...prefs.get() }
        for (const [name, value] of Object.entries(changes)) {
          if (expected && (next[name] ?? null) !== expected[name]) throw new Error('stale')
          if (value === null) delete next[name]
          else next[name] = value
        }
        prefs.set(next)
      },
    })
  const start = async (runtime = make()) => {
    const stop = runtime.start()
    await runtime.reload()
    const row = () => {
      const item = runtime.state.get().plugins[0]
      if (!item) throw new Error('Missing plugin')
      return item
    }
    return { runtime, row, stop }
  }
  return {
    start,
    frames,
    prefs,
    edit: () => {
      current = { ...plugin, source: 'changed', digest: 'sha-2' }
    },
    delay() {
      const pause = Promise.withResolvers<void>()
      resume = pause.promise
      return pause.resolve
    },
  }
}

test('switching another plugin on and off keeps the first plugin and its in-memory state', async () => {
  const companion = { ...plugin, id: 'other', path: '/local/other/plugin.js' }
  const f = fixture([companion])
  const { stop, runtime, row } = await f.start()
  await runtime.enable(row())
  const original = [...f.frames]
  const other = runtime.state.get().plugins[1]
  if (!other) throw new Error('Missing companion')
  await runtime.enable(other)
  expect(f.frames.size).toBe(2)
  await runtime.disable(other.id)
  expect([...f.frames]).toEqual(original)
  stop()
  expect(f.frames.size).toBe(0)
})

test('an approved change in another window activates the matching local version only', async () => {
  const f = fixture()
  const first = await f.start()
  const second = await f.start()
  await first.runtime.enable(first.row())
  expect(f.frames.size).toBe(2)
  f.edit()
  await first.runtime.reload()
  await first.runtime.enable(first.row())
  expect(second.row().digest).toBe('sha-2')
  expect(f.frames.size).toBe(2)
  second.stop()
  first.stop()
  expect(f.frames.size).toBe(0)
})

for (const same of [false, true]) {
  test(
    'a delayed review cannot reopen its stopped owner when restarting ' +
      (same ? 'in place' : 'in another window'),
    async () => {
      const f = fixture()
      const first = await f.start()
      const release = f.delay()
      const waiting = first.runtime.enable(first.row())
      first.stop()
      const next = await f.start(same ? first.runtime : undefined)
      release()
      await expect(waiting).rejects.toThrow('no longer current')
      await next.runtime.reload()
      expect(next.row().state).toBe('disabled')
      expect(f.prefs.get()[key]).toBeUndefined()
      next.stop()
      expect(f.frames.size).toBe(0)
    },
  )
}

test('a later cross-window disable wins over a review waiting on a disk read', async () => {
  const f = fixture()
  const first = await f.start()
  await first.runtime.enable(first.row())
  const second = await f.start()
  expect(f.frames.size).toBe(2)
  const release = f.delay()
  const waiting = first.runtime.enable(first.row())
  await second.runtime.disable(plugin.id)
  expect(f.frames.size).toBe(0)
  release()
  await expect(waiting).rejects.toThrow('no longer current')
  first.stop()
  second.stop()
  const next = await f.start()
  expect(next.row().state).toBe('disabled')
  expect(f.frames.size).toBe(0)
  next.stop()
})

test('teardown and a newer scan each supersede an old scan holding approved bytes', async () => {
  const f = fixture()
  const first = await f.start()
  await first.runtime.enable(first.row())
  const release = f.delay()
  const scan = first.runtime.reload()
  f.edit()
  await first.runtime.reload()
  release()
  await scan
  expect(first.row().state).toBe('changed')
  expect(f.frames.size).toBe(0)
  await first.runtime.enable(first.row())
  expect(f.frames.size).toBe(1)
  const finish = f.delay()
  const finalScan = first.runtime.reload()
  first.stop()
  finish()
  await finalScan
  expect(f.frames.size).toBe(0)
})
