import { admittedMedia, mediaEmbed, mediaGuest, MEDIA_ORIGIN } from '@hermes/desktop-ipc'
import { expect, test } from 'bun:test'
import fc from 'fast-check'
import { holds } from './support/holds'

const sample = 'https://youtu.be/AbcDef09_-1?t=1m20s&si=secret'

test('provider URLs become fixed HTTPS players without unrelated share parameters', () => {
  for (const [source, provider, expected] of [
    [sample, 'youtube', 'www.youtube-nocookie.com/embed/AbcDef09_-1?'],
    ['https://player.vimeo.com/video/102', 'vimeo', 'player.vimeo.com/video/102'],
    ['https://vimeo.com/channels/staffpicks/132', 'vimeo', 'player.vimeo.com/video/132'],
    ['https://www.tiktok.com/@author/video/12345', 'tiktok', 'www.tiktok.com/player/v1/12345'],
    ['https://open.spotify.com/intl-de/album/ab123', 'spotify', 'open.spotify.com/embed/album/ab123'],
    ['https://instagram.com/reels/a-b_C/', 'instagram', 'www.instagram.com/reel/a-b_C/embed'],
    ['https://fr.pinterest.com/pin/123/', 'pinterest', 'assets.pinterest.com/ext/embed.html?id=123'],
    ['https://x.com/author/status/17', 'twitter', 'platform.twitter.com/embed/Tweet.html?id=17&theme=dark'],
    ['https://www.google.com/maps/@1,2,10z', 'googlemaps', 'maps.google.com/maps?output=embed&q=1%2C2&z=10'],
    ['https://maps.google.com/?q=The+Hill', 'googlemaps', 'maps.google.com/maps?output=embed&q=The+Hill'],
    [
      'https://openstreetmap.org/#map=12/1/2',
      'openstreetmap',
      'www.openstreetmap.org/export/embed.html?bbox=',
    ],
  ] as const) {
    const guest = mediaGuest(source, 'second-1', true)
    if (!guest) throw new Error(source)
    expect(guest.partition).toBe('hermes-media-' + provider + '-second-1')
    expect(guest.descriptor.player.startsWith('https://' + expected)).toBe(true)
    expect(admittedMedia(guest.src, guest.partition)).toEqual(guest.descriptor)
  }
  const player = new URL(mediaEmbed(sample)?.player ?? '')
  expect(player.searchParams.get('origin')).toBe(MEDIA_ORIGIN)
  expect(player.searchParams.get('start')).toBe('80')
  expect(player.searchParams.has('si')).toBe(false)
})

test('unsupported links cannot become players or open an arbitrary guest in a media partition', () => {
  for (const source of [
    'ftp://youtu.be/abcdefghijk',
    'https://user@example.com@youtu.be/abcdefghijk',
    'https://youtu.be:2000/abcdefghijk',
    'https://youtube.com.example.org/watch?v=abcdefghijk',
    'https://www.youtube.com/watch?v=short',
    'https://www.instagram.com/author',
    'https://open.spotify.com/track/',
    'https://openstreetmap.org/#map=20/100/90',
    'https://example.org',
    'https://www.google.com/maps/place/%C0',
    'https://x.com/author/status/abc',
    'bad',
  ])
    expect(mediaEmbed(source)).toBeNull()
  const guest = mediaGuest(sample, 'default', false)
  if (!guest) throw new Error(sample)
  expect(mediaGuest(sample, 'persist:hermes-preview', true)).toBeNull()
  for (const partition of [
    'persist:hermes-preview',
    'hermes-media-tiktok-default',
    'hermes-media-youtube-',
    'hermes-media-youtube-../',
  ])
    expect(admittedMedia(guest.src, partition)).toBeNull()
  for (const source of [
    sample,
    guest.src.replace('127.0.0.1', 'example.org'),
    guest.src.replace('hermes-media', 'other'),
    guest.src + '&dark=1',
    guest.src + '#',
    guest.src.replace('youtu.be', 'example.org'),
  ])
    expect(admittedMedia(source, guest.partition)).toBeNull()
})

test('arbitrary map search text cannot inject wrapper markup or add player parameters', () => {
  holds(
    fc.property(fc.string({ minLength: 1 }), term => {
      const guest = mediaGuest('https://www.google.com/maps?q=' + encodeURIComponent(term), 'default', false)
      if (!guest) throw new Error(term)
      const frame = admittedMedia(guest.src, guest.partition)
      if (!frame) throw new Error(guest.src)
      const url = new URL(frame.player)
      expect(url.origin).toBe('https://maps.google.com')
      expect([...url.searchParams.entries()]).toEqual([
        ['output', 'embed'],
        ['q', term],
      ])
      expect(frame.player).not.toMatch(/[<>"']/)
    }),
    100,
  )
})
