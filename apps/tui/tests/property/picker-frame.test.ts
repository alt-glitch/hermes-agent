/**
 * Every row of a framed popup (pickers, the /new confirm, Ctrl+F) is exactly as wide as its frame, so
 * the right border is one straight line (designer round 2 #12: item rows were one column wider).
 */
import { expect, test } from 'bun:test'
import fc from 'fast-check'
import { parseRecording, render } from '../../src/headless/frames'
import { textWidth } from '../../src/text/width'
import { NIGHT } from '../../src/views/palette'

const empty = { messages: [], events: [], now: 1_800_000_000 }

test('the right border of a popup or panel is one straight column', () => {
  fc.assert(
    fc.property(
      fc.integer({ min: 40, max: 220 }),
      fc.constantFrom('popup' as const, 'panel' as const),
      fc.array(fc.record({ label: fc.string({ maxLength: 90 }), detail: fc.string({ maxLength: 60 }) }), {
        minLength: 1,
        maxLength: 12,
      }),
      fc.boolean(),
      fc.constantFrom(undefined, '↑↓ choose · enter confirm · y/n · esc cancel'),
      (cols, style, items, lit, keys) => {
        const picker = {
          title: 'Pick one',
          items: items.map(i => (lit && i.label.length > 2 ? { ...i, lit: [{ start: 0, end: 2 }] } : i)),
          index: 0,
          filter: 'ab',
          style,
          ...(keys === undefined ? {} : { keys }),
        }
        const s = render(empty, {
          cols,
          rows: 30,
          look: { theme: NIGHT, density: 'comfortable', toolLines: 3, status: 'line' },
          picker,
        })
        const framed = s.rows
          .map(r => r.map(x => x.text).join(''))
          .filter(r => /[│╮╯]\s*$/.test(r) && /[│╭╰]/.test(r))
        const rights = new Set(framed.map(r => textWidth(r.trimEnd())))
        expect(rights.size).toBe(1)
        // A card that takes keys says which, in its bottom border (designer round 2: the /new confirm had none).
        if (keys !== undefined && cols >= 60) expect(framed.at(-1)).toContain('enter confirm')
      },
    ),
    { numRuns: 200 },
  )
})

test('a failed turn says what to do in full, once, wrapped at any width', () => {
  const said = 'Your request was not processed. Send it again if you still want me to carry it out.'
  const rec = {
    now: 1_800_000_000,
    events: [],
    messages: [
      {
        id: 'm00001',
        role: 'user',
        parts: [{ kind: 'text', text: 'first message' }],
        created_at: 1,
        display_kind: null,
        widget: null,
      },
      {
        id: 'm00002',
        role: 'assistant',
        parts: [{ kind: 'text', text: said }],
        created_at: 2,
        display_kind: null,
        widget: null,
      },
    ],
  } as const
  const error =
    "custom rejected your API key, so the model can't be reached. Update it in Settings → Providers, or run `hermes setup`." +
    `\nProvider said: HTTP 401: Unauthorized: invalid API key\n${said}`
  for (const cols of [60, 80, 120]) {
    const s = render(parseRecording(JSON.stringify(rec)), {
      cols,
      rows: 30,
      look: { theme: NIGHT, density: 'comfortable', toolLines: 3, status: 'line' },
      notices: [{ level: 'error', text: error }],
    })
    // Rows joined back into sentences (both the reply and the notice wrap at the width).
    const text = s.rows
      .map(r =>
        r
          .map(x => x.text)
          .join('')
          .trim(),
      )
      .filter(r => r !== '')
      .join(' ')
    expect(text.split(said).length - 1).toBe(1)
    expect(text).toContain('or run `hermes setup`.')
  }
})
