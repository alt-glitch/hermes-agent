import { expect, test } from 'bun:test'
import fc from 'fast-check'

import { NIGHT } from '../../src/views/palette'
import { matchLine } from '../../src/views/switcher'

test('a literal marker, emoji or tab before a match cannot move its highlight', () => {
  fc.assert(
    fc.property(fc.array(fc.constantFrom('>>>', '<<<', '🌊', '語', 'a', '\t'), { maxLength: 15 }), parts => {
      const prefix = parts.join('')
      const start = Array.from(prefix).length
      const line = matchLine(
        {
          kind: 'message',
          message: null,
          role: 'user',
          at: 1,
          hits: 1,
          snippet: prefix + 'island <<<',
          ranges: [{ start, end: start + 6 }],
        },
        NIGHT,
        200,
      )
      expect(line.filter(span => span.style.bold).map(span => span.text)).toEqual(['island'])
      expect(line.map(span => span.text).join('')).toBe(prefix.replaceAll('\t', '    ') + 'island <<<')
    }),
  )
})
