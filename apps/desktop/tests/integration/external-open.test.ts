/**
 * Opening things outside the app (`main/external-open.ts`), as `main`'s external-open.ts and
 * local-filesystem-path.ts do, on real files in a scratch folder with the OS openers faked. Bug
 * classes from main's fix history, each with a check below:
 * - #126939: inside WSL a link goes to the Windows browser as ONE rundll32 argument; `cmd /c start`
 *   split `?a=1&b=2` at the `&` (an injection and a broken link); quotes, spaces and control
 *   characters are refused; rundll32 failing to start falls back to the Linux opener;
 * - hermes-agent 80946 / 84361: a bare local path (`/…`, `~/…`, `C:\…`, `\\server\…`) is a file to
 *   open, not an invalid URL; `//host/x` is a web address, never a path;
 * - an agent-written link to something the OS would run (`setup.exe`, `run.command`, an
 *   extensionless executable, a `notes.pdf` linking to `Tool.app`) is shown in its folder, never run;
 * - #122027: a path that is not there answers false before the OS is asked (a reveal of nothing is
 *   silently a no-op on macOS); #53170: a file the OS cannot open is shown in its folder.
 */

import { afterAll, expect, test } from 'bun:test'
import { chmodSync, mkdirSync, mkdtempSync, rmSync, symlinkSync, writeFileSync } from 'node:fs'
import { realpath, stat } from 'node:fs/promises'
import { join } from 'node:path'
import { pathToFileURL } from 'node:url'
import {
  isLaunchable,
  isUnsafeWslArgument,
  openOutside,
  openTarget,
  type OpenerDeps,
  type PathFacts,
} from '../../main/external-open.ts'

const TMP = process.env['DESKTOP_TEST_TMP'] ?? '/home/dev/workspaces/_refs/tmp/desktop-main'
mkdirSync(TMP, { recursive: true })
const root = mkdtempSync(join(TMP, 'external-open-'))
afterAll(() => rmSync(root, { recursive: true, force: true }))

const inspect = async (path: string): Promise<PathFacts | null> => {
  const info = await stat(path).catch(() => null)
  if (info === null) return null
  return {
    real: await realpath(path).catch(() => null),
    executableFile: info.isFile() && (info.mode & 0o111) !== 0,
  }
}

interface Calls {
  readonly external: string[]
  readonly spawned: string[][]
  readonly opened: string[]
  readonly revealed: string[]
}

function deps(over: Partial<OpenerDeps> & { openPathAnswer?: string; spawnFails?: boolean } = {}): {
  deps: OpenerDeps
  calls: Calls
} {
  const calls: Calls = { external: [], spawned: [], opened: [], revealed: [] }
  return {
    calls,
    deps: {
      platform: 'linux',
      wsl: false,
      home: root,
      openExternal: url => {
        calls.external.push(url)
        return Promise.resolve()
      },
      spawnDetached: (command, args, failed) => {
        calls.spawned.push([command, ...args])
        if (over.spawnFails === true) failed()
      },
      openPath: path => {
        calls.opened.push(path)
        return Promise.resolve(over.openPathAnswer ?? '')
      },
      reveal: path => void calls.revealed.push(path),
      resolve: path => Promise.resolve(path.startsWith('~/') ? join(root, path.slice(2)) : path),
      inspect,
      log: () => undefined,
      ...over,
    },
  }
}

test('what a raw link names', () => {
  expect(openTarget('https://example.com/a?b=1&c=2', 'linux')).toEqual({
    kind: 'web',
    url: 'https://example.com/a?b=1&c=2',
  })
  expect(openTarget('  mailto:a@b.c ', 'linux')).toEqual({ kind: 'web', url: 'mailto:a@b.c' })
  expect(openTarget('//cdn.example.com/img.png', 'linux')).toEqual({
    kind: 'web',
    url: 'https://cdn.example.com/img.png',
  })
  for (const path of [
    '/home/u/report.pdf',
    '///tmp/x',
    '~/notes.md',
    'C:\\Users\\u\\a.txt',
    'C:/a.txt',
    '\\\\server\\share\\a',
  ])
    expect(openTarget(path, 'linux')).toEqual({ kind: 'path', path })
  expect(openTarget('file:///tmp/a%20b.txt', 'linux')).toEqual({ kind: 'file', path: '/tmp/a b.txt' })
  for (const refused of [
    '',
    'javascript:alert(1)',
    'hermes://open/x',
    'vscode://file/x',
    'not a url',
    'ftp://x/y',
  ])
    expect(openTarget(refused, 'linux')).toBeNull()
})

test('a NUL or a Windows device path is never a link (main rejectUnsafePathSyntax)', async () => {
  for (const unsafe of [
    '\\\\?\\C:\\Windows\\notepad.exe',
    '\\\\.\\PhysicalDrive0',
    '//./pipe/x',
    'C:\\x\\GLOBALROOT\\Device\\HarddiskVolume1',
    '/tmp/a\u0000b',
    'file:///tmp/a%00b',
    'file://?/C:/x',
  ])
    expect(openTarget(unsafe, 'win32')).toBeNull()
  // A plain UNC share is still a path.
  expect(openTarget('\\\\server\\share\\a.txt', 'win32')).toEqual({
    kind: 'path',
    path: '\\\\server\\share\\a.txt',
  })
  const none = deps()
  expect(await openOutside('\\\\.\\PhysicalDrive0', none.deps)).toBe(false)
  expect(none.calls).toEqual({ external: [], spawned: [], opened: [], revealed: [] })
})

test('files the OS would run are recognized, documents are not', () => {
  const plain: PathFacts = { real: null, executableFile: false }
  for (const name of ['setup.exe', 'run.command', 'Tool.app', 'x.AppImage', 'install.sh', 'a.desktop'])
    expect(isLaunchable(`/d/${name}`, 'linux', plain)).toBe(true)
  // Windows drops trailing dots and reads name:stream as the name.
  expect(isLaunchable('C:\\d\\setup.exe.', 'win32', plain)).toBe(true)
  expect(isLaunchable('C:\\d\\setup.exe::$DATA', 'win32', plain)).toBe(true)
  expect(isLaunchable('/d/notes.pdf', 'linux', plain)).toBe(false)
  // A document that links to an app is the app.
  expect(
    isLaunchable('/d/notes.pdf', 'darwin', { real: '/Applications/Tool.app', executableFile: false }),
  ).toBe(true)
  // An extensionless executable is a program; an executable document (WSL /mnt/c) is a document.
  expect(isLaunchable('/d/tool', 'linux', { real: null, executableFile: true })).toBe(true)
  expect(isLaunchable('/d/readme.md', 'linux', { real: null, executableFile: true })).toBe(false)
  expect(isLaunchable('C:\\d\\tool', 'win32', { real: null, executableFile: true })).toBe(false)
})

test('inside WSL a link goes to the Windows browser as one argument (#126939)', async () => {
  const url = 'https://example.com/search?a=1&b=2|c^d%PATH%'
  expect(isUnsafeWslArgument(url)).toBe(false)
  const wsl = deps({ wsl: true })
  expect(await openOutside(url, wsl.deps)).toBe(true)
  expect(wsl.calls.spawned).toEqual([['rundll32.exe', 'url.dll,FileProtocolHandler', url]])
  expect(wsl.calls.external).toEqual([])
  for (const unsafe of ['https://x.com/a"b', 'https://x.com/a b', 'https://x.com/a\tb'])
    expect(isUnsafeWslArgument(unsafe)).toBe(true)
  const quoted = deps({ wsl: true })
  expect(await openOutside('https://x.com/"; calc', quoted.deps)).toBe(true)
  // The URL parser escapes the quote and space: what reaches rundll32 is still one safe argument.
  expect(quoted.calls.spawned[0]?.[2]).toBe('https://x.com/%22;%20calc')
  // rundll32 missing: the Linux opener gets it.
  const missing = deps({ wsl: true, spawnFails: true })
  expect(await openOutside(url, missing.deps)).toBe(true)
  expect(missing.calls.external).toEqual([url])
  // Outside WSL the system browser opens it directly.
  const plain = deps()
  expect(await openOutside(url, plain.deps)).toBe(true)
  expect(plain.calls.external).toEqual([url])
  expect(plain.calls.spawned).toEqual([])
})

test('a local path opens with its application, a launchable one or a file: link is shown in its folder', async () => {
  const doc = join(root, 'report.pdf')
  writeFileSync(doc, '%PDF')
  const tool = join(root, 'tool')
  writeFileSync(tool, '#!/bin/sh\necho hi\n')
  chmodSync(tool, 0o755)
  const app = join(root, 'Tool.app')
  mkdirSync(app)
  const disguised = join(root, 'notes.pdf')
  symlinkSync(app, disguised)

  const opened = deps()
  expect(await openOutside(doc, opened.deps)).toBe(true)
  expect(await openOutside('~/report.pdf', opened.deps)).toBe(true)
  expect(opened.calls.opened).toEqual([doc, doc])
  expect(opened.calls.revealed).toEqual([])

  const shown = deps()
  for (const launchable of [tool, app, disguised])
    expect(await openOutside(launchable, shown.deps)).toBe(true)
  expect(await openOutside(pathToFileURL(doc).toString(), shown.deps)).toBe(true)
  expect(shown.calls.opened).toEqual([])
  expect(shown.calls.revealed).toEqual([tool, app, disguised, doc])
})

test('a missing path asks nothing of the OS (#122027); one the OS cannot open is shown (#53170)', async () => {
  const none = deps()
  expect(await openOutside(join(root, 'gone.pdf'), none.deps)).toBe(false)
  expect(await openOutside(pathToFileURL(join(root, 'gone.pdf')).toString(), none.deps)).toBe(false)
  expect([none.calls.opened, none.calls.revealed, none.calls.external]).toEqual([[], [], []])
  const archive = join(root, 'bundle.7z')
  writeFileSync(archive, '7z')
  const failing = deps({ openPathAnswer: 'No application is associated' })
  expect(await openOutside(archive, failing.deps)).toBe(true)
  expect(failing.calls.opened).toEqual([archive])
  expect(failing.calls.revealed).toEqual([archive])
  // Refused schemes never reach any opener.
  const refused = deps()
  expect(await openOutside('javascript:alert(1)', refused.deps)).toBe(false)
  expect(refused.calls).toEqual({ external: [], spawned: [], opened: [], revealed: [] })
})
