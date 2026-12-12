import { expect, test } from 'bun:test'
import { parseId, type CronJob, type CronJobs } from '@hermes/wire'

import { createTranslator } from '../../i18n/load'
import { routineGroups } from '../../cron/model'
import { createCronPage, queued } from '../../cron/store'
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
