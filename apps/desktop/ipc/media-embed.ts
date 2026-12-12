/** The only player URLs accepted for a transcript embed. Renderer and main
 * derive these independently from the link. The original URL is never the
 * webview's navigation target or part of the player's referrer. */
import { PROFILE_ID_PATTERN } from './types.ts'

export const mediaProviders = {
  youtube: 'YouTube',
  vimeo: 'Vimeo',
  spotify: 'Spotify',
  instagram: 'Instagram',
  twitter: 'X',
  tiktok: 'TikTok',
  pinterest: 'Pinterest',
  googlemaps: 'Google Maps',
  openstreetmap: 'OpenStreetMap',
} as const
export type MediaProvider = keyof typeof mediaProviders

export interface MediaEmbed {
  readonly provider: MediaProvider
  readonly source: string
  readonly player: string
  readonly width: number
  readonly height: number
  readonly ratio: boolean
}

// Intercepted wholly inside the media session by Electron's protocol.handle.
// The packaged renderer is file://, which YouTube rejects as a player origin.
export const MEDIA_ORIGIN = 'http://127.0.0.1'
const endpoint = MEDIA_ORIGIN + '/hermes-media'
const prefix = 'hermes-media-'

const seconds = (value: string) => {
  const units = /^(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?$/.exec(value)
  const result = /^\d+$/.test(value)
    ? Number(value)
    : units
      ? Number(units[1] ?? 0) * 3600 + Number(units[2] ?? 0) * 60 + Number(units[3] ?? 0)
      : 0
  return Number.isSafeInteger(result) ? result : 0
}

const map = (url: URL) => {
  const params = new URLSearchParams({ output: 'embed' })
  const coords = /@(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)(?:,(\d+(?:\.\d+)?)z)?/.exec(url.pathname)
  if (coords) {
    params.set('q', coords[1] + ',' + coords[2])
    if (coords[3]) params.set('z', String(Math.round(Number(coords[3]))))
  } else {
    const place = /\/place\/([^/@]+)/.exec(url.pathname)?.[1]
    const query = url.searchParams.get('q') || url.searchParams.get('query')
    if (query) params.set('q', query)
    else if (place) {
      try {
        params.set('q', decodeURIComponent(place.replaceAll('+', ' ')))
      } catch {
        return null
      }
    } else return null
  }
  return 'https://maps.google.com/maps?' + params.toString()
}

export const mediaEmbed = (raw: string, dark = false): MediaEmbed | null => {
  if (raw.length > 4096 || !/^https?:\/\//i.test(raw)) return null
  const url = URL.parse(raw)
  if (!url || url.username || url.password || url.port) return null
  const host = url.hostname.replace(/^(?:www|m|mobile)\./, '')
  const parts = url.pathname.split('/').filter(Boolean)
  const [section = '', second = ''] = parts
  const player = (
    provider: MediaProvider,
    target: string,
    width = 640,
    height = 360,
    ratio = true,
  ): MediaEmbed => ({ provider, player: target, source: url.href, width, height, ratio })
  switch (host) {
    case 'youtu.be':
    case 'youtube.com':
    case 'youtube-nocookie.com': {
      const id =
        host === 'youtu.be'
          ? section
          : section === 'watch'
            ? url.searchParams.get('v')
            : ['embed', 'shorts', 'live', 'v'].includes(section)
              ? second
              : null
      if (!id || !/^[A-Za-z0-9_-]{11}$/.test(id)) return null
      const params = new URLSearchParams({ modestbranding: '1', rel: '0', origin: MEDIA_ORIGIN })
      const start = seconds(url.searchParams.get('t') || url.searchParams.get('start') || '')
      if (start) params.set('start', String(start))
      return player('youtube', 'https://www.youtube-nocookie.com/embed/' + id + '?' + params.toString())
    }
    case 'player.vimeo.com':
    case 'vimeo.com': {
      const id = parts.findLast(segment => /^\d+$/.test(segment))
      return id ? player('vimeo', 'https://player.vimeo.com/video/' + id) : null
    }
    case 'open.spotify.com': {
      const [type = '', id = ''] = section.startsWith('intl-') ? parts.slice(1) : parts
      if (
        !['album', 'artist', 'track', 'episode', 'playlist', 'show'].includes(type) ||
        !/^[A-Za-z0-9]+$/.test(id)
      )
        return null
      const params = '?utm_source=generator' + (dark ? '&theme=0' : '')
      return player('spotify', 'https://open.spotify.com/embed/' + type + '/' + id + params, 480, 152, false)
    }
    case 'instagram.com': {
      const kind = section === 'reels' ? 'reel' : section
      if (!['p', 'reel', 'tv'].includes(kind) || !/^[A-Za-z0-9_-]+$/.test(second)) return null
      return player(
        'instagram',
        'https://www.instagram.com/' + kind + '/' + second + '/embed',
        400,
        450,
        false,
      )
    }
    case 'tiktok.com': {
      const id = /\/video\/(\d+)(?:\/|$)/.exec(url.pathname)?.[1]
      return id ? player('tiktok', 'https://www.tiktok.com/player/v1/' + id, 365, 649) : null
    }
    case 'x.com':
    case 'twitter.com': {
      const id = /\/status\/(\d+)(?:\/|$)/.exec(url.pathname)?.[1]
      return id
        ? player(
            'twitter',
            'https://platform.twitter.com/embed/Tweet.html?id=' +
              id +
              '&theme=' +
              (dark ? 'dark' : 'light') +
              '&dnt=true',
            480,
            450,
            false,
          )
        : null
    }
    case 'openstreetmap.org': {
      const coord = /^#map=(\d+(?:\.\d+)?)\/(-?\d+(?:\.\d+)?)\/(-?\d+(?:\.\d+)?)/.exec(url.hash)
      if (!coord) return null
      const z = Number(coord[1]),
        lat = Number(coord[2]),
        lon = Number(coord[3])
      if (z > 30 || Math.abs(lat) > 90 || Math.abs(lon) > 180) return null
      const delta = 180 / 2 ** z
      const bbox = [lon - delta, lat - delta / 2, lon + delta, lat + delta / 2]
        .map(value => value.toFixed(5))
        .join(',')
      const params = new URLSearchParams({ bbox, layer: 'mapnik', marker: lat + ',' + lon })
      return player(
        'openstreetmap',
        'https://www.openstreetmap.org/export/embed.html?' + params.toString(),
        640,
        400,
      )
    }
  }
  if (
    /^(?:[a-z]{2}\.)?pinterest\.(?:com|co\.uk|[a-z]{2})$/.test(host) &&
    section === 'pin' &&
    /^\d+$/.test(second)
  )
    return player('pinterest', 'https://assets.pinterest.com/ext/embed.html?id=' + second, 236, 380, false)
  if (
    host === 'maps.google.com' ||
    (/^google\.(?:com|[a-z]{2}|(?:co|com)\.[a-z]{2})$/.test(host) && section === 'maps')
  ) {
    const frame = map(url)
    if (frame) return player('googlemaps', frame, 640, 400)
  }
  return null
}

export const mediaGuest = (source: string, profile: string, dark: boolean) => {
  const descriptor = mediaEmbed(source, dark)
  if (!descriptor || !PROFILE_ID_PATTERN.test(profile)) return null
  const partition = prefix + descriptor.provider + '-' + profile
  const themed = descriptor.provider === 'spotify' || descriptor.provider === 'twitter'
  const params = new URLSearchParams({ source: descriptor.source, dark: themed && dark ? '1' : '0' })
  return { partition, src: endpoint + '?' + params.toString(), descriptor }
}

/** Reject other routes, malformed parameters, mismatched providers and any
 * request to reuse a persistent browser partition. */
export const admittedMedia = (src: string, partition: string): MediaEmbed | null => {
  if (!partition.startsWith(prefix) || !src.startsWith(endpoint + '?') || src.length > 16384) return null
  const url = URL.parse(src)
  if (!url) return null
  const profile = partition.slice(partition.indexOf('-', prefix.length) + 1)
  const guest = mediaGuest(
    url.searchParams.get('source') ?? '',
    profile,
    url.searchParams.get('dark') === '1',
  )
  return guest && guest.src === src && guest.partition === partition ? guest.descriptor : null
}
