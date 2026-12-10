/**
 * The workspace features in the real app, as flows: a terminal from start to exit, a change
 * from status through diff, stage and commit, files written, renamed, watched and trashed, and a
 * quit while a terminal (with a job that ignores hangups) and a git push (held by a slow
 * pre-push hook) are both live, which must leave no process behind.
 *
 * The app starts with one granted folder (`workspace-grants.json`, as an earlier "open folder"
 * left it), `/bin/sh` as its terminal shell, and its own XDG data folder so the trash is ours.
 */

import { afterEach, describe, expect, test } from 'bun:test'
import { existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { alive, App, describeProcess, Driver, stopStandins, TMP, until } from './harness.ts'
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
  mkdirSync(join(dir, 'user-data'), { recursive: true })
  writeFileSync(join(dir, 'user-data', 'workspace-grants.json'), JSON.stringify({ roots: [root] }))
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
})
