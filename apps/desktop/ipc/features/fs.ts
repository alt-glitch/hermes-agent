/**
 * Files and folders on this computer: list, read, write, rename, trash, and watching a file or
 * folder the preview shows. Any folder opens, as in `main` (pick one with `dialog.open` in
 * `directory` mode); main makes each path canonical and operates on that. Expected outcomes come
 * back as `FsResult` values, so a preview of a file that was deleted is not an exception.
 */

import * as s from '../schema.ts'
import { invoke, out, path, profileId, push, send } from '../define.ts'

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
  /** Verified preview of an interrupted save, only requested by the local editor. */
  readonly recovery?: { readonly path: string; readonly modified: number; readonly text: string }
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

/** The same document runs in an opaque-origin frame in the pane and in a
 * browser preview. Only the frame's own inline code and embedded media run. */
export const PREVIEW_POLICY = [
  "default-src 'none'",
  "script-src 'unsafe-inline'",
  "style-src 'unsafe-inline'",
  'font-src data:',
  'img-src data: blob:',
  'media-src data: blob:',
  "base-uri 'none'",
  "form-action 'none'",
].join('; ')

export const previewDocument = (html: string): string =>
  '<!doctype html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="' +
  PREVIEW_POLICY +
  '"><meta name="viewport" content="width=device-width,initial-scale=1">' +
  html

const moving = { path, edits: s.optional(s.array(path, { max: 4096 })) }

export const fsChannels = {
  /** A project tree chooses its ignore policy. Other callers read the directory as usual. */
  'fs.list': invoke(
    s.object({ path, showIgnored: s.optional(s.boolean) }),
    out<FsResult<readonly DirEntry[]>>(),
  ),
  /** The nearest folder at or above `path` holding `.git`, or null. */
  'fs.gitRoot': invoke(s.object({ path }), out<string | null>()),
  'fs.readText': invoke(s.object({ path, profile: s.optional(profileId) }), out<FsResult<TextPreview>>()),
  /** Up to the size Settings > Chat allows (`settings.dataUrlReadMaxMb`, 16 MB by default, as `main`). */
  /**
   * A file's bytes as a data URL, capped by the preview setting (`dataUrlReadMaxMb`); `attach` (a
   * file sent to a remote backend) is capped at 256 MB instead, as main's readFileDataUrlForAttach.
   */
  'fs.readDataUrl': invoke(s.object({ path, attach: s.optional(s.boolean) }), out<FsResult<DataUrlFile>>()),
  /** Open a generated, sandboxed preview. The renderer never chooses a path or a URL. */
  'fs.previewHtml': invoke(s.object({ html: s.string({ min: 1, max: 8 << 20 }) }), out<void>()),
  /** One in-memory PDF for a child frame of the requesting app page. */
  'fs.previewPdf': invoke(
    s.union(
      s.object({ dataUrl: s.string({ min: 1, max: 24 << 20 }) }),
      s.object({ release: s.string({ min: 1, max: 180 }) }),
    ),
    out<{ readonly url: string; readonly name: string } | null>(),
  ),
  /** Existing edits carry the exact text that was opened. A conflicting write returns 'changed'. */
  'fs.writeText': invoke(
    s.object({
      path,
      profile: s.optional(profileId),
      text: s.string({ max: 1_000_000 }),
      expected: s.optional(s.string({ max: 1_000_000 })),
    }),
    out<FsResult<string>>(),
  ),
  /** Renames in place (same folder); refuses to replace. Resolves with the new path. */
  'fs.rename': invoke(
    s.object({ ...moving, name: s.string({ pattern: FILE_NAME }) }),
    out<FsResult<string>>(),
  ),
  /** Moves to the system trash. */
  'fs.trash': invoke(s.object(moving), out<FsResult<null>>()),

  /** Watches a file or folder; changes come as `watch.changed` with the returned id. */
  'watch.start': invoke(s.object({ path }), out<FsResult<string>>()),
  'watch.stop': send(s.object({ id: s.string({ min: 1, max: 64 }) })),
  'watch.changed': push(out<WatchChange>()),
} as const
