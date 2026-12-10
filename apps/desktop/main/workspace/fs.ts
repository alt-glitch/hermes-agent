/**
 * The file channels (`ipc/features/fs.ts`): list a folder, find a repository's root, read a file
 * as text or as a data URL, write text, rename, move to the trash. Every path goes through the
 * grants (`grants.ts`) first, and the operation runs on the canonical path the grant returned.
 */

import { existsSync } from 'node:fs'
import { lstat, open, readdir, readFile, rename, stat, unlink, writeFile } from 'node:fs/promises'
import { basename, dirname, extname, join } from 'node:path'
import type { DataUrlFile, DirEntry, FsError, FsErrorKind, FsResult, TextPreview } from '@hermes/desktop-ipc'
import { lexical, Outside } from './grants.ts'
import type { Workspaces } from './grants.ts'

const TEXT_MAX_BYTES = 512 * 1024
const DATA_URL_MAX_BYTES = { preview: 16 * 1024 * 1024, attach: 64 * 1024 * 1024 } as const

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
  '.mp4': 'video/mp4',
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
    if (error instanceof Outside) return fail('outside', error.message)
    if (error instanceof Refusal) return fail(error.kind, error.message)
    const code = (error as { code?: unknown }).code
    if (code === 'ENOENT' || code === 'ENOTDIR') return fail('missing', 'That file or folder is gone.')
    return fail('failed', error instanceof Error ? error.message : String(error))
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
  readonly grants: Workspaces
  readonly home: string
  /** Electron's `shell.trashItem`. */
  readonly trash: (path: string) => Promise<void>
}

export class FileOps {
  readonly #deps: FileOpsDeps

  constructor(deps: FileOpsDeps) {
    this.#deps = deps
  }

  list(input: string): Promise<FsResult<readonly DirEntry[]>> {
    return attempt(async () => {
      const { path, shown } = await this.#deps.grants.inside(input)
      if (!(await stat(path)).isDirectory()) throw new Refusal('not-a-directory', 'That is not a folder.')
      const dirents = (await readdir(path, { withFileTypes: true })).filter(d => !HIDDEN.has(d.name))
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
      return entries.toSorted(
        (a, b) =>
          Number(b.kind === 'directory') - Number(a.kind === 'directory') || a.name.localeCompare(b.name),
      )
    })
  }

  /** Only says where a `.git` is, so it needs no grant. */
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

  readText(input: string): Promise<FsResult<TextPreview>> {
    return attempt(async () => {
      const { path, shown } = await this.#deps.grants.inside(input)
      const info = await stat(path)
      if (!info.isFile()) throw new Refusal('not-a-file', 'That is not a file.')
      const handle = await open(path, 'r')
      try {
        const buffer = Buffer.alloc(Math.min(info.size, TEXT_MAX_BYTES))
        const { bytesRead } = await handle.read(buffer, 0, buffer.length, 0)
        const bytes = buffer.subarray(0, bytesRead)
        return {
          path: shown,
          text: bytes.toString('utf8'),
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

  readDataUrl(input: string, purpose: 'preview' | 'attach'): Promise<FsResult<DataUrlFile>> {
    return attempt(async () => {
      const { path, shown } = await this.#deps.grants.inside(input)
      const info = await stat(path)
      if (!info.isFile()) throw new Refusal('not-a-file', 'That is not a file.')
      const max = DATA_URL_MAX_BYTES[purpose]
      if (info.size > max) throw new Refusal('too-large', `That file is larger than ${max >> 20} MB.`)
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

  /**
   * Writes into an existing folder. The text lands in a temporary file first, so a full disk
   * leaves the old text; an existing file is then written in place, so its links, permissions
   * and attributes stay.
   */
  writeText(input: string, text: string): Promise<FsResult<string>> {
    return attempt(async () => {
      const { path, shown } = await this.#deps.grants.inside(input)
      if ((await stat(dirname(path)).catch(() => null))?.isDirectory() !== true) {
        throw new Refusal('missing', 'The folder for that file does not exist.')
      }
      const existing = await lstat(path).catch(() => null)
      if (existing !== null && !existing.isFile()) throw new Refusal('not-a-file', 'That is not a file.')
      const staged = join(dirname(path), `.${basename(path)}.${process.pid}.${Date.now()}.tmp`)
      await writeFile(staged, text, 'utf8')
      if (existing === null) await rename(staged, path)
      else {
        try {
          await writeFile(path, text, 'utf8')
        } finally {
          await unlink(staged).catch(() => undefined)
        }
      }
      return shown
    })
  }

  rename(input: string, name: string): Promise<FsResult<string>> {
    return attempt(async () => {
      const { path, shown } = await this.#deps.grants.entry(input)
      await lstat(path)
      const target = join(dirname(path), name)
      if (target === path) return shown
      if ((await lstat(target).catch(() => null)) !== null) {
        throw new Refusal('exists', `"${name}" already exists.`)
      }
      await rename(path, target)
      return join(dirname(shown), name)
    })
  }

  trash(input: string): Promise<FsResult<null>> {
    return attempt(async () => {
      const { path } = await this.#deps.grants.entry(input)
      await lstat(path)
      await this.#deps.trash(path)
      return null
    })
  }
}
