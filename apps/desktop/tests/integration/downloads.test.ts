import { afterAll, expect, test } from 'bun:test'
import { mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { Downloads, suggestedName } from '../../main/downloads.ts'

const tmp = process.env['DESKTOP_TEST_TMP'] ?? tmpdir()
mkdirSync(tmp, { recursive: true })
const home = mkdtempSync(join(tmp, 'download-'))
afterAll(() => rmSync(home, { recursive: true, force: true }))
const item = { id: 'task', gateway: 'test', generation: 0, name: 'stream.bin', path: null }
const block = 1 << 20
const first = Buffer.alloc(block, 47)
const signal = new AbortController().signal

test('one window cannot inject download bytes into another window or replace a pending operation', async () => {
  const downloads = new Downloads()
  const target = join(home, 'delivered')
  const waiting = Promise.withResolvers<void>()
  const transfer = downloads.save(1, item, {
    home,
    signal,
    choose: async () => target,
    request: ({ id, offset }) => {
      const fake = { id, offset, size: 4, data: Buffer.from('fake').toString('base64') }
      downloads.receive(2, fake)
      downloads.receive(1, { ...fake, id: 'other' })
      waiting.resolve()
    },
  })
  await waiting.promise
  await expect(
    downloads.save(1, item, { home, signal, choose: async () => null, request: () => {} }),
  ).rejects.toThrow('in progress')
  downloads.receive(1, { id: item.id, offset: 0, size: 4, data: Buffer.from('real').toString('base64') })
  expect(await transfer).toBe(true)
  expect(readFileSync(target, 'utf8')).toBe('real')
})

test('cancel, bad data and source failure during a download preserve the chosen file and remove the staging file', async () => {
  const downloads = new Downloads()
  const target = join(home, 'existing')
  writeFileSync(target, 'keep')
  const before = readdirSync(home)
  for (const problem of ['generation', 'offline', 'truncated', 'changed', 'reordered', 'invalid']) {
    const gateway = new AbortController()
    const offsets: number[] = []
    await expect(
      downloads.save(3, item, {
        home,
        signal: gateway.signal,
        choose: async () => target,
        request: ({ id, offset }) => {
          offsets.push(offset)
          const size = block + 1
          if (!offset) return downloads.receive(3, { id, offset, size, data: first.toString('base64') })
          if (problem === 'generation') return gateway.abort()
          if (problem === 'offline') return downloads.receive(3, { id, error: 'Disconnected' })
          downloads.receive(3, {
            id,
            offset: problem === 'reordered' ? 0 : offset,
            size: problem === 'changed' ? size + 1 : size,
            data: problem === 'invalid' ? 'QQ==!' : problem === 'truncated' ? '' : 'QQ==',
          })
        },
      }),
    ).rejects.toThrow()
    expect(offsets).toEqual([0, block])
    expect(readFileSync(target, 'utf8')).toBe('keep')
    expect(readdirSync(home)).toEqual(before)
  }
})

test('a local export streams more than a preview, and a cancelled dialog never reads its source', async () => {
  const downloads = new Downloads()
  const target = join(home, 'large')
  const path = join(home, 'original.bin')
  const bytes = Buffer.alloc(17 * block + 3, 128)
  bytes.write('end', bytes.length - 3)
  const request = () => {
    throw new Error('unexpected gateway read for ' + path)
  }
  expect(
    await downloads.save(2, { ...item, path }, { home, signal, choose: async () => null, request }),
  ).toBe(false)
  writeFileSync(path, bytes)
  expect(
    await downloads.save(2, { ...item, path }, { home, signal, choose: async () => target, request }),
  ).toBe(true)
  expect(readFileSync(target).equals(bytes)).toBe(true)
  expect(suggestedName('../folder\\clip.mov')).toBe('clip.mov')
  for (const input of ['../..', '.', 'CON.exe', 'a\0b']) expect(suggestedName(input)).toBe('download')
})

test('two windows choosing one destination reserve it before requesting bytes', async () => {
  const downloads = new Downloads()
  const target = join(home, 'reserved')
  writeFileSync(target, 'keep')
  const waiting = Promise.withResolvers<void>()
  const choose = async () => target
  const transfer = downloads.save(1, item, { home, signal, choose, request: () => waiting.resolve() })
  await waiting.promise
  try {
    await expect(
      downloads.save(2, item, {
        home,
        signal,
        choose,
        request: () => {
          throw new Error('unexpected request for a reserved destination')
        },
      }),
    ).rejects.toThrow('in progress')
    expect(readFileSync(target, 'utf8')).toBe('keep')
  } finally {
    downloads.receive(1, { id: item.id, offset: 0, size: 4, data: Buffer.from('real').toString('base64') })
    await transfer
  }
  expect(readFileSync(target, 'utf8')).toBe('real')
})
