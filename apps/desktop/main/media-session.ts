import { createHash } from 'node:crypto'
import { isIP } from 'node:net'
import { session, type Session } from 'electron'
import { admittedMedia } from '@hermes/desktop-ipc'

/** A temporary cookie jar per provider and profile. A player sees its own
 * service and the in-memory wrapper, never the browser pane's sessions. */
const media = new WeakSet<Session>()

export const isMediaSession = (value: Session) => media.has(value)

// The provider's usual widget script lives in the embedding page. In its
// place this fixed handler relays only a bounded height through the guest's
// title, with neither a preload bridge nor general-purpose messaging.
const measure = `
const player = document.querySelector('iframe')
const origin = new URL(player.src).origin
window.addEventListener('message', event => {
  if (event.source !== player.contentWindow || event.origin !== origin) return
  let value = event.data
  if (typeof value === 'string') {
    if (value.length > 16384) return
    try { value = JSON.parse(value) } catch { return }
  }
  const tweet = value?.['twttr.embed']
  const height = tweet?.method === 'twttr.private.resize'
    ? tweet.params?.[0]?.height
    : value?.type === 'MEASURE' ? value.details?.height : null
  if (Number.isFinite(height) && height > 0)
    document.title = String(Math.max(100, Math.min(1200, Math.ceil(height))))
})
`
const digest = createHash('sha256').update(measure).digest('base64')

/** A real HTTP origin for packaged players without a listening port.
 * No HTTP request in this partition is ever forwarded to a server. */
const wrapper = (request: Request, partition: string) => {
  const frame = request.method === 'GET' ? admittedMedia(request.url, partition) : null
  if (!frame) return new Response(null, { status: 404 })
  const player = frame.player.replaceAll('&', '&amp;').replaceAll('"', '&quot;').replaceAll('<', '&lt;')
  const social = frame.provider === 'instagram' || frame.provider === 'twitter'
  return new Response(
    '<!doctype html><meta charset="utf-8"><style>html,body,iframe{display:block;border:0;margin:0;width:100%;height:100%;overflow:hidden}</style>' +
      '<iframe title="Player" sandbox="allow-scripts allow-same-origin allow-presentation" allow="fullscreen; encrypted-media; picture-in-picture" ' +
      'referrerpolicy="origin" src="' +
      player +
      '"></iframe>' +
      (social ? '<script>' + measure + '</script>' : ''),
    {
      headers: {
        'Content-Type': 'text/html; charset=utf-8',
        'Referrer-Policy': 'origin',
        'Cache-Control': 'no-store',
        'Content-Security-Policy':
          "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'; frame-src " +
          new URL(frame.player).origin +
          (social ? "; script-src 'sha256-" + digest + "'" : ''),
      },
    },
  )
}

export const prepareMedia = (partition: string) => {
  const jar = session.fromPartition(partition, { cache: false })
  if (media.has(jar)) return
  jar.setPermissionCheckHandler(() => false)
  jar.setPermissionRequestHandler((_guest, _permission, reply) => reply(false))
  jar.on('will-download', event => event.preventDefault())
  jar.protocol.handle('http', request => wrapper(request, partition))
  jar.webRequest.onBeforeRequest((details, reply) => {
    if (details.resourceType === 'mainFrame') {
      reply({ cancel: !admittedMedia(details.url, partition) })
      return
    }
    const url = URL.parse(details.url)
    const remote =
      url &&
      (url.protocol === 'https:' || url.protocol === 'wss:') &&
      !url.username &&
      !url.password &&
      !url.port &&
      !isIP(url.hostname.replace(/^\[|\]$/g, '')) &&
      !/(?:^|\.)(?:local|localhost)\.?$/i.test(url.hostname)
    reply({ cancel: !remote && !['data:', 'blob:', 'about:'].includes(url?.protocol ?? '') })
  })
  media.add(jar)
}
