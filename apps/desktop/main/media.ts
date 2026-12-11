/**
 * `hermes-media://stream/<encoded path>`: images, audio, video and PDFs on this machine that a
 * transcript shows (what the agent made or the user attached), served with byte ranges so video
 * and audio can seek (Chromium's `file://` loader ignores `Range`). Only media file types are
 * served, so the scheme cannot read a key or a config file whatever path a page asks for.
 *
 * Media on a remote backend (`hermes-media://remote/...` in the old app) is not served here: it
 * needs the backend's media route, which the rewrite's server does not have yet.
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

/** The file a media URL names, or null when it is not one this scheme serves. */
export function mediaPath(url: string): string | null {
  let parsed: URL
  try {
    parsed = new URL(url)
  } catch {
    return null
  }
  if (parsed.protocol !== `${MEDIA_SCHEME}:` || parsed.hostname !== 'stream') return null
  let path: string
  try {
    path = decodeURIComponent(parsed.pathname.replace(/^\/+/, ''))
  } catch {
    return null
  }
  return path !== '' && TYPES[extname(path).toLowerCase()] !== undefined ? path : null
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
  Readable.toWeb(createReadStream(path, range)) as ReadableStream

export async function mediaResponse(request: Request): Promise<Response> {
  const path = mediaPath(request.url)
  if (path === null) return new Response('not a media file', { status: 404 })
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
