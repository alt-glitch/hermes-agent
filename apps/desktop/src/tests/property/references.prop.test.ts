import { parseProfileId } from '@hermes/desktop-ipc'
import { parseId } from '@hermes/wire'
import { expect, test } from 'bun:test'
import fc from 'fast-check'
import { atRows, enterFolder, refText } from '../../composer/at'
import { findTrigger } from '../../composer/trigger'
import {
  contextPaths,
  promptParts,
  referenceTarget,
  sessionReferences,
  sessionTarget,
} from '../../conversation/references'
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

const triggerAtEnd = (input: string) =>
  findTrigger({ segments: [{ kind: 'text', text: input }] }, input.length)
test('completion scopes typed prefixes, retains quoted folders on Tab and separates profiles from filenames', () => {
  for (const scope of ['file', 'folder'] as const) {
    const token = '@' + scope
    expect(triggerAtEnd(token)).toEqual({ kind: 'at', scope, query: '', from: 0, to: token.length })
    const path = 'Design notes/image data/'
    const unfinished = enterFolder(path, scope)
    expect(triggerAtEnd(unfinished + 'a')).toEqual({
      kind: 'at',
      scope,
      query: path + 'a',
      from: 0,
      to: unfinished.length + 1,
    })
  }
  expect(triggerAtEnd('send @file:`design notes.md`')).toBeNull()
  expect(triggerAtEnd('name@example.org')).toBeNull()
  const profile = {
    name: 'scout',
    description: 'Research',
    display_name: null,
    color: null,
    shape: null,
    avatar_revision: null,
    screen_auto_open: false,
    section: null,
    pinned: false,
    groups: [],
    revision: 0,
    active: false,
    path: '/profile',
    model: null,
  }
  expect(atRows(null, 'sc', ['scan.md'], [profile])).toEqual([
    { kind: 'handle', text: '@scout', description: 'Research' },
    { kind: 'path', ref: 'file', label: 'scan.md', path: 'scan.md' },
  ])
  expect(atRows('file', 'sc', ['scouts/', 'scan.md'], [profile])).toEqual([
    { kind: 'path', ref: 'file', label: 'scan.md', path: 'scan.md' },
  ])
  expect(atRows(null, 'he', [], [profile])).toEqual([])
})

const chip = (kind: 'paste' | 'file' | 'ref', value: string) => ({
  kind: 'chip' as const,
  chip: { kind, text: value, id: value, label: value, status: 'ready' as const, href: null },
})

test('only visible user references authorize exact files and line ranges for this submission', () => {
  const paths = contextPaths({
    segments: [
      {
        kind: 'text',
        text: 'Review @file:`with spaces.md`:3-4 and @file:one.ts:7. @image:photo.jpg @folder:. ',
      },
      chip('ref', '@file:`picked file.md`'),
      chip('file', '@file:unrelated.txt'),
      chip('paste', '@file:`with spaces.md` @file:private.txt'),
      {
        kind: 'text',
        text: '\n> @file:quote\n    @file:example\n:folder[labels] \n~~~\n@file:code\n~~~\n`@file:more`',
      },
    ],
  })
  expect(paths).toEqual([
    '@file:`with spaces.md`:3-4',
    '@file:one.ts:7.',
    '@folder:.',
    '@file:`picked file.md`',
  ])
})
