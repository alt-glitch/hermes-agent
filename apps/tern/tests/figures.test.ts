import { expect, test } from 'bun:test'
import { figures, problems } from '../src/figures'
import { replyParts } from '../src/replyParts'

test('nested and unfinished fences are kept as examples, even with a media marker', () => {
  const text = [
    '~~~~example',
    '```svg',
    '<svg/>',
    '```',
    'MEDIA:/tmp/code.stl',
    '~~~~',
    '```mermaid',
    'graph LR',
    '```',
    'MEDIA:/tmp/figure.pdf',
    '```svg',
    '<svg/>',
  ].join('\n')
  expect(figures(text)).toEqual([{ lang: 'mermaid', source: 'graph LR', n: 1 }])
  const parts = replyParts(text)
  expect(parts.filter(p => p.kind === 'media')).toEqual([{ kind: 'media', path: '/tmp/figure.pdf' }])
  expect(problems({ results: [{ ok: true }, { ok: false, line: 3, error: 'Unknown node' }] })).toEqual([
    'Figure 2, line 3 · Unknown node',
  ])
})

test('do not open an incomplete media path, malformed file URI or remote image as a file', () => {
  for (const text of [
    'MEDIA:/tmp/frame.p',
    '![a](https://invalid.example/remote.png)',
    '![a](file:///tmp/%xx.svg)',
  ]) {
    expect(replyParts(text, true)).toEqual([{ kind: 'md', text }])
  }
  expect(replyParts('![a](file:///tmp/%xx.svg)')).toEqual([{ kind: 'md', text: '![a](file:///tmp/%xx.svg)' }])
  expect(replyParts('MEDIA:/tmp/frame.png\n', true)).toEqual([{ kind: 'media', path: '/tmp/frame.png' }])
})
