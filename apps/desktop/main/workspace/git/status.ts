/**
 * What changed in a repository: the coding rail's status, the review pane's change lists and
 * one file's diff. All are automatic reads (`run.ts`): they answer empty, never throw.
 *
 * Status comes from `git status --porcelain=v2 -z`, a format meant for programs (stable across
 * versions and locales, paths unquoted); line counts from `--numstat -z`.
 */

import { createHash } from 'node:crypto'
import { lstat, open } from 'node:fs/promises'
import { join } from 'node:path'
import type { ChangedFile, ChangeList, RepoStatus, StatusFile } from '@hermes/desktop-ipc'
import type { Git } from './run.ts'
import { errnoCode } from '../../errors.ts'

export interface Entry {
  readonly path: string
  /** The porcelain record retains the HEAD and index blob IDs. */
  readonly record: string
  /** Index and worktree codes (`.` is unchanged), `?` for untracked, `U`-style for conflicts. */
  readonly x: string
  readonly y: string
  readonly kind: 'changed' | 'renamed' | 'conflict' | 'untracked'
}

export interface ParsedStatus {
  readonly branch: string | null
  readonly ahead: number
  readonly behind: number
  readonly entries: readonly Entry[]
}

/** Parses `git status --porcelain=v2 -z --branch`. */
export function parseStatus(text: string): ParsedStatus {
  const fields = text.split('\0')
  let branch: string | null = null
  let ahead = 0
  let behind = 0
  const entries: Entry[] = []
  for (let i = 0; i < fields.length; i += 1) {
    const field = fields[i] ?? ''
    if (field.startsWith('# branch.head ')) {
      const head = field.slice('# branch.head '.length)
      branch = head === '(detached)' ? null : head
    } else if (field.startsWith('# branch.ab ')) {
      const [a = '+0', b = '-0'] = field.slice('# branch.ab '.length).split(' ')
      ahead = Math.abs(Number(a)) || 0
      behind = Math.abs(Number(b)) || 0
    } else if (field.startsWith('? ')) {
      entries.push({ path: field.slice(2), record: field, x: '?', y: '?', kind: 'untracked' })
    } else if (/^[12u] /.test(field)) {
      const type = field[0]
      const xy = field.slice(2, 4)
      // Fields before the path: 1 has 8, 2 has 9 (plus the original path after a NUL), u has 10.
      const skip = type === '1' ? 8 : type === '2' ? 9 : 10
      const path = field.split(' ').slice(skip).join(' ')
      if (type === '2') i += 1
      entries.push({
        path,
        record: type === '2' ? field + '\0' + fields[i] : field,
        x: xy[0] ?? '.',
        y: xy[1] ?? '.',
        kind: type === 'u' ? 'conflict' : type === '2' ? 'renamed' : 'changed',
      })
    }
  }
  return { branch, ahead, behind, entries }
}

/** Parses `--numstat -z`: added and removed lines per path (binary files count 0). */
export function parseNumstat(text: string): Map<string, { added: number; removed: number }> {
  const counts = new Map<string, { added: number; removed: number }>()
  const fields = text.split('\0')
  for (let i = 0; i < fields.length; i += 1) {
    const [added = '', removed = '', ...parts] = (fields[i] ?? '').split('\t')
    const path = parts.join('\t')
    if (added === '' && removed === '') continue
    // A rename is `added<TAB>removed<TAB>` then the old and the new path as fields of their own.
    let target = path
    if (path === '') {
      target = fields[i + 2] ?? ''
      i += 2
    }
    counts.set(target, { added: Number(added) || 0, removed: Number(removed) || 0 })
  }
  return counts
}

const STATUS_FILES = 200
const CHANGE_FILES = 10_000
const UNTRACKED_COUNT_MAX_BYTES = 1024 * 1024
const DIFF_MAX_CHARS = 4 * 1024 * 1024
const NO_DRIVERS = ['--no-ext-diff', '--no-textconv']

/** Lines in an untracked regular file (a final line without a newline counts); 0 for binary. */
async function lineCount(repo: string, path: string): Promise<number> {
  try {
    const full = join(repo, path)
    const info = await lstat(full)
    if (!info.isFile() || info.size > UNTRACKED_COUNT_MAX_BYTES) return 0
    const handle = await open(full, 'r')
    try {
      const bytes = Buffer.alloc(info.size)
      await handle.read(bytes, 0, info.size, 0)
      if (bytes.includes(0)) return 0
      let lines = 0
      for (const byte of bytes) if (byte === 10) lines += 1
      return bytes.length > 0 && bytes.at(-1) !== 10 ? lines + 1 : lines
    } finally {
      await handle.close()
    }
  } catch {
    return 0
  }
}

async function batches<T, R>(paths: readonly T[], read: (path: T) => Promise<R>): Promise<R[]> {
  const results: R[] = []
  for (let i = 0; i < paths.length; i += 16) {
    // oxlint-disable-next-line no-await-in-loop -- sixteen files at a time
    results.push(...(await Promise.all(paths.slice(i, i + 16).map(read))))
  }
  return results
}
const sumLines = (repo: string, paths: readonly string[]) => batches(paths, path => lineCount(repo, path))
const inIndex = (entry: Entry) => entry.kind !== 'untracked' && entry.kind !== 'conflict' && entry.x !== '.'

const statusArgs = ['status', '--porcelain=v2', '-z', '--branch', '--untracked-files=normal']

export async function defaultBranch(git: Git, repo: string): Promise<string | null> {
  const head = await git.readOk(repo, ['symbolic-ref', '--quiet', '--short', 'refs/remotes/origin/HEAD'])
  if (head !== null && head.trim() !== '') return head.trim().replace(/^origin\//, '')
  const refs = await git.readOk(repo, [
    'for-each-ref',
    '--format=%(refname)',
    'refs/heads/main',
    'refs/heads/master',
    'refs/remotes/origin/main',
    'refs/remotes/origin/master',
  ])
  const first = refs?.split('\n').find(line => line !== '')
  return first === undefined ? null : first.replace(/^refs\/(heads|remotes\/origin)\//, '')
}

/** The coding rail: branch, ahead/behind, counts by kind, lines against HEAD; null outside a repository. */
export async function repoStatus(git: Git, repo: string): Promise<RepoStatus | null> {
  const ran = await git.readOk(repo, statusArgs)
  if (ran === null) return null
  const parsed = parseStatus(ran)
  const files: StatusFile[] = parsed.entries.map(entry => ({
    path: entry.path,
    staged: inIndex(entry),
    unstaged: entry.kind !== 'untracked' && entry.kind !== 'conflict' && entry.y !== '.',
    untracked: entry.kind === 'untracked',
    conflicted: entry.kind === 'conflict',
  }))
  const numstat = parseNumstat(
    (await git.readOk(repo, ['diff', ...NO_DRIVERS, '--numstat', '-z', 'HEAD'])) ?? '',
  )
  const fresh = files.filter(f => f.untracked).map(f => f.path)
  const untrackedLines = await sumLines(repo, fresh.slice(0, 500))
  let added = untrackedLines.reduce((a, b) => a + b, 0)
  let removed = 0
  for (const count of numstat.values()) {
    added += count.added
    removed += count.removed
  }
  return {
    branch: parsed.branch,
    defaultBranch: await defaultBranch(git, repo),
    detached: parsed.branch === null,
    ahead: parsed.ahead,
    behind: parsed.behind,
    staged: files.filter(f => f.staged).length,
    unstaged: files.filter(f => f.unstaged).length,
    untracked: fresh.length,
    conflicted: files.filter(f => f.conflicted).length,
    changed: files.length,
    added,
    removed,
    files: files.slice(0, STATUS_FILES),
  }
}

/** The merge base of HEAD and the trunk (origin's default branch, then main, then master). */
export async function branchBase(git: Git, repo: string): Promise<string | null> {
  const head = await git.readOk(repo, ['symbolic-ref', '--quiet', '--short', 'refs/remotes/origin/HEAD'])
  const candidates = [head?.trim() ?? '', 'origin/main', 'origin/master', 'main', 'master'].filter(
    c => c !== '',
  )
  for (const candidate of candidates) {
    // oxlint-disable-next-line no-await-in-loop -- first trunk that exists wins
    const base = await git.readOk(repo, ['merge-base', 'HEAD', candidate])
    if (base !== null && base.trim() !== '') return base.trim()
  }
  return null
}

const letter = (entry: Entry): string => {
  if (entry.kind === 'untracked') return '?'
  if (entry.kind === 'conflict') return 'U'
  const code = entry.x !== '.' ? entry.x : entry.y
  return code === '.' ? 'M' : code.toUpperCase()
}

export async function reviewStatus(git: Git, repo: string) {
  const raw = await git.readOk(repo, [
    'status',
    '--porcelain=v2',
    '-z',
    '--branch',
    '--no-ahead-behind',
    '--untracked-files=all',
  ])
  if (raw === null) return null
  const parsed = parseStatus(raw)
  const head = raw.split('\0').find(line => line.startsWith('# branch.oid '))
  const complete =
    parsed.entries.length <= CHANGE_FILES &&
    !!head &&
    !parsed.entries.some(entry => entry.kind === 'conflict' || entry.record.includes('\uFFFD'))
  const staged = parsed.entries.filter(inIndex)
  const indexVersion =
    complete && staged.length
      ? createHash('sha256')
          .update(JSON.stringify([repo, head, parsed.branch, staged.map(entry => entry.record)]))
          .digest('hex')
      : null
  const version = async (entry: Entry) => {
    // A replacement character may stand for arbitrary, undecodable path bytes.
    if (entry.path.includes('\uFFFD')) return null
    // A directory here would broaden a one-file pathspec to every descendant.
    const hash = createHash('sha256').update([repo, head, parsed.branch, entry.record].join('\0'))
    try {
      const info = await lstat(join(repo, entry.path), { bigint: true })
      if (!info.isFile() && !info.isSymbolicLink()) return null
      hash.update([info.dev, info.ino, info.size, info.ctimeNs, info.mtimeNs].join(':'))
    } catch (error) {
      if (errnoCode(error) !== 'ENOENT' || (entry.x !== 'D' && entry.y !== 'D')) return null
    }
    return hash.digest('hex')
  }
  const selection = async () => {
    const files = parsed.entries.slice(0, CHANGE_FILES)
    const rows = await batches(files, async entry => ({ entry, version: await version(entry) }))
    const paths = files.filter(entry => entry.y !== '.').map(entry => entry.path)
    const stageVersion =
      complete && paths.length && rows.every(row => row.version)
        ? createHash('sha256')
            .update(rows.map(row => row.version).join(''))
            .digest('hex')
        : null
    return { rows, paths, stageVersion }
  }
  return { entries: parsed.entries, version, indexVersion, selection }
}

export async function changes(
  git: Git,
  repo: string,
  scope: 'uncommitted' | 'branch' | 'since',
  ref: string | undefined,
): Promise<ChangeList> {
  const empty: ChangeList = { files: [], base: null, omitted: 0, indexVersion: null, stageVersion: null }
  let omitted = 0
  let indexVersion: string | null = null
  let stageVersion: string | null = null
  // A review row grants stage/revert on exactly the file the user saw.
  // Collapsing a new directory here would silently include unseen siblings.
  const status = await reviewStatus(git, repo)
  if (status === null) return empty
  const { entries } = status
  let files: ChangedFile[]
  let base: string | null = null
  if (scope === 'uncommitted') {
    const [staged, unstaged, selection] = await Promise.all([
      git.readOk(repo, ['diff', ...NO_DRIVERS, '--numstat', '-z', '--cached']),
      git.readOk(repo, ['diff', ...NO_DRIVERS, '--numstat', '-z']),
      status.selection(),
    ])
    const s = parseNumstat(staged ?? '')
    const u = parseNumstat(unstaged ?? '')
    omitted = entries.length - selection.rows.length
    indexVersion = status.indexVersion
    stageVersion = selection.stageVersion
    files = selection.rows.map(({ entry, version }) => ({
      version,
      path: entry.path,
      status: letter(entry),
      staged: inIndex(entry),
      added: (s.get(entry.path)?.added ?? 0) + (u.get(entry.path)?.added ?? 0),
      removed: (s.get(entry.path)?.removed ?? 0) + (u.get(entry.path)?.removed ?? 0),
    }))
  } else {
    base = scope === 'branch' ? await branchBase(git, repo) : (ref ?? null)
    if (base === null) return empty
    const diff = await git.readOk(
      repo,
      scope === 'branch'
        ? ['diff', ...NO_DRIVERS, '--numstat', '-z', `${base}...HEAD`]
        : ['diff', ...NO_DRIVERS, '--numstat', '-z', base],
    )
    if (diff === null) return empty
    const known = parseNumstat(diff)
    omitted = Math.max(0, known.size - CHANGE_FILES)
    files = [...known].slice(0, CHANGE_FILES).map(([path, count]) => ({
      path,
      status: 'M',
      staged: false,
      added: count.added,
      removed: count.removed,
    }))
    // Since a turn began, files it created are changes too, though git does not track them yet.
    if (scope === 'since') {
      for (const entry of entries) {
        if (entry.kind === 'untracked' && !known.has(entry.path)) {
          if (files.length === CHANGE_FILES) {
            omitted++
            continue
          }
          files.push({ path: entry.path, status: '?', staged: false, added: 0, removed: 0 })
        }
      }
    }
  }
  const fresh = files.filter(f => f.status === '?').map(f => f.path)
  const counts = await sumLines(repo, fresh)
  const lines = new Map(fresh.map((path, index) => [path, counts[index] ?? 0]))
  return {
    base,
    omitted,
    indexVersion,
    stageVersion,
    files: files
      .map(file => ({
        version: file.version ?? null,
        path: file.path,
        status: file.status,
        staged: file.staged,
        removed: file.removed,
        added: file.status === '?' ? (lines.get(file.path) ?? 0) : file.added,
      }))
      .toSorted((a, b) => a.path.localeCompare(b.path)),
  }
}

const capped = (text: string): string =>
  text.length <= DIFF_MAX_CHARS
    ? text
    : `${text.slice(0, DIFF_MAX_CHARS)}\n# diff truncated: ${text.length - DIFF_MAX_CHARS} characters omitted\n`

/** An untracked file as an all-added diff; git exits 1 when the files differ, as they do. */
async function allAdded(git: Git, repo: string, file: string): Promise<string> {
  const ran = await git.read(repo, ['diff', ...NO_DRIVERS, '--no-index', '--', '/dev/null', file])
  return ran !== null && (ran.code === 0 || ran.code === 1) ? ran.stdout : ''
}

async function untracked(git: Git, repo: string, file: string): Promise<boolean> {
  const out = await git.readOk(repo, ['status', '--porcelain=v2', '-z', '--untracked-files=all', '--', file])
  return out !== null && out.startsWith('? ')
}

export async function fileDiff(
  git: Git,
  repo: string,
  file: string,
  scope: 'worktree' | 'staged' | 'head' | 'branch' | 'since',
  ref: string | undefined,
): Promise<string> {
  const diff = async (...args: string[]): Promise<string> =>
    (await git.readOk(repo, ['diff', ...NO_DRIVERS, ...args, '--', file])) ?? ''
  switch (scope) {
    case 'staged':
      return capped(await diff('--cached'))
    case 'branch': {
      const base = await branchBase(git, repo)
      return base === null ? '' : capped(await diff(`${base}...HEAD`))
    }
    case 'since':
    case 'worktree':
    case 'head': {
      if (scope === 'since' && !ref) return ''
      const text =
        scope === 'since' && ref ? await diff(ref) : scope === 'head' ? await diff('HEAD') : await diff()
      if (text.trim() !== '') return capped(text)
      return (await untracked(git, repo, file)) ? capped(await allAdded(git, repo, file)) : ''
    }
  }
}
