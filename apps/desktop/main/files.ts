/**
 * Whole-file reads and writes for the renderer (an attachment's bytes, an export the user saved),
 * on any path as in `main`, made canonical first (`workspace/paths.ts`).
 */

import { readFile, stat, writeFile } from 'node:fs/promises'
import { basename, extname, resolve } from 'node:path'
import type { FileContent, PickedFile } from '@hermes/desktop-ipc'
import { resolvePath } from './workspace/paths.ts'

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
