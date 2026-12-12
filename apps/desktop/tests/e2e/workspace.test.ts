/**
 * The workspace features in the real app, as flows: a terminal from start to exit, a change
 * from status through diff, stage and commit, files written, renamed, watched and trashed, and a
 * quit while a terminal (with a job that ignores hangups) and a git push (held by a slow
 * pre-push hook) are both live, which must leave no process behind.
 *
 * The app starts with `/bin/sh` as its terminal shell and its own XDG data folder so the trash
 * is ours. No folder is granted beforehand: any folder opens, as in `main`.
 */

import { afterEach, describe, expect, test } from 'bun:test'
import { spawn } from 'node:child_process'
import { existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import {
  alive,
  App,
  describeProcess,
  Driver,
  FIXTURE,
  freePort,
  Page,
  stopStandins,
  TMP,
  until,
} from './harness.ts'
import { git, makeRepository } from './rows/workspace.ts'

let app: App | undefined

afterEach(async () => {
  await app?.kill()
  if (app !== undefined) stopStandins(app.dir)
  app = undefined
})

interface Launched {
  readonly d: Driver
  readonly root: string
}

async function launch(): Promise<Launched> {
  mkdirSync(TMP, { recursive: true })
  const dir = mkdtempSync(join(TMP, 'e2e-'))
  const root = join(dir, 'work', 'project')
  makeRepository(root)
  mkdirSync(join(dir, 'xdg'), { recursive: true })
  app = await App.launch({ dir, env: { HERMES_DESKTOP_SHELL: '/bin/sh', XDG_DATA_HOME: join(dir, 'xdg') } })
  return { d: new Driver(app, await app.firstPage()), root }
}

/** Everything the terminal printed so far. */
async function screen(d: Driver, id: string): Promise<string> {
  return ((await d.pushes('terminal.output')) as { id: string; data: string }[])
    .filter(o => o.id === id)
    .map(o => o.data)
    .join('')
}

const shows = (d: Driver, id: string, text: string, what: string): Promise<true> =>
  until(async () => ((await screen(d, id)).includes(text) ? true : null), 10_000, what)

describe('workspace', () => {
  test('a terminal: start, echo, resize, exit', async () => {
    const { d, root } = await launch()
    const started = await d.invoke<{ ok: boolean; id: string; shell: string; cwd: string }>(
      'terminal.start',
      {
        cwd: root,
        cols: 80,
        rows: 24,
      },
    )
    expect(started).toMatchObject({ ok: true, shell: 'sh', cwd: root })
    // Output before the attach is held, not lost.
    await d.send('terminal.write', { id: started.id, data: 'echo hi\n' })
    await Bun.sleep(300)
    expect(await screen(d, started.id)).toBe('')
    await d.send('terminal.attach', { id: started.id })
    await shows(d, started.id, 'hi\r\n', 'the echo')
    await d.send('terminal.resize', { id: started.id, cols: 120, rows: 40 })
    await d.send('terminal.write', { id: started.id, data: 'stty size; pwd\n' })
    await shows(d, started.id, '40 120', 'the new size')
    expect(await screen(d, started.id)).toContain(root)
    await d.send('terminal.write', { id: started.id, data: 'exit\n' })
    const exit = await until(
      async () =>
        ((await d.pushes('terminal.exited')) as { id: string; code: number | null }[]).find(
          e => e.id === started.id,
        ) ?? null,
      10_000,
      'the exit',
    )
    expect(exit.code).toBe(0)
  }, 60_000)

  test('git: status, diff, stage, commit', async () => {
    const { d, root } = await launch()
    writeFileSync(join(root, 'README.md'), '# project\nmore\n')
    writeFileSync(join(root, 'new.txt'), 'new\n')
    const before = await d.invoke<{ unstaged: number; untracked: number; added: number }>('git.status', {
      repo: root,
    })
    expect(before).toMatchObject({ unstaged: 1, untracked: 1, added: 2 })
    expect(await d.invoke('git.diff', { repo: root, file: 'README.md', scope: 'head' })).toContain('+more')
    await d.invoke('git.stage', { repo: root, files: ['README.md'] })
    expect(await d.invoke('git.diff', { repo: root, file: 'README.md', scope: 'staged' })).toContain('+more')
    // Only the staged file goes in: something is staged.
    await d.invoke('git.commit', { repo: root, message: 'readme', push: false })
    expect(git(root, 'show', '--name-only', '--format=%s', 'HEAD').trim().split('\n')).toEqual([
      'readme',
      '',
      'README.md',
    ])
    const after = await d.invoke<{ changed: number; untracked: number }>('git.status', { repo: root })
    expect(after).toMatchObject({ changed: 1, untracked: 1 })
  }, 60_000)

  test('files: write, read, list, rename, watch, trash', async () => {
    const { d, root } = await launch()
    const file = join(root, 'notes.md')
    expect(await d.invoke('fs.writeText', { path: file, text: 'v1' })).toEqual({ ok: true, value: file })
    const watch = await d.invoke<{ ok: boolean; value: string }>('watch.start', { path: file })
    expect(watch.ok).toBe(true)
    await d.invoke('fs.writeText', { path: file, text: 'v2' })
    await until(
      async () =>
        ((await d.pushes('watch.changed')) as { id: string; exists: boolean }[]).find(
          c => c.id === watch.value && c.exists,
        ) ?? null,
      5000,
      'the change',
    )
    const read = await d.invoke<{ value: { text: string } }>('fs.readText', { path: file })
    expect(read.value.text).toBe('v2')
    const renamed = await d.invoke<{ value: string }>('fs.rename', { path: file, name: 'plan.md' })
    expect(renamed.value).toBe(join(root, 'plan.md'))
    await until(
      async () =>
        ((await d.pushes('watch.changed')) as { id: string; exists: boolean }[]).find(
          c => c.id === watch.value && !c.exists,
        ) ?? null,
      5000,
      'the watched file going away',
    )
    await d.send('watch.stop', { id: watch.value })
    const listed = await d.invoke<{ value: { name: string }[] }>('fs.list', { path: root })
    expect(listed.value.map(e => e.name)).toEqual(['plan.md', 'README.md'])
    expect(await d.invoke('fs.trash', { path: join(root, 'plan.md') })).toEqual({ ok: true, value: null })
    expect(existsSync(join(root, 'plan.md'))).toBe(false)
    expect(readdirSync(join(root, '..', '..', 'xdg', 'Trash', 'files'))).toEqual(['plan.md'])
  }, 60_000)

  test('a quit with a live terminal and a running git child leaves no process', async () => {
    const { d, root } = await launch()
    const running = app as App
    // A push that the repository's pre-push hook holds, with a grandchild of its own.
    writeFileSync(join(root, '.git', 'hooks', 'pre-push'), '#!/bin/sh\nsleep 600 &\nsleep 600\n', {
      mode: 0o755,
    })
    const started = await d.invoke<{ id: string }>('terminal.start', { cwd: root, cols: 80, rows: 24 })
    await d.send('terminal.attach', { id: started.id })
    await d.send('terminal.write', {
      id: started.id,
      data: "trap '' HUP; sleep 700 & echo started-$((1+1))\n",
    })
    await shows(d, started.id, 'started-2', 'the background job')
    await d.page.eval(
      `void window.hermes.invoke('git.push', { repo: ${JSON.stringify(root)} }).catch(() => {}); 1`,
    )
    const sleeping = (seconds: string): number[] =>
      running.descendants().filter(pid => describeProcess(pid).endsWith(`sleep ${seconds} `))
    await until(
      () => (sleeping('600').length >= 2 && sleeping('700').length >= 1 ? true : null),
      10_000,
      'the hook',
    )
    const everything = running.descendants()
    expect(everything.length).toBeGreaterThan(5)
    await d.send('app.quit')
    expect(await running.exited).toBe(0)
    await until(() => (everything.every(pid => !alive(pid)) ? true : null), 5000, 'every process gone').catch(
      () => undefined,
    )
    expect(everything.filter(alive).map(describeProcess)).toEqual([])
    // The quit was the teardown, not a crash.
    expect(readFileSync(join(running.home, 'logs', 'desktop.log'), 'utf8')).toContain('running -> quitting')
  }, 60_000)

  const packaged = join(import.meta.dir, '..', '..', 'release', 'linux-unpacked', 'Hermes')
  test.skipIf(process.platform !== 'linux' || !existsSync(packaged))(
    'packaged: the terminal host loads node-pty unpacked from the archive',
    async () => {
      const dir = mkdtempSync(join(TMP, 'packaged-'))
      const port = await freePort()
      const child = spawn(packaged, [`--remote-debugging-port=${port}`], {
        stdio: 'ignore',
        env: {
          ...process.env,
          HERMES_DESKTOP_USER_DATA_DIR: join(dir, 'user-data'),
          HERMES_HOME: join(dir, 'home'),
          HERMES_DESKTOP_HERMES: join(FIXTURE, 'hermes'),
          HERMES_DESKTOP_SKIP_QUIT_CONFIRM: '1',
          HERMES_DESKTOP_SHELL: '/bin/sh',
          STANDIN_DIR: join(dir, 'standin'),
        },
      })
      try {
        const target = await until(
          async () => {
            const response = await fetch(`http://127.0.0.1:${port}/json/list`).catch(() => null)
            const list = ((await response?.json()) ?? []) as { url: string; webSocketDebuggerUrl: string }[]
            return list.find(t => t.url.endsWith('index.html'))
          },
          30_000,
          'the packaged window',
        )
        const page = await Page.open(target.webSocketDebuggerUrl, target.url)
        // The shipped Portal renderer has no fixture collector. Listen to this PTY directly.
        await until(
          () => page.eval<boolean>('typeof window.hermes?.on === "function" || null'),
          10_000,
          'the bridge',
        )
        const output = await page.eval<string>(`(async () => {
          const started = await window.hermes.invoke('terminal.start', { cols: 80, rows: 24 })
          if (!started.ok) return 'failed: ' + started.reason
          const { id } = started
          let text = ''
          const stop = window.hermes.on('terminal.output', chunk => {
            if (chunk.id === id) text += chunk.data
          })
          try {
            window.hermes.send('terminal.attach', { id })
            window.hermes.send('terminal.write', { id, data: 'echo packaged-$((40+2))\\nexit\\n' })
            for (let i = 0; i < 200; i += 1) {
              if (text.includes('packaged-42')) return text
              await new Promise(resolve => setTimeout(resolve, 50))
            }
            return 'no output'
          } finally {
            stop()
          }
        })()`)
        expect(output).toContain('packaged-42')
        page.close()
      } finally {
        child.kill('SIGKILL')
        stopStandins(dir)
      }
    },
    60_000,
  )
})
