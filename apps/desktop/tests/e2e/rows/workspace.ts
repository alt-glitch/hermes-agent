/**
 * Round trips for the terminal, git and file channels on the shared app, on a project folder (a
 * git repository with a local remote) and on a file in no project at all: any folder opens, as
 * in `main`, with no grant and no prompt. Whole flows, the trash and the quit run in
 * `workspace.test.ts`.
 */

import { expect } from 'bun:test'
import { spawnSync } from 'node:child_process'
import { existsSync, mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { until } from '../harness.ts'
import type { Driver } from '../harness.ts'
import type { Rows } from '../rows.ts'
import { gone as windowGone, pageOf, received } from './windows.ts'

interface Project {
  readonly root: string
  readonly outside: string
}

let project: Project | null = null

export function git(cwd: string, ...args: string[]): string {
  const result = spawnSync('git', args, { cwd, encoding: 'utf8' })
  if (result.status !== 0) throw new Error(`git ${args.join(' ')}: ${result.stderr}`)
  return result.stdout
}

/** A repository with one commit, an identity of its own, and a bare remote beside it. */
export function makeRepository(root: string): void {
  mkdirSync(root, { recursive: true })
  git(root, 'init', '-q', '-b', 'main')
  git(root, 'config', 'user.name', 'E2E')
  git(root, 'config', 'user.email', 'e2e@example.com')
  writeFileSync(join(root, 'README.md'), '# project\n')
  git(root, 'add', '.')
  git(root, 'commit', '-q', '-m', 'first')
  git(join(root, '..'), 'init', '-q', '--bare', join(root, '..', 'remote.git'))
  git(root, 'remote', 'add', 'origin', join(root, '..', 'remote.git'))
}

function projectOf(d: Driver): Project {
  if (project !== null) return project
  const root = join(d.app.dir, 'work', 'project')
  makeRepository(root)
  const outside = join(d.app.dir, 'outside.txt')
  writeFileSync(outside, 'in no project')
  project = { root, outside }
  return project
}

interface Result<T> {
  ok: boolean
  value: T
  error: { kind: string }
}

export const workspaceRows = (d: () => Driver): Rows => {
  const p = (): Project => projectOf(d())
  const terminal = { id: '' }
  return {
    'fs.list': async () => {
      const listed = await d().invoke<Result<{ name: string }[]>>('fs.list', { path: p().root })
      expect(listed.value.map(e => e.name)).toEqual(['README.md'])
      const anywhere = await d().invoke<Result<{ name: string }[]>>('fs.list', { path: d().app.dir })
      expect(anywhere.value.map(e => e.name)).toContain('outside.txt')
    },
    'fs.gitRoot': async () => {
      expect(await d().invoke('fs.gitRoot', { path: join(p().root, 'README.md') })).toBe(p().root)
    },
    'fs.readText': async () => {
      const read = await d().invoke<Result<{ text: string; mime: string }>>('fs.readText', {
        path: join(p().root, 'README.md'),
      })
      expect(read.value).toMatchObject({ text: '# project\n', mime: 'text/markdown' })
      const anywhere = await d().invoke<Result<{ text: string }>>('fs.readText', { path: p().outside })
      expect(anywhere.value.text).toBe('in no project')
    },
    'fs.readDataUrl': async () => {
      const read = await d().invoke<Result<{ dataUrl: string }>>('fs.readDataUrl', {
        path: join(p().root, 'README.md'),
      })
      expect(read.value.dataUrl).toStartWith('data:text/markdown;base64,')
      expect(await d().refused('fs.readDataUrl', { path: p().root, purpose: 'steal' })).toContain('purpose')
      // The cap is Settings > Chat's (1 MB here): a larger file is refused as too large.
      writeFileSync(join(p().root, 'big.bin'), Buffer.alloc(1024 * 1024 + 1))
      await d().invoke('settings.set', { dataUrlReadMaxMb: 1 })
      const big = await d().invoke<Result<unknown>>('fs.readDataUrl', { path: join(p().root, 'big.bin') })
      expect(big.error.kind).toBe('too-large')
      await d().invoke('settings.set', { dataUrlReadMaxMb: 16 })
      rmSync(join(p().root, 'big.bin'))
    },
    'fs.previewHtml': async () => {
      expect(await d().refused('fs.previewHtml', { html: '<h1>Hi</h1>', path: p().outside })).toContain(
        'path',
      )
      expect(await d().refused('fs.previewHtml', { html: '' })).toContain('html')
    },
    'fs.previewPdf': async () => {
      for (const value of [
        'data:text/html;base64,JVBERi0=',
        'data:application/pdf;base64,PGh0bWw+',
        'data:application/pdf;base64,JVBERi0=extra',
      ]) {
        // oxlint-disable-next-line no-await-in-loop -- check each rejected payload individually
        expect(await d().invoke('fs.previewPdf', { dataUrl: value })).toBeNull()
      }
      expect(
        await d().refused('fs.previewPdf', {
          dataUrl: 'data:application/pdf;base64,JVBERi0=',
          path: p().outside,
        }),
      ).toContain('path')
      const ticket = await d().invoke<{ url: string }>('fs.previewPdf', {
        dataUrl: 'data:application/pdf;base64,JVBERi0=',
      })
      expect(ticket.url).toStartWith('hermes-media://pdf/')
      expect(await d().invoke('fs.previewPdf', { release: ticket.url })).toBeNull()
    },
    'fs.writeText': async () => {
      const wrote = await d().invoke<Result<string>>('fs.writeText', {
        path: join(p().root, 'notes.txt'),
        text: 'n',
      })
      expect(wrote.value).toBe(join(p().root, 'notes.txt'))
      const anywhere = await d().invoke<Result<string>>('fs.writeText', { path: p().outside, text: 'kept' })
      expect(anywhere.value).toBe(p().outside)
    },
    'fs.rename': async () => {
      const notes = join(p().root, 'notes.txt')
      const target = join(p().root, 'renamed.txt')
      const blocked = await d().invoke<Result<string>>('fs.rename', {
        path: notes,
        name: 'renamed.txt',
        edits: [target],
      })
      expect(blocked.error.kind).toBe('failed')
      expect(readFileSync(notes, 'utf8')).toBe('n')
      expect(existsSync(target)).toBe(false)
      const renamed = await d().invoke<Result<string>>('fs.rename', {
        path: join(p().root, 'notes.txt'),
        name: 'renamed.txt',
      })
      expect(renamed.value).toBe(join(p().root, 'renamed.txt'))
      expect(await d().refused('fs.rename', { path: join(p().root, 'renamed.txt'), name: '../x' })).toContain(
        'name',
      )
    },
    'fs.trash': async () => {
      const path = join(p().root, 'renamed.txt')
      const blocked = await d().invoke<Result<unknown>>('fs.trash', { path, edits: [path] })
      expect(blocked.error.kind).toBe('failed')
      expect(readFileSync(path, 'utf8')).toBe('n')
      // The real trash runs in workspace.test.ts (with its own XDG data folder); here, a gone file.
      const gone = await d().invoke<Result<unknown>>('fs.trash', { path: join(p().root, 'gone.txt') })
      expect(gone.error.kind).toBe('missing')
    },
    'watch.start': async () => {
      const started = await d().invoke<Result<string>>('watch.start', { path: join(p().root, 'README.md') })
      writeFileSync(join(p().root, 'README.md'), '# project\nchanged\n')
      await until(
        async () =>
          ((await d().pushes('watch.changed')) as { id: string }[]).some(c => c.id === started.value) || null,
        5000,
        'the watch push',
      )
      await d().send('watch.stop', { id: started.value })
    },
    'watch.stop': async () => {
      await d().refusedSend('watch.stop', { id: '' })
    },
    'watch.changed': async () => {
      // Checked in the watch.start row.
    },

    'terminal.start': async () => {
      const started = await d().invoke<{ ok: boolean; id: string; cwd: string }>('terminal.start', {
        cwd: p().root,
        cols: 80,
        rows: 24,
      })
      expect(started).toMatchObject({ ok: true, cwd: p().root })
      terminal.id = started.id
      // Any folder is a working folder; a missing one starts in the home folder instead.
      const anywhere = await d().invoke<{ ok: boolean; id: string; cwd: string }>('terminal.start', {
        cwd: d().app.dir,
        cols: 80,
        rows: 24,
      })
      expect(anywhere.cwd).toBe(d().app.dir)
      await d().send('terminal.dispose', { id: anywhere.id })
      const missing = await d().invoke<{ ok: boolean; id: string; cwd: string }>('terminal.start', {
        cwd: join(d().app.dir, 'gone'),
        cols: 80,
        rows: 24,
      })
      expect(missing.cwd).not.toBe(join(d().app.dir, 'gone'))
      await d().send('terminal.dispose', { id: missing.id })
      // No folder asked: the default project directory from Settings (`project-dir.json`).
      await d().invoke('settings.set', { projectDir: p().root })
      const inProject = await d().invoke<{ id: string; cwd: string }>('terminal.start', {
        cols: 80,
        rows: 24,
      })
      expect(inProject.cwd).toBe(p().root)
      expect(JSON.parse(readFileSync(join(d().app.userData, 'project-dir.json'), 'utf8'))).toEqual({
        dir: p().root,
      })
      await d().send('terminal.dispose', { id: inProject.id })
      await d().invoke('settings.set', { projectDir: null })
    },
    'terminal.attach': async () => {
      await d().send('terminal.attach', { id: terminal.id })
      await d().refusedSend('terminal.attach', { id: 7 })
    },
    'terminal.write': async () => {
      await d().send('terminal.write', { id: terminal.id, data: 'echo hermes-$((6*7))\n' })
      await until(
        async () =>
          ((await d().pushes('terminal.output')) as { id: string; data: string }[])
            .filter(o => o.id === terminal.id)
            .map(o => o.data)
            .join('')
            .includes('hermes-42') || null,
        10_000,
        'the shell output',
      )
    },
    'terminal.output': async () => {
      // Checked in the write row.
    },
    'terminal.resize': async () => {
      await d().send('terminal.resize', { id: terminal.id, cols: 101, rows: 33 })
      await d().send('terminal.write', { id: terminal.id, data: 'stty size\n' })
      await until(
        async () =>
          ((await d().pushes('terminal.output')) as { id: string; data: string }[])
            .filter(o => o.id === terminal.id)
            .map(o => o.data)
            .join('')
            .includes('33 101') || null,
        10_000,
        'the new size',
      )
      await d().refusedSend('terminal.resize', { id: terminal.id, cols: 1, rows: 1 })
    },
    'terminal.cwd': async () => {
      expect(await d().invoke('terminal.cwd', { id: terminal.id })).toBe(p().root)
      expect(await d().invoke('terminal.cwd', { id: 'not-a-terminal' })).toBeNull()
    },
    'terminal.dispose': async () => {
      await d().send('terminal.dispose', { id: terminal.id })
      // Disposed by the window: no exit push is owed, and writing to it does nothing.
      await d().send('terminal.write', { id: terminal.id, data: 'echo after\n' })
    },
    'terminal.exited': async () => {
      const started = await d().invoke<{ id: string }>('terminal.start', { cols: 80, rows: 24 })
      await d().send('terminal.attach', { id: started.id })
      await d().send('terminal.write', { id: started.id, data: 'exit 3\n' })
      await until(
        async () =>
          ((await d().pushes('terminal.exited')) as { id: string; code: number }[]).find(
            e => e.id === started.id,
          ) ?? null,
        10_000,
        'the exit push',
      )
      const exit = ((await d().pushes('terminal.exited')) as { id: string; code: number }[]).find(
        e => e.id === started.id,
      )
      expect(exit?.code).toBe(3)
    },

    'git.status': async () => {
      writeFileSync(join(p().root, 'change.txt'), 'one\n')
      const status = await d().invoke<{ branch: string; untracked: number }>('git.status', { repo: p().root })
      expect(status).toMatchObject({ branch: 'main', untracked: 2 })
      expect(await d().invoke('git.status', { repo: d().app.dir })).toBeNull()
    },
    'git.changes': async () => {
      const list = await d().invoke<{ files: { path: string; status: string }[] }>('git.changes', {
        repo: p().root,
        scope: 'uncommitted',
      })
      expect(list.files.map(f => [f.path, f.status])).toEqual([
        ['change.txt', '?'],
        ['README.md', 'M'],
        ['renamed.txt', '?'],
      ])
    },
    'git.diff': async () => {
      expect(
        await d().invoke('git.diff', { repo: p().root, file: 'change.txt', scope: 'worktree' }),
      ).toContain('+one')
      // A file outside the repository is git's to refuse: a read answers empty.
      expect(await d().invoke('git.diff', { repo: p().root, file: '../../outside.txt', scope: 'head' })).toBe(
        '',
      )
    },
    'git.stage': async () => {
      await d().invoke('git.stage', { repo: p().root, files: ['change.txt'] })
      expect(git(p().root, 'diff', '--cached', '--name-only').trim()).toBe('change.txt')
    },
    'git.unstage': async () => {
      await d().invoke('git.unstage', { repo: p().root, files: null })
      expect(git(p().root, 'diff', '--cached', '--name-only').trim()).toBe('')
    },
    'git.revert': async () => {
      await d().invoke('git.revert', { repo: p().root, files: ['renamed.txt'] })
      expect(existsSync(join(p().root, 'renamed.txt'))).toBe(false)
    },
    'git.commitContext': async () => {
      const context = await d().invoke<{ diff: string; recent: string }>('git.commitContext', {
        repo: p().root,
      })
      expect(context.diff).toContain('change.txt')
      expect(context.recent).toBe('first')
    },
    'git.commit': async () => {
      await d().invoke('git.commit', { repo: p().root, message: 'add change', push: false })
      expect(git(p().root, 'log', '-1', '--format=%s').trim()).toBe('add change')
      expect(await d().refused('git.commit', { repo: p().root, message: 'nothing', push: false })).toContain(
        'nothing',
      )
    },
    'git.push': async () => {
      await d().invoke('git.push', { repo: p().root })
      expect(git(join(p().root, '..', 'remote.git'), 'log', '-1', '--format=%s', 'main').trim()).toBe(
        'add change',
      )
    },
    'git.revParse': async () => {
      expect(await d().invoke('git.revParse', { repo: p().root })).toBe(
        git(p().root, 'rev-parse', 'HEAD').trim(),
      )
      expect(await d().refused('git.revParse', { repo: p().root, ref: '--output=/tmp/x' })).toContain('ref')
    },
    'git.branches': async () => {
      const list = await d().invoke<{ name: string; isDefault: boolean }[]>('git.branches', {
        repo: p().root,
      })
      expect(list.find(b => b.name === 'main')?.isDefault).toBe(true)
    },
    'git.worktreeAdd': async () => {
      const added = await d().invoke<{ path: string; branch: string; repoRoot: string }>('git.worktreeAdd', {
        repo: p().root,
        name: 'e2e work',
      })
      expect(added).toEqual({
        path: join(p().root, '.worktrees', 'e2e-work'),
        branch: 'hermes/e2e-work',
        repoRoot: p().root,
      })
    },
    'git.worktrees': async () => {
      const trees = await d().invoke<{ path: string; branch: string }[]>('git.worktrees', { repo: p().root })
      expect(trees.map(t => t.branch)).toEqual(['main', 'hermes/e2e-work'])
    },
    'git.worktreeCheck': async () => {
      await d().invoke('window.openInstance', {})
      const peer = await pageOf(d().app, 'instance')
      const path = join(p().root, '.worktrees', 'e2e-work')
      const attempt = () => d().refused('git.worktreeRemove', { repo: p().root, path, force: false })
      const requestAt = (index: number) =>
        until(async () => (await received(peer, 'git.worktreeCheck'))[index], 2000, 'worktree check')
      let closing: Promise<string> | undefined
      try {
        await peer.eval(
          `window.worktreeUses = [{ kind: 'edit', path: ${JSON.stringify(join(path, 'README.md'))} }]`,
        )
        const failure = await attempt()
        expect(failure).toContain('unsaved')
        expect(await received(peer, 'git.worktreeCheck')).toEqual([expect.any(String)])
        expect(existsSync(path)).toBe(true)
        // A silent peer cannot be vouched for by the caller, nor can it answer
        // its earlier check to clear a later one.
        await peer.eval('window.stopWorktreeReplies()')
        const silent = attempt()
        const request = await requestAt(1)
        await d().send('git.worktreeUsage', { request, uses: [] })
        expect(await silent).toContain('every chat window')
        closing = attempt()
        expect(await requestAt(2)).not.toBe(request)
        await peer.eval(
          `window.hermes.send('git.worktreeUsage', { request: ${JSON.stringify(request)}, uses: [] })`,
        )
      } finally {
        await peer.evalEnding("window.hermes.send('window.control', { action: 'close' })")
        await windowGone(d().app, 'instance')
      }
      expect(await closing).toContain('every chat window')
      expect(existsSync(path)).toBe(true)
    },
    'git.worktreeUsage': async () => {
      await d().refusedSend('git.worktreeUsage', { request: '', uses: [] })
    },
    'git.worktreeRemove': async () => {
      await d().invoke('git.worktreeRemove', {
        repo: p().root,
        path: join(p().root, '.worktrees', 'e2e-work'),
        force: false,
      })
      expect(existsSync(join(p().root, '.worktrees', 'e2e-work'))).toBe(false)
    },
    'git.switch': async () => {
      expect(
        await d().refused('git.switch', {
          repo: p().root,
          branch: 'hermes/e2e-work',
          edits: [join(p().root, 'README.md')],
        }),
      ).toContain('unsaved')
      expect(await d().invoke('git.switch', { repo: p().root, branch: 'hermes/e2e-work' })).toBe(
        'hermes/e2e-work',
      )
      expect(git(p().root, 'branch', '--show-current').trim()).toBe('hermes/e2e-work')
      expect(await d().refused('git.switch', { repo: p().root, branch: '-f' })).toContain('branch')
    },
    'git.scan': async () => {
      const found = await d().invoke<{ root: string }[]>('git.scan', { roots: [join(d().app.dir, 'work')] })
      expect(found.map(r => r.root)).toEqual([p().root])
    },
    'git.prs': async () => {
      // No GitHub remote: nothing to badge.
      expect(await d().invoke('git.prs', { repo: p().root, branches: ['main'], numbers: [] })).toEqual({
        ghReady: false,
        prs: [],
      })
    },
    'git.createPr': async () => {
      // `gh` refuses a repository without a GitHub remote (or is missing); its words come back.
      expect(await d().refused('git.createPr', { repo: p().root })).not.toBe('accepted')
    },
  }
}
