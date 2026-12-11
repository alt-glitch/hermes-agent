/**
 * T23: the text sent equals the on-screen draft with every chip expanded in on-screen order,
 * across pastes that land late and out of order, sibling pastes with equal labels, deletions
 * and expansions (notes/bugclasses/desktop-tui-state.md). The model is a plain list of units.
 */

import { describe, expect, test } from 'bun:test'
import fc from 'fast-check'

import {
  deleteRange,
  draftLength,
  emptyDraft,
  expandChip,
  insertChip,
  insertText,
  outgoing,
  resolveChip,
  type Draft,
} from '../../composer/draft'
import { holds } from './support/holds'

type Unit =
  | { readonly kind: 'char'; readonly c: string }
  | { readonly kind: 'chip'; readonly id: string; readonly paste: boolean }

type Command =
  | { readonly kind: 'type'; readonly pos: number; readonly text: string }
  | { readonly kind: 'paste'; readonly pos: number; readonly body: number }
  | { readonly kind: 'attach'; readonly pos: number }
  | { readonly kind: 'land'; readonly pick: number }
  | { readonly kind: 'delete'; readonly from: number; readonly len: number }
  | { readonly kind: 'expand'; readonly pick: number }

// Two tracebacks sharing their first and last characters give equal labels, as in the TUI bug.
const bodies = [
  'Traceback (most recent call last):\n  A\nValueError: boom',
  'Traceback (most recent call last):\n  B\nValueError: boom',
]
const label = (body: string): string =>
  `[pasted ${body.split('\n').length} lines: ${body.slice(0, 9)}…${body.slice(-4)}]`

const command: fc.Arbitrary<Command> = fc.oneof(
  fc.record({
    kind: fc.constant('type' as const),
    pos: fc.nat(80),
    text: fc.constantFrom('a', 'bc', ' ', 'x\n'),
  }),
  fc.record({ kind: fc.constant('paste' as const), pos: fc.nat(80), body: fc.nat(1) }),
  fc.record({ kind: fc.constant('attach' as const), pos: fc.nat(80) }),
  fc.record({ kind: fc.constant('land' as const), pick: fc.nat() }),
  fc.record({ kind: fc.constant('delete' as const), from: fc.nat(80), len: fc.nat(4) }),
  fc.record({ kind: fc.constant('expand' as const), pick: fc.nat() }),
)

describe('composer draft', () => {
  test('what is sent is what is on screen, in screen order', () => {
    holds(
      fc.property(fc.array(command, { maxLength: 40 }), commands => {
        let draft: Draft = emptyDraft
        let model: Unit[] = []
        const bodyOf = new Map<string, string>()
        const landed = new Set<string>()
        const waiting: string[] = []
        let next = 0
        for (const c of commands) {
          const clamp = (p: number) => Math.min(p, model.length)
          if (c.kind === 'type') {
            const at = clamp(c.pos)
            draft = insertText(draft, at, c.text)
            model.splice(at, 0, ...[...c.text].map(ch => ({ kind: 'char' as const, c: ch })))
          } else if (c.kind === 'paste' || c.kind === 'attach') {
            const id = `chip-${next++}`
            const at = clamp(c.pos)
            const body = bodies[c.kind === 'paste' ? c.body : 0] ?? ''
            const paste = c.kind === 'paste'
            draft = insertChip(draft, at, {
              id,
              kind: paste ? 'paste' : 'file',
              label: paste ? label(body) : 'report.pdf',
              text: null,
              status: 'reading',
              href: null,
            })
            model.splice(at, 0, { kind: 'chip', id, paste })
            bodyOf.set(id, body)
            waiting.push(id)
          } else if (c.kind === 'land' && waiting.length > 0) {
            const [id] = waiting.splice(c.pick % waiting.length, 1)
            if (id === undefined) continue
            const unit = model.find(u => u.kind === 'chip' && u.id === id)
            draft = resolveChip(
              draft,
              id,
              unit?.kind === 'chip' && unit.paste
                ? { text: bodyOf.get(id) ?? '' }
                : { href: `upload://${id}` },
            )
            landed.add(id)
          } else if (c.kind === 'delete') {
            const from = clamp(c.from)
            const to = clamp(from + c.len)
            draft = deleteRange(draft, from, to)
            model = [...model.slice(0, from), ...model.slice(to)]
          } else if (c.kind === 'expand') {
            const pastes = model.flatMap((u, i) =>
              u.kind === 'chip' && u.paste && landed.has(u.id) ? [i] : [],
            )
            const at = pastes[c.pick % Math.max(pastes.length, 1)]
            const unit = at === undefined ? undefined : model[at]
            if (at === undefined || unit?.kind !== 'chip') continue
            draft = expandChip(draft, unit.id)
            model.splice(
              at,
              1,
              ...[...(bodyOf.get(unit.id) ?? '')].map(ch => ({ kind: 'char' as const, c: ch })),
            )
          }
          expect(draftLength(draft)).toBe(model.length)
          const sent = outgoing(draft)
          const expectedText = model
            .map(u => (u.kind === 'char' ? u.c : u.paste && landed.has(u.id) ? (bodyOf.get(u.id) ?? '') : ''))
            .join('')
          expect(sent.text).toBe(expectedText)
          expect(sent.attachments.map(a => a.id)).toEqual(
            model.flatMap(u => (u.kind === 'chip' && !u.paste && landed.has(u.id) ? [u.id] : [])),
          )
        }
      }),
      500,
    )
  })

  test('counterexample t.ts: paste A at the end, then B at the start, with equal labels; B is sent first', () => {
    let draft = insertText(emptyDraft, 0, 'see ')
    draft = insertChip(draft, 4, {
      id: 'a',
      kind: 'paste',
      label: label(bodies[0] ?? ''),
      text: null,
      status: 'reading',
      href: null,
    })
    draft = insertChip(draft, 0, {
      id: 'b',
      kind: 'paste',
      label: label(bodies[1] ?? ''),
      text: null,
      status: 'reading',
      href: null,
    })
    draft = resolveChip(draft, 'a', { text: bodies[0] ?? '' })
    draft = resolveChip(draft, 'b', { text: bodies[1] ?? '' })
    expect(outgoing(draft).text).toBe(`${bodies[1]}see ${bodies[0]}`)
  })
})
