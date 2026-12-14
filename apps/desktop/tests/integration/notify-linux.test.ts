/**
 * Linux notifications over a real session bus: a private `dbus-daemon` and a notification service
 * written with the same library, answering (or not) as a daemon would.
 *
 * Bug classes from `main`'s history: the main process froze for 25 s per notification when the
 * service did not answer (326ce363a3); a failure against a daemon that was being replaced armed the
 * cooldown and dropped the new daemon's notifications (c93b157249); "can notify" answered true with
 * no service on the bus (af6bb72497); a notification closed by the daemon kept its handler
 * (ab4455d965).
 */

import { afterAll, beforeAll, describe, expect, test } from 'bun:test'
import { spawn, type ChildProcess } from 'node:child_process'
import { createInterface } from 'node:readline'
import { createClient } from 'dbus-native'
import type { MessageBus } from 'dbus-native'
import { linuxNotifier, type Toast } from '../../main/notify/linux.ts'

const SERVICE = 'org.freedesktop.Notifications'
const PATH = '/org/freedesktop/Notifications'
const TIMEOUT_MS = 400

let daemon: ChildProcess
let address = ''

beforeAll(async () => {
  daemon = spawn('dbus-daemon', ['--session', '--nofork', '--print-address=1'], {
    stdio: ['ignore', 'pipe', 'inherit'],
  })
  const stdout = daemon.stdout
  if (stdout === null) throw new Error('dbus-daemon has no stdout')
  const lines = createInterface({ input: stdout })
  address = await new Promise<string>(resolve => lines.once('line', resolve))
})

afterAll(() => {
  daemon.kill()
})

interface Notified {
  readonly id: number
  readonly title: string
  readonly body: string
  readonly actions: readonly string[]
  readonly hints: Readonly<Record<string, unknown>>
}

/** A notification service on the private bus. `answer: false` never replies to Notify. */
async function service({ answer = true, capabilities = ['actions', 'body'] } = {}) {
  const bus: MessageBus = createClient({ busAddress: address })
  const notified: Notified[] = []
  const closed: number[] = []
  const waiting: ((value: Notified) => void)[] = []
  const closing: ((id: number) => void)[] = []
  let next = 1
  bus.exportInterface(
    {
      GetCapabilities: () => capabilities,
      GetServerInformation: () => ['stub', 'hermes', '1', '1.2'],
      Notify: (
        _app: string,
        _replaces: number,
        _icon: string,
        title: string,
        body: string,
        actions: string[],
        hints: Record<string, unknown>,
      ) => {
        const entry = { id: next++, title, body, actions, hints }
        notified.push(entry)
        for (const resolve of waiting.splice(0)) resolve(entry)
        return answer ? entry.id : new Promise<never>(() => undefined)
      },
      CloseNotification: (id: number) => {
        closed.push(id)
        for (const resolve of closing.splice(0)) resolve(id)
      },
    },
    PATH,
    {
      name: SERVICE,
      methods: {
        GetCapabilities: ['', 'as', [], ['caps']],
        GetServerInformation: ['', 'ssss', [], ['name', 'vendor', 'version', 'spec']],
        Notify: ['susssasa{sv}i', 'u', [], ['id']],
        CloseNotification: ['u', '', [], []],
      },
      signals: { ActionInvoked: ['us', 'id', 'key'], NotificationClosed: ['uu', 'id', 'reason'] },
    },
  )
  const name = await bus.ownName(SERVICE)
  expect(name.isPrimaryOwner).toBe(true)
  return {
    notified,
    closed,
    /** The next Notify this service receives. */
    nextNotify: () => new Promise<Notified>(resolve => waiting.push(resolve)),
    /** The next CloseNotification this service receives. */
    nextClose: () => new Promise<number>(resolve => closing.push(resolve)),
    action: (id: number, key: string) => bus.sendSignal(PATH, SERVICE, 'ActionInvoked', 'us', [id, key]),
    dismissed: (id: number) => bus.sendSignal(PATH, SERVICE, 'NotificationClosed', 'uu', [id, 2]),
    stop: async () => {
      await name.release()
      bus.connection.end()
    },
  }
}

const once = (toast: Toast, event: 'click' | 'action' | 'close' | 'failed') =>
  new Promise<unknown>(resolve => toast.once(event, (...args: unknown[]) => resolve(args[0])))

/** The longest gap between 10 ms ticks while `work` runs: how long the event loop was blocked. */
async function stall<T>(work: Promise<T>): Promise<{ value: T; worstMs: number }> {
  let last = performance.now()
  let worstMs = 0
  const tick = setInterval(() => {
    const now = performance.now()
    worstMs = Math.max(worstMs, now - last)
    last = now
  }, 10)
  try {
    return { value: await work, worstMs }
  } finally {
    clearInterval(tick)
  }
}

describe('Linux notifications over the session bus', () => {
  test('shows the title, body and buttons; a button and a body click come back, and the toast closes', async () => {
    const stub = await service()
    const notifier = linuxNotifier({ busAddress: address, timeoutMs: TIMEOUT_MS })
    try {
      const toast = notifier.create({
        title: 'Approval needed',
        body: 'rm -rf build',
        silent: true,
        actions: ['Approve', 'Reject'],
      })
      expect(await toast.show()).toBe(true)
      const [shown] = stub.notified
      expect(shown?.title).toBe('Approval needed')
      expect(shown?.body).toBe('rm -rf build')
      expect(shown?.actions).toEqual(['default', 'View', '0', 'Approve', '1', 'Reject'])
      expect(shown?.hints['suppress-sound']).toBe(true)
      const action = once(toast, 'action')
      const firstClose = stub.nextClose()
      stub.action(shown?.id ?? 0, '1')
      expect(await action).toBe(1)
      expect(await firstClose).toBe(shown?.id ?? 0)

      const second = notifier.create({ title: 'Done', body: '', silent: false, actions: [] })
      expect(await second.show()).toBe(true)
      const clicked = once(second, 'click')
      const secondClose = stub.nextClose()
      stub.action(stub.notified[1]?.id ?? 0, 'default')
      await clicked
      // Used once, it is closed by us.
      expect(await secondClose).toBe(stub.notified[1]?.id ?? 0)
    } finally {
      notifier.dispose()
      await stub.stop()
    }
  })

  test('a service with no actions capability gets no buttons', async () => {
    const stub = await service({ capabilities: ['body'] })
    const notifier = linuxNotifier({ busAddress: address, timeoutMs: TIMEOUT_MS })
    try {
      expect(
        await notifier.create({ title: 't', body: 'b', silent: false, actions: ['Approve'] }).show(),
      ).toBe(true)
      expect(stub.notified[0]?.actions).toEqual([])
    } finally {
      notifier.dispose()
      await stub.stop()
    }
  })

  test('a service that never answers costs a failed notification, never a blocked main process', async () => {
    const stub = await service({ answer: false })
    const notifier = linuxNotifier({ busAddress: address, timeoutMs: TIMEOUT_MS, cooldownMs: 60_000 })
    try {
      const toast = notifier.create({ title: 'hung', body: '', silent: false, actions: [] })
      const failed = once(toast, 'failed')
      const { value, worstMs } = await stall(toast.show())
      expect(value).toBe(false)
      await failed
      expect(worstMs).toBeLessThan(TIMEOUT_MS)
      // The service that failed is still the current one: deliveries cool down, without a call.
      expect(await notifier.create({ title: 'next', body: '', silent: false, actions: [] }).show()).toBe(
        false,
      )
      expect(stub.notified.map(entry => entry.title)).toEqual(['hung'])
    } finally {
      notifier.dispose()
      await stub.stop()
    }
  })

  test('a failure against a daemon that was replaced does not cool the new daemon down', async () => {
    const old = await service({ answer: false })
    const notifier = linuxNotifier({ busAddress: address, timeoutMs: 5000, cooldownMs: 60_000 })
    try {
      const toast = notifier.create({ title: 'in flight', body: '', silent: false, actions: [] })
      const delivery = toast.show()
      await old.nextNotify()
      await old.stop()
      const replacement = await service()
      try {
        expect(await delivery).toBe(false)
        const after = notifier.create({ title: 'after the swap', body: '', silent: false, actions: [] })
        expect(await after.show()).toBe(true)
        expect(replacement.notified.map(entry => entry.title)).toEqual(['after the swap'])
      } finally {
        await replacement.stop()
      }
    } finally {
      notifier.dispose()
    }
  })

  test('a notification the daemon closed releases its handler', async () => {
    const stub = await service()
    const notifier = linuxNotifier({ busAddress: address, timeoutMs: TIMEOUT_MS })
    try {
      const toast = notifier.create({ title: 't', body: 'b', silent: false, actions: ['Open'] })
      expect(await toast.show()).toBe(true)
      const id = stub.notified[0]?.id ?? 0
      const closed = once(toast, 'close')
      stub.dismissed(id)
      await closed
      let acted = false
      toast.on('action', () => {
        acted = true
      })
      // A later button press for the same id (a daemon replaying it) reaches no one.
      stub.action(id, '0')
      const probe = notifier.create({ title: 'probe', body: '', silent: false, actions: [] })
      expect(await probe.show()).toBe(true)
      expect(acted).toBe(false)
    } finally {
      notifier.dispose()
      await stub.stop()
    }
  })

  test('can notify: only while a service owns the name', async () => {
    const notifier = linuxNotifier({ busAddress: address, timeoutMs: TIMEOUT_MS })
    try {
      expect(await notifier.available()).toBe(false)
      const stub = await service()
      expect(await notifier.available()).toBe(true)
      await stub.stop()
      expect(await notifier.available()).toBe(false)
    } finally {
      notifier.dispose()
    }
  })

  test('no bus at all: cannot notify, and a notification fails', async () => {
    const notifier = linuxNotifier({ busAddress: 'unix:path=/nonexistent/bus', timeoutMs: TIMEOUT_MS })
    try {
      expect(await notifier.available()).toBe(false)
      expect(await notifier.create({ title: 't', body: '', silent: false, actions: [] }).show()).toBe(false)
    } finally {
      notifier.dispose()
    }
  })

  test('quitting fails every notification still on screen', async () => {
    const stub = await service()
    const notifier = linuxNotifier({ busAddress: address, timeoutMs: TIMEOUT_MS })
    try {
      const toast = notifier.create({ title: 't', body: '', silent: false, actions: [] })
      expect(await toast.show()).toBe(true)
      const failed = once(toast, 'failed')
      notifier.dispose()
      await failed
    } finally {
      await stub.stop()
    }
  })
})
