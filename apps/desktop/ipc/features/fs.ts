/**
 * Files and folders on this computer: list, read, write, rename, trash, and watching a file or
 * folder the preview shows. Any folder opens, as in `main` (pick one with `dialog.open` in
 * `directory` mode); main makes each path canonical and operates on that. Expected outcomes come
 * back as `FsResult` values, so a preview of a file that was deleted is not an exception.
 */

import * as s from '../schema.ts'
import { invoke, out, path, push, send } from '../define.ts'

export type FsErrorKind =
  | 'missing'
  | 'not-a-file'
  | 'not-a-directory'
  | 'too-large'
  | 'exists'
  | 'changed'
  | 'failed'

export interface FsError {
  readonly kind: FsErrorKind
  readonly message: string
}

export type FsResult<T> =
  | { readonly ok: true; readonly value: T }
  | { readonly ok: false; readonly error: FsError }

export interface DirEntry {
  readonly name: string
  readonly path: string
  /** A symlink is reported as what it points at; a dangling one as `other`. */
  readonly kind: 'file' | 'directory' | 'other'
}

export interface TextPreview {
  readonly path: string
  /** At most the first 512 KB, decoded as UTF-8. */
  readonly text: string
  readonly truncated: boolean
  /** A NUL byte in the first 4 KB: the renderer shows "binary file" instead of the text. */
  readonly binary: boolean
  readonly size: number
  readonly mime: string
}

export interface DataUrlFile {
  readonly path: string
  readonly name: string
  readonly mime: string
  readonly size: number
  readonly dataUrl: string
}

export interface WatchChange {
  readonly id: string
  readonly path: string
  /** False when the watched file or folder is gone (deleted or renamed away). */
  readonly exists: boolean
}

// A file or folder name: no separators, not `.` or `..`, no NUL.
export const FILE_NAME = /^(?!\.\.?$)[^/\\\0]{1,255}$/

export const fsChannels = {
  'fs.list': invoke(s.object({ path }), out<FsResult<readonly DirEntry[]>>()),
  /** The nearest folder at or above `path` holding `.git`, or null. */
  'fs.gitRoot': invoke(s.object({ path }), out<string | null>()),
  'fs.readText': invoke(s.object({ path }), out<FsResult<TextPreview>>()),
  /** Up to the size Settings > Chat allows (`settings.dataUrlReadMaxMb`, 16 MB by default, as `main`). */
  'fs.readDataUrl': invoke(s.object({ path }), out<FsResult<DataUrlFile>>()),
  /** Existing edits carry the exact text that was opened. A conflicting write returns 'changed'. */
  'fs.writeText': invoke(
    s.object({
      path,
      text: s.string({ max: 1_000_000 }),
      expected: s.optional(s.string({ max: 1_000_000 })),
    }),
    out<FsResult<string>>(),
  ),
  /** Renames in place (same folder); refuses to replace. Resolves with the new path. */
  'fs.rename': invoke(s.object({ path, name: s.string({ pattern: FILE_NAME }) }), out<FsResult<string>>()),
  /** Moves to the system trash. */
  'fs.trash': invoke(s.object({ path }), out<FsResult<null>>()),

  /** Watches a file or folder; changes come as `watch.changed` with the returned id. */
  'watch.start': invoke(s.object({ path }), out<FsResult<string>>()),
  'watch.stop': send(s.object({ id: s.string({ min: 1, max: 64 }) })),
  'watch.changed': push(out<WatchChange>()),
} as const
