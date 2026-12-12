/**
 * Branches and worktrees: the pickers' lists (reads), switching, and the "start work" flow that
 * puts a branch in a worktree of its own under `<repo>/.worktrees/` (changes).
 */

import { existsSync } from 'node:fs'
import { join } from 'node:path'
import type { Branch, Worktree, WorktreeAdded } from '@hermes/desktop-ipc'
import { defaultBranch } from './status.ts'
import type { Git } from './run.ts'

/** `-z` keeps paths with newlines and non-ASCII characters literal. */
export function parseWorktrees(text: string): Worktree[] {
  const trees: Worktree[] = []
  const separator = text.includes('\0') ? '\0' : '\n'
  for (const record of text.split(separator + separator)) {
    const lines = record.split(separator)
    const path = lines.find(l => l.startsWith('worktree '))?.slice('worktree '.length)
    if (path === undefined) continue
    const branch = lines.find(l => l.startsWith('branch '))?.slice('branch '.length) ?? null
    trees.push({
      path,
      branch: branch === null ? null : branch.replace(/^refs\/heads\//, ''),
      isMain: trees.length === 0,
      detached: lines.includes('detached'),
      locked: lines.some(l => l === 'locked' || l.startsWith('locked ')),
    })
  }
  return trees
}

export async function worktrees(git: Git, repo: string): Promise<readonly Worktree[]> {
  return parseWorktrees((await git.readOk(repo, ['worktree', 'list', '--porcelain', '-z'])) ?? '')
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
  const trees = await worktrees(git, repo)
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
export async function switchBranch(git: Git, repo: string, branch: string): Promise<string | null> {
  if ((await git.readOk(repo, ['rev-parse', '--is-inside-work-tree']))?.trim() !== 'true') return null
  await git.change(repo, ['switch', branch])
  return branch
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
): Promise<WorktreeAdded> {
  await ensureRepository(git, repo)
  const root = (await worktrees(git, repo))[0]?.path ?? repo
  if (request.existingBranch !== undefined) return addExisting(git, root, request.existingBranch)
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
async function addExisting(git: Git, root: string, requested: string): Promise<WorktreeAdded> {
  const remotes = ((await git.readOk(root, ['remote'])) ?? '').split('\n').filter(r => r !== '')
  const remote = remotes.find(r => requested.startsWith(`${r}/`))
  const isRemoteRef =
    remote !== undefined &&
    (await git.readOk(root, ['rev-parse', '--verify', '--quiet', `refs/heads/${requested}`])) === null
  const branch = isRemoteRef ? requested.slice(remote.length + 1) : requested
  if (!isRemoteRef && branch === (await defaultBranch(git, root))) {
    // The trunk lives in the main checkout.
    await git.change(root, ['switch', branch])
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

export async function removeWorktree(git: Git, repo: string, path: string, force: boolean): Promise<void> {
  const root = (await worktrees(git, repo))[0]?.path ?? repo
  await git.change(root, ['worktree', 'remove', ...(force ? ['--force'] : []), path])
}
