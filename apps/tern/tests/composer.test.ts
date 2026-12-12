import { expect, test } from 'bun:test'
import { History } from '@hermes/terminal-model/history'
import type { Key } from '@stencil-hq/tern'
import { Composer } from '../src/draft/composer'

function key(name: string): Key {
  return { name, ctrl: false, alt: false, shift: false, meta: false }
}

test('native edits, UTF-16 selection, stale events, undo and prompt history', () => {
  const history = new History(null)
  const editor = new Composer(history)
  editor.set('Hi 🦜')
  const select = {
    ev: 'edit',
    sf: 'hermes',
    id: 'editor',
    from: 3,
    to: 3,
    cursor: 3,
    len: 5,
    text: '',
    raw: { anchor: 5 },
  } as const
  editor.edit(select)
  expect(editor.selection).toEqual([3, 5])
  editor.insert('reader')
  expect(editor.text).toBe('Hi reader')
  editor.edit({ ...select, text: 'stale' })
  expect(editor.text).toBe('Hi reader')
  editor.undo()
  expect(editor.text).toBe('Hi 🦜')
  editor.key(key('end'))
  editor.key(key('backspace'))
  expect(editor.text).toBe('Hi ')
  editor.take()
  editor.set('unfinished')
  editor.key(key('up'))
  expect(editor.text).toBe('Hi ')
  editor.key(key('down'))
  expect(editor.text).toBe('unfinished')
})

test('list continuation remains one undoable change and Enter sends', () => {
  const editor = new Composer()
  editor.set('- [x] **read**')
  editor.key({ ...key('enter'), shift: true })
  expect(editor.text).toBe('- [x] **read**\n- [ ] ')
  editor.undo()
  expect(editor.text).toBe('- [x] **read**')
  expect(editor.key(key('enter'))).toBe('submit')
})
