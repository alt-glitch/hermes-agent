import { expect, test } from 'bun:test'
import type { UpdateStatus } from '@hermes/desktop-ipc'
import { Updater } from '../../main/updates/updater.ts'
import { FeedMechanism } from '../../main/updates/feed.ts'
import { silent } from './fixtures/workspace.ts'

test('a staged download is only ready for its own version', async () => {
  let version = '1.0.1'
  let downloads = 0
  const feed = new FeedMechanism({
    current: '1.0.0',
    channel: 'stable',
    url: 'http://127.0.0.1/',
    log: silent,
    emit() {},
    installOnQuit() {
      throw new Error('unexpected install')
    },
    client: {
      autoDownload: false,
      autoInstallOnAppQuit: false,
      forceDevUpdateConfig: true,
      setFeedURL() {},
      on() {},
      quitAndInstall() {
        throw new Error('unexpected install')
      },
      checkForUpdates: async () => ({ updateInfo: { version } }),
      downloadUpdate: async () => ++downloads,
    },
  })
  expect((await feed.check()).state).toBe('available')
  expect((await feed.prestage()).state).toBe('ready')
  expect((await feed.check()).state).toBe('ready')
  version = '1.0.2'
  expect((await feed.check()).state).toBe('available')
  expect(await feed.prestage()).toMatchObject({ state: 'ready', next: '1.0.2' })
  expect(downloads).toBe(2)
})

test('a background download is shared with apply and cannot be replaced by a second check', async () => {
  const download = Promise.withResolvers<UpdateStatus>()
  const events: string[] = []
  let checks = 0
  let applies = 0
  const updater = new Updater(
    'starting',
    () => true,
    status => events.push(status.state),
  )
  const ready = { state: 'ready' as const, current: '1.0.0', next: '2.0.0' }
  updater.attach(
    {
      async check() {
        checks++
        return { ...ready, state: 'available', notes: null }
      },
      prestage: () => download.promise,
      async apply() {
        applies++
        return ready
      },
    },
    '1.0.0',
  )
  await updater.check(true)
  expect(updater.status.state).toBe('downloading')
  await updater.check(true)
  const one = updater.apply()
  const two = updater.apply()
  expect(applies).toBe(0)
  download.resolve(ready)
  await Promise.all([one, two])
  expect(checks).toBe(1)
  expect(applies).toBe(1)
  expect(events).toContain('ready')
  updater.stop()
})

test('a rejected update request reports the failure and permits retry', async () => {
  const updater = new Updater(
    'starting',
    () => true,
    () => {},
  )
  let offline = true
  updater.attach(
    {
      async check() {
        if (offline) throw new Error('feed offline')
        return { state: 'idle', current: '1.0.0', checkedAt: 1 }
      },
      async apply() {
        throw new Error('no update')
      },
    },
    '1.0.0',
  )
  expect(await updater.check(true)).toMatchObject({ state: 'failed', code: 'check-failed' })
  offline = false
  expect((await updater.check(true)).state).toBe('idle')
  updater.stop()
})
