/**
 * A desktop's notification service for tests: a private, bare session bus with a stand-in that
 * owns org.freedesktop.Notifications (written with the library the app uses). It records each
 * notification and can press its buttons, click it or dismiss it as a person would; `answer: false`
 * stands in for a hung daemon that never answers `Notify`. Point an app at it with
 * `DBUS_SESSION_BUS_ADDRESS`.
 */

import { spawn } from 'node:child_process'
import { mkdtempSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { createClient } from 'dbus-native'

const SERVICE = 'org.freedesktop.Notifications'
const PATH = '/org/freedesktop/Notifications'

export interface Shown {
  readonly id: number
  readonly title: string
  readonly body: string
  readonly actions: readonly string[]
}

export interface NotificationHost {
  readonly address: string
  readonly shown: readonly Shown[]
  /** Starts the stand-in service (none is on the bus until then). */
  serve(options?: { answer?: boolean }): Promise<void>
  /** The person presses a button (`key` is `default` for the body). */
  press(id: number, key: string): void
  stop(): void
}

export async function startNotificationHost(tmp: string): Promise<NotificationHost> {
  const dir = mkdtempSync(join(tmp, 'notify-bus-'))
  const config = join(dir, 'bus.conf')
  writeFileSync(
    config,
    `<busconfig><type>session</type><listen>unix:dir=${dir}</listen><auth>EXTERNAL</auth>` +
      '<policy context="default"><allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/>' +
      '<allow own="*"/></policy></busconfig>',
  )
  const daemon = spawn('dbus-daemon', [`--config-file=${config}`, '--nofork', '--print-address=1'], {
    stdio: ['ignore', 'pipe', 'inherit'],
  })
  const address = await new Promise<string>((resolve, reject) => {
    let printed = ''
    daemon.stdout?.on('data', chunk => {
      printed += String(chunk)
      const line = printed.split('\n')
      if (line.length > 1 && line[0]) resolve(line[0].trim())
    })
    daemon.once('exit', code => reject(new Error(`dbus-daemon exited ${String(code)}`)))
  })
  const shown: Shown[] = []
  const bus = createClient({ busAddress: address })
  let next = 1
  return {
    address,
    shown,
    serve: async ({ answer = true } = {}) => {
      bus.exportInterface(
        {
          GetCapabilities: () => ['actions', 'body'],
          GetServerInformation: () => ['stand-in', 'hermes', '1', '1.2'],
          Notify: (
            _app: string,
            _id: number,
            _icon: string,
            title: string,
            body: string,
            actions: string[],
          ) => {
            const id = next++
            shown.push({ id, title, body, actions })
            return answer ? id : new Promise<never>(() => undefined)
          },
          CloseNotification: () => undefined,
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
      await bus.ownName(SERVICE)
    },
    press: (id, key) => bus.sendSignal(PATH, SERVICE, 'ActionInvoked', 'us', [id, key]),
    stop: () => {
      bus.connection.end()
      daemon.kill('SIGKILL')
    },
  }
}
