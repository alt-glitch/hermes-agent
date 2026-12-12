import { afterEach, expect, test } from 'bun:test'
import { mkdtempSync, rmSync, readFileSync, readdirSync, statSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { DEFAULT_PROFILE, parseProfileId, type ParamsOf } from '@hermes/desktop-ipc'
import { groupJournal, groupEndpoint } from '../../main/group-journal.ts'

const tmp = process.env['DESKTOP_TEST_TMP'] ?? '/home/dev/workspaces/_refs/tmp/desktop-main'
const dirs: string[] = []
afterEach(() => {
  for (const dir of dirs.splice(0)) rmSync(dir, { recursive: true, force: true })
})
const setup = () => {
  const directory = mkdtempSync(join(tmp, 'groups-'))
  dirs.push(directory)
  const input = { target: { gateway: 'local', generation: 1 }, room: 'study', profile: DEFAULT_PROFILE }
  const write = (change?: ParamsOf<'group.pending'>['change'], endpoint = 'local') =>
    groupJournal(directory, 'null', { ...input, ...(change ? { change } : {}) }, () => endpoint)
  const file = () => join(directory, readdirSync(directory).find(name => name.endsWith('.json')) ?? 'missing')
  return { directory, input, write, file }
}
const post = { request: 'r1', text: 'Original note', attempts: 1, revision: 1, epoch: 1 }
const change = { expected: null, next: post }

test('concurrent group submissions elect one record, stale cleanup cannot remove a newer attempt', async () => {
  const { write, file } = setup()
  const race = await Promise.all([
    write(change),
    write({ ...change, next: { ...post, text: 'Another window' } }),
  ])
  expect(race.filter(item => item.applied)).toHaveLength(1)
  const first = race[0]?.current
  if (!first || !('post' in first)) throw new Error('Missing saved post')
  expect(race[1]?.current).toEqual(first)
  expect((await write()).current).toEqual(first)
  if (process.platform !== 'win32') expect(statSync(file()).mode & 0o777).toBe(0o600)
  const expected = first.version
  const retry = await write({ expected, next: { ...first.post, attempts: 2 } })
  expect(retry.applied).toBe(true)
  expect(retry.current?.version).not.toBe(expected)
  expect(await write({ expected, next: null })).toEqual({ ...retry, applied: false })
  expect((await write()).current).toEqual(retry.current)
})

test('group journal is private to the origin, machine, endpoint, profile and room; a stale lease cannot write', async () => {
  const { directory, input, write } = setup()
  await write(change)
  const profile = parseProfileId('work')
  if (!profile) throw new Error('invalid fixture')
  const read = async (args: ParamsOf<'group.pending'>, origin = 'null') =>
    (await groupJournal(directory, origin, args, () => 'local')).current
  expect(await read({ ...input, profile })).toBeNull()
  expect(await read({ ...input, room: 'other' })).toBeNull()
  expect(await read({ ...input, target: { ...input.target, gateway: 'other' } })).toBeNull()
  expect(await read(input, 'https://unrelated.test')).toBeNull()
  expect((await write(undefined, 'changed')).current).toBeNull()
  let calls = 0
  await expect(
    groupJournal(directory, 'null', { ...input, change }, () => (calls++ === 0 ? 'local' : 'changed')),
  ).rejects.toThrow('gateway')
  const target = {
    kind: 'remote',
    id: null,
    agentId: null,
    url: 'https://test.invalid/one',
    auth: 'token',
    token: 'old',
    headers: {},
  } as const
  expect(groupEndpoint(target)).toBe(groupEndpoint({ ...target, token: 'new' }))
  expect(groupEndpoint(target)).not.toBe(groupEndpoint({ ...target, url: 'https://test.invalid/two' }))
})

test('unreadable group submissions and unrelated prepared records survive attempts to send', async () => {
  const { write, file } = setup()
  await write(change)
  const path = file()
  const raw = readFileSync(path, 'utf8')
  for (const broken of ['{', raw.replace('"request": "r1"', '"request": null')]) {
    writeFileSync(path, broken)
    await expect(write(change)).rejects.toThrow('verified')
    expect(readFileSync(path, 'utf8')).toBe(broken)
  }
  writeFileSync(path, '{"other":{"data":"keep"}}')
  expect((await write(change)).applied).toBe(true)
  expect(JSON.parse(readFileSync(path, 'utf8'))).toMatchObject({ other: { data: 'keep' } })
})

test('pre-upgrade direct event IDs surface for review and are never converted into new posts', async () => {
  const { write, file } = setup()
  await write(change)
  const key = JSON.stringify(['canonical-group-send-v1', 'local', 'default', 'study'])
  const legacy = {
    binding: { connectionId: 'local', profile: 'default', roomId: 'study' },
    params: { room_id: 'study', event_id: 'e-1', payload: { text: 'Earlier', attachments: [{}] } },
  }
  writeFileSync(file(), JSON.stringify({ [key]: legacy }))
  const restored = await write(change)
  expect(restored.applied).toBe(false)
  expect(restored.current).toMatchObject({ previous: { text: 'Earlier', event: 'e-1', attachments: true } })
  const expected = restored.current?.version ?? null
  await expect(write({ expected, next: post })).rejects.toThrow('Review')
  expect(await write({ expected, next: null })).toEqual({ applied: true, current: null })
})
