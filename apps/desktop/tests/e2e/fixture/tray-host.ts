/**
 * A tray host for tests: a private, bare session bus (no service files, so nothing on it is ever
 * activated) with `tray-watcher.py` owning org.kde.StatusNotifierWatcher, as a KDE or XFCE panel
 * does. Point an app at it with `DBUS_SESSION_BUS_ADDRESS`.
 */

import { spawn } from 'node:child_process'
import { mkdtempSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { HERMES } from './real-backend.ts'

const PYTHON = join(HERMES, '..', 'python')
const WATCHER = join(import.meta.dir, 'tray-watcher.py')

export interface TrayHost {
  readonly address: string
  /** How many tray icons registered with the host so far. */
  registrations(): number
  /** The panel goes away: the watcher leaves the bus, which stays up. */
  leave(): void
  stop(): void
}

const until = async <T>(probe: () => T | null, ms: number, what: string): Promise<T> => {
  const deadline = Date.now() + ms
  for (;;) {
    const value = probe()
    if (value !== null) return value
    if (Date.now() > deadline) throw new Error(`timed out waiting for ${what}`)
    // oxlint-disable-next-line no-await-in-loop -- polling
    await Bun.sleep(25)
  }
}

export async function startTrayHost(tmp: string): Promise<TrayHost> {
  const dir = mkdtempSync(join(tmp, 'tray-bus-'))
  const config = join(dir, 'bus.conf')
  writeFileSync(
    config,
    `<busconfig><type>session</type><listen>unix:dir=${dir}</listen><auth>EXTERNAL</auth>` +
      '<policy context="default"><allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/>' +
      '<allow own="*"/></policy></busconfig>',
  )
  const bus = spawn('dbus-daemon', [`--config-file=${config}`, '--nofork', '--print-address=1'], {
    stdio: ['ignore', 'pipe', 'inherit'],
  })
  let printed = ''
  bus.stdout?.on('data', chunk => (printed += String(chunk)))
  const address = await until(() => printed.split('\n')[0]?.trim() || null, 5000, 'the session bus address')
  const watcher = spawn(PYTHON, ['-I', WATCHER], {
    stdio: ['ignore', 'pipe', 'inherit'],
    env: { ...process.env, DBUS_SESSION_BUS_ADDRESS: address },
  })
  let log = ''
  watcher.stdout?.on('data', chunk => (log += String(chunk)))
  await until(() => (log.includes('ready') ? true : null), 5000, 'the tray watcher')
  return {
    address,
    registrations: () => log.match(/call RegisterStatusNotifierItem/g)?.length ?? 0,
    leave: () => watcher.kill('SIGKILL'),
    stop: () => {
      watcher.kill('SIGKILL')
      bus.kill('SIGKILL')
    },
  }
}
