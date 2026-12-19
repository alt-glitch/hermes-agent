/**
 * The main process entry. Before anything touches the user-data dir it fixes the product
 * identity and that dir, keeps Electron's default menu out, and decides the one instance; only
 * the primary goes on to load the app. A second launch hands its argv to the primary and exits.
 */

import { app, Menu, protocol } from 'electron'
import { existsSync, mkdirSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import type { Launches } from './app.ts'
import { identity } from './identity.ts'
import { claimInstance, lockAddress } from './instance.ts'
import type { Launch } from './instance.ts'
import { launchSwitches, readDesktopConfig } from './desktop-config.ts'
import { MEDIA_SCHEME } from './media.ts'
import type { Switch } from './desktop-config.ts'
import { isRemoteDisplay, LaunchRemedy, plan, readRecord, REMEDY_FILE, writeRecord } from './launch-remedy.ts'
import type { LaunchFacts } from './launch-remedy.ts'
import { readStartup } from './startup.ts'

// `hermes desktop` checks that Electron can start here at all (an AppArmor or sandbox refusal
// kills it before this line): reaching this line is the answer.
if (process.argv.includes('--hermes-sandbox-probe')) app.exit(0)

const startup = readStartup(process.argv, process.env, process.platform, app.isPackaged)
const appRoot = join(dirname(fileURLToPath(import.meta.url)), '..')

app.setName(identity.displayName)
const userData =
  startup.userDataDir ?? join(app.getPath('appData'), identity.userDataName + startup.dataDirSuffix)
app.setPath('userData', userData)
// Electron installs its default menu at will-finish-launching unless one is set first.
Menu.setApplicationMenu(null)
if (startup.cdpPort !== null) app.commandLine.appendSwitch('remote-debugging-port', String(startup.cdpPort))

// macOS delivers links through `open-url`, possibly before the app is ready: hold them.
const openUrls: string[] = []
let openUrlListener: ((url: string) => void) | null = null
app.on('open-url', (event, url) => {
  event.preventDefault()
  if (openUrlListener === null) openUrls.push(url)
  else openUrlListener(url)
})

const launch: Launch = { argv: process.argv, cwd: process.cwd() }
let launches: Launches | null = null

if (startup.platform === 'darwin') {
  // Chromium takes a kernel flock on macOS, so Electron's own lock has no stale state to judge.
  if (app.requestSingleInstanceLock(launch)) {
    const pending: Launch[] = []
    let listener: ((launch: Launch) => void) | null = null
    app.on('second-instance', (_event, argv, cwd) => {
      const next = { argv, cwd }
      if (listener === null) pending.push(next)
      else listener(next)
    })
    launches = {
      onLaunch: fn => {
        listener = fn
        for (const next of pending.splice(0)) fn(next)
      },
      onOpenUrl: fn => {
        openUrlListener = fn
        for (const url of openUrls.splice(0)) fn(url)
      },
    }
  }
} else {
  const claim = await claimInstance(lockAddress(userData, startup.platform), launch)
  if (claim.role === 'primary') {
    launches = {
      onLaunch: fn => claim.lock.onLaunch(fn),
      onOpenUrl: fn => {
        openUrlListener = fn
        for (const url of openUrls.splice(0)) fn(url)
      },
    }
  } else if (!claim.delivered) {
    process.stderr.write('Hermes is already running but did not answer; this launch exits.\n')
  }
}

// Renderers keep their process priority when hidden: throttling is decided per window (`stream-throttle.ts`).
app.commandLine.appendSwitch('disable-renderer-backgrounding')

const appendSwitch = ({ name, value }: Switch): void =>
  value === undefined ? app.commandLine.appendSwitch(name) : app.commandLine.appendSwitch(name, value)

if (launches === null) {
  app.exit(0)
} else {
  // Only the primary gets here: it alone reads the launch config and keeps the remedy record.
  protocol.registerSchemesAsPrivileged([
    {
      scheme: MEDIA_SCHEME,
      privileges: { standard: true, secure: true, stream: true, supportFetchAPI: true },
    },
  ])
  const config = await readDesktopConfig(startup.hermesHome)
  for (const flag of launchSwitches(config, process.argv)) appendSwitch(flag)
  const remedyPath = join(userData, REMEDY_FILE)
  const facts: LaunchFacts = {
    platform: process.platform,
    version: app.getVersion(),
    nvidia: process.platform === 'linux' && existsSync('/proc/driver/nvidia/version'),
    gpu: startup.gpu,
    remoteDisplay: isRemoteDisplay(process.platform, process.env),
    argv: process.argv,
  }
  const launchPlan = plan(readRecord(remedyPath), facts)
  mkdirSync(userData, { recursive: true })
  writeRecord(remedyPath, launchPlan.record)
  for (const flag of launchPlan.switches) appendSwitch(flag)
  if (launchPlan.relaunchWith !== null) {
    // The zygote is already sandboxed by now: only a fresh process can start without it.
    app.relaunch({ args: [...process.argv.slice(1), ...launchPlan.relaunchWith] })
    app.exit(0)
  } else {
    const { start } = await import('./app.ts')
    const context = {
      config,
      plan: launchPlan,
      remedy: new LaunchRemedy(launchPlan.record, facts),
      remedyPath,
    }
    // Not awaited: Electron holds `ready` until this module's top-level awaits settle, and
    // `start` itself waits for `ready`.
    start(startup, identity, launches, appRoot, context).catch((error: unknown) => {
      process.stderr.write(`Hermes failed to start: ${String(error)}\n`)
      app.exit(1)
    })
  }
}
