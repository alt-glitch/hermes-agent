/**
 * Whole-file reads and writes for the renderer (an attachment's bytes, an export the user saved),
 * on any path as in `main`, made canonical first (`workspace/paths.ts`).
 */

import { randomUUID } from 'node:crypto'
import {
  access,
  constants,
  lstat,
  open,
  readFile,
  realpath,
  rename,
  stat,
  unlink,
  writeFile,
  type FileHandle,
} from 'node:fs/promises'
import { basename, dirname, extname, join, resolve } from 'node:path'
import type { FileContent, PickedFile } from '@hermes/desktop-ipc'
import { resolvePath } from './workspace/paths.ts'
import { reservePaths } from './workspace/reservations.ts'

const MAX_READ_BYTES = 64 * 1024 * 1024

const MIME: Readonly<Record<string, string>> = {
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.gif': 'image/gif',
  '.webp': 'image/webp',
  '.svg': 'image/svg+xml',
  '.pdf': 'application/pdf',
  '.txt': 'text/plain',
  '.md': 'text/markdown',
  '.json': 'application/json',
  '.csv': 'text/csv',
  '.html': 'text/html',
  '.mp3': 'audio/mpeg',
  '.wav': 'audio/wav',
  '.m4a': 'audio/mp4',
  '.mp4': 'video/mp4',
  '.webm': 'video/webm',
}

/** What the open dialog returned, with names and sizes for the renderer's chips. */
export async function pickedFiles(paths: readonly string[]): Promise<readonly PickedFile[]> {
  return Promise.all(
    paths.map(async input => {
      const path = resolve(input)
      const info = await stat(path).catch(() => null)
      return { path, name: basename(path), size: info?.isFile() === true ? info.size : 0 }
    }),
  )
}

export async function readFileContent(input: string, home: string): Promise<FileContent> {
  const { path } = await resolvePath(input, home)
  const info = await stat(path)
  if (!info.isFile()) throw new Error('That is not a file.')
  if (info.size > MAX_READ_BYTES) throw new Error('That file is larger than 64 MB.')
  const bytes = await readFile(path)
  return {
    name: basename(path),
    mime: MIME[extname(path).toLowerCase()] ?? 'application/octet-stream',
    size: bytes.length,
    base64: bytes.toString('base64'),
  }
}

export async function writeFileText(input: string, text: string, home: string): Promise<void> {
  await writeFile((await resolvePath(input, home)).path, text, 'utf8')
}

async function destination(path: string) {
  try {
    const info = await lstat(path, { bigint: true })
    if (!info.isFile()) throw new Error('Choose a regular file for this export.')
    return info
  } catch (error) {
    if (error instanceof Error && 'code' in error && error.code === 'ENOENT') return null
    throw error
  }
}

/** Publish only a complete export. Stage beside the chosen file, keeping
 * the old bytes in place on a write, flush, close or rename error. */
export async function saveExport(
  path: string,
  write: (file: FileHandle) => Promise<void>,
  signal?: AbortSignal,
): Promise<void> {
  signal?.throwIfAborted()
  const target = join(await realpath(dirname(path)), basename(path))
  const release = reservePaths(target)
  try {
    await publish(target, write, signal)
  } finally {
    release()
  }
}

async function publish(path: string, write: (file: FileHandle) => Promise<void>, signal?: AbortSignal) {
  signal?.throwIfAborted()
  const before = await destination(path)
  if (before) await access(path, constants.W_OK)
  const staged = join(dirname(path), '.hermes-' + randomUUID() + '.tmp')
  const file = await open(staged, 'wx', 0o600)
  try {
    try {
      await write(file)
      if (before) {
        const current = await file.stat({ bigint: true })
        if (current.uid !== before.uid || current.gid !== before.gid)
          await file.chown(Number(before.uid), Number(before.gid))
        await file.chmod(Number(before.mode & 0o777n))
      }
      await file.sync()
    } finally {
      await file.close()
    }
    const after = await destination(path)
    if (
      after?.dev !== before?.dev ||
      after?.ino !== before?.ino ||
      after?.size !== before?.size ||
      after?.mtimeNs !== before?.mtimeNs ||
      after?.ctimeNs !== before?.ctimeNs
    )
      throw new Error('The chosen file changed during export.')
    signal?.throwIfAborted()
    await rename(staged, path)
  } catch (error) {
    await unlink(staged).catch(() => undefined)
    throw error
  }
}
