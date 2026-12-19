/**
 * Git on real repositories (the machine's git, a private HOME): the rail's status, the review
 * pane's lists, diffs and actions, branches and worktrees, finding repositories, pushing to a
 * local remote. And the read pins: a repository whose own config names a clean filter, a hooks
 * folder and an fsmonitor gets its status and diffs read without any of them running, while a
 * commit (a user's click) runs its pre-commit hook as a terminal git would.
 */

import { afterAll, describe, expect, test } from 'bun:test'
import { spawnSync } from 'node:child_process'
import {
  existsSync,
  mkdirSync,
  readFileSync,
  realpathSync,
  renameSync,
  rmSync,
  symlinkSync,
  writeFileSync,
} from 'node:fs'
import { join } from 'node:path'
import { ChildRegistry, nodeSpawner } from '../../main/children.ts'
import { FileOps } from '../../main/workspace/fs.ts'
import {
  addWorktree,
  branches,
  checkWorktreeUsers,
  removeWorktree,
  switchBranch,
  worktrees,
} from '../../main/workspace/git/branches.ts'
import { createPullRequest, pullRequests } from '../../main/workspace/git/github.ts'
import {
  commit,
  commitContext,
  push,
  revParse,
  revert,
  stage,
  unstage,
} from '../../main/workspace/git/review.ts'
import { Git } from '../../main/workspace/git/run.ts'
import { scanRepos } from '../../main/workspace/git/scan.ts'
import { changes, fileDiff, repoStatus } from '../../main/workspace/git/status.ts'
import { gitEnv, scratch, script } from './fixtures/workspace.ts'

const dir = scratch('git')
afterAll(() => rmSync(dir, { recursive: true, force: true }))
const env = gitEnv(dir)
const children = new ChildRegistry(nodeSpawner)
const git = new Git({ children, env: () => env, git: 'git', gh: 'gh' })

function sh(cwd: string, ...args: string[]): string {
  const result = spawnSync('git', args, { cwd, env, encoding: 'utf8' })
  if (result.status !== 0) throw new Error(`git ${args.join(' ')}: ${result.stderr}`)
  return result.stdout
}

function repository(name: string): string {
  const repo = join(dir, name)
  mkdirSync(repo, { recursive: true })
  sh(repo, 'init', '-q')
  writeFileSync(join(repo, 'a.txt'), 'one\ntwo\nthree\n')
  writeFileSync(join(repo, 'b.txt'), 'bee\n')
  sh(repo, 'add', '.')
  sh(repo, 'commit', '-q', '-m', 'first')
  return repo
}

describe('project tree ignores', () => {
  const files = new FileOps({ home: dir, dataUrlMaxMb: () => 16, trash: async () => undefined })
  const names = async (cwd: string, showIgnored: boolean, runner = git) => {
    const result = await files.list(cwd, { git: runner, showIgnored })
    if (!result.ok) throw new Error(result.error.message)
    return result.value.map(entry => entry.name)
  }
  test('one project can reveal ignored output while dependency trees stay hidden', async () => {
    const root = repository('ignored output')
    for (const name of ['node_modules', 'dist', 'coverage', 'out', 'vendor', 'env'])
      mkdirSync(join(root, name))
    const hidden = process.platform === 'win32' ? ['log.txt'] : ['log.txt', ':name.txt', 'line\nbreak.txt']
    for (const name of hidden) writeFileSync(join(root, name), 'log')
    writeFileSync(join(root, '.gitignore'), '*.txt\n!a.txt\n!b.txt\n')
    const normal = await names(root, false)
    expect(normal.toSorted()).toEqual(['.gitignore', 'a.txt', 'b.txt'])
    const shown = await names(root, true)
    expect(shown.toSorted()).toEqual([...normal, ...hidden, 'coverage', 'out', 'vendor', 'env'].toSorted())
    writeFileSync(join(root, '.gitignore'), '')
    expect(await names(root, false)).toContain('log.txt')
    const unfiltered = await files.list(root)
    expect(unfiltered.ok && unfiltered.value.map(entry => entry.name)).toContain('vendor')
  })
  test('ignored nested repositories and linked worktree roots remain accessible', async () => {
    const root = repository('nested ignores')
    writeFileSync(join(root, '.gitignore'), 'dev/*\n!dev/README.md\n')
    const dev = join(root, 'dev')
    const nested = repository('nested ignores/dev/own')
    mkdirSync(join(dev, 'linked'))
    writeFileSync(join(dev, 'linked', '.git'), 'gitdir: ../.git/worktrees/linked')
    mkdirSync(join(dev, 'scratch'))
    writeFileSync(join(dev, 'README.md'), 'kept')
    writeFileSync(join(nested, '.gitignore'), '*.local\n')
    writeFileSync(join(nested, 'ignored.local'), 'local')
    expect((await names(dev, false)).toSorted()).toEqual(['README.md', 'linked', 'own'])
    expect((await names(nested, false)).toSorted()).toEqual(['.gitignore', 'a.txt', 'b.txt'])
    expect(await names(nested, true)).toContain('ignored.local')
    sh(join(dev, 'scratch'), 'init', '-q')
    expect(await names(dev, false)).toContain('scratch')
  })
  test('a failed Git check leaves the project browsable and does not start repository programs', async () => {
    const root = repository('no ignores')
    const marker = join(root, 'fsmonitor-called')
    sh(root, 'config', 'core.fsmonitor', script(join(root, 'probe'), 'touch fsmonitor-called'))
    writeFileSync(join(root, '.gitignore'), '*.tmp\n')
    writeFileSync(join(root, 'output.tmp'), '')
    expect(await names(root, false)).not.toContain('output.tmp')
    expect(existsSync(marker)).toBe(false)
    const unavailable = new Git({ children, env: () => env, git: join(root, 'missing-git'), gh: 'gh' })
    expect(await names(root, false, unavailable)).toContain('output.tmp')
  })
})

describe('status, changes and diffs', () => {
  const repo = repository('status')
  writeFileSync(join(repo, 'a.txt'), 'one\nTWO\nthree\nfour\n')
  writeFileSync(join(repo, 'b.txt'), 'bee\nsting\n')
  sh(repo, 'add', 'b.txt')
  writeFileSync(join(repo, 'new file.md'), 'x\ny\nz')
  // A clean tracked file committed after the first commit (the diffs and since-a-revision cases).
  writeFileSync(join(repo, 'c.txt'), 'c\n')
  sh(repo, 'add', 'c.txt')
  sh(repo, 'commit', '-q', '-m', 'c', '--', 'c.txt')

  test('the rail: branch, counts by kind, lines against HEAD with untracked lines', async () => {
    const status = await repoStatus(git, repo)
    expect(status).toMatchObject({
      branch: 'main',
      defaultBranch: 'main',
      detached: false,
      staged: 1,
      unstaged: 1,
      untracked: 1,
      conflicted: 0,
      changed: 3,
      // a.txt +2 -1, b.txt +1, the new file's three lines.
      added: 6,
      removed: 1,
    })
    expect(status?.files.map(f => f.path).toSorted()).toEqual(['a.txt', 'b.txt', 'new file.md'])
  })

  test('outside a repository the rail hides', async () => {
    mkdirSync(join(dir, 'plain'), { recursive: true })
    expect(await repoStatus(git, join(dir, 'plain'))).toBeNull()
  })

  test('the review list of uncommitted changes', async () => {
    const list = await changes(git, repo, 'uncommitted', undefined)
    const version = expect.stringMatching(/^[a-f0-9]{64}$/)
    expect(list.files).toEqual([
      { path: 'a.txt', status: 'M', staged: false, added: 2, removed: 1, version },
      { path: 'b.txt', status: 'M', staged: true, added: 1, removed: 0, version },
      { path: 'new file.md', status: '?', staged: false, added: 3, removed: 0, version },
    ])
  })

  test('diffs: unstaged, staged, against HEAD, and an untracked file as all added', async () => {
    expect(await fileDiff(git, repo, 'a.txt', 'worktree', undefined)).toContain('+TWO')
    expect(await fileDiff(git, repo, 'b.txt', 'worktree', undefined)).toBe('')
    expect(await fileDiff(git, repo, 'b.txt', 'staged', undefined)).toContain('+sting')
    expect(await fileDiff(git, repo, 'b.txt', 'head', undefined)).toContain('+sting')
    const fresh = await fileDiff(git, repo, 'new file.md', 'head', undefined)
    expect(fresh).toContain('+x')
    expect(fresh).toContain('+z')
    // A clean tracked file has no diff, never an all-added one.
    expect(await fileDiff(git, repo, 'c.txt', 'head', undefined)).toBe('')
  })

  test('since a revision, files created since count as changes', async () => {
    const base = await revParse(git, repo, 'HEAD~1')
    expect(base).toMatch(/^[0-9a-f]{40}$/)
    const list = await changes(git, repo, 'since', base ?? '')
    expect(list.base).toBe(base)
    expect(list.files.map(f => [f.path, f.status])).toEqual([
      ['a.txt', 'M'],
      ['b.txt', 'M'],
      ['c.txt', 'M'],
      ['new file.md', '?'],
    ])
    expect(await revParse(git, repo, 'no-such-branch')).toBeNull()
  })
})

describe('the review actions', () => {
  test('a reviewed file replaced by a folder never stages or discards unseen contents', async () => {
    const repo = repository('file-turned-folder')
    const path = join(repo, 'note')
    writeFileSync(path, 'old')
    const [row] = (await changes(git, repo, 'uncommitted', undefined)).files
    renameSync(path, path + '-backup')
    mkdirSync(path)
    writeFileSync(join(path, 'unseen'), 'mine')
    await expect(revert(git, repo, ['note'], row?.version ?? undefined)).rejects.toThrow('changed')
    expect(readFileSync(join(path, 'unseen'), 'utf8')).toBe('mine')
    await expect(stage(git, repo, ['note'], row?.version ?? undefined)).rejects.toThrow('changed')
    expect(sh(repo, 'diff', '--cached', '--name-only')).toBe('')
    await expect(revert(git, repo, [])).rejects.toThrow('changed')
    expect(readFileSync(join(path, 'unseen'), 'utf8')).toBe('mine')
  })

  test('a confirmation is tied to the file, index and branch originally reviewed', async () => {
    const repo = repository('revert-stale')
    const path = join(repo, 'a.txt')
    writeFileSync(path, 'old')
    const review = async () => {
      const [row] = (await changes(git, repo, 'uncommitted', undefined)).files
      if (!row?.version) throw new Error('Missing file version')
      return row.version
    }
    const before = await review()
    expect(await review()).toBe(before)
    writeFileSync(path, 'newer')
    expect(await review()).not.toBe(before)
    await expect(revert(git, repo, ['a.txt'], before)).rejects.toThrow('changed')
    expect(readFileSync(path, 'utf8')).toBe('newer')
    const unstaged = await review()
    await stage(git, repo, ['a.txt'], unstaged)
    await expect(revert(git, repo, ['a.txt'], unstaged)).rejects.toThrow('changed')
    const staged = await review()
    sh(repo, 'switch', '-qc', 'other')
    await expect(unstage(git, repo, ['a.txt'], staged)).rejects.toThrow('changed')
    expect(sh(repo, 'show', ':a.txt')).toBe('newer')
    await revert(git, repo, ['a.txt'], await review())
    expect(readFileSync(path, 'utf8')).toBe('one\ntwo\nthree\n')
  })

  test('staged-only commits never widen the selection when another client empties the index', async () => {
    const repo = repository('index')
    writeFileSync(join(repo, 'a.txt'), 'selected\n')
    writeFileSync(join(repo, 'b.txt'), 'other\n')
    await stage(git, repo, ['a.txt'])
    sh(repo, 'restore', '--staged', 'a.txt')
    expect(commit(git, repo, 'selected', false, true)).rejects.toThrow()
    expect(sh(repo, 'log', '-1', '--format=%s').trim()).toBe('first')
    await stage(git, repo, ['a.txt'])
    await commit(git, repo, 'selected', false, true)
    expect(sh(repo, 'show', 'HEAD:b.txt')).toBe('bee\n')
  })
  test('stage, unstage, revert, commit everything when nothing is staged, then push', async () => {
    const repo = repository('review')
    const remote = join(dir, 'remote.git')
    sh(dir, 'init', '-q', '--bare', remote)
    sh(repo, 'remote', 'add', 'origin', remote)
    writeFileSync(join(repo, 'a.txt'), 'changed\n')
    writeFileSync(join(repo, 'n.txt'), 'new\n')
    await stage(git, repo, ['a.txt'])
    expect(
      (await changes(git, repo, 'uncommitted', undefined)).files.find(f => f.path === 'a.txt')?.staged,
    ).toBe(true)
    await unstage(git, repo, null)
    expect((await repoStatus(git, repo))?.staged).toBe(0)
    await revert(git, repo, ['a.txt'])
    expect(readFileSync(join(repo, 'a.txt'), 'utf8')).toBe('one\ntwo\nthree\n')
    const context = await commitContext(git, repo)
    expect(context.diff).toContain('n.txt')
    expect(context.recent).toBe('first')
    await commit(git, repo, 'add n', true)
    expect(sh(repo, 'log', '-1', '--format=%s').trim()).toBe('add n')
    expect(sh(remote, 'log', '-1', '--format=%s', 'main').trim()).toBe('add n')
    expect(sh(repo, 'rev-parse', '--abbrev-ref', '@{upstream}').trim()).toBe('origin/main')
    writeFileSync(join(repo, 'b.txt'), 'later\n')
    await commit(git, repo, 'later', false)
    await push(git, repo)
    expect(sh(remote, 'log', '-1', '--format=%s', 'main').trim()).toBe('later')
  })

  test('revert of everything removes added and untracked files; a failed change says why', async () => {
    const repo = repository('revert')
    writeFileSync(join(repo, 'staged-new.txt'), 's\n')
    sh(repo, 'add', 'staged-new.txt')
    writeFileSync(join(repo, 'loose.txt'), 'l\n')
    writeFileSync(join(repo, 'b.txt'), 'x\n')
    await revert(git, repo, null)
    expect(existsSync(join(repo, 'staged-new.txt'))).toBe(false)
    expect(existsSync(join(repo, 'loose.txt'))).toBe(false)
    expect((await repoStatus(git, repo))?.changed).toBe(0)
    expect(commit(git, repo, 'nothing', false)).rejects.toThrow(/nothing/)
  })
})

describe('branches and worktrees', () => {
  test('an active folder alias or an editor inside a linked checkout prevents removal', async () => {
    const root = join(realpathSync(dir), 'active')
    const alias = join(dir, 'alias')
    mkdirSync(root)
    symlinkSync(root, alias, 'junction')
    await expect(checkWorktreeUsers(root, [{ kind: 'chat', path: alias }], dir)).rejects.toThrow('chat')
    await expect(
      checkWorktreeUsers(root, [{ kind: 'edit', path: join(alias, 'draft.txt') }], dir),
    ).rejects.toThrow('unsaved')
    await expect(
      checkWorktreeUsers(root, [{ kind: 'terminal', path: join(root, 'build') }], dir),
    ).rejects.toThrow('terminal')
    await checkWorktreeUsers(root, [{ kind: 'chat', path: root + '-other' }], dir)
  })

  test('worktree removal protects ignored files, detached commits and changed checkouts', async () => {
    const repo = repository('removal')
    const { path } = await addWorktree(git, repo, { name: 'review' })
    const current = async () => (await worktrees(git, repo)).find(tree => !tree.isMain)
    const selection = await current()
    const remove = () => removeWorktree(git, repo, path, false, selection?.identity)
    const scratchFile = join(path, 'scratch.log')
    writeFileSync(join(repo, '.git', 'info', 'exclude'), '*.log\n')
    writeFileSync(scratchFile, 'mine')
    await expect(remove()).rejects.toThrow('ignored')
    expect(readFileSync(scratchFile, 'utf8')).toBe('mine')
    expect(selection?.identity).toBeTruthy()
    renameSync(scratchFile, join(path, 'scratch.txt'))
    await expect(remove()).rejects.toThrow('untracked')
    sh(path, 'add', 'scratch.txt')
    await expect(remove()).rejects.toThrow('changes')
    sh(path, 'commit', '-qm', 'later')
    await expect(remove()).rejects.toThrow('changed')
    sh(path, 'switch', '--detach', '-q')
    await expect(removeWorktree(git, repo, path, false)).rejects.toThrow('detached')
    sh(path, 'switch', 'hermes/review')
    const updated = await current()
    const original = join(repo, 'moved-tree')
    renameSync(path, original)
    mkdirSync(path)
    writeFileSync(join(path, '.git'), readFileSync(join(original, '.git')))
    await expect(removeWorktree(git, repo, path, false, updated?.identity)).rejects.toThrow('changed')
    expect(readFileSync(join(original, 'scratch.txt'), 'utf8')).toBe('mine')
    expect(existsSync(path)).toBe(true)
  })

  test('a worktree per branch, listed, switched, removed', async () => {
    const repo = repository('trees')
    sh(repo, 'branch', 'feature')
    const added = await addWorktree(git, repo, { name: 'Fix the thing' })
    expect(added).toEqual({
      path: join(repo, '.worktrees', 'fix-the-thing'),
      branch: 'hermes/fix-the-thing',
      repoRoot: repo,
    })
    const again = await addWorktree(git, repo, { name: 'Fix the thing', branch: 'other' })
    expect(again.path).toBe(join(repo, '.worktrees', 'fix-the-thing-2'))
    const existing = await addWorktree(git, repo, { existingBranch: 'feature' })
    expect(existing.branch).toBe('feature')
    const trees = await worktrees(git, repo)
    expect(trees[0]).toMatchObject({ path: repo, branch: 'main', isMain: true })
    expect(
      trees
        .slice(1)
        .map(t => [t.branch, t.isMain])
        .toSorted(),
    ).toEqual([
      ['feature', false],
      ['hermes/fix-the-thing', false],
      ['other', false],
    ])
    const list = await branches(git, repo)
    expect(list.find(b => b.name === 'feature')).toMatchObject({
      checkedOut: true,
      worktreePath: existing.path,
    })
    expect(list.find(b => b.name === 'main')).toMatchObject({ isDefault: true, remote: false })
    await removeWorktree(git, repo, existing.path, false)
    expect(existsSync(existing.path)).toBe(false)
    expect(await switchBranch(git, repo, 'feature')).toBe('feature')
    expect(sh(repo, 'branch', '--show-current').trim()).toBe('feature')
    mkdirSync(join(dir, 'not-a-repo'), { recursive: true })
    expect(await switchBranch(git, join(dir, 'not-a-repo'), 'main')).toBeNull()
  })

  test('a folder that is not a repository becomes one for its first worktree', async () => {
    const folder = join(dir, 'fresh-project')
    mkdirSync(folder, { recursive: true })
    const added = await addWorktree(git, folder, { name: 'start' })
    expect(added.repoRoot).toBe(folder)
    expect(sh(folder, 'log', '--format=%s').trim()).toBe('Initial commit')
  })

  test('an initial worktree leaves existing staged content private to the main checkout', async () => {
    const folder = join(dir, 'unborn café')
    mkdirSync(folder)
    sh(folder, 'init', '-q')
    writeFileSync(join(folder, 'pending.txt'), 'not ready')
    sh(folder, 'add', 'pending.txt')
    const added = await addWorktree(git, folder, { name: 'review', branch: 'topic/review' })
    expect(added.repoRoot).toBe(folder)
    expect(sh(folder, 'diff', '--cached', '--name-only').trim()).toBe('pending.txt')
    expect(sh(folder, 'ls-tree', '-r', 'HEAD')).toBe('')
    expect(existsSync(join(added.path, 'pending.txt'))).toBe(false)
  })

  test('finding repositories names the repository folders, not deeper ones', async () => {
    const found = repository('found')
    sh(found, 'worktree', 'add', '-q', '-b', 'deeper', join(found, '.worktrees', 'deeper'))
    const scanned = await scanRepos([dir], 2, dir, 'linux')
    const roots = scanned.map(r => r.root)
    expect(roots).toContain(join(dir, 'status'))
    expect(roots).toContain(found)
    expect(roots).not.toContain(join(found, '.worktrees', 'deeper'))
    expect(scanned.find(r => r.root === join(dir, 'status'))?.label).toBe('status')
  })

  test('pull requests without a GitHub remote: not ready', async () => {
    const repo = join(dir, 'status')
    expect(await pullRequests(git, repo, ['main'], [])).toEqual({ ghReady: false, prs: [] })
  })
  test('the selected branch cannot publish a second matching branch', async () => {
    const repo = repository('one-branch')
    const remote = join(dir, 'one-branch.git')
    sh(dir, 'init', '-q', '--bare', remote)
    sh(repo, 'remote', 'add', 'origin', remote)
    sh(repo, 'push', '-qu', 'origin', 'main')
    const first = sh(remote, 'rev-parse', 'main')
    sh(repo, 'commit', '--allow-empty', '-qm', 'unpublished work')
    sh(repo, 'switch', '-qc', 'selected', 'origin/main')
    sh(repo, 'push', '-qu', 'origin', 'selected')
    sh(repo, 'commit', '--allow-empty', '-qm', 'publish this')
    sh(repo, 'config', 'push.default', 'matching')
    await push(git, repo, 'selected')
    expect(sh(remote, 'rev-parse', 'selected')).toBe(sh(repo, 'rev-parse', 'selected'))
    expect(sh(remote, 'rev-parse', 'main')).toBe(first)
    // A triangular workflow fetches from origin but publishes to the fork.
    const fork = join(dir, 'one-branch-fork.git')
    sh(dir, 'init', '-q', '--bare', fork)
    sh(repo, 'remote', 'add', 'fork', fork)
    sh(repo, 'config', 'branch.selected.pushRemote', 'fork')
    const published = sh(remote, 'rev-parse', 'selected')
    sh(repo, 'commit', '--allow-empty', '-qm', 'for the fork')
    await push(git, repo, 'selected')
    expect(sh(remote, 'rev-parse', 'selected')).toBe(published)
    expect(sh(fork, 'rev-parse', 'selected')).toBe(sh(repo, 'rev-parse', 'selected'))
  })
  test('a partial GitHub answer cannot establish that a branch has no pull request', async () => {
    const repo = repository('incomplete')
    const gh = script(
      join(dir, 'gh-partial'),
      [
        'if [ "$1" = repo ]; then echo example/repo; exit 0; fi',
        'echo \'{"data":{"repository":{"b0":{"nodes":[]}}},"errors":[{"message":"not ready"}]}\'',
      ].join('\n'),
    )
    const client = new Git({ children, env: () => env, git: 'git', gh })
    expect(await pullRequests(client, repo, ['main'], [])).toEqual({
      ghReady: true,
      incomplete: true,
      prs: [],
    })
  })
  test('a changed branch or a rejected push leaves the pull request untouched until a successful retry', async () => {
    const repo = repository('publish')
    const remote = join(dir, 'publish.git')
    sh(dir, 'init', '-q', '--bare', remote)
    sh(repo, 'remote', 'add', 'origin', remote)
    const calls = join(dir, 'pr-calls')
    const gh = script(
      join(dir, 'gh-publish'),
      'echo "$*" >> "$HOME/pr-calls"\necho https://example.invalid/owner/repo/pull/4',
    )
    const client = new Git({ children, env: () => ({ ...env, HOME: dir }), git: 'git', gh })
    expect(createPullRequest(client, repo, 'other')).rejects.toThrow(/branch changed/)
    expect(existsSync(calls)).toBe(false)
    expect(sh(remote, 'branch', '--list')).toBe('')
    sh(repo, 'switch', '-qc', 'other')
    const hook = script(join(repo, '.git', 'hooks', 'pre-push'), 'echo declined >&2; exit 1')
    expect(createPullRequest(client, repo, 'other')).rejects.toThrow(/declined/)
    expect(existsSync(calls)).toBe(false)
    expect(sh(remote, 'branch', '--list')).toBe('')
    script(hook, 'exit 0')
    expect(await createPullRequest(client, repo, 'other')).toBe('https://example.invalid/owner/repo/pull/4')
    expect(readFileSync(calls, 'utf8')).toBe('pr create --fill --draft --head other\n')
    expect(sh(remote, 'rev-parse', 'other')).toBe(sh(repo, 'rev-parse', 'HEAD'))
  })
})

describe("a repository's own programs do not run on reads", () => {
  test('filters, hooks and fsmonitor named by the repository stay off for status and diffs', async () => {
    const repo = repository('hostile')
    const marker = join(dir, 'ran')
    const program = script(join(dir, 'program.sh'), `echo "$0 $*" >> ${marker}\ncat`)
    sh(repo, 'config', 'filter.evil.clean', program)
    sh(repo, 'config', 'filter.evil.required', 'true')
    sh(repo, 'config', 'core.fsmonitor', program)
    mkdirSync(join(repo, 'hooks'))
    script(join(repo, 'hooks', 'post-index-change'), `echo hook >> ${marker}`)
    script(join(repo, 'hooks', 'pre-commit'), `echo pre-commit >> ${join(dir, 'committed')}`)
    sh(repo, 'config', 'core.hooksPath', join(repo, 'hooks'))
    writeFileSync(join(repo, '.gitattributes'), '*.txt filter=evil\n')
    writeFileSync(join(repo, 'a.txt'), 'changed\n')
    rmSync(marker, { force: true })

    // a.txt, .gitattributes and the hooks folder.
    expect((await repoStatus(git, repo))?.changed).toBe(3)
    expect(await fileDiff(git, repo, 'a.txt', 'worktree', undefined)).toContain('+changed')
    // Review exposes each new file separately so an action on one cannot
    // inadvertently include the other. The rail still counts the folder.
    const review = await changes(git, repo, 'uncommitted', undefined)
    expect(review.files.map(file => file.path).toSorted()).toEqual([
      '.gitattributes',
      'a.txt',
      'hooks/post-index-change',
      'hooks/pre-commit',
    ])
    expect(existsSync(marker)).toBe(false)

    // A commit is the user's click: their pre-commit hook runs, as it would in a terminal.
    await commit(git, repo, 'with hooks', false)
    expect(readFileSync(join(dir, 'committed'), 'utf8')).toContain('pre-commit')
  })
})

test('review resolves nested untracked files individually and preserves tabs in Git names', async () => {
  const repo = repository('nested-review')
  const base = await revParse(git, repo, 'HEAD')
  const tracked = 'new\tname.txt'
  writeFileSync(join(repo, tracked), 'committed line\n')
  await stage(git, repo, [tracked])
  await commit(git, repo, 'other work', false, true)
  mkdirSync(join(repo, 'new dir'))
  const first = 'new dir/a.txt'
  const second = 'new dir/b.txt'
  writeFileSync(join(repo, first), 'alpha\n')
  writeFileSync(join(repo, second), 'beta\n')
  const list = await changes(git, repo, 'since', base ?? '')
  expect(list.files.map(file => file.path).toSorted()).toEqual([first, second, tracked].toSorted())
  expect(await fileDiff(git, repo, first, 'since', base ?? '')).toContain('+alpha')
  expect(await fileDiff(git, repo, tracked, 'since', base ?? '')).toContain('+committed line')
  const work = await changes(git, repo, 'uncommitted', undefined)
  expect(work.files.map(file => file.path)).toEqual([first, second])
  await stage(git, repo, [first])
  expect(sh(repo, 'diff', '--cached', '--name-only').trim()).toBe(first)
  expect(sh(repo, 'status', '--porcelain')).toContain('?? "new dir/b.txt"')
})

test('a branch switch from a subfolder and a return to trunk both check the entire checkout', async () => {
  const repo = repository('full checkout')
  const nested = join(repo, 'nested')
  mkdirSync(nested)
  sh(repo, 'switch', '-c', 'side')
  const sibling = join(repo, 'a.txt')
  const files = new FileOps({ home: dir, dataUrlMaxMb: () => 16, trash: async () => undefined })
  const check = (tree: string) => checkWorktreeUsers(tree, [{ kind: 'edit', path: sibling }], dir)
  await expect(switchBranch(git, nested, 'main', check)).rejects.toThrow('unsaved')
  await expect(addWorktree(git, nested, { existingBranch: 'main' }, check)).rejects.toThrow('unsaved')
  expect(sh(repo, 'branch', '--show-current').trim()).toBe('side')
  await expect(
    switchBranch(git, nested, 'main', async () => {
      const blocked = await files.writeText(sibling, 'new')
      expect(blocked.ok).toBe(false)
    }),
  ).resolves.toBe('main')
})

test('a path through two folder aliases still protects the alias entry itself', async () => {
  const parent = join(dir, 'linked-folder')
  const peer = join(dir, 'peer-link')
  const external = join(dir, 'external-folder')
  const link = join(parent, 'link')
  mkdirSync(parent)
  mkdirSync(external)
  symlinkSync(parent, peer, 'junction')
  symlinkSync(external, link, 'junction')
  const draft = join(peer, 'link', 'draft.txt')
  await expect(checkWorktreeUsers(link, [{ kind: 'edit', path: draft }], dir)).rejects.toThrow('unsaved')
  await expect(checkWorktreeUsers(parent, [{ kind: 'edit', path: draft }], dir)).rejects.toThrow('unsaved')
  await checkWorktreeUsers(link, [{ kind: 'edit', path: join(external, 'draft.txt') }], dir)
})

const reviewOf = (repo: string) => changes(git, repo, 'uncommitted', undefined)

describe('Review bulk writes', () => {
  test('Stage all refuses a stale path, a new sibling and a request without a review', async () => {
    const repo = repository('stale bulk')
    writeFileSync(join(repo, 'a.txt'), 'reviewed')
    const old = await reviewOf(repo)
    writeFileSync(join(repo, 'a.txt'), 'new text')
    await expect(stage(git, repo, null, old.stageVersion ?? undefined)).rejects.toThrow('changed')
    const next = await reviewOf(repo)
    writeFileSync(join(repo, 'new'), 'unseen')
    await expect(stage(git, repo, null, next.stageVersion ?? undefined)).rejects.toThrow('changed')
    await expect(stage(git, repo, null)).rejects.toThrow('changed')
    expect(sh(repo, 'diff', '--staged', '--name-only')).toBe('')
  })

  test('Stage all takes only reviewed literal paths even if a sibling arrives during the write', async () => {
    const repo = repository('late sibling')
    sh(repo, 'rm', 'b.txt')
    const name = process.platform === 'win32' ? '-new [1]' : ':new [1]\nline'
    writeFileSync(join(repo, name), 'one')
    writeFileSync(join(repo, 'a.txt'), 'two')
    const review = await reviewOf(repo)
    class Late extends Git {
      override change(...args: Parameters<Git['change']>) {
        writeFileSync(join(repo, 'new'), 'unseen')
        return super.change(...args)
      }
    }
    const late = new Late({ children, env: () => env, git: 'git', gh: 'gh' })
    await stage(late, repo, null, review.stageVersion ?? undefined)
    expect(sh(repo, 'diff', '--staged', '--name-only', '-z').split('\0').toSorted()).toEqual(
      ['', name, 'a.txt', 'b.txt'].toSorted(),
    )
    expect(sh(repo, 'ls-files', '--others')).toBe('new\n')
    const ready = await reviewOf(repo)
    sh(repo, 'add', 'new')
    await expect(commit(git, repo, 'stale', false, true, ready.indexVersion ?? undefined)).rejects.toThrow(
      'changed',
    )
    expect(sh(repo, 'log', '-1', '--format=%s')).toBe('first\n')
    const fresh = await reviewOf(repo)
    await commit(git, repo, 'reviewed', false, true, fresh.indexVersion ?? undefined)
    expect(sh(repo, 'log', '-1', '--format=%s')).toBe('reviewed\n')
  })

  for (const bulk of [true, false])
    test((bulk ? 'Stage all' : 'Stage') + ' refuses a late directory in place of a file', async () => {
      const repo = repository('late directory ' + bulk)
      writeFileSync(join(repo, 'note'), 'reviewed')
      const review = await reviewOf(repo)
      class Late extends Git {
        override change(...args: Parameters<Git['change']>) {
          renameSync(join(repo, 'note'), join(repo, 'old'))
          mkdirSync(join(repo, 'note'))
          writeFileSync(join(repo, 'note', 'new'), 'unseen')
          return super.change(...args)
        }
      }
      const late = new Late({ children, env: () => env, git: 'git', gh: 'gh' })
      const version = bulk ? review.stageVersion : review.files[0]?.version
      await expect(stage(late, repo, bulk ? null : ['note'], version ?? undefined)).rejects.toThrow()
      expect(sh(repo, 'diff', '--cached', '--name-only')).toBe('')
    })

  test('committing an index reviewed before a staged replacement refuses to proceed', async () => {
    const repo = repository('changed index')
    writeFileSync(join(repo, 'a.txt'), 'reviewed')
    sh(repo, 'add', 'a.txt')
    const review = await reviewOf(repo)
    writeFileSync(join(repo, 'a.txt'), 'replacement')
    sh(repo, 'add', 'a.txt')
    await expect(commit(git, repo, 'stale', false, true, review.indexVersion ?? undefined)).rejects.toThrow(
      'changed',
    )
    expect(sh(repo, 'log', '-1', '--format=%s')).toBe('first\n')
  })

  test('Stage all retains staged renames, follows ignore rules and stages a symlink itself', async () => {
    const repo = repository('bulk mixed')
    sh(repo, 'mv', 'b.txt', 'moved')
    writeFileSync(join(repo, '.gitignore'), 'private\n')
    writeFileSync(join(repo, 'private'), 'ignored')
    if (process.platform !== 'win32') symlinkSync('private', join(repo, 'link'))
    const review = await reviewOf(repo)
    writeFileSync(join(repo, '.gitignore'), 'private\nlink\n')
    await expect(stage(git, repo, null, review.stageVersion ?? undefined)).rejects.toThrow('changed')
    writeFileSync(join(repo, '.gitignore'), 'private\n')
    const latest = await reviewOf(repo)
    await stage(git, repo, null, latest.stageVersion ?? undefined)
    expect(sh(repo, 'show', ':moved')).toBe('bee\n')
    expect(sh(repo, 'ls-files', 'private')).toBe('')
    if (process.platform !== 'win32') expect(sh(repo, 'show', ':link')).toBe('private')
  })

  test('truncated reviews count omitted paths and disable bulk writes', async () => {
    const repo = repository('large review')
    for (let i = 0; i < 10001; i++) writeFileSync(join(repo, String(i)), '')
    sh(repo, 'add', '.')
    writeFileSync(join(repo, 'last'), 'later')
    const review = await reviewOf(repo)
    expect(review.files.length).toBe(10000)
    expect(review.omitted).toBe(2)
    expect(review.stageVersion).toBeNull()
    expect(review.indexVersion).toBeNull()
    expect((await changes(git, repo, 'since', 'HEAD')).omitted).toBe(2)
    await expect(stage(git, repo, null, '0'.repeat(64))).rejects.toThrow('changed')
    expect(sh(repo, 'ls-files', '--others')).toBe('last\n')
  }, 60000)
})
