/**
 * Branches and worktrees: the pickers' lists (reads), switching, and the "start work" flow that
 * puts a branch in a worktree of its own under `<repo>/.worktrees/` (changes).
 */

import { createHash } from 'node:crypto'
import { existsSync } from 'node:fs'
import { lstat } from 'node:fs/promises'
import { dirname, isAbsolute, join, relative, sep } from 'node:path'
import type { Branch, Worktree, WorktreeAdded, WorktreeUse } from '@hermes/desktop-ipc'
import { canonical, entryPath, lexical } from '../paths.ts'
import { reservePaths } from '../reservations.ts'
import { defaultBranch } from './status.ts'
import type { Git } from './run.ts'

/** `-z` keeps paths with newlines and non-ASCII characters literal. */
type Listed = Worktree & { readonly head: string }
export function parseWorktrees(text: string): Listed[] {
  const trees: Listed[] = []
  const separator = text.includes('\0') ? '\0' : '\n'
  for (const record of text.split(separator + separator)) {
    const lines = record.split(separator)
    const path = lines.find(l => l.startsWith('worktree '))?.slice('worktree '.length)
    if (path === undefined) continue
    const branch = lines.find(l => l.startsWith('branch '))?.slice('branch '.length) ?? null
    trees.push({
      path,
      head: lines.find(line => line.startsWith('HEAD '))?.slice(5) ?? '',
      branch: branch === null ? null : branch.replace(/^refs\/heads\//, ''),
      isMain: trees.length === 0,
      detached: lines.includes('detached'),
      locked: lines.some(l => l === 'locked' || l.startsWith('locked ')),
    })
  }
  return trees
}

async function listed(git: Git, repo: string): Promise<readonly Listed[]> {
  return parseWorktrees((await git.readOk(repo, ['worktree', 'list', '--porcelain', '-z'])) ?? '')
}

async function identify(tree: Listed): Promise<Worktree> {
  if (tree.isMain || tree.locked || tree.detached || !tree.branch || !tree.head) return tree
  try {
    const dir = await lstat(tree.path, { bigint: true })
    const link = await lstat(join(tree.path, '.git'), { bigint: true })
    if (!dir.isDirectory() || !link.isFile()) return tree
    const key = [
      tree.path,
      tree.branch,
      tree.head,
      dir.dev,
      dir.ino,
      dir.birthtimeNs,
      link.dev,
      link.ino,
      link.ctimeNs,
    ]
    return { ...tree, identity: createHash('sha256').update(key.join('\0')).digest('hex') }
  } catch {
    // A prunable or inaccessible checkout can still appear in Git's list.
    return tree
  }
}

export async function worktrees(git: Git, repo: string): Promise<readonly Worktree[]> {
  return Promise.all((await listed(git, repo)).map(identify))
}

export async function branches(git: Git, repo: string): Promise<readonly Branch[]> {
  const out = await git.readOk(repo, [
    'for-each-ref',
    '--sort=-committerdate',
    '--format=%(refname)',
    'refs/heads',
    'refs/remotes',
  ])
  if (out === null) return []
  const refs = out.split('\n').filter(line => line !== '')
  const locals = refs.filter(r => r.startsWith('refs/heads/')).map(r => r.slice('refs/heads/'.length))
  const localSet = new Set(locals)
  const remotes = refs
    .filter(r => r.startsWith('refs/remotes/'))
    .map(r => r.slice('refs/remotes/'.length))
    // `origin/HEAD` is an alias, and a remote branch tracked locally is reached through the local one.
    .filter(name => !name.endsWith('/HEAD') && !localSet.has(name.slice(name.indexOf('/') + 1)))
  const trees = await listed(git, repo)
  const treeOf = new Map(trees.flatMap(t => (t.branch === null ? [] : [[t.branch, t.path] as const])))
  const trunk = await defaultBranch(git, repo)
  return [
    ...locals.map(name => ({
      name,
      remote: false,
      isDefault: name === trunk,
      checkedOut: treeOf.has(name),
      worktreePath: treeOf.get(name) ?? null,
    })),
    ...remotes.map(name => ({ name, remote: true, isDefault: false, checkedOut: false, worktreePath: null })),
  ]
}

/** Switches the repository's checkout; null (and nothing done) for a folder that is not a repository. */
export async function switchBranch(
  git: Git,
  repo: string,
  branch: string,
  check?: (root: string) => Promise<void>,
): Promise<string | null> {
  // Even when invoked in a nested folder, Git changes the entire checkout.
  const root = (await git.readOk(repo, ['rev-parse', '--show-toplevel']))?.replace(/\r?\n$/, '')
  if (!root) return null
  const release = reservePaths(root)
  try {
    await check?.(root)
    await git.change(root, ['switch', branch])
    return branch
  } finally {
    release()
  }
}

const slug = (name: string): string =>
  name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 60) || 'work'

function freeFolder(base: string): string {
  let dir = base
  for (let n = 2; existsSync(dir); n += 1) dir = `${base}-${n}`
  return dir
}

/** A folder that is not a repository yet becomes one, with an empty first commit to branch from. */
async function ensureRepository(git: Git, repo: string): Promise<void> {
  const inside = (await git.readOk(repo, ['rev-parse', '--is-inside-work-tree']))?.trim() === 'true'
  if (!inside) await git.change(repo, ['init', '--quiet'])
  if (inside && (await git.readOk(repo, ['rev-parse', '--verify', '--quiet', 'HEAD'])) !== null) return
  // An unborn repository can already have files staged. Build an empty tree
  // without reading its index, and install it only if HEAD is still unborn.
  const tree = (await git.change(repo, ['mktree'])).trim()
  const commit = await git.change(repo, [
    '-c',
    'user.email=hermes@localhost',
    '-c',
    'user.name=Hermes',
    'commit-tree',
    tree,
    '-m',
    'Initial commit',
  ])
  await git.change(repo, ['update-ref', 'HEAD', commit.trim(), ''])
}

/** Brings `<remote>/<branch>` up to date by an explicit refspec; best effort (offline is fine). */
async function fetchBranch(git: Git, root: string, remote: string, branch: string): Promise<boolean> {
  return git
    .change(root, ['fetch', '--quiet', remote, `+refs/heads/${branch}:refs/remotes/${remote}/${branch}`])
    .then(
      () => true,
      () => false,
    )
}

export async function addWorktree(
  git: Git,
  repo: string,
  request: { name?: string; branch?: string; base?: string; existingBranch?: string },
  check?: (root: string) => Promise<void>,
): Promise<WorktreeAdded> {
  await ensureRepository(git, repo)
  const root = (await listed(git, repo))[0]?.path ?? repo
  if (request.existingBranch !== undefined) return addExisting(git, root, request.existingBranch, check)
  const name = slug(request.name ?? `work-${Date.now().toString(36)}`)
  const branch = request.branch ?? `hermes/${name}`
  const dir = freeFolder(join(root, '.worktrees', name))
  const args = ['worktree', 'add', '--quiet', '-b', branch, dir]
  if (request.base !== undefined) {
    const remote = /^origin\/(.+)$/.exec(request.base)?.[1]
    // A fresh remote base, and a standalone branch rather than one wired to the remote's upstream.
    if (remote !== undefined) {
      await fetchBranch(git, root, 'origin', remote)
      args.push('--no-track')
    }
    args.push(request.base)
  }
  try {
    await git.change(root, args)
  } catch (error) {
    // The branch exists already: check it out in the new folder instead.
    if (!/already exists/.test(String(error))) throw error
    await git.change(root, ['worktree', 'add', '--quiet', dir, branch])
  }
  return { path: dir, branch, repoRoot: root }
}

/** A worktree for a branch that exists: a remote one gets a local branch tracking it. */
async function addExisting(
  git: Git,
  root: string,
  requested: string,
  check?: (root: string) => Promise<void>,
): Promise<WorktreeAdded> {
  const remotes = ((await git.readOk(root, ['remote'])) ?? '').split('\n').filter(r => r !== '')
  const remote = remotes.find(r => requested.startsWith(`${r}/`))
  const isRemoteRef =
    remote !== undefined &&
    (await git.readOk(root, ['rev-parse', '--verify', '--quiet', `refs/heads/${requested}`])) === null
  const branch = isRemoteRef ? requested.slice(remote.length + 1) : requested
  if (!isRemoteRef && branch === (await defaultBranch(git, root))) {
    // The trunk lives in the main checkout.
    if (!(await switchBranch(git, root, branch, check)))
      throw new Error('The checkout is no longer available.')
    return { path: root, branch, repoRoot: root }
  }
  const dir = freeFolder(join(root, '.worktrees', slug(branch)))
  if (isRemoteRef) {
    await fetchBranch(git, root, remote, branch)
    await git.change(root, ['worktree', 'add', '--quiet', '--track', '-b', branch, dir, requested])
  } else {
    await git.change(root, ['worktree', 'add', '--quiet', dir, branch])
  }
  return { path: dir, branch, repoRoot: root }
}

/** Protect both an editor's visible name and the folder a symlink reaches. */
export async function checkWorktreeUsers(tree: string, uses: readonly WorktreeUse[], home: string) {
  const inside = (path: string) => {
    const suffix = relative(tree, path)
    return !isAbsolute(suffix) && suffix !== '..' && !suffix.startsWith('..' + sep)
  }
  // Two nested aliases can place the visible name and final file outside the folder being
  // moved, even though the editor relies on a link in it: walk the visible name's parents and
  // stop at the first canonical one.
  const linkedParent = async (shown: string): Promise<boolean> => {
    if (dirname(shown) === shown) return false
    const entry = await entryPath(shown, home)
    if (entry.path === shown) return false
    if (inside(entry.path)) return true
    return linkedParent(dirname(shown))
  }
  const protectedPath = async ({ path }: WorktreeUse) => {
    const shown = lexical(path, home)
    if (inside(shown)) return true
    const real = await canonical(path, home)
    if (inside(real)) return true
    return real !== shown && linkedParent(shown)
  }
  const active = await Promise.all(uses.map(protectedPath))
  const use = uses.find((_, index) => active[index])
  if (!use) return
  if (use.kind === 'edit')
    throw new Error('Save or discard unsaved edits in all open windows before continuing.')
  if (use.kind === 'terminal') throw new Error('Close the terminal using this worktree first.')
  throw new Error('Close the chat or finish the turn using this worktree first.')
}

export async function removeWorktree(
  git: Git,
  repo: string,
  path: string,
  force: boolean,
  expected?: string,
): Promise<void> {
  const selection = async () => {
    const trees = await listed(git, repo)
    const tree = trees.find(item => relative(item.path, path) === '')
    const root = trees[0]
    if (!root || !tree || tree.isMain || tree.locked || tree.detached)
      throw new Error('Cannot remove a missing, primary, locked or detached worktree.')
    const { identity } = await identify(tree)
    if (!identity || (expected !== undefined && identity !== expected))
      throw new Error('The worktree changed. Choose it again.')
    return { root: root.path, identity }
  }
  const before = await selection()
  if (!force) {
    // Git's non-force removal silently deletes ignored files too.
    const status = await git.readOk(path, [
      'status',
      '--porcelain',
      '-z',
      '--untracked-files=normal',
      '--ignored=matching',
      '--ignore-submodules=none',
    ])
    if (status === null) throw new Error('Could not check this worktree for changes.')
    if (status !== '')
      throw new Error(
        'Save or move changes, untracked files and ignored files before removing this worktree.',
      )
  }
  const current = await selection()
  if (current.root !== before.root || current.identity !== before.identity)
    throw new Error('The worktree changed. Choose it again.')
  await git.change(current.root, ['worktree', 'remove', ...(force ? ['--force'] : []), path])
}
