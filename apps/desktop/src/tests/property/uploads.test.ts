import { expect, test } from 'bun:test'
import { decode } from '@hermes/wire'
import { createBuffer } from '../../composer/buffer'
import { emptyDraft, insertText } from '../../composer/draft'
import { createDrafts, draftStorageKey } from '../../composer/drafts'
import { UploadSourceLost } from '../../composer/uploads'
import { sharedStorage } from './support/shared-storage'

const first = decode('Attachment', { id: 'file1', name: 'notes.txt', mime: 'text/plain', size: 11 })
const next = decode('Attachment', { id: 'file2', name: 'report.txt', mime: 'text/plain', size: 20 })

test('a failed upload holds later files in order and retries once, even across tab promotion', async () => {
  const drafts = createDrafts(sharedStorage().view('window'))
  const buffer = createBuffer(drafts, 'fresh')
  const { uploads } = buffer
  let attempts = 0
  const done = Promise.withResolvers<void>()
  uploads.add(first.name, async () => {
    if (++attempts === 1) throw new Error('Offline')
    return () => buffer.files(files => [...files, first])
  })
  uploads.add(next.name, async () => () => {
    buffer.files(files => [...files, next])
    done.resolve()
  })
  await Promise.resolve()
  const blocked = uploads.state.get()[0]
  if (!blocked) throw new Error('Expected a retry')
  expect(blocked.error).toBe('Offline')
  expect(buffer.state.get().files).toEqual([])
  expect(buffer.clear).toThrow()
  buffer.moved('chat')
  uploads.retry(blocked)
  uploads.retry(blocked)
  await done.promise
  expect(attempts).toBe(2)
  expect(drafts.read('fresh')?.files).toBeUndefined()
  expect(drafts.read('chat')?.files).toEqual([first, next])
  expect(uploads.state.get()).toEqual([])
})

test('a lost screenshot holds the draft until removed and cannot capture another page on retry', async () => {
  const buffer = createBuffer(createDrafts(sharedStorage().view('window')), 'chat')
  let attempts = 0
  buffer.uploads.add('preview.png', async () => {
    attempts++
    throw new UploadSourceLost('Guest closed')
  })
  await Promise.resolve()
  const failed = buffer.uploads.state.get()[0]
  if (!failed) throw new Error('Expected a failed screenshot')
  expect(failed.error).toBe('Guest closed')
  expect(failed.retryable).toBe(false)
  buffer.uploads.retry(failed)
  expect(attempts).toBe(1)
  expect(buffer.clear).toThrow()
  buffer.uploads.remove(failed)
  expect(buffer.uploads.state.get()).toEqual([])
})

test('removing a stalled file lets the next one finish and ignores a late completion', async () => {
  const buffer = createBuffer(createDrafts(sharedStorage().view('window')), 'chat')
  const delayed = Promise.withResolvers<() => void>()
  const reads: AbortSignal[] = []
  buffer.uploads.add(first.name, signal => {
    reads.push(signal)
    return delayed.promise
  })
  buffer.uploads.add(next.name, async signal => {
    reads.push(signal)
    return () => buffer.files(files => [...files, next])
  })
  const held = buffer.uploads.state.get()[0]
  if (!held) throw new Error('Expected pending file')
  expect(() => buffer.clearFiles([])).toThrow()
  buffer.uploads.remove(held)
  await Promise.resolve()
  expect(reads.map(signal => signal.aborted)).toEqual([true, false])
  expect(buffer.state.get().files).toEqual([next])
  delayed.resolve(() => buffer.files(files => [...files, first]))
  await Promise.resolve()
  expect(buffer.state.get().files).toEqual([next])
})

test('a HUD clear cannot erase a late attachment or overwrite a newer draft before its storage event', () => {
  const storage = sharedStorage()
  const main = createBuffer(createDrafts(storage.view('main')), 'chat')
  const hud = createBuffer(createDrafts(storage.view('hud')), 'chat')
  const newer = insertText(emptyDraft, 0, 'Keep this draft')
  main.edit(newer)
  hud.files(() => [first])
  const sent = hud.state.get().files
  main.files(files => [...files, next])
  expect(() => hud.clearFiles(sent)).toThrow()
  expect(hud.state.get()).toEqual({ draft: newer, files: [first, next] })
  hud.clearFiles([first, next])
  expect(createBuffer(createDrafts(storage.view('reopen')), 'chat').state.get()).toEqual({
    draft: newer,
    files: [],
  })
})

const interruptedDraft = () => {
  const storage = sharedStorage()
  const kv = storage.view('main')
  let full = false
  const drafts = createDrafts({
    ...kv,
    set: (key, value) => {
      if (full) throw new Error('Quota exceeded')
      kv.set(key, value)
    },
  })
  const buffer = createBuffer(drafts, 'chat')
  const original = insertText(emptyDraft, 0, 'Original')
  const typed = insertText(original, 8, ' and more')
  buffer.edit(original)
  full = true
  buffer.edit(typed)
  return {
    storage,
    drafts,
    buffer,
    typed,
    original,
    recover: () => {
      full = false
    },
  }
}

test('a failed keystroke save stays visible through upload, recovery, storage and promotion', () => {
  const { drafts, buffer, typed, original, recover } = interruptedDraft()
  expect(buffer.unsaved.get()?.error).toBe('Quota exceeded')
  expect(drafts.read('chat')?.draft).toEqual(original)
  expect(() => buffer.files(() => [first])).toThrow('Quota exceeded')
  expect(() => buffer.clearFiles([])).toThrow('Quota exceeded')
  expect(() => buffer.moved('other')).toThrow('Quota exceeded')
  expect(() => buffer.restoreOnce('chat', 'request', original, [])).toThrow('Quota exceeded')
  expect(buffer.clear).toThrow('Quota exceeded')
  buffer.refresh(draftStorageKey('chat'))
  expect(buffer.state.get().draft).toEqual(typed)
  recover()
  buffer.files(() => [first])
  expect(buffer.unsaved.get()).toBeNull()
  expect(buffer.state.get()).toEqual({ draft: typed, files: [first] })
  buffer.moved('other')
  expect(drafts.read('other')).toMatchObject({ draft: typed, files: [first] })
})

test('a stale save confirmation cannot overwrite a newer peer draft or silently discard its files', () => {
  const { buffer, storage, typed, recover } = interruptedDraft()
  const peer = createDrafts(storage.view('other'))
  const theirs = insertText(emptyDraft, 0, 'Other')
  peer.write('chat', theirs, [first])
  recover()
  buffer.refresh(draftStorageKey('chat'))
  expect(() => buffer.files(() => [next])).toThrow()
  const conflict = buffer.unsaved.get()
  if (!conflict?.conflict) throw new Error('Expected an explicit conflict')
  expect(buffer.state.get().draft).toEqual(typed)
  peer.write('chat', theirs, [next])
  buffer.retrySave(conflict)
  expect(peer.read('chat')).toMatchObject({ draft: theirs, files: [next] })
  buffer.retrySave(conflict)
  expect(peer.read('chat')?.draft).toEqual(theirs)
  const confirmed = buffer.unsaved.get()
  if (!confirmed?.conflict) throw new Error('Expected the newer conflict')
  buffer.retrySave(confirmed)
  expect(buffer.unsaved.get()).toBeNull()
  expect(peer.read('chat')?.draft).toEqual(typed)
})
