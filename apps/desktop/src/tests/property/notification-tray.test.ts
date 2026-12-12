import { expect, test } from 'bun:test'
import { parseId, type CronJobs, type CronOptions } from '@hermes/wire'
import { latestResult, trayStore } from '../../menus/tray'
import { sharedStorage } from './support/shared-storage'

const snapshot = (profile: string, at: number, changes: Partial<CronOptions> = {}) => {
  const id = parseId('CronJobId', 'briefing')
  if (!id) throw new Error('invalid test job')
  const data: CronJobs = {
    jobs: [
      {
        id,
        name: profile + ' news',
        prompt: 'Headlines',
        schedule: '0 8 * * *',
        enabled: false,
        next_run_at: null,
        last_run_at: at,
        last_status: 'ok',
        deliver: 'local',
      },
    ],
    live: [],
    options: [
      {
        id,
        model: null,
        catch_up: null,
        script: null,
        script_only: false,
        last_error: null,
        cancelled: false,
        completed: false,
        spent: false,
        delivery_error: false,
        revision: 'v1',
        run_limit: null,
        remember: false,
        queued_at: null,
        last_run_silent: false,
        ...changes,
      },
    ],
  }
  return { profile, data }
}

test('the newest reported run owns its machine, agent and job even with colliding job IDs', () => {
  const work = snapshot('work', 110)
  const result = latestResult('remote', [
    snapshot('home', 100),
    work,
    snapshot('quiet', 120, { last_run_silent: true }),
    snapshot('legacy', 130, { last_run_silent: null }),
    snapshot('failed', 140, { delivery_error: true }),
    snapshot('cancelled', 150, { cancelled: true }),
  ])
  expect(result?.title).toBe('work news')
  expect(result?.query).toEqual({ connection: 'remote', profile: 'work', job: 'briefing' })
  expect(result?.id).not.toBe(latestResult('local', [work])?.id)
  expect(result?.id).not.toBe(latestResult('remote', [snapshot('home', 110)])?.id)
  expect(latestResult('remote', [{ ...work, data: { ...work.data, options: [] } }])).toBeNull()
  for (const last_status of ['running', 'error', null] as const) {
    const jobs = work.data.jobs.map(job => ({ ...job, last_status }))
    expect(latestResult('remote', [{ ...work, data: { ...work.data, jobs } }])).toBeNull()
  }
})

test('stale windows merge dismissals without suppressing the next result or reviving an old card', () => {
  const storage = sharedStorage()
  storage.data.set('hermes.desktop.notificationTray.v1', '{"cleared":[null,4],"seen":"stale"}')
  const first = trayStore(storage.view('first'))
  const second = trayStore(storage.view('second'))
  const stop = first.follow()
  const initial = latestResult('remote', [snapshot('work', 10)])
  const next = latestResult('remote', [snapshot('work', 20)])
  if (!initial || !next) throw new Error('expected two results')
  first.clear(initial.id)
  second.see(['check-in'])
  second.clear('first-time')
  second.clear('first-time')
  const saved = trayStore(storage.view('restarted')).get()
  expect(saved.cleared).toEqual(['first-time', initial.id])
  expect(saved.seen).toContain('check-in')
  expect(saved.seen).not.toContain(next.id)
  storage.deliver('first', false)
  expect(first.get()).toEqual(saved)
  stop()
  second.clear(next.id)
  storage.deliver('first', false)
  expect(first.get()).toEqual(saved)
})
