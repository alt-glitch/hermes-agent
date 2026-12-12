import { type LinkPreview, type LinkRef, type Transport } from '@hermes/wire'
import { expect, test } from 'bun:test'
import fc from 'fast-check'
import { createBackends } from '../../app/backends'
import { createLinkCache, linkLabel, trackedLink } from '../../conversation/tracked-links'
import { holds } from './support/holds'

const pull = { provider: 'github', scope: 'team/repo', identifier: '72' } as const
const clock = () => 100
const issue = { provider: 'linear', scope: 'team', identifier: 'ABC-92' } as const

test('PR and issue routing strips untrusted subpaths, queries and comments but retains authored labels', () => {
  holds(
    fc.property(fc.string(), text => {
      const fragment = encodeURIComponent(text)
      const url = 'https://github.com/TEAM/Repo/pull/72/files?q=' + fragment + '#' + fragment
      expect(trackedLink(url)).toEqual(pull)
      expect(linkLabel(url, pull)).toBe('PR #72')
      expect(trackedLink('https://linear.app/Team/issue/abc-92/summary#' + fragment)).toEqual(issue)
    }),
    100,
  )
  for (const text of ['#72', 'PR #72', 'pull request #72', 'github.com/team/repo/pull/72'])
    expect(linkLabel(text, pull)).toBe('PR #72')
  for (const text of ['team/repo#72', 'other/repo#72', 'github.com/team/repo/pull/71', 'Authored title'])
    expect(linkLabel(text, pull)).toBeNull()
  expect(linkLabel('abc-92', issue)).toBe('ABC-92')
  for (const url of [
    'https://github.com/owner/project/pull/0',
    'https://github.com/owner/project/pull/098',
    'https://github.com/owner/project/pull/2147483648',
    'https://github.com/owner--team/project/pull/8',
    'https://github.com/owner/project/issues/2',
    'https://github.com:3456/a/b/pull/7',
    'https://www.github.com.example.org/a/b/pull/5',
    'https://user@linear.app/team/issue/ABC-2',
    'https://linear.app/team/issue/2-2',
    'https://linear.app/team/issue/A-0',
    'https://linear.app/team/issue/ABC-2/slug/extra',
  ])
    expect(trackedLink(url)).toBeNull()
})

const answer = (title: string): LinkPreview => ({
  title,
  state: 'open',
  excerpt: '',
  updated_at: '',
  person: '',
  private: false,
  base: '',
  head: '',
  additions: null,
  deletions: null,
  changed_files: null,
  state_name: '',
  color: '',
  priority: '',
  team: '',
  project: '',
  labels: {},
})

test('reference lookups share one flight, cap parallel reads and route through the tile owner', async () => {
  const requests: string[] = []
  const release = Promise.withResolvers<void>()
  const started = Promise.withResolvers<void>()
  const gateway = (connection: string) =>
    createBackends(async owner => {
      const profile = owner ?? 'primary'
      let deliver: (text: string) => void
      const transport: Transport = {
        listen: receive => {
          deliver = receive
        },
        close: () => {},
        send: text => {
          const { id, method, params } = JSON.parse(text) as { id: number; method: string; params: LinkRef }
          const send = (result: unknown) => deliver(JSON.stringify({ jsonrpc: '2.0', id, result }))
          if (method === 'hello') {
            send({ profile, home: '/profile', pid: 1, protocol: 1, epoch: 'test', server_version: 'dev' })
            return
          }
          const name = connection + '/' + profile + '/' + params.identifier
          requests.push(name)
          if (requests.length === 4) started.resolve()
          void release.promise.then(() => send(answer(name)))
        },
      }
      return { connection, profile, transport }
    }, '0')
  const [local, remote] = await Promise.all([gateway('local'), gateway('remote')])
  const cache = createLinkCache()
  const first = cache(local, 'primary', pull, clock)
  const copies = cache(local, 'primary', { ...pull }, clock)
  const reads = [
    first,
    copies,
    cache(remote, 'primary', pull, clock),
    cache(local, 'sibling', pull, clock),
    cache(remote, 'sibling', pull, clock),
    cache(local, 'primary', issue, clock),
  ]
  const done = reads.map(
    read =>
      new Promise<void>(resolve => {
        const unlisten = read.data.subscribe(() => {
          unlisten()
          resolve()
        })
        read.fetch(false)
      }),
  )
  await started.promise
  expect(requests.length).toBe(4)
  release.resolve()
  await Promise.all(done)
  copies.fetch(true)
  expect(requests.length).toBe(5)
  expect(reads.map(row => row.data.get()?.title)).toEqual([
    'local/primary/72',
    'local/primary/72',
    'remote/primary/72',
    'local/sibling/72',
    'remote/sibling/72',
    'local/primary/ABC-92',
  ])
})
