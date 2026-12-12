/**
 * `hermes-media://stream/<encoded path>`: images, audio, video and PDFs on this machine that a
 * transcript shows (what the agent made or the user attached), served with byte ranges so video
 * and audio can seek (Chromium's `file://` loader ignores `Range`). Only media file types are
 * served, so the scheme cannot read a key or a config file whatever path a page asks for.
 *
 * `hermes-media://remote/<encoded path>`: the same file on the machine the backend runs on. For a
 * local backend that is this disk; for a remote gateway it is `GET <base>/api/files/stream?path=`
 * with the connection's bearer, the range and cache headers passed through.
 */

import { createReadStream } from 'node:fs'
import { stat } from 'node:fs/promises'
import { extname } from 'node:path'
import { Readable } from 'node:stream'

export const MEDIA_SCHEME = 'hermes-media'

const TYPES: Readonly<Record<string, string>> = {
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.gif': 'image/gif',
  '.webp': 'image/webp',
  '.avif': 'image/avif',
  '.bmp': 'image/bmp',
  '.ico': 'image/x-icon',
  '.svg': 'image/svg+xml',
  '.pdf': 'application/pdf',
  '.mp3': 'audio/mpeg',
  '.m4a': 'audio/mp4',
  '.wav': 'audio/wav',
  '.ogg': 'audio/ogg',
  '.opus': 'audio/ogg',
  '.flac': 'audio/flac',
  '.mp4': 'video/mp4',
  '.mov': 'video/quicktime',
  '.webm': 'video/webm',
  '.mkv': 'video/x-matroska',
  '.avi': 'video/x-msvideo',
}

export function imageExtension(mime: string): string | undefined {
  if (!mime.startsWith('image/')) return undefined
  return Object.keys(TYPES).find(extension => TYPES[extension] === mime)
}

export interface MediaTarget {
  /** `stream`: this disk; `remote`: the disk of the machine the backend runs on. */
  readonly where: 'stream' | 'remote'
  readonly path: string
}

/** Where the backend's media is read from (`Connections.mediaSource`). */
export type MediaSource =
  | { readonly kind: 'local' }
  | {
      readonly kind: 'remote'
      readonly base: string
      readonly token: string
      readonly headers?: Readonly<Record<string, string>>
    }

/** The file a media URL names, or null when it is not one this scheme serves. */
export function mediaTarget(url: string): MediaTarget | null {
  let parsed: URL
  try {
    parsed = new URL(url)
  } catch {
    return null
  }
  const where = parsed.hostname
  if (parsed.protocol !== `${MEDIA_SCHEME}:` || (where !== 'stream' && where !== 'remote')) return null
  let path: string
  try {
    path = decodeURIComponent(parsed.pathname.replace(/^\/+/, ''))
  } catch {
    return null
  }
  return path !== '' && TYPES[extname(path).toLowerCase()] !== undefined ? { where, path } : null
}

const FORWARDED = ['accept', 'if-modified-since', 'if-none-match', 'if-range', 'range'] as const

/** The gateway's media route for `path`, under the base URL's own path. */
export function remoteMediaUrl(base: string, path: string): string {
  const url = new URL(`${base.replace(/\/+$/, '')}/api/files/stream`)
  url.searchParams.set('path', path)
  return url.href
}

/** One `bytes=` range within `size`, or null for none, several, or one that does not fit. */
export function byteRange(header: string | null, size: number): { start: number; end: number } | null {
  const match = /^bytes=(\d*)-(\d*)$/.exec(header?.trim() ?? '')
  if (match === null || size === 0) return null
  const [, from = '', to = ''] = match
  if (from === '' && to === '') return null
  if (from === '') {
    const suffix = Math.min(Number(to), size)
    return suffix === 0 ? null : { start: size - suffix, end: size - 1 }
  }
  const start = Number(from)
  const end = to === '' ? size - 1 : Math.min(Number(to), size - 1)
  return start <= end && start < size ? { start, end } : null
}

const body = (path: string, range?: { start: number; end: number }): ReadableStream =>
  Readable.toWeb(createReadStream(path, range))

/** The scheme's handler; `source` says where `remote` URLs read from. */
export function mediaHandler(
  source: () => Promise<MediaSource | null>,
): (request: Request) => Promise<Response> {
  return async request => {
    const target = mediaTarget(request.url)
    if (target === null) return new Response('not a media file', { status: 404 })
    if (target.where === 'stream') return localResponse(request, target.path)
    const from = await source()
    if (from === null) return new Response('media unavailable on this connection', { status: 404 })
    if (from.kind === 'local') return localResponse(request, target.path)
    const headers = new Headers({ ...from.headers, authorization: `Bearer ${from.token}` })
    for (const name of FORWARDED) {
      const value = request.headers.get(name)
      if (value !== null) headers.set(name, value)
    }
    try {
      const response = await fetch(remoteMediaUrl(from.base, target.path), {
        method: request.method === 'HEAD' ? 'HEAD' : 'GET',
        headers,
        redirect: 'error',
      })
      // fetch has already decoded a compressed body: its encoding and length no longer apply.
      const passed = new Headers(response.headers)
      if (passed.has('content-encoding'))
        for (const name of ['content-encoding', 'content-length']) passed.delete(name)
      return new Response(response.body, { status: response.status, headers: passed })
    } catch {
      return new Response('the backend did not answer', { status: 502 })
    }
  }
}

async function localResponse(request: Request, path: string): Promise<Response> {
  let size: number
  try {
    const info = await stat(path)
    if (!info.isFile()) return new Response('not found', { status: 404 })
    size = info.size
  } catch {
    return new Response('not found', { status: 404 })
  }
  const type = TYPES[extname(path).toLowerCase()] ?? 'application/octet-stream'
  const headers = { 'content-type': type, 'accept-ranges': 'bytes', 'cache-control': 'no-store' }
  const head = request.method === 'HEAD'
  const wanted = request.headers.get('range')
  const range = byteRange(wanted, size)
  if (wanted !== null && range === null && /^bytes=\d*-\d*$/.test(wanted.trim()) && size > 0) {
    return new Response(null, { status: 416, headers: { ...headers, 'content-range': `bytes */${size}` } })
  }
  if (range === null) {
    return new Response(head ? null : body(path), {
      status: 200,
      headers: { ...headers, 'content-length': String(size) },
    })
  }
  return new Response(head ? null : body(path, range), {
    status: 206,
    headers: {
      ...headers,
      'content-length': String(range.end - range.start + 1),
      'content-range': `bytes ${range.start}-${range.end}/${size}`,
    },
  })
}
