/**
 * The file channels (`ipc/features/fs.ts`): list a folder, find a repository's root, read a file
 * as text or as a data URL, write text, rename, move to the trash. Any path on this computer, as
 * in `main`; each is made canonical first (`paths.ts`) and the operation runs on that path.
 */

import { existsSync } from 'node:fs'
import { lstat, open, readdir, readFile, rename, stat, unlink } from 'node:fs/promises'
import { basename, dirname, extname, join } from 'node:path'
import type { DataUrlFile, DirEntry, FsError, FsErrorKind, FsResult, TextPreview } from '@hermes/desktop-ipc'
import { entryPath, lexical, resolvePath } from './paths.ts'
import { PathBusy, reservePaths } from './reservations.ts'
import { errnoCode, errorMessage } from '../errors.ts'
import { saveTarget, saveText } from './save-text.ts'
import { recoveryCopy } from './recovery.ts'
import type { Git } from './git/run.ts'

/** main's cap for a file sent as an attachment (hardening.ts:23: 256 MiB). */
const ATTACH_MAX_MB = 256

const TEXT_MAX_BYTES = 512 * 1024

// Folders a project tree never shows, with or without a .gitignore saying so.
const HIDDEN = new Set([
  '.git',
  '.hg',
  '.svn',
  '.cache',
  '.next',
  '.turbo',
  '.venv',
  '__pycache__',
  'build',
  'dist',
  'node_modules',
  'target',
  'venv',
])

// Project trees also omit OS and tool caches, even when revealing ignored files.
const TREE_HIDDEN = new Set([
  ...HIDDEN,
  'bower_components',
  '.mypy_cache',
  '.pytest_cache',
  '.ruff_cache',
  '.tox',
  '.gradle',
  '.idea',
  'Pods',
  '.nuxt',
  '.svelte-kit',
  '.output',
  '.parcel-cache',
  '.terraform',
  '.expo',
  '.angular',
  '.DS_Store',
  'Thumbs.db',
])
const REVEALABLE = new Set(['env', 'vendor', 'out', 'coverage'])

/** Ask Git once per opened folder. It resolves nested .gitignore rules and
 * negations in the nearest repository, including linked worktrees. A missing
 * Git or a failed check leaves the project browsable. */
const filterIgnored = async (git: Git, cwd: string, entries: DirEntry[]) => {
  const input = entries.map(entry => './' + entry.name + '\0').join('')
  const result = await git.read(cwd, ['check-ignore', '--no-index', '--stdin', '-z'], undefined, input)
  if (!result || result.cut || result.code !== 0 || !result.stdout.endsWith('\0')) return entries
  const ignored = new Set(result.stdout.split('\0'))
  const visible = await Promise.all(
    entries.map(async entry => {
      if (!ignored.has('./' + entry.name)) return true
      // A nested repository is real work even when its parent ignores it.
      if (entry.kind !== 'directory') return false
      return stat(join(cwd, entry.name, '.git')).then(
        info => info.isDirectory() || info.isFile(),
        () => false,
      )
    }),
  )
  return entries.filter((_, index) => visible[index])
}

const MIME: Readonly<Record<string, string>> = {
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.gif': 'image/gif',
  '.webp': 'image/webp',
  '.svg': 'image/svg+xml',
  '.ico': 'image/x-icon',
  '.bmp': 'image/bmp',
  '.avif': 'image/avif',
  '.pdf': 'application/pdf',
  '.json': 'application/json',
  '.md': 'text/markdown',
  '.txt': 'text/plain',
  '.csv': 'text/csv',
  '.html': 'text/html',
  '.htm': 'text/html',
  '.css': 'text/css',
  '.js': 'text/javascript',
  '.mjs': 'text/javascript',
  '.ts': 'text/x-typescript',
  '.tsx': 'text/x-typescript',
  '.py': 'text/x-python',
  '.xml': 'application/xml',
  '.yaml': 'application/yaml',
  '.yml': 'application/yaml',
  '.zip': 'application/zip',
  '.mp3': 'audio/mpeg',
  '.wav': 'audio/wav',
  '.m4a': 'audio/mp4',
  '.ogg': 'audio/ogg',
  '.opus': 'audio/ogg',
  '.flac': 'audio/flac',
  '.mp4': 'video/mp4',
  '.m4v': 'video/mp4',
  '.mkv': 'video/x-matroska',
  '.avi': 'video/x-msvideo',
  '.webm': 'video/webm',
  '.mov': 'video/quicktime',
}

export const mimeOf = (path: string): string =>
  MIME[extname(path).toLowerCase()] ?? 'application/octet-stream'

const fail = (kind: FsErrorKind, message: string): { ok: false; error: FsError } => ({
  ok: false,
  error: { kind, message },
})

/** Turns the expected failures into results; anything else is `failed` with its message. */
async function attempt<T>(work: () => Promise<T>): Promise<FsResult<T>> {
  try {
    return { ok: true, value: await work() }
  } catch (error) {
    if (error instanceof PathBusy) return fail('changed', error.message)
    if (error instanceof Refusal) return fail(error.kind, error.message)
    const code = errnoCode(error)
    if (code === 'ENOENT' || code === 'ENOTDIR') return fail('missing', 'That file or folder is gone.')
    return fail('failed', errorMessage(error))
  }
}

class Refusal extends Error {
  readonly kind: FsErrorKind
  constructor(kind: FsErrorKind, message: string) {
    super(message)
    this.kind = kind
  }
}

export interface FileOpsDeps {
  readonly home: string
  readonly recoveryDir?: string
  /** The largest file read as a data URL, in MB (Settings > Chat; `main`'s default 16). */
  readonly dataUrlMaxMb: () => number
  /** Electron's `shell.trashItem`. */
  readonly trash: (path: string) => Promise<void>
}

type MoveCheck = (...paths: string[]) => Promise<void>

export class FileOps {
  readonly #deps: FileOpsDeps
  readonly #writing = new Set<string>()

  constructor(deps: FileOpsDeps) {
    this.#deps = deps
  }

  list(input: string, tree?: { git: Git; showIgnored: boolean }): Promise<FsResult<readonly DirEntry[]>> {
    return attempt(async () => {
      const { path, shown } = await resolvePath(input, this.#deps.home)
      if (!(await stat(path)).isDirectory()) throw new Refusal('not-a-directory', 'That is not a folder.')
      const excluded = tree ? TREE_HIDDEN : HIDDEN
      const dirents = (await readdir(path, { withFileTypes: true })).filter(
        d => !excluded.has(d.name) && (!tree || tree.showIgnored || !REVEALABLE.has(d.name)),
      )
      const entries = await Promise.all(
        dirents.map(async (dirent): Promise<DirEntry> => {
          let kind: DirEntry['kind'] = dirent.isDirectory() ? 'directory' : dirent.isFile() ? 'file' : 'other'
          if (dirent.isSymbolicLink()) {
            const target = await stat(join(path, dirent.name)).catch(() => null)
            kind = target === null ? 'other' : target.isDirectory() ? 'directory' : 'file'
          }
          return { name: dirent.name, path: join(shown, dirent.name), kind }
        }),
      )
      const visible =
        tree && !tree.showIgnored && entries.length && (await this.gitRoot(path))
          ? await filterIgnored(tree.git, path, entries)
          : entries
      return visible.toSorted(
        (a, b) =>
          Number(b.kind === 'directory') - Number(a.kind === 'directory') || a.name.localeCompare(b.name),
      )
    })
  }

  /** The nearest folder at or above `input` holding `.git`, by name only. */
  async gitRoot(input: string): Promise<string | null> {
    const start = lexical(input, this.#deps.home)
    let dir = (await stat(start).catch(() => null))?.isDirectory() === false ? dirname(start) : start
    for (;;) {
      if (existsSync(join(dir, '.git'))) return dir
      const parent = dirname(dir)
      if (parent === dir) return null
      dir = parent
    }
  }

  readText(input: string, profile?: string): Promise<FsResult<TextPreview>> {
    return attempt(async () => {
      const { path, shown } = await resolvePath(input, this.#deps.home)
      const info = await stat(path)
      if (!info.isFile()) throw new Refusal('not-a-file', 'That is not a file.')
      const handle = await open(path, 'r')
      try {
        const buffer = Buffer.alloc(Math.min(info.size, TEXT_MAX_BYTES))
        const { bytesRead } = await handle.read(buffer, 0, buffer.length, 0)
        const bytes = buffer.subarray(0, bytesRead)
        const text = bytes.toString('utf8')
        const original = profile && this.#deps.recoveryDir ? await handle.stat({ bigint: true }) : null
        const recovery =
          original &&
          profile &&
          this.#deps.recoveryDir &&
          !this.#writing.has(`${original.dev}:${original.ino}`)
            ? await recoveryCopy(this.#deps.recoveryDir, path, original, profile)
            : null
        return {
          path: shown,
          text,
          ...(recovery && recovery.text !== text ? { recovery } : {}),
          truncated: info.size > TEXT_MAX_BYTES,
          binary: bytes.subarray(0, 4096).includes(0),
          size: info.size,
          mime: mimeOf(path),
        }
      } finally {
        await handle.close()
      }
    })
  }

  /**
   * The preview cap is the user's setting; an attachment's is main's ATTACHMENT_UPLOAD_DEFAULT_MAX_BYTES
   * (hardening.ts:23), so an archive past the 16 MB preview default can still be sent.
   */
  readDataUrl(input: string, attach = false): Promise<FsResult<DataUrlFile>> {
    return attempt(async () => {
      const { path, shown } = await resolvePath(input, this.#deps.home)
      const info = await stat(path)
      if (!info.isFile()) throw new Refusal('not-a-file', 'That is not a file.')
      const mb = attach ? ATTACH_MAX_MB : this.#deps.dataUrlMaxMb()
      if (info.size > mb * 1024 * 1024) throw new Refusal('too-large', `That file is larger than ${mb} MB.`)
      const bytes = await readFile(path)
      const mime = mimeOf(path)
      return {
        path: shown,
        name: basename(shown),
        mime,
        size: bytes.length,
        dataUrl: `data:${mime};base64,${bytes.toString('base64')}`,
      }
    })
  }

  writeText(input: string, text: string, expected?: string, profile?: string): Promise<FsResult<string>> {
    return attempt(async () => {
      const shown = lexical(input, this.#deps.home)
      const { path, existing } = await saveTarget(shown, this.#deps.home)
      if (!(await stat(dirname(path)).catch(() => null))?.isDirectory()) {
        throw new Refusal('missing', 'The folder for that file does not exist.')
      }
      if (existing && !existing.isFile()) throw new Refusal('not-a-file', 'That is not a file.')
      // Two hard links can open separate editors on the same file.
      const key = existing ? `${existing.dev}:${existing.ino}` : path
      if (this.#writing.has(key)) throw new Refusal('changed', 'A save is already in progress.')
      const release = reservePaths(path)
      this.#writing.add(key)
      try {
        if (!(await saveText(path, existing, text, expected, this.#deps.recoveryDir, profile)))
          throw new Refusal('changed', 'This file changed on disk.')
        // Only retire an intact copy once those exact bytes are safely on disk.
        if (existing && profile && this.#deps.recoveryDir) {
          const previous = await recoveryCopy(this.#deps.recoveryDir, path, existing, profile)
          if (previous?.text === text) await unlink(previous.path).catch(() => undefined)
        }
      } finally {
        this.#writing.delete(key)
        release()
      }
      return shown
    })
  }

  // A peer may need time to answer. Refuse a swapped entry or a redirected
  // parent when it replies, even if no editor in that window was dirty.
  async #checkMove(shown: string, path: string, check?: MoveCheck, target?: string) {
    const before = await lstat(path, { bigint: true })
    if (!check) return
    if (target) await check(path, target)
    else await check(path)
    const current = await entryPath(shown, this.#deps.home)
    const after = await lstat(path, { bigint: true })
    if (
      current.path !== path ||
      before.dev !== after.dev ||
      before.ino !== after.ino ||
      before.mtimeNs !== after.mtimeNs ||
      before.ctimeNs !== after.ctimeNs
    )
      throw new Refusal('changed', 'This file or folder changed. Choose it again.')
  }

  rename(input: string, name: string, check?: MoveCheck): Promise<FsResult<string>> {
    return attempt(async () => {
      const { path, shown } = await entryPath(input, this.#deps.home)
      const target = join(dirname(path), name)
      if (target === path) {
        await lstat(path)
        return shown
      }
      const release = reservePaths(path, target)
      try {
        await this.#checkMove(shown, path, check, target)
        const existing = await lstat(target).catch((error: unknown) => {
          if (errnoCode(error) !== 'ENOENT') throw error
          return null
        })
        if (existing) throw new Refusal('exists', `"${name}" already exists.`)
        await rename(path, target)
        return join(dirname(shown), name)
      } finally {
        release()
      }
    })
  }

  trash(input: string, check?: MoveCheck): Promise<FsResult<null>> {
    return attempt(async () => {
      const { path, shown } = await entryPath(input, this.#deps.home)
      const release = reservePaths(path)
      try {
        await this.#checkMove(shown, path, check)
        await this.#deps.trash(path)
        return null
      } finally {
        release()
      }
    })
  }
}
