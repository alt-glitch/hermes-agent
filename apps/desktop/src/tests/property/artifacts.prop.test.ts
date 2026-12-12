import { documentSource, fileName, series } from '../../artifacts/documents'
import { expect, test } from 'bun:test'
import { parseId, type Artifact, type Transport } from '@hermes/wire'
import fc from 'fast-check'
import { createLibrary, distinct, localPath, readOutputs, type LibraryItem } from '../../artifacts/library'
import { readRemote, remotePreview } from '../../artifacts/remote'
import { createBackends } from '../../app/backends'
import { owner, sessionRef } from '../../core/ids'
import { sessionAt } from './support/server-model'
import { holds } from './support/holds'

const message = parseId('MessageId', 'test')
if (!message) throw new Error('Missing message id')

const file = (index: number, at: number): Artifact => ({
  kind: 'file',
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

const connected = (respond: (method: string, params: unknown) => unknown) => {
  let deliver: (text: string) => void
  const transport: Transport = {
    listen: next => {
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
  return createBackends(async () => ({ profile: 'a', connection: 'away', transport }), '0')
}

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
    { method: 'sessions.read_artifact', params: { session: 'chat', message, identity: '1' } },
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
