import { parseProfileId } from '@hermes/desktop-ipc'
import { parseId } from '@hermes/wire'
import { expect, test } from 'bun:test'
import fc from 'fast-check'
import { refText } from '../../composer/at'
import { promptParts, referenceTarget, sessionReferences, sessionTarget } from '../../conversation/references'
import { holds } from './support/holds'

test('quoted file and folder references survive the composer, code markers and punctuation', () => {
  holds(
    fc.property(
      fc.array(
        fc.constantFrom('a', ' ', 'z', '[', ']', '?', '.', '!', ';', ',', '`', '"', "'", '#', '✓', '\\', '@'),
        { minLength: 1, maxLength: 18 },
      ),
      fc.boolean(),
      (chars, folder) => {
        const path = 'file' + chars.join('') + (folder ? '/' : '')
        const ref = folder ? 'folder' : 'file'
        const text = refText({ kind: 'path', ref, path, label: path })
        expect(promptParts('See ' + text + '!')).toEqual([
          { kind: 'text', text: 'See ' },
          { kind: 'reference', type: ref, value: path, label: path },
          { kind: 'text', text: '!' },
        ])
      },
    ),
    200,
  )
})

test('inline and fenced examples, mail addresses and absolute paths remain separate from prompt references', () => {
  const parts = promptParts(
    '/skill-one /usr/local/bin foo@session:bar `@staged` @diff @url:"https://www.example.org/a(b)" :tool[Compile]{name=build}\n```bash\ncat @file:secret\n```',
  )
  expect(parts.filter(part => part.kind === 'reference')).toEqual([
    { kind: 'reference', type: 'skill', value: '/skill-one', label: '/skill-one' },
    { kind: 'reference', type: 'diff', value: '@diff', label: '@diff' },
    { kind: 'reference', type: 'url', value: 'https://www.example.org/a(b)', label: 'example.org/a(b)' },
    { kind: 'reference', type: 'tool', value: 'build', label: 'Compile' },
  ])
  expect(parts.filter(part => part.kind === 'code')).toEqual([
    { kind: 'code', code: '@staged', language: null },
    { kind: 'code', code: 'cat @file:secret', language: 'bash' },
  ])
})

const text = (value: string) => ({ type: 'text', value })

test('session references preserve authored links and punctuation and ignore missing profile or session identities', () => {
  for (const value of ['', '@/id', '/id', 'me/', 'me/one/two', 'a b', 'a\\b', 'me/ x', './one'])
    expect(sessionTarget(value)).toBeNull()
  expect(referenceTarget('#session/%')).toBeNull()
  const target = referenceTarget('#session/me%2F01234567890123')
  expect(target?.profile).toBe(parseProfileId('me'))
  expect(target?.session ?? null).toBe(parseId('SessionId', '01234567890123'))
  expect(target?.fallback).toBe('01234567…')
  const link = { type: 'link', url: 'https://example.org', children: [text('@session:me/one')] }
  const code = { type: 'code', value: '@session:two' }
  const root = {
    type: 'paragraph',
    children: [
      text('mail@session:word /@session:skip @session:me/one, then @session:'),
      { type: 'inlineCode', value: 'two' },
      text('.'),
      link,
      code,
    ],
  }
  sessionReferences()(root)
  expect(root.children).toEqual([
    text('mail@session:word /@session:skip '),
    { type: 'link', url: '#session/me%2Fone', children: [text('one')] },
    text(', then '),
    { type: 'link', url: '#session/two', children: [text('two')] },
    text('.'),
    link,
    code,
  ])
})
