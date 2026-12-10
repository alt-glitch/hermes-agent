/**
 * File access for the renderer, limited to what the user chose: a path is readable after it came
 * back from an open dialog, writable after it came back from a save dialog. A renderer cannot
 * name an arbitrary path and get its bytes.
 */

import { readFile, stat, writeFile } from 'node:fs/promises'
import { basename, extname, resolve } from 'node:path'
import type { FileContent, PickedFile } from '@hermes/desktop-ipc'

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

export class FileGrants {
  readonly #readable = new Set<string>()
  readonly #writable = new Set<string>()

  async picked(paths: readonly string[]): Promise<readonly PickedFile[]> {
    const files: PickedFile[] = []
    for (const path of paths.map(p => resolve(p))) {
      this.#readable.add(path)
      // oxlint-disable-next-line no-await-in-loop -- a handful of user-picked files, in order
      const info = await stat(path).catch(() => null)
      files.push({ path, name: basename(path), size: info?.isFile() === true ? info.size : 0 })
    }
    return files
  }

  savable(path: string): string {
    const resolved = resolve(path)
    this.#writable.add(resolved)
    return resolved
  }

  async read(path: string): Promise<FileContent> {
    const resolved = resolve(path)
    if (!this.#readable.has(resolved)) throw new Error('That file was not chosen in this session.')
    const info = await stat(resolved)
    if (!info.isFile()) throw new Error('That is not a file.')
    if (info.size > MAX_READ_BYTES) throw new Error('That file is larger than 64 MB.')
    const bytes = await readFile(resolved)
    return {
      name: basename(resolved),
      mime: MIME[extname(resolved).toLowerCase()] ?? 'application/octet-stream',
      size: bytes.length,
      base64: bytes.toString('base64'),
    }
  }

  async write(path: string, text: string): Promise<void> {
    const resolved = resolve(path)
    if (!this.#writable.has(resolved)) throw new Error('That file was not chosen in this session.')
    await writeFile(resolved, text, 'utf8')
  }
}
