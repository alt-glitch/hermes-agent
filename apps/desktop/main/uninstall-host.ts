/**
 * The uninstaller (`uninstall.ts`) with Electron's and the OS's pieces: the summary runs as a child
 * of the registry (stopped at quit like any other), the cleanup script goes to the temp folder and
 * runs detached, outside the registry, since it must outlive the app.
 */

import { app, shell } from 'electron'
import type { JsonRecord } from '@hermes/desktop-ipc'
import { spawn } from 'node:child_process'
import { writeFileSync } from 'node:fs'
import { join } from 'node:path'
import type { ChildRegistry } from './children.ts'
import type { Located } from './locate.ts'
import type { Logger } from './log.ts'
import { Uninstaller } from './uninstall.ts'

export interface UninstallHost {
  readonly platform: NodeJS.Platform
  readonly stamp: JsonRecord | null
  readonly hermesHome: string
  readonly children: ChildRegistry
  readonly env: NodeJS.ProcessEnv
  readonly locate: () => Located | null
  readonly protectEdits: () => boolean
  readonly quit: () => void
  readonly log: Logger
}

export function uninstaller(host: UninstallHost): Uninstaller {
  return new Uninstaller({
    platform: host.platform,
    packaged: app.isPackaged,
    stamp: host.stamp,
    execPath: process.execPath,
    env: process.env,
    hermesHome: host.hermesHome,
    userData: app.getPath('userData'),
    pid: process.pid,
    locate: host.locate,
    run: (command, args, timeoutMs) => {
      const child = host.children.spawn(`hermes ${args.join(' ')}`, command, args, {
        env: { ...host.env, HERMES_HOME: host.hermesHome, NO_COLOR: '1' },
        stdio: ['ignore', 'pipe', 'ignore'],
        windowsHide: true,
      })
      let stdout = ''
      child.process.stdout?.on('data', (chunk: Buffer) => {
        if (stdout.length < 1 << 16) stdout += chunk.toString('utf8')
      })
      const timer = setTimeout(() => child.process.kill('SIGKILL'), timeoutMs)
      return child.process.exited.then(code => {
        clearTimeout(timer)
        return { code, stdout }
      })
    },
    writeScript: (name, text) => {
      const path = join(app.getPath('temp'), name)
      writeFileSync(path, text, { mode: 0o755 })
      return path
    },
    spawnDetached: (command, args) => {
      const child = spawn(command, args, {
        detached: true,
        stdio: 'ignore',
        windowsHide: true,
        env: { ...host.env, HERMES_HOME: host.hermesHome },
      })
      child.unref()
    },
    protectEdits: host.protectEdits,
    quit: host.quit,
    openAppsSettings: () => shell.openExternal('ms-settings:appsfeatures'),
    log: host.log,
  })
}
