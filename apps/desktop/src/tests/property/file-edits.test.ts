/** Save/rename ordering, external edits and stale paths from 7cc7fee504 and ec7340dd52. */
import { expect, test } from 'bun:test'
import { createEdits } from '../../workspace/edits'

const refused = async () => {
  throw new Error('locked')
}

const draft = { original: 'initial', text: 'my changes', state: 'editing' } as const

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
