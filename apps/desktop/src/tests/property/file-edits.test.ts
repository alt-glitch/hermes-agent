/** Save/rename ordering, external edits and stale paths from 7cc7fee504 and ec7340dd52. */
import { expect, test } from 'bun:test'
import { createEdits, pendingEdits } from '../../workspace/edits'

const refused = async () => {
  throw new Error('locked')
}

const draft = { original: 'initial', text: 'my changes', state: 'editing' } as const

test('exit review keeps failed writes, pending saves and later typing in their original profile', async () => {
  const edits = createEdits()
  const key = edits.key('work', '/reports/notes.md')
  const current = () => pendingEdits(edits.drafts.get())
  edits.write(key, { ...draft, text: 'initial' })
  expect(current()).toEqual([])
  edits.write(key, draft)
  await expect(edits.save(key, refused)).rejects.toThrow('locked')
  expect(current()).toEqual([{ key, edit: draft, path: '/reports/notes.md', profile: 'work' }])
  const result = Promise.withResolvers<null>()
  const save = edits.save(key, () => result.promise)
  edits.change(key, 'initial')
  expect(current()[0]?.edit.state).toBe('saving')
  result.resolve(null)
  await save
  expect(current()[0]?.edit).toEqual({ original: 'my changes', text: 'initial', state: 'editing' })
  await edits.save(key, async () => null)
  expect(current()).toEqual([])
})

test('folder rename waits for a started save and carries newer typing to the new path', async () => {
  const edits = createEdits()
  const key = edits.key('work', '/notes/one.md')
  const other = edits.key('default', '/notes/one.md')
  const neighbor = edits.key('work', '/notes.backup/one.md')
  for (const entry of [key, other, neighbor]) edits.write(entry, draft)
  const writing = Promise.withResolvers<null>()
  const moving = Promise.withResolvers<void>()
  const renamed = Promise.withResolvers<void>()
  const calls: string[] = []
  const save = edits.save(key, current => {
    calls.push(current.text)
    return writing.promise
  })
  const move = edits.move('work', '/notes', '/guide', () => {
    calls.push('rename')
    moving.resolve()
    return renamed.promise
  })
  edits.change(key, 'newer')
  await Promise.resolve()
  expect(calls).toEqual(['my changes'])
  writing.resolve(null)
  await save
  await moving.promise
  expect(calls).toEqual(['my changes', 'rename'])
  const unexpected = async () => {
    calls.push('competing mutation')
    return null
  }
  await edits.save(key, unexpected)
  edits.change(key, 'newest')
  const moved = edits.key('work', '/guide/one.md')
  edits.write(moved, draft)
  expect(edits.drafts.get().has(moved)).toBe(false)
  renamed.resolve()
  expect(await move).toBe(true)
  edits.change(key, 'stale editor')
  await edits.save(key, unexpected)
  expect(calls).toEqual(['my changes', 'rename'])
  expect(edits.drafts.get().get(moved)).toEqual({ original: 'my changes', text: 'newest', state: 'editing' })
  expect(edits.drafts.get().has(key)).toBe(false)
  expect(edits.drafts.get().get(other)).toEqual(draft)
  expect(edits.drafts.get().get(neighbor)).toEqual(draft)
})

test('a failed move preserves the conflict and a destination draft or trash blocks it before disk access', async () => {
  const edits = createEdits()
  const key = edits.key('work', 'C:\\notes\\draft.txt')
  edits.write(key, draft)
  const read = Promise.withResolvers<string>()
  const save = edits.save(key, () => read.promise)
  edits.change(key, 'typed during conflict check')
  read.resolve('another writer')
  await save
  const current = edits.drafts.get().get(key)
  expect(current).toMatchObject({
    state: 'conflict',
    text: 'typed during conflict check',
    observed: 'another writer',
  })
  await expect(edits.move('work', 'C:\\notes', 'C:\\guide', refused)).rejects.toThrow('locked')
  expect(edits.drafts.get().get(key)).toBe(current)
  edits.write(edits.key('work', 'C:\\guide\\draft.txt'), draft)
  expect(await edits.move('work', 'C:\\notes', 'C:\\guide', refused)).toBe(false)
  expect(await edits.move('work', 'C:\\notes', null, refused)).toBe(false)
  expect(edits.drafts.get().get(key)).toBe(current)
})

test('only the moving editor and its own descendants may follow a rename in this window', () => {
  const edits = createEdits()
  const source = edits.key('work', '/notes')
  for (const key of [
    edits.key('work', '/notes/current.md'),
    edits.key('default', '/notes/peer.md'),
    edits.key('work', '/renamed/target.md'),
    edits.key('work', '/notes-two/neighbor.md'),
  ])
    edits.write(key, draft)
  expect(edits.paths(source)).toEqual(['/notes/peer.md', '/renamed/target.md', '/notes-two/neighbor.md'])
  expect(edits.paths()).toContain('/notes/current.md')
})
