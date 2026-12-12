import { expect, test } from 'bun:test'
import { newSessionId, parseId, type InboxItem, type InboxPage } from '@hermes/wire'

import { createInbox } from '../../inbox/store'
import { readAlerts } from '../../notify/preferences'

const noop = () => {}
const job = parseId('CronJobId', 'job')
if (!job) throw new Error('invalid test job')

const result = (running = false): InboxItem => ({
  session: newSessionId(),
  job_id: job,
  job_name: 'Digest',
  preview: 'A result',
  delivered_at: 100,
  unread: true,
  running,
})
const page = (...items: InboxItem[]): InboxPage => ({
  items,
  unread_count: items.filter(item => item.unread).length,
})

test('Inbox: historical and running deliveries are quiet, each new result announces once per window', async () => {
  const history = result()
  const running = result(true)
  let list = page(history, running)
  const announcements: InboxItem[] = []
  let reset = noop
  let watched = false
  const inbox = createInbox(
    'default',
    {
      list: async () => list,
      read: async () => {},
      follow: async (_change, onReset) => {
        watched = true
        reset = onReset
        return () => {
          watched = false
        }
      },
    },
    items => announcements.push(...items),
  )
  const stop = inbox.watch()
  try {
    await inbox.refresh()
    expect(watched).toBe(true)
    expect(announcements).toEqual([])
    const next = result()
    const finished = { ...running, running: false }
    list = page(next, finished, history)
    await inbox.refresh()
    await inbox.refresh()
    expect(announcements).toEqual([next, finished])
    list = page(result(), ...list.items)
    reset()
    await inbox.refresh()
    expect(announcements).toEqual([next, finished])
  } finally {
    stop()
  }
  list = page(result())
  await inbox.refresh()
  expect(watched).toBe(false)
  expect(announcements).toHaveLength(2)
})

test('Inbox: overlapping reads retain a pending watermark, roll back only a failed write and ignore stale lists', async () => {
  const one = result()
  const two = result()
  const first = Promise.withResolvers<void>()
  const second = Promise.withResolvers<void>()
  const writes: string[] = []
  let list = Promise.resolve(page(one, two))
  const inbox = createInbox(
    'work',
    {
      list: () => list,
      read: async id => {
        writes.push(id)
        return id === one.session ? first.promise : second.promise
      },
      follow: async () => () => {},
    },
    () => {},
  )
  await inbox.refresh()
  const pending = inbox.markRead(one.session)
  await inbox.markRead(one.session)
  const other = inbox.markRead(two.session)
  expect(writes).toEqual([one.session, two.session])
  await inbox.refresh()
  expect(inbox.state.get().value).toEqual(page({ ...one, unread: false }, { ...two, unread: false }))
  const stale = Promise.withResolvers<InboxPage>()
  list = stale.promise
  const loading = inbox.refresh()
  const next = result()
  const current = page(next, { ...one, unread: false }, two)
  list = Promise.resolve(current)
  first.resolve()
  await pending
  second.reject(new Error('disconnected'))
  await expect(other).rejects.toThrow('disconnected')
  stale.resolve(page(one, two))
  await loading
  expect(inbox.state.get().value).toEqual(current)
})

test('Inbox: existing desktop notification switches apply until changed in Settings', () => {
  const old = JSON.stringify({ enabled: false, kinds: { inbox: false } })
  expect(readAlerts(undefined, old)).toEqual({ all: false, inbox: false })
  expect(readAlerts('{"all":true,"inbox":true}', old)).toEqual({ all: true, inbox: true })
  expect(readAlerts('invalid', null)).toEqual({})
})
