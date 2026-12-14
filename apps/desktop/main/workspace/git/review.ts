/**
 * The review pane's actions: stage, unstage, revert, commit and push (changes the user clicked,
 * with the repository's hooks), and the reads that support them (what a commit would take, a
 * revision's commit). File paths are relative to the repository and taken literally.
 */

import type { CommitContext } from '@hermes/desktop-ipc'
import { parseStatus, reviewStatus } from './status.ts'
import type { Git } from './run.ts'

const CONTEXT_DIFF_MAX = 40_000
const CONTEXT_UNTRACKED_MAX = 50
const NO_DRIVERS = ['--no-ext-diff', '--no-textconv']

const paths = (files: readonly string[] | null): string[] => ['--', ...(files ?? ['.'])]

async function hasHead(git: Git, repo: string): Promise<boolean> {
  return (await git.readOk(repo, ['rev-parse', '--verify', '--quiet', 'HEAD'])) !== null
}

async function checkSelection(git: Git, repo: string, files: readonly string[] | null, version?: string) {
  if (files === null && version === undefined) return null
  const changed = new Error('The file or checkout changed. Refresh and review it again.')
  if (!files?.length || (version && files.length !== 1)) throw changed
  const current = await reviewStatus(git, repo)
  if (!current) throw changed
  const rows = new Map(current.entries.map(row => [row.path, row]))
  // One file at a time, failing at the first invalid path.
  const check = async (
    rest: readonly string[],
    untracked: ReadonlySet<string>,
  ): Promise<ReadonlySet<string>> => {
    const [file, ...others] = rest
    if (file === undefined) return untracked
    const row = rows.get(file)
    if (!row) throw changed
    const actual = await current.version(row)
    if (!actual || (version && actual !== version)) throw changed
    return check(others, row.kind === 'untracked' ? new Set([...untracked, file]) : untracked)
  }
  return check(files, new Set())
}

export async function stage(
  git: Git,
  repo: string,
  files: readonly string[] | null,
  version?: string,
): Promise<void> {
  let approved: readonly string[]
  if (files === null) {
    const status = version ? await reviewStatus(git, repo) : null
    const selection = await status?.selection()
    if (!selection || selection.stageVersion !== version)
      throw new Error('The files or checkout changed. Refresh and review them again.')
    approved = selection.paths
  } else {
    await checkSelection(git, repo, files, version)
    approved = files
  }
  // Even a literal add pathspec would recurse into an unseen directory
  // substituted after validation. update-index takes only exact paths.
  await git.change(
    repo,
    ['update-index', '--add', '--remove', '-z', '--stdin'],
    undefined,
    approved.join('\0') + '\0',
  )
}

export async function unstage(
  git: Git,
  repo: string,
  files: readonly string[] | null,
  version?: string,
): Promise<void> {
  const head = await hasHead(git, repo)
  await checkSelection(git, repo, files, version)
  // Before the first commit there is no HEAD to reset to: take the paths out of the index instead.
  if (head) await git.change(repo, ['reset', '--quiet', 'HEAD', ...paths(files)])
  else await git.change(repo, ['rm', '-r', '--cached', '--quiet', '--ignore-unmatch', ...paths(files)])
}

/** Back to the last commit: the index and the worktree, files added since removed, untracked ones deleted. */
export async function revert(
  git: Git,
  repo: string,
  files: readonly string[] | null,
  version?: string,
): Promise<void> {
  const head = await hasHead(git, repo)
  const untracked = await checkSelection(git, repo, files, version)
  const tracked = files?.filter(file => !untracked?.has(file)) ?? null
  if (head && (tracked === null || tracked.length)) {
    await git.change(repo, ['restore', '--source=HEAD', '--staged', '--worktree', ...paths(tracked)])
  }
  // Never clean the path of a restored tracked file. Another writer may
  // already have created a new file there after the restore.
  if (untracked === null) await git.change(repo, ['clean', '-f', '-d', ...paths(null)])
  else if (untracked.size) await git.change(repo, ['clean', '-f', ...paths([...untracked])])
}

/** Commits what is staged, or everything when nothing is (as VS Code does); pushes after when asked. */
export async function commit(
  git: Git,
  repo: string,
  message: string,
  andPush: boolean,
  stagedOnly = false,
  indexVersion?: string,
): Promise<void> {
  if (
    indexVersion !== undefined &&
    (!stagedOnly || (await reviewStatus(git, repo))?.indexVersion !== indexVersion)
  )
    throw new Error('The staged changes or checkout changed. Refresh and review them again.')
  // When the user chose the index explicitly, even an index emptied in
  // another client must never widen that selection to the whole checkout.
  if (!stagedOnly) {
    const status = parseStatus((await git.readOk(repo, ['status', '--porcelain=v2', '-z'])) ?? '')
    const staged = status.entries.some(e => e.kind !== 'untracked' && e.kind !== 'conflict' && e.x !== '.')
    if (!staged) await git.change(repo, ['add', '--all'])
  }
  await git.change(repo, ['commit', '--quiet', '-m', message])
  if (andPush) await push(git, repo)
}

/** Pushes the current branch, setting its upstream on `origin` the first time. */
export async function push(git: Git, repo: string, expectedBranch?: string): Promise<void> {
  const upstream = await git.readOk(repo, [
    'rev-parse',
    '--abbrev-ref',
    '--symbolic-full-name',
    '@{upstream}',
  ])
  const branch = (await git.readOk(repo, ['symbolic-ref', '--quiet', '--short', 'HEAD']))?.trim()
  if (branch === undefined || branch === '') throw new Error('There is no branch to push (HEAD is detached).')
  if (expectedBranch !== undefined && expectedBranch !== branch)
    throw new Error('The checked-out branch changed. Refresh the review and try again.')
  // Honor the configured push remote but never delegate the selection of
  // refs to push.default=matching or a multi-branch push refspec.
  const ref = 'refs/heads/' + branch
  const remote = await git.readOk(repo, ['for-each-ref', '--count=1', '--format=%(push:remotename)', ref])
  if (remote === null) throw new Error('Could not resolve the push remote.')
  await git.change(repo, [
    'push',
    '--no-follow-tags',
    ...(upstream === null ? ['--set-upstream'] : []),
    '--',
    remote.trim() || 'origin',
    ref + ':' + ref,
  ])
}

/** What a commit would take (the staged diff, or everything against HEAD), for drafting its message. */
export async function commitContext(git: Git, repo: string): Promise<CommitContext> {
  const raw = await git.readOk(repo, ['status', '--porcelain=v2', '-z'])
  if (raw === null) return { diff: '', recent: '' }
  const entries = parseStatus(raw).entries
  const staged = entries.some(e => e.kind !== 'untracked' && e.kind !== 'conflict' && e.x !== '.')
  let diff = (await git.readOk(repo, ['diff', ...NO_DRIVERS, staged ? '--cached' : 'HEAD'])) ?? ''
  if (diff.length > CONTEXT_DIFF_MAX) {
    diff = `${diff.slice(0, CONTEXT_DIFF_MAX)}\n# diff truncated for commit-message generation: ${diff.length - CONTEXT_DIFF_MAX} chars omitted\n`
  }
  const untracked = entries.filter(e => e.kind === 'untracked').map(e => e.path)
  if (untracked.length > 0) {
    const shown = untracked.slice(0, CONTEXT_UNTRACKED_MAX).map(p => `#   ${p}`)
    const more = untracked.length - shown.length
    diff += `\n# New (untracked) files:\n${shown.join('\n')}\n${more > 0 ? `#   ... ${more} more omitted\n` : ''}`
  }
  const recent = await git.readOk(repo, ['log', '--no-show-signature', '-n', '10', '--pretty=format:%s'])
  return { diff, recent: (recent ?? '').trim() }
}

export async function revParse(git: Git, repo: string, ref: string | undefined): Promise<string | null> {
  const sha = await git.readOk(repo, ['rev-parse', '--verify', '--quiet', `${ref ?? 'HEAD'}^{commit}`])
  return sha === null || sha.trim() === '' ? null : sha.trim()
}
