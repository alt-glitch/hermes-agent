/** The external opener (`external-open.ts`) with Electron's shell and the file system. */

import { shell } from 'electron'
import { spawn } from 'node:child_process'
import { realpath, stat } from 'node:fs/promises'
import { openOutside, type PathFacts } from './external-open.ts'
import type { Logger } from './log.ts'
import { canonical } from './workspace/paths.ts'

async function inspect(path: string): Promise<PathFacts | null> {
  const info = await stat(path).catch(() => null)
  if (info === null) return null
  const real = await realpath(path).catch(() => null)
  return { real, executableFile: info.isFile() && (info.mode & 0o111) !== 0 }
}

export function outsideOpener(input: {
  readonly platform: NodeJS.Platform
  readonly wsl: boolean
  readonly home: string
  readonly log: Logger
}): (raw: string) => Promise<boolean> {
  return raw =>
    openOutside(raw, {
      platform: input.platform,
      wsl: input.wsl,
      home: input.home,
      openExternal: url => shell.openExternal(url),
      spawnDetached: (command, args, failed) => {
        const child = spawn(command, args, { detached: true, stdio: 'ignore', windowsHide: true })
        child.once('error', failed)
        child.unref()
      },
      openPath: path => shell.openPath(path),
      reveal: path => shell.showItemInFolder(path),
      resolve: path => canonical(path, input.home),
      inspect,
      log: (message, fields) => input.log.warn('open', message, fields),
    })
}
