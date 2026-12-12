import { expect, test } from 'bun:test'
import fc from 'fast-check'
import { newSessionId } from '@hermes/wire'
import { createBuffer } from '../../composer/buffer'
import { createDrafts } from '../../composer/drafts'
import { outgoing } from '../../composer/draft'
import { memoryKeyValue } from '../../core/kv'
import { createFileDrag, relativePath } from '../../workspace/file-refs'
import { createFilePreferences } from '../../workspace/project'
import { holds } from './support/holds'

test('the ignored file preference survives relaunch for one root and preserves changes in other windows', () => {
  const kv = memoryKeyValue()
  const key = 'hermes.desktop.files.showIgnored'
  kv.set(key, '["C:/Repo/", "/Users/Dev/Work", "//share/TEAM/"]')
  const first = createFilePreferences(kv)
  const second = createFilePreferences(kv)
  expect(first.roots.get().has('c:/repo')).toBe(true)
  expect(first.roots.get().has('/users/dev/work')).toBe(false)
  expect(first.roots.get().has('//share/team')).toBe(true)
  first.set('c:\\Repo', false)
  second.set('/other/', true)
  expect([...createFilePreferences(kv).roots.get()]).toEqual(['/Users/Dev/Work', '//share/team', '/other'])
  const remote = createFilePreferences()
  remote.set('/other', true)
  expect(remote.roots.get().size).toBe(0)
  kv.set(key, '["unfinished"')
  expect(createFilePreferences(kv).roots.get().size).toBe(0)
})

const target = (profile: string, connection = 'local') => ({
  profile,
  route: { kind: 'session' as const, session: newSessionId(), owner: { connection, profile } },
  buffer: createBuffer(createDrafts(memoryKeyValue()), 'draft'),
})
const entry = { kind: 'file' as const, path: '/work/docs/my #1.md', name: 'my #1.md' }
test('file references are profile scoped and can only come from an active local drag', () => {
  const source = target('home')
  const sibling = target('home')
  const foreign = target('other')
  const remote = target('home', 'elsewhere')
  const drag = createFileDrag(true)
  const start = () => drag.begin(source, '/work', entry) ?? ''
  const full = outgoing(source.buffer.state.get().draft)
  expect(createFileDrag(false).begin(source, '/work', entry)).toBeNull()
  expect(drag.begin(remote, '/work', entry)).toBeNull()
  expect(drag.take(start(), remote)).toBe(false)
  expect(drag.take(start(), foreign)).toBe(false)
  expect(drag.takePath(start(), foreign.profile)).toBeNull()
  const token = start()
  expect(drag.takePath(token, source.profile)).toBe(entry.path)
  expect(drag.take(token, source)).toBe(false)
  const stale = start()
  drag.clear()
  expect(drag.take(stale, source)).toBe(false)
  const old = start()
  const current = start()
  expect(drag.take(old, source)).toBe(false)
  expect(drag.take(entry.path, source)).toBe(false)
  expect(outgoing(source.buffer.state.get().draft)).toEqual(full)
  expect(drag.take(current, sibling)).toBe(true)
  expect(drag.take(current, sibling)).toBe(false)
  expect(outgoing(sibling.buffer.state.get().draft)).toEqual({
    text: '@file:`/work/docs/my #1.md` ',
    attachments: [],
  })
  expect(drag.take(start(), source)).toBe(true)
  expect(outgoing(source.buffer.state.get().draft)).toEqual({
    text: '@file:`docs/my #1.md` ',
    attachments: [],
  })
})

test('relative names respect directory boundaries and platform separators', () => {
  expect(relativePath('C:\\Repo\\', 'c:\\repo\\sub\\readme.md')).toBe('sub/readme.md')
  expect(relativePath('/project/', '/project/file\\name.md')).toBe('file\\name.md')
  expect(relativePath('/', '/note.txt')).toBe('note.txt')
  holds(
    fc.property(fc.stringMatching(/^[a-zA-Z0-9#? ._-]{1,48}$/), name => {
      expect(relativePath('/work', '/work/' + name)).toBe(name)
      expect(relativePath('/work', '/workspace/' + name)).toBe('/workspace/' + name)
    }),
    500,
  )
})
