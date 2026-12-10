/**
 * Builds the update mechanism the update plan names, with its OS-facing pieces. The only
 * processes started outside the child registry are the two hand-offs (App Installer's
 * PowerShell, `hermes update --desktop-handoff`): each must outlive the app to do its job.
 */

import { app, net, shell } from 'electron'
import type { UpdateStatus } from '@hermes/desktop-ipc'
import { spawn } from 'node:child_process'
import { mkdir, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import type { ChildRegistry } from './children.ts'
import type { Identity } from './identity.ts'
import type { Logger } from './log.ts'
import { FeedMechanism } from './update-feed.ts'
import { HandoffMechanism } from './update-handoff.ts'
import type { UpdatePlan } from './update-plan.ts'
import { AppInstallerMechanism, StoreMechanism } from './update-windows.ts'
import type { UpdateMechanism } from './updater.ts'

export interface MechanismDeps {
  readonly identity: Identity
  readonly children: ChildRegistry
  readonly log: Logger
  readonly hermes: () => string | null
  readonly emit: (status: UpdateStatus) => void
  /** Quits through the lifecycle; `exit` (when given) replaces the plain exit once children are stopped. */
  readonly quit: (exit?: () => void) => void
}

const CHECK_TIMEOUT_MS = 60_000

function detached(command: string, args: readonly string[]): void {
  const child = spawn(command, args, { detached: true, stdio: 'ignore', windowsHide: true })
  child.unref()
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
        runDetached: detached,
        pid: process.pid,
        relaunch: {
          command: process.env['APPIMAGE'] ?? process.execPath,
          args: app.isPackaged ? [] : [app.getAppPath()],
        },
        quit: () => deps.quit(),
        log,
      })
  }
}
