import { expect, test } from 'bun:test'
import fc from 'fast-check'
import { emptyDraft, insertText, outgoing } from '../../composer/draft'
import { appendSelection } from '../../workspace/selection'
import { terminalIntent } from '../../workspace/terminal-input'
import { holds } from './support/holds'

const keydown = (key: string) => ({
  type: 'keydown',
  key,
  altKey: false,
  ctrlKey: true,
  metaKey: false,
  shiftKey: false,
  isComposing: false,
})
test('unselected shell control letters pass through, including interrupt, clear screen and quoted input', () => {
  for (const key of 'abcdefghijklmnopqrstuvwxyz')
    for (const platform of ['linux', 'win32', 'darwin'] as const)
      expect(terminalIntent(keydown(key), false, platform)).toBeNull()
  expect(terminalIntent(keydown('c'), true, 'linux')).toBe('copy')
  expect(terminalIntent(keydown('l'), true, 'linux')).toBe('composer')
  expect(terminalIntent({ ...keydown('V'), shiftKey: true }, false, 'win32')).toBe('paste')
  expect(terminalIntent({ ...keydown('v'), ctrlKey: false, metaKey: true }, false, 'darwin')).toBe('paste')
  holds(
    fc.property(
      fc.constantFrom('linux', 'win32', 'darwin'),
      fc.constantFrom('C', 'l', 'L', 'v', 'V', 'c'),
      fc.boolean(),
      fc.boolean(),
      fc.boolean(),
      (platform, key, selected, shiftKey, metaKey) => {
        const event = { ...keydown(key), shiftKey, metaKey, ctrlKey: !metaKey }
        for (const interrupted of [
          { altKey: true },
          { isComposing: true },
          { type: 'keyup' },
          { metaKey: true, ctrlKey: true },
        ])
          expect(terminalIntent({ ...event, ...interrupted }, selected, platform)).toBeNull()
        if (!selected) expect(terminalIntent(event, false, platform)).not.toBe('copy')
      },
    ),
    500,
  )
})

test('selected terminal and preview text is removable, in place, never a replacement or an attachment', () => {
  holds(
    fc.property(fc.string(), fc.string(), fc.string(), (before, first, second) => {
      const draft = insertText(emptyDraft, 0, before)
      const updated = appendSelection(appendSelection(draft, first, 'Terminal'), second, 'File')
      let text = before
      for (const value of [first, second])
        if (value.trim()) text += (/\S$/.test(text) ? ' ' : '') + value + ' '
      expect(outgoing(updated)).toEqual({ text, attachments: [] })
      expect(updated.segments.filter(s => s.kind === 'chip')).toHaveLength(
        [first, second].filter(x => x.trim()).length,
      )
      expect(outgoing(draft).text).toBe(before)
      expect(appendSelection(updated, ' \n\t', 'Terminal')).toBe(updated)
    }),
    500,
  )
})
