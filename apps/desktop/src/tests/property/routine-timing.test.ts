import { expect, test } from 'bun:test'
import { parseId, type CronJob, type CronJobs, type Transport, field, parseJson } from '@hermes/wire'

import { createBackends } from '../../app/backends'
import { createTranslator } from '../../i18n/load'
import { routineGroups } from '../../cron/model'
import { offlineReaders } from '../../cron/sources'
import { createCronPage, createRunHistory, queued } from '../../cron/store'
import { templatesByCategory } from '../../cron/template-picker'

import { expression, timingFor } from '../../cron/timing'

test('editing a routine retains exact schedules until a preset is changed', () => {
  for (const value of [
    '15 9 * * 1-5',
    '17 * * * *',
    '0 9 * * 7',
    '0 15 31 * *',
    '0 9 * * *',
    'every 23m',
    '2030-01-01T10:00',
  ]) {
    expect(expression(timingFor(value))).toBe(value)
  }
  const picked = { ...timingFor('17 3 * * 5'), original: '' }
  expect(expression({ ...picked, frequency: 'weekdays' })).toBe('17 3 * * 1-5')
  expect(expression({ ...picked, frequency: 'monthly', monthDay: '31' })).toBe('17 3 31 * *')
  expect(expression({ ...picked, time: '' })).toBe('')
  const tomorrow = timingFor('', new Date(2029, 11, 31))
  expect(expression({ ...tomorrow, frequency: 'once' })).toBe('2030-01-01T09:00')
})

test('a manual trigger blocks duplicates until claimed or two scheduler ticks have elapsed', () => {
  expect(queued(null, 0)).toBe(false)
  expect(queued(100, 100000)).toBe(true)
  expect(queued(100, 219999)).toBe(true)
  expect(queued(100, 220000)).toBe(false)
})

const groups = (job: CronJob, now = 1000000, query = '') => routineGroups([job], [], query, now)

test('routine groups put failures before schedules and leave room for a busy scheduler tick', () => {
  const id = parseId('CronJobId', 'receipts')
  if (!id) throw new Error('invalid test fixture')
  const job: CronJob = {
    id,
    name: 'Work',
    prompt: 'Receipts',
    schedule: '0 9 * * *',
    deliver: 'inbox',
    enabled: true,
    next_run_at: 1000,
    last_status: null,
    last_run_at: null,
  }
  expect(groups(job, 1900000).scheduled).toHaveLength(1)
  expect(groups(job, 1900001).attention[0]?.status).toBe('overdue')
  expect(groups({ ...job, enabled: false }, 1900001).paused).toHaveLength(1)
  expect(groups({ ...job, last_status: 'error' }).attention[0]?.status).toBe('error')
  expect(groups({ ...job, last_status: 'running' }, 1900001).scheduled[0]?.status).toBe('running')
  expect(groups(job, 1900000, 'receipts').scheduled).toHaveLength(1)
  expect(routineGroups([job], [], 'operations work Receipts', 1900000, 'Operations').scheduled).toHaveLength(
    1,
  )
  expect(routineGroups([job], [], 'other Receipts', 1900000, 'Operations').scheduled).toHaveLength(0)
  expect(groups(job, 1900000, 'other').scheduled).toHaveLength(0)
})

test('template searches intersect words across categories, tags, provider and copy', () => {
  const weekly = {
    key: 'summary',
    category: 'weekly',
    title: 'Recap',
    description: 'Your recent activity',
    plugin: null,
    tags: ['work'],
  }
  const daily = { ...weekly, key: 'day', category: 'daily' }
  const plugin = { ...weekly, key: 'ops:oncall', category: 'ops', plugin: 'Acme' }
  const catalog = [plugin, weekly, daily]
  expect(templatesByCategory(catalog, '').map(([key]) => key)).toEqual(['daily', 'weekly', 'ops'])
  expect(templatesByCategory(catalog, 'RECAP weekly').map(([key]) => key)).toEqual(['weekly'])
  expect(templatesByCategory(catalog, 'work acme recent').map(([key]) => key)).toEqual(['ops'])
  expect(templatesByCategory(catalog, 'weekly daily')).toHaveLength(0)
})

test('listing a peer starts no agent, and a stale success cannot erase a read failure', async () => {
  const stale = Promise.withResolvers<CronJobs>()
  const empty = { jobs: [], options: [], live: [] }
  let requests = 0
  let dials = 0
  const page = createCronPage({
    profile: 'work',
    t: createTranslator('en', [], 'portal'),
    client: async () => {
      dials += 1
      throw new Error('agent unexpectedly attached')
    },
    overview: async () => {
      requests += 1
      if (requests === 1) return stale.promise
      if (requests === 2) throw new Error('access refused')
      return empty
    },
  })
  const stop = page.watch()
  try {
    await page.reload()
    expect(page.jobs.state.get().status).toBe('failed')
    stale.resolve(empty)
    await stale.promise
    await new Promise(resolve => setTimeout(resolve, 0))
    expect(page.jobs.state.get().status).toBe('failed')
    expect(page.jobs.state.get().value).toBeNull()
    await page.reload()
    expect(page.jobs.state.get().status).toBe('ready')
    expect(page.jobs.state.get().value).toEqual(empty)
    expect(dials).toBe(0)
  } finally {
    stop()
  }
})

test('Run now remains queued until this job has a fresh result, then preserves each viewed revision', async () => {
  const id = parseId('CronJobId', 'receipts')
  if (!id) throw new Error('invalid test fixture')
  const job: CronJob = {
    id,
    name: 'Receipts',
    prompt: 'Review',
    schedule: '0 9 * * *',
    deliver: 'local',
    enabled: true,
    next_run_at: 1000,
    last_status: null,
    last_run_at: null,
  }
  let answer: (text: string) => void
  let count = 0
  let done = false
  let resultTime = 420
  type Issue = 'error' | 'delivery' | 'cancelled' | null
  let issue: Issue = null
  const transport: Transport = {
    listen: listener => {
      answer = listener
    },
    close: () => {},
    send: text => {
      const request = parseJson(text)
      const method = field(request, 'method')
      const result =
        method === 'hello'
          ? { profile: 'work', home: '/test', pid: 1, protocol: 1, epoch: 'test', server_version: 'dev' }
          : { session: null }
      if (method === 'cron.run') count += 1
      answer(JSON.stringify({ jsonrpc: '2.0', id: field(request, 'id'), result }))
    },
  }
  const backends = await createBackends(async () => ({ profile: 'work', transport }), '0')
  const page = createCronPage({
    profile: 'work',
    client: () => backends.client(),
    t: createTranslator('en', [], 'portal'),
    overview: async () => ({
      jobs: [
        done
          ? {
              ...job,
              last_run_at: resultTime,
              last_status: issue === 'error' || issue === 'delivery' ? 'error' : 'ok',
            }
          : { ...job },
      ],
      live: [],
      options: [
        {
          id,
          model: null,
          catch_up: null,
          script: null,
          script_only: false,
          last_error: issue === 'error' ? 'The report timed out.' : null,
          cancelled: issue === 'cancelled',
          completed: false,
          spent: false,
          delivery_error: issue === 'delivery',
          run_limit: null,
          remember: false,
          revision: done ? 'new' : 'initial',
          queued_at: count && !done ? Date.now() / 1000 : null,
          last_run_silent: null,
        },
      ],
    }),
  })
  const current = () => {
    const value = page.jobs.state.get().value?.jobs[0]
    if (!value) throw new Error('missing job')
    return value
  }
  await page.reload()
  const original = current()
  await page.run(original)
  expect(page.outcome.get()?.title).toBe('cron.queuedRun')
  await page.run(current())
  expect(count).toBe(1)
  done = true
  await page.reload()
  expect(page.outcome.get()?.title).toBe('cron.triggered')
  expect(page.reference(original).revision).toBe('initial')
  expect(page.reference(current()).revision).toBe('new')

  const finish = async (status: Issue) => {
    resultTime += 10
    issue = status
    await page.run(current())
    expect(page.triggering.get().has(id)).toBe(false)
  }
  await finish('error')
  expect(page.outcome.get()?.tone).toBe('error')
  expect(page.outcome.get()?.detail).toContain('The report timed out.')
  await finish('delivery')
  expect(page.outcome.get()?.tone).toBe('error')
  expect(page.outcome.get()?.title).toBe('features.routines.banner.notDelivered.last')
  await finish('cancelled')
  expect(page.outcome.get()?.title).toBe('cron.control.stopped')
  await finish(null)
  expect(page.outcome.get()?.title).toBe('cron.triggered')
  expect(count).toBe(5)
})

test('history keeps the rows being read through a failed next batch, ignores late replies and stops at 100', async () => {
  const id = parseId('CronJobId', 'receipts')
  if (!id) throw new Error('invalid test fixture')
  const batch = (size: number) => ({
    runs: Array.from({ length: size }, (_, i) => ({
      id,
      execution: String(i),
      session: null,
      status: 'completed' as const,
      started_at: 200 - i,
      finished_at: 201 - i,
      error: null,
      delivery: null,
      stopping: false,
      preview: null,
    })),
  })
  const slow = Promise.withResolvers<ReturnType<typeof batch>>()
  const limits: number[] = []
  const history = createRunHistory(async limit => {
    limits.push(limit)
    if (limits.length === 2) return slow.promise
    if (limits.length === 3) throw new Error('offline')
    return batch(limit)
  })
  await history.load()
  const more = history.more()
  expect(history.state.get().value?.runs).toHaveLength(20)
  await history.more()
  expect(limits).toEqual([20, 40])
  await history.load()
  expect(history.state.get().status).toBe('failed')
  expect(history.state.get().value?.runs).toHaveLength(20)
  slow.resolve(batch(40))
  await more
  expect(history.state.get().status).toBe('failed')
  await history.load()
  expect(history.state.get().value?.runs).toHaveLength(40)
  for (let i = 0; i < 5; i += 1) await history.more()
  expect(limits).toEqual([20, 40, 40, 40, 60, 80, 100])
  expect(history.state.get().value?.runs).toHaveLength(100)
  const short = createRunHistory(async () => batch(19))
  await short.load()
  expect(short.canGrow()).toBe(false)
})

test('a background routine poll keeps the previous failure until a successful reply', async () => {
  const next = Promise.withResolvers<CronJobs>()
  let first = true
  const page = createCronPage({
    profile: 'reporter',
    t: createTranslator('en', [], 'portal'),
    client: async () => {
      throw new Error('must not open dormant agent')
    },
    overview: async () => {
      if (first) {
        first = false
        throw new Error('offline')
      }
      return next.promise
    },
  })
  await page.reload()
  const retry = page.reload()
  expect(page.listing.get().status).toBe('failed')
  next.resolve({ jobs: [], options: [], live: [] })
  await retry
  expect(page.listing.get().status).toBe('ready')
})

test('a routine reconnect goes only to the gateway that failed the read', () => {
  const roster = { profile: 'home', online: false, failed: false }
  const active = { profile: 'selected', online: false }
  expect(offlineReaders(roster, active, ['sleeping'])).toEqual(['home'])
  expect(offlineReaders(roster, active, ['selected'])).toEqual(['selected'])
  expect(offlineReaders({ ...roster, failed: true }, active, ['selected'])).toEqual(['home', 'selected'])
  expect(offlineReaders(roster, roster, ['home', 'sleeping'])).toEqual(['home'])
  expect(offlineReaders({ ...roster, online: true }, active, ['sleeping'])).toEqual([])
})
