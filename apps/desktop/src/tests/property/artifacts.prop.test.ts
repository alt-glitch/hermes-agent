import { documentSource, fileName, series } from '../../artifacts/documents'
import { expect, test } from 'bun:test'
import { parseId, type Artifact, type Transport } from '@hermes/wire'
import fc from 'fast-check'
import {
  available,
  createLibrary,
  distinct,
  localPath,
  readOutputs,
  type LibraryItem,
} from '../../artifacts/library'
import { readRemote, remotePreview, served } from '../../artifacts/remote'
import { fileReference, mediaPath, renderDeliveries, widgetHeight } from '../../artifacts/media'
import { clipKey, createVideoPlayback } from '../../artifacts/playback'
import { sharedStorage } from './support/shared-storage'
import { widgetEvent } from '../../artifacts/widget-runtime'
import { parseListings } from '../../artifacts/listings'
import { moveImage } from '../../artifacts/image-view'
import { createBackends } from '../../app/backends'
import { owner, sessionRef } from '../../core/ids'
import { sessionAt } from './support/server-model'
import { holds } from './support/holds'

const message = parseId('MessageId', 'test')
if (!message) throw new Error('Missing message id')

test('ordinary Markdown file references retain their exact lookup spelling and never become local paths', () => {
  const raw = 'file:///tmp/report%201.md'
  const source = '[lease](' + raw + ')'
  const target = renderDeliveries(source).slice(8, -1)
  expect(fileReference(target)).toEqual({ identity: 'reference:' + raw, path: '/tmp/report 1.md' })
  const examples =
    '\u0060' +
    source +
    '\u0060\n![bad](/tmp/secret.jpg)\n[unsafe](file://host/share)\n[website](https://example.org)'
  expect(renderDeliveries(examples)).toBe(examples)
})

test('listing cards accept common portal shapes and strip unsupported and credential URLs', () => {
  const card = {
    title: '7 Brook Lane',
    price: '$1800 / mo',
    beds: '3',
    baths: 2.5,
    sqft: '1,420 sqft',
    facts: 'Back yard',
    catches: ['No pets', ''],
    why: 'Near transit',
    images: ['file:///home/foo.png', 'https://example.org/a', 'https://example.org/a'],
    links: ['javascript:alert(0)', 'https://www.example.org/7', { url: 'https://secret@secret.org/' }],
  }
  for (const value of [card, [card], { listings: [false, {}, card] }]) {
    expect(parseListings(JSON.stringify(value))).toEqual([
      {
        address: '7 Brook Lane',
        price: '$1800 / mo',
        details: ['3 bd', '2.5 ba', '1,420 sqft', 'Back yard'],
        catches: ['No pets'],
        note: 'Near transit',
        images: ['https://example.org/a'],
        links: [{ label: 'example.org', url: 'https://www.example.org/7' }],
      },
    ])
  }
  expect(parseListings('not JSON')).toEqual([])
  expect(parseListings('[{"price":"1200"}]')).toEqual([])
  expect(parseListings(JSON.stringify(Array.from({ length: 80 }, () => card)))).toHaveLength(24)
})

test('widget directives stay data, frame messages are bounded and sends wait for confirmation', () => {
  const body = '::preview{height=333 file="my [chart].html"}'
  const href = /\]\((#media:[^)]+)\)/.exec(renderDeliveries(body))?.[1] ?? ''
  expect(mediaPath(href)).toBe('./my [chart].html')
  expect(widgetHeight(href)).toBe(333)
  for (const inert of [
    '::preview{file="https://example.org/demo.html"}',
    '~~~\n' + body + '\n~~~',
    '> ' + body,
  ])
    expect(renderDeliveries(inert)).toBe(inert)
  const event = { widget: 'abc', id: 5, prompt: 'Save' }
  const parse = (data: unknown) => widgetEvent(data, event.widget, 1000, false)
  expect(parse({ ...event, widget: 'sibling' })).toBeNull()
  expect(parse({ widget: 'abc', height: Infinity })).toBeNull()
  expect(parse({ widget: 'abc', height: 5000 })).toEqual({ kind: 'size', height: 1200 })
  expect(parse({ ...event, prompt: ' '.repeat(502) })).toMatchObject({
    kind: 'reject',
    reason: { error: 'invalid' },
  })
  expect(parse({ ...event, prompt: 'a'.repeat(501) })).toMatchObject({
    kind: 'reject',
    reason: { error: 'too_long' },
  })
  expect(widgetEvent(event, 'abc', 970, false)).toMatchObject({
    kind: 'reject',
    reason: { error: 'throttled', retryAfterMs: 30 },
  })
  expect(widgetEvent(event, 'abc', 1000, true)).toMatchObject({
    kind: 'reject',
    reason: { error: 'throttled' },
  })
  expect(parse(event)).toEqual({ kind: 'proposal', request: { id: 5, prompt: 'Save' } })
})

test('assistant deliveries round-trip paths while Markdown examples and unsupported protocols stay inert', () => {
  const text = [
    "MEDIA:/tmp/user's chart (1).png",
    'MEDIA:C:\\my files\\result.md',
    'Other outputs: MEDIA:/tmp/one.csv, MEDIA:/tmp/two.wav!',
    'MEDIA:`/tmp/data set.txt`',
    'MEDIA:"/tmp/你好 [88%].png"',
  ].join('\n')
  const links = Array.from(renderDeliveries(text).matchAll(/\]\((#media:[^)]+)\)/g), link =>
    mediaPath(link[1]),
  )
  expect(links).toEqual([
    "/tmp/user's chart (1).png",
    'C:\\my files\\result.md',
    '/tmp/one.csv',
    '/tmp/two.wav',
    '/tmp/data set.txt',
    '/tmp/你好 [88%].png',
  ])
  const untouched = [
    '`MEDIA:/tmp/sample.md`',
    '~~~',
    'MEDIA:/tmp/code.html',
    '~~~',
    '> MEDIA:/tmp/quoted.zip',
    'MEDIA:javascript:alert(0)',
    'MEDIA:unfinished',
  ].join('\n')
  expect(renderDeliveries(untouched)).toBe(untouched)
  expect(mediaPath('#media:file%3A%2F%2F%2FC%3A%2Fmy%2520file.txt')).toBe('C:/my file.txt')
  expect(mediaPath('#media:javascript%3Aalert(0)')).toBeNull()
  expect(mediaPath('#media:%zz')).toBeNull()
})

const file = (index: number, at: number): Artifact => ({
  kind: 'file',
  source: 'host',
  message,
  value: '/tmp/' + index + '.md',
  identity: String(index),
  label: index + '.md',
  at,
})

test('arbitrary artifact page boundaries and duplicates recover the earliest delivery', async () => {
  await holds(
    fc.asyncProperty(
      fc.array(fc.array(fc.integer({ min: 0, max: 5 }), { maxLength: 8 }), { minLength: 1, maxLength: 15 }),
      async pages => {
        const flat = pages.flat()
        let at = flat.length
        let position = pages.length
        const items = await readOutputs(async before => {
          expect(before).toBe(position === pages.length ? null : parseId('MessageId', String(position)))
          position -= 1
          const page = pages[position] ?? []
          at -= page.length
          const first = new Map<number, Artifact>()
          page.forEach((id, index) => {
            if (!first.has(id)) first.set(id, file(id, at + index))
          })
          return {
            items: [...first.values()],
            before: position ? parseId('MessageId', String(position)) : null,
          }
        }, new AbortController().signal)
        expect(items.toReversed()).toEqual([...new Set(flat)].map(id => file(id, flat.indexOf(id))))
      },
    ),
    125,
  )
})

test('a bad history cursor or a cancellation cannot publish partial chat output', async () => {
  const signal = new AbortController()
  await expect(readOutputs(read, signal.signal)).rejects.toThrow('Repeated history cursor')
  signal.abort()
  await expect(readOutputs(read, signal.signal)).rejects.toThrow()
})

test('the same path on different machines never reads another machine’s file', () => {
  const local = row('local', 'a')
  const other = row('local', 'b')
  const remote = row('away', 'a')
  expect(distinct([local, other, remote])).toEqual([local, remote])
  expect(localPath(remote)).toBeNull()
  expect(localPath(local)).toBe(local.value)
  expect(localPath({ ...local, value: './report.txt', cwd: '/work' })).toBe('/work/./report.txt')
  expect(localPath({ ...local, value: '//server/share/test.png' })).toBeNull()
})

const read = async () => ({ items: [file(1, 2)], before: parseId('MessageId', 'loop') })

const row = (connection: string, profile: string): LibraryItem => ({
  ...file(1, 2),
  key: connection + profile,
  title: 'test',
  cwd: null,
  chat: sessionRef(owner(connection, profile), 'chat'),
})

test('versions remain in message order when older history arrives last or mounted cards repeat', () => {
  holds(
    fc.property(fc.array(fc.nat(4), { minLength: 1, maxLength: 30 }), ids => {
      const versions = ids.map((id, index) => {
        const source = documentSource(
          'html',
          '<html><title>Design</title>' + id + '<br>'.repeat(50) + '</html>',
        )
        if (!source) throw new Error('HTML missed')
        return { message: String(index), offset: 0, source }
      })
      const found = series(
        [...versions.toReversed(), ...versions],
        versions.map(v => v.message),
      )
      expect([...found.values()].map(group => group.map(source => source.content))).toEqual([
        [...new Set(versions.map(v => v.source.content))],
      ])
    }),
    80,
  )
})

test('short snippets and custom renderers stay inline, a generated script has a safe download name', () => {
  const code = 'def hello():\n' + '    print(1)\n'.repeat(48)
  expect(documentSource('python', 'print(1)')).toBeNull()
  expect(documentSource('html', '<span>short</span>')).toBeNull()
  for (const tag of ['mermaid', 'listing', 'diff', 'text', 'console'])
    expect(documentSource(tag, code)).toBeNull()
  const generated = documentSource('python', code)
  expect(generated?.title).toBe('hello')
  if (generated) {
    expect(fileName(generated)).toBe('hello.py')
    expect(fileName({ ...generated, title: '../../file.exe' })).toBe('file.exe.py')
  }
})

const connected = (
  respond: (method: string, params: unknown) => unknown,
  connection = 'away',
  disconnect?: AbortSignal,
) => {
  let deliver: (text: string) => void
  const transport: Transport = {
    listen: (next, close) => {
      disconnect?.addEventListener('abort', () => close('lost gateway'))
      deliver = next
    },
    close: () => {},
    send: text => {
      const { id, method, params } = JSON.parse(text) as { id: number; method: string; params: unknown }
      const result =
        method === 'hello'
          ? { profile: 'a', home: '/home/a', pid: 1, protocol: 1, epoch: 'test', server_version: 'dev' }
          : respond(method, params)
      void Promise.resolve(result).then(value =>
        deliver(JSON.stringify({ jsonrpc: '2.0', id, result: value })),
      )
    },
  }
  return createBackends(async () => ({ profile: 'a', connection, transport }), '0')
}

test('draft routine counts use the selected profile without activating a dormant peer', async () => {
  const requests: unknown[] = []
  const backends = await connected((method, params) => {
    requests.push([method, params])
    return { live: [], options: [], jobs: [] }
  })
  const library = createLibrary({
    ...backends,
    client: (profile?: string | null) => {
      if (profile === 'work') throw new Error('Secondary profile started')
      return backends.client(profile)
    },
  })
  const peer = library.routines('work')
  const own = library.routines('a')
  await peer.load('work')
  expect(own.state.get().status).toBe('idle')
  expect(peer.state.get().status).toBe('ready')
  await own.load('a')
  expect(library.routines('work')).toBe(peer)
  expect(backends.attached('work').get()).toBe(false)
  expect(requests).toEqual([
    ['cron.profile', { name: 'work' }],
    ['cron.list', {}],
  ])
})

test('a guest on a local connection stays on its listed terminal for every preview', async () => {
  const requests: unknown[] = []
  const backends = await connected((method, params) => {
    requests.push({ method, params })
    return { mime: 'text/plain', data: btoa('guest') }
  }, 'local')
  const local = row('local', 'a')
  const guest = { ...local, source: { token: 'first' } }
  expect(localPath(guest)).toBeNull()
  expect(served(guest)).toBe(true)
  expect(localPath({ ...local, source: 'profile' })).toBeNull()
  expect(localPath({ ...local, source: null })).toBeNull()
  expect(distinct([guest, local])).toEqual([guest, local])
  await readRemote(backends, guest, true)
  expect(requests).toEqual([
    {
      method: 'sessions.read_artifact',
      params: { session: 'chat', message, identity: '1', source: guest.source, thumbnail: true },
    },
  ])
})

test('remote previews ask only the owning machine for that exact delivery', async () => {
  const requests: unknown[] = []
  const backends = await connected((method, params) => {
    requests.push({ method, params })
    return { mime: 'text/markdown', data: btoa('## Title') }
  })
  for (const wrong of [row('local', 'a'), row('other', 'a')])
    await expect(readRemote(backends, wrong)).rejects.toThrow('another machine')
  const found = await readRemote(backends, row('away', 'a'))
  expect(requests).toEqual([
    { method: 'sessions.read_artifact', params: { session: 'chat', message, identity: '1', source: 'host' } },
  ])
  expect(remotePreview(found)).toEqual({ kind: 'text', text: '## Title', markdown: true, truncated: false })
  expect(remotePreview({ mime: 'text/html', data: btoa('<script>hello</script>') })).toMatchObject({
    kind: 'text',
    markdown: false,
  })
  expect(remotePreview({ mime: 'application/zip', data: 'AAAA' })).toEqual({ kind: 'binary' })
  expect(remotePreview({ mime: 'audio/wav', data: 'AAAA' })).toEqual({
    kind: 'audio',
    src: 'data:audio/wav;base64,AAAA',
  })
})

test('failed refresh keeps the last complete chat and a slow older response cannot revive it', async () => {
  let turn = 1
  const pending = Promise.withResolvers<unknown>()
  const requested = Promise.withResolvers<void>()
  const backends = await connected(method => {
    if (method === 'sessions.query')
      return {
        rows: [{ session: sessionAt(turn, turn), match: null, live: false }],
        used: 'none',
        took_ms: 1,
        next: null,
      }
    if (method !== 'sessions.artifacts') throw new Error(method)
    if (turn === 2) return { items: null }
    if (turn === 3) {
      requested.resolve()
      return pending.promise
    }
    return { items: [file(turn, turn)], before: null }
  })
  const library = createLibrary(backends)
  const refresh = () => library.refresh(['a'], () => turn)
  await refresh()
  expect(library.state.get().rows.map(entry => entry.identity)).toEqual(['1'])
  turn = 2
  await refresh()
  expect(library.state.get().errors).toHaveLength(1)
  expect(library.state.get().rows.map(entry => entry.identity)).toEqual(['1'])
  turn = 3
  const stale = refresh()
  await requested.promise
  turn = 4
  await refresh()
  pending.resolve({ items: [file(3, 3)], before: null })
  await stale
  expect(library.state.get().errors).toHaveLength(0)
  expect(library.state.get().rows.map(entry => entry.identity)).toEqual(['4'])
  await library.refresh([], () => turn)
  expect(library.state.get().rows).toHaveLength(0)
})

test('a page, web photo or inline image keeps one newest owner across machines', () => {
  for (const [identity, value] of [
    ['https://example.org/page', 'https://example.org/page'],
    ['https://example.org/pic.png', 'https://example.org/pic.png'],
    ['data:0001', 'data:image/png;base64,AAAA'],
  ] as const) {
    const kind = value.endsWith('/page') ? 'link' : 'image'
    const photo = (connection: string, at: number): LibraryItem => ({
      ...row(connection, 'a'),
      identity,
      value,
      at,
      kind,
      source: null,
    })
    const recent = photo('away', 8)
    const old = photo('local', 2)
    expect(distinct([recent, old])).toEqual([recent])
    expect(served(recent)).toBe(false)
    expect(localPath(old)).toBeNull()
  }
})

const chart = (cwd: string): LibraryItem => ({
  ...row('local', 'a'),
  cwd,
  value: './chart.png',
  identity: './chart.png',
  kind: 'image',
})

test('identical relative image names in two folders and in two terminals remain separate', () => {
  const first = chart('/work')
  const second = chart('/another')
  const guest = { ...first, source: { token: 'guest' } }
  const other = { ...guest, chat: sessionRef(guest.chat.owner, 'chat2') }
  expect(distinct([first, second, guest, other, chart('/work')])).toEqual([first, second, guest, other])
})

test('a photo holds its listed source for thumbnails, full previews and interrupted reads', async () => {
  const requests: unknown[] = []
  const pending = Promise.withResolvers<void>()
  const entered = Promise.withResolvers<void>()
  const backends = await connected((_, params) => {
    requests.push(params)
    if (requests.length === 3) {
      entered.resolve()
      return pending.promise
    }
    return { mime: 'image/png', data: 'AAAA' }
  })
  const photo = { ...row('away', 'a'), kind: 'image' as const, value: '/work/chart.png' }
  await readRemote(backends, photo, true)
  await readRemote(backends, { ...photo, source: 'profile' })
  const interrupted = readRemote(backends, photo)
  await entered.promise
  const client = await backends.client()
  client.detach('lost photo gateway')
  await expect(interrupted).rejects.toThrow('lost photo gateway')
  pending.resolve()
  await expect(readRemote(backends, photo)).rejects.toThrow('not connected')
  const query = { session: 'chat', message, identity: '1', source: 'host' }
  expect(requests).toEqual([{ ...query, thumbnail: true }, { ...query, source: 'profile' }, query])
})

test('refresh rechecks the terminal for a host delivery even when history stayed unchanged', async () => {
  const session = sessionAt(1, 1)
  const photo = { ...file(1, 1), value: '/work/pic.png', kind: 'image' as const }
  let current: Artifact = photo
  const backends = await connected(method => {
    if (method === 'sessions.query')
      return { rows: [{ session, match: null, live: false }], used: 'none', took_ms: 1, next: null }
    if (method === 'sessions.artifacts') return { items: [current], before: null }
    throw new Error(method)
  }, 'local')
  const library = createLibrary(backends)
  const refresh = async () => {
    await library.refresh(['a'], () => 0)
    const first = library.state.get().rows[0]
    if (!first) throw new Error('missing photo')
    return first
  }
  expect(localPath(await refresh())).toBe('/work/pic.png')
  current = { ...photo, source: { token: 'attached' } }
  const guest = await refresh()
  expect(localPath(guest)).toBeNull()
  expect(guest.source).toEqual(current.source)
  current = { ...photo, source: { token: 'unavailable' } }
  expect((await refresh()).source).toEqual(current.source)
})

test('a preview selection never moves to the same name in another folder, terminal or message', async () => {
  let session = { ...sessionAt(1, 1), cwd: '/one' }
  let item: Artifact = { ...file(1, 1), identity: './brief.md', value: './brief.md' }
  const backends = await connected(method => {
    if (method === 'sessions.query')
      return { rows: [{ session, match: null, live: false }], used: 'none', took_ms: 1, next: null }
    if (method === 'sessions.artifacts') return { items: [item], before: null }
    throw new Error(method)
  }, 'local')
  const library = createLibrary(backends)
  const selected = async () => {
    await library.refresh(['a'], () => 0)
    const first = library.state.get().rows[0]
    if (!first) throw new Error('Missing output')
    return first.key
  }
  const key = await selected()
  expect(await selected()).toBe(key)
  session = { ...session, cwd: '/two' }
  const moved = await selected()
  item = { ...item, source: { token: 'one' } }
  const firstGuest = await selected()
  item = { ...item, source: { token: 'two' } }
  const otherGuest = await selected()
  const next = parseId('MessageId', 'next')
  if (!next) throw new Error('Missing message')
  item = { ...item, message: next }
  expect(new Set([key, moved, firstGuest, otherGuest, await selected()]).size).toBe(5)
})

test('a failed recheck keeps labels but revokes host reads until a successful retry', async () => {
  let fail = ''
  const session = sessionAt(1, 1)
  const backends = await connected(method => {
    if (method === fail) return null
    if (method === 'sessions.query')
      return { rows: [{ session, match: null, live: false }], used: 'none', took_ms: 1, next: null }
    if (method === 'sessions.artifacts') return { items: [file(1, 1)], before: null }
    throw new Error(method)
  }, 'local')
  const library = createLibrary(backends)
  const refresh = async (failure = '') => {
    fail = failure
    await library.refresh(['a'], () => 0)
    const first = library.state.get().rows[0]
    if (!first) throw new Error('Missing output')
    expect(first.label).toBe('1.md')
    return first
  }
  expect(localPath(await refresh())).toBe('/tmp/1.md')
  for (const method of ['sessions.query', 'sessions.artifacts']) {
    const unavailable = await refresh(method)
    expect(available(unavailable, backends)).toBe(false)
    expect(localPath(unavailable)).toBeNull()
    expect(localPath(await refresh())).toBe('/tmp/1.md')
  }
})

test('a delayed peer refresh cannot take over the same session and filename on another profile', async () => {
  const session = sessionAt(1, 1)
  const item = { ...file(1, 1), source: 'profile' }
  const pending = Promise.withResolvers<unknown>()
  const requested = Promise.withResolvers<void>()
  const backends = await connected((method, params) => {
    const peer =
      typeof params === 'object' && params !== null && 'profile' in params && params.profile === 'work'
    if (method === 'sessions.query')
      return { rows: [{ session, match: null, live: false }], used: 'none', took_ms: 1, next: null }
    if (method === 'sessions.artifacts') {
      if (!peer) return { items: [item], before: null }
      requested.resolve()
      return pending.promise
    }
    if (method === 'sessions.read_artifact') return { mime: 'text/plain', data: btoa(peer ? 'work' : 'a') }
    throw new Error(method)
  }, 'local')
  const library = createLibrary(backends)
  const changing = library.refresh(['work'], () => 1)
  await requested.promise
  await library.refresh(['a'], () => 2)
  pending.resolve({ items: [item], before: null })
  await changing
  const preview = async () => {
    const rows = library.state.get().rows
    expect(rows).toHaveLength(1)
    const output = rows[0]
    if (!output) throw new Error('Missing output')
    return {
      key: output.key,
      profile: output.chat.owner.profile,
      bytes: atob((await readRemote(backends, output)).data),
    }
  }
  const own = await preview()
  expect(own).toMatchObject({ profile: 'a', bytes: 'a' })
  await library.refresh(['work'], () => 3)
  const peer = await preview()
  expect(peer).toMatchObject({ profile: 'work', bytes: 'work' })
  expect(peer.key).not.toBe(own.key)
  expect(backends.attached('work').get()).toBe(false)
})

test('Library inspects a dormant profile through the serving gateway and keeps its owner for previews', async () => {
  const lost = new AbortController()
  const dials: string[] = []
  const requests: unknown[] = []
  const session = sessionAt(1, 1)
  const item = { ...file(1, 1), source: 'profile' }
  const backends = await connected(
    (method, params) => {
      requests.push(params)
      if (method === 'sessions.query')
        return { rows: [{ session, match: null, live: false }], used: 'none', took_ms: 1, next: null }
      if (method === 'sessions.artifacts') return { items: [item], before: null }
      if (method === 'sessions.read_artifact') return { mime: 'text/plain', data: btoa('peer') }
      throw new Error(method)
    },
    'local',
    lost.signal,
  )
  const monitored = {
    ...backends,
    client: (profile?: string | null) => {
      dials.push(profile ?? backends.home())
      if (profile === 'work') throw new Error('Secondary profile started')
      return backends.client(profile)
    },
  }
  const library = createLibrary(monitored)
  await library.refresh(['work'], () => 1)
  expect(library.state.get().errors).toEqual([])
  const output = library.state.get().rows[0]
  if (!output) throw new Error('Missing profile output')
  expect(output.chat.owner).toEqual(owner('local', 'work'))
  expect(available(output, monitored)).toBe(true)
  await readRemote(monitored, output, true)
  expect(requests).toEqual([
    { profile: 'work', limit: 30 },
    { profile: 'work', session: session.id, before: null, limit: 100 },
    { profile: 'work', session: session.id, message, identity: '1', source: 'profile', thumbnail: true },
  ])
  expect(dials).toEqual(['a', 'a', 'a'])
  expect(backends.attached('work').get()).toBe(false)
  lost.abort()
  expect(available(output, monitored)).toBe(false)
})

test('a passive local preview checks the listed host again at the serving gateway', async () => {
  const active = row('local', 'work')
  const item = { ...active, reader: 'a' }
  const calls: unknown[] = []
  const backends = await connected((method, params) => {
    calls.push({ method, params })
    return { mime: 'text/plain', data: btoa('work') }
  }, 'local')
  expect(localPath(item)).toBeNull()
  expect(localPath(active)).toBe(active.value)
  expect(served(item)).toBe(true)
  await readRemote(backends, item, true)
  expect(calls).toEqual([
    {
      method: 'sessions.read_artifact',
      params: { profile: 'work', session: 'chat', message, identity: '1', source: 'host', thumbnail: true },
    },
  ])
})

test('refocusing a stale Library checks the current source once and leaves an in-flight check alone', async () => {
  let checks = 0
  let now = 123
  const pending = Promise.withResolvers<unknown>()
  const checking = Promise.withResolvers<void>()
  const backends = await connected(method => {
    if (method === 'sessions.query')
      return {
        rows: [{ session: sessionAt(1, 1), match: null, live: false }],
        used: 'none',
        took_ms: 1,
        next: null,
      }
    if (method !== 'sessions.artifacts') throw new Error(method)
    checks++
    if (checks !== 2 || now <= 30_123) return { items: [file(1, 1)], before: null }
    checking.resolve()
    return pending.promise
  }, 'local')
  const library = createLibrary(backends)
  const clock = () => now
  const focus = () => library.refresh(['a'], clock, 'focus')
  await library.refresh(['a'], clock)
  now += 30_000
  await focus()
  expect(checks).toBe(1)
  now++
  const update = focus()
  await checking.promise
  await focus()
  expect(checks).toBe(2)
  pending.resolve({ items: [{ ...file(1, 1), source: { token: 'guest' } }], before: null })
  await update
  expect(library.state.get().rows[0]?.source).toEqual({ token: 'guest' })
  expect(library.state.get().updated).toBe(now)
})

test('video speed synchronizes with an existing device setting and discards invalid rates', () => {
  const storage = sharedStorage()
  const key = 'hermes.desktop.videoPlaybackSpeed'
  storage.data.set(key, '1.75')
  const main = createVideoPlayback(storage.view('main'))
  const second = createVideoPlayback(storage.view('second'))
  expect(main.speed.get()).toBe(1.75)
  for (const rate of [NaN, Infinity, 0.24, -1, 4.1]) main.setSpeed(rate)
  expect(storage.data.get(key)).toBe('1.75')
  main.setSpeed(0.25)
  storage.deliver('second', false)
  expect(second.speed.get()).toBe(0.25)
  second.setSpeed(4)
  storage.deliver('main', false)
  expect(main.speed.get()).toBe(4)
  main.setSpeed(1)
  expect(storage.data.has(key)).toBe(false)
  storage.view('legacy').set(key, 'invalid')
  storage.deliver('main', false)
  expect(main.speed.get()).toBe(1)
})

test('positions expire by recency and cannot cross chats, delivery sources or windows', () => {
  const storage = sharedStorage()
  const playback = createVideoPlayback(storage.view('main'))
  const local = row('local', 'home')
  const clip = clipKey(local)
  playback.remember(clip, 12, false)
  expect(playback.recall(clip)).toEqual({ time: 12, paused: false })
  for (const other of [
    row('local', 'work'),
    row('remote', 'home'),
    { ...local, chat: sessionRef(local.chat.owner, 'other') },
    { ...local, source: { token: 'other' } },
    { ...local, cwd: '/elsewhere' },
    { ...local, identity: 'another/file.webm' },
  ])
    expect(playback.recall(clipKey(other))).toBeUndefined()
  expect(createVideoPlayback(storage.view('other')).recall(clip)).toBeUndefined()
  for (let i = 0; i < 23; i++) playback.remember(String(i), 1, true)
  playback.remember(clip, 15, true)
  playback.remember('next', 2, false)
  expect(playback.recall('0')).toBeUndefined()
  expect(playback.recall(clip)).toEqual({ time: 15, paused: true })
  playback.remember(clip, 0, true)
  expect(playback.recall(clip)).toBeUndefined()
  expect(storage.data.size).toBe(0)
})

test('modal zoom keeps the pinched point under the moving midpoint even at scale limits', () => {
  const pixel = fc.integer({ min: -2000, max: 2000 })
  const point = fc.record({ x: pixel, y: pixel })
  holds(
    fc.property(
      point,
      point,
      point,
      fc.integer({ min: 25, max: 800 }),
      fc.nat(2000),
      (origin, from, to, initial, next) => {
        const view = { ...origin, scale: initial / 100 }
        const moved = moveImage(view, next / 100, from, to)
        expect(moved.scale).toBe(Math.max(0.25, Math.min(8, next / 100)))
        for (const axis of ['x', 'y'] as const) {
          const position = (from[axis] - origin[axis]) / view.scale
          expect(position * moved.scale + moved[axis]).toBeCloseTo(to[axis], 7)
        }
      },
    ),
    1000,
  )
})

const listedChat = (session = sessionAt(1, 1)) => ({
  rows: [{ session, match: null, live: false }],
  used: 'none',
  took_ms: 1,
  next: null,
})

test('retiring a dormant owner revokes its previews and cached outputs before a same-name replacement', async () => {
  let who = 'previous'
  const reads: string[] = []
  const backends = await connected(method => {
    if (method === 'sessions.query') return listedChat()
    if (method === 'sessions.artifacts')
      return { items: [{ ...file(1, 1), source: 'profile', label: who }], before: null }
    if (method === 'sessions.read_artifact') {
      reads.push(who)
      return { mime: 'text/plain', data: btoa(who) }
    }
    throw new Error(method)
  })
  const library = createLibrary(backends)
  const refresh = () => library.refresh(['work'], () => 1)
  await refresh()
  const old = library.state.get().rows[0]
  if (!old) throw new Error('Missing original output')
  const jobs = library.routines('work')
  expect(atob((await readRemote(backends, old)).data)).toBe('previous')
  backends.retire('work')
  who = 'replacement'
  expect(available(old, backends)).toBe(false)
  expect(library.state.get().rows).toEqual([])
  expect(library.routines('work')).not.toBe(jobs)
  await expect(readRemote(backends, old)).rejects.toThrow()
  await refresh()
  const next = library.state.get().rows[0]
  if (!next) throw new Error('Missing replacement output')
  expect(next.label).toBe('replacement')
  expect(next.key).not.toBe(old.key)
  expect(atob((await readRemote(backends, next)).data)).toBe('replacement')
  expect(reads).toEqual(['previous', 'replacement'])
  expect(backends.attached('work').get()).toBe(false)
})

test('a late page from a retired owner cannot load another page from the replacement', async () => {
  let calls = 0
  const started = Promise.withResolvers<void>()
  const pending = Promise.withResolvers<unknown>()
  const backends = await connected(method => {
    if (method === 'sessions.query') return listedChat()
    if (method !== 'sessions.artifacts') throw new Error(method)
    if (++calls === 1) {
      started.resolve()
      return pending.promise
    }
    return { items: [file(2, 2)], before: null }
  })
  const library = createLibrary(backends)
  const opening = library.refresh(['work'], () => 1)
  await started.promise
  backends.retire('work')
  pending.resolve({ items: [file(1, 1)], before: message })
  await opening
  expect(calls).toBe(1)
  expect(library.state.get().rows).toEqual([])
  expect(library.state.get().busy).toBe(false)
})

test('a passive preview cannot deliver bytes after its profile has been retired', async () => {
  const started = Promise.withResolvers<void>()
  const bytes = Promise.withResolvers<unknown>()
  const backends = await connected(method => {
    if (method === 'sessions.query') return listedChat()
    if (method === 'sessions.artifacts') return { items: [file(1, 1)], before: null }
    if (method !== 'sessions.read_artifact') throw new Error(method)
    started.resolve()
    return bytes.promise
  })
  const library = createLibrary(backends)
  await library.refresh(['work'], () => 1)
  const item = library.state.get().rows[0]
  if (!item) throw new Error('Missing output')
  const preview = readRemote(backends, item)
  await started.promise
  backends.retire('work')
  bytes.resolve({ mime: 'text/plain', data: btoa('no longer available') })
  await expect(preview).rejects.toThrow()
})
