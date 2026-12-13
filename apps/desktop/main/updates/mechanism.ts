/**
 * Builds the update mechanism the update plan names, with its OS-facing pieces. The only
 * processes started outside the child registry are the two hand-offs (App Installer's
 * PowerShell, `hermes update --desktop-handoff`): each must outlive the app to do its job.
 */

import { app, net, shell } from 'electron'
import type { UpdateStatus } from '@hermes/desktop-ipc'
import { spawn } from 'node:child_process'
import { mkdir, writeFile } from 'node:fs/promises'
import { closeSync, mkdirSync, openSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { relaunchTarget } from '../appimage.ts'
import type { ChildRegistry } from '../children.ts'
import type { Identity } from '../identity.ts'
import type { Logger } from '../log.ts'
import { FeedMechanism } from './feed.ts'
import { HandoffMechanism } from './handoff.ts'
import type { UpdatePlan } from './plan.ts'
import { handoffLog, recordHandoff } from './report.ts'
import { AppInstallerMechanism, StoreMechanism } from './windows.ts'
import type { UpdateMechanism } from './updater.ts'

export interface MechanismDeps {
  readonly identity: Identity
  readonly children: ChildRegistry
  readonly log: Logger
  readonly hermes: () => string | null
  readonly emit: (status: UpdateStatus) => void
  /** Quits through the lifecycle; `exit` (when given) replaces the plain exit once children are stopped. */
  readonly quit: (exit?: () => void) => void
  /** The Hermes home (the hand-off's log goes under its `logs/`) and the user-data folder. */
  readonly hermesHome: string
  readonly userData: string
}

const CHECK_TIMEOUT_MS = 60_000

function detached(command: string, args: readonly string[], log: number | 'ignore' = 'ignore'): void {
  const child = spawn(command, args, { detached: true, stdio: ['ignore', log, log], windowsHide: true })
  child.unref()
}

/** `hermes update --desktop-handoff` writing to `logs/desktop-update-handoff.log`, which the report opens. */
function detachedToLog(home: string) {
  return (command: string, args: readonly string[]): void => {
    const path = handoffLog(home)
    mkdirSync(dirname(path), { recursive: true })
    const fd = openSync(path, 'a')
    try {
      detached(command, args, fd)
    } finally {
      closeSync(fd)
    }
  }
}

function runToEnd(
  children: ChildRegistry,
  command: string,
  args: readonly string[],
): Promise<{ code: number | null; stdout: string }> {
  const child = children.spawn(`hermes ${args.join(' ')}`, command, args, {
    stdio: ['ignore', 'pipe', 'ignore'],
    windowsHide: true,
  })
  let stdout = ''
  child.process.stdout?.on('data', (chunk: Buffer) => {
    if (stdout.length < 1 << 16) stdout += chunk.toString('utf8')
  })
  const timer = setTimeout(() => child.process.kill('SIGKILL'), CHECK_TIMEOUT_MS)
  return child.process.exited.then(code => {
    clearTimeout(timer)
    return { code, stdout }
  })
}

export async function mechanismFor(plan: UpdatePlan, deps: MechanismDeps): Promise<UpdateMechanism | null> {
  const current = app.getVersion()
  const { log } = deps
  switch (plan.kind) {
    case 'none':
      return null
    case 'feed': {
      const { autoUpdater } = await import('electron-updater')
      autoUpdater.forceDevUpdateConfig = !app.isPackaged
      return new FeedMechanism({
        client: autoUpdater,
        url: plan.url,
        channel: plan.channel,
        current,
        log,
        emit: deps.emit,
        installOnQuit: install => deps.quit(install),
      })
    }
    case 'app-installer': {
      const msix = deps.identity.msix
      if (msix === null) return null
      return new AppInstallerMechanism({
        descriptorUrl: plan.descriptorUrl,
        current,
        msix,
        log,
        fetchText: async url => {
          const response = await net.fetch(url, { cache: 'no-store' })
          if (!response.ok) throw new Error(`the update feed answered ${response.status}`)
          return response.text()
        },
        save: async text => {
          const dir = join(app.getPath('temp'), 'hermes-update')
          await mkdir(dir, { recursive: true })
          const path = join(dir, 'Hermes.appinstaller')
          await writeFile(path, text)
          return path
        },
        runDetached: script =>
          detached('powershell.exe', ['-NoProfile', '-ExecutionPolicy', 'Bypass', '-Command', script]),
        quit: () => deps.quit(),
      })
    }
    case 'store':
      return new StoreMechanism(current, uri => shell.openExternal(uri))
    case 'handoff':
      return new HandoffMechanism({
        current,
        hermes: deps.hermes,
        run: (command, args) => runToEnd(deps.children, command, args),
        runDetached: detachedToLog(deps.hermesHome),
        recordHandoff: () => recordHandoff(deps.userData, process.pid),
        pid: process.pid,
        relaunch: {
          command: relaunchTarget(process.execPath, process.env),
          args: app.isPackaged ? [] : [app.getAppPath()],
        },
        quit: () => deps.quit(),
        log,
      })
  }
}
