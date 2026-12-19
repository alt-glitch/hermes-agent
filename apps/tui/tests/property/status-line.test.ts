/**
 * The status line carries main's data segments (ui-tui appChrome.tsx): the prompt cache's hit rate over the
 * conversation (`◎ 63%`, from 96 columns), the model's average seconds per call (`◷ 1.2s`, from 104) and output
 * tokens per second (`↑ 42 t/s`, from 110) over its last 10 calls, each shown whole or not at all; and it honours
 * `display.status_bar.fields` (main's and the classic bar's key): a profile that lists fields sees only those.
 */

import { expect, test } from 'bun:test'
import fc from 'fast-check'
import { parseId, type Session, type SessionId, type Usage } from '@hermes/wire'
import { Draft } from '../../src/model/composer'
import { SessionState } from '../../src/state/session'
import { textWidth } from '../../src/text/width'
import { Viewport } from '../../src/transcript/viewport'
import { NIGHT } from '../../src/views/palette'
import { screen } from '../../src/views/screen'

function sessionId(): SessionId {
  const id = parseId('SessionId', 'status-line')
  if (id === null) throw new Error('bad id')
  return id
}
const ID = sessionId()

const usage = (u: Partial<Usage>): Usage => ({
  input_tokens: 0,
  output_tokens: 0,
  cache_read_tokens: 0,
  cache_write_tokens: 0,
  reasoning_tokens: 0,
  api_calls: 0,
  cost_usd: null,
  context_tokens: 0,
  prompt_tokens: 0,
  model_seconds: 0,
  ...u,
})

function state(total: Usage, turns: readonly Usage[]): SessionState {
  const s = new SessionState(ID)
  const info: Session = {
    id: ID,
    title: 'Logo work',
    source: 'tui',
    model: 'fake',
    provider: 'custom',
    started_at: 1,
    last_active_at: 2,
    message_count: 0,
    preview: '',
    pinned: false,
    archived: false,
    unread: false,
    project: null,
    parent: null,
    title_source: null,
    first_branch_message: null,
    cwd: '/work',
    usage: total,
    ended: false,
    system_prompt_chars: null,
    reasoning: null,
  }
  s.apply({ kind: 'session.updated', session: info }, 1)
  for (const turn of turns) {
    const id = parseId('TurnId', crypto.randomUUID())
    const request = parseId('RequestId', crypto.randomUUID())
    if (id === null || request === null) throw new Error('bad id')
    s.apply(
      {
        kind: 'turn.finished',
        turn: id,
        request,
        outcome: 'answered',
        error: null,
        usage: turn,
        failure: null,
        stopped_by: 'nobody',
        withheld: false,
      },
      2,
    )
  }
  return s
}

function statusRow(s: SessionState, cols: number, fields: ReadonlySet<string> | null = null): string {
  const draft = new Draft()
  const shown = screen({
    cols,
    rows: 10,
    now: 3,
    look: { theme: NIGHT, density: 'compact', toolLines: 3, status: 'line' },
    session: s,
    viewport: new Viewport(s.store, {
      tool: call => s.tool(call, 3),
      calls: id => s.callsOf(id),
      delegated: call => s.delegated(call, 3),
    }),
    expanded: new Set(),
    draft: { units: draft.view(), cursor: draft.cursor },
    completions: [],
    completion: 0,
    picker: null,
    connection: 'ready',
    model: 'fake-model',
    window: 200_000,
    cwd: '~/work',
    placeholder: '',
    statusFields: fields,
  })
  return (shown.rows.at(-1) ?? []).map(span => span.text).join('')
}

const busy = state(usage({ input_tokens: 1000, cache_read_tokens: 630 }), [
  usage({ api_calls: 2, model_seconds: 2.4, output_tokens: 100 }),
])

test("main's segments appear at main's widths: cache from 96, seconds per call from 104, tokens per second from 110", () => {
  expect(statusRow(busy, 95)).not.toContain('◎')
  expect(statusRow(busy, 100)).toContain('◎ 63%')
  expect(statusRow(busy, 100)).not.toContain('◷')
  expect(statusRow(busy, 106)).toContain('◷ 1.2s')
  expect(statusRow(busy, 106)).not.toContain('t/s')
  expect(statusRow(busy, 120)).toContain('↑ 42 t/s')
  expect(statusRow(busy, 120)).toContain('Logo work')
})

test('display.status_bar.fields shows only the listed segments', () => {
  const row = statusRow(busy, 140, new Set(['tps']))
  expect(row).toContain('↑ 42 t/s')
  expect(row).not.toContain('◎')
  expect(row).not.toContain('◷')
  expect(row).not.toContain('Logo work') // `title` is not listed: the folder shows instead
  expect(row).not.toContain('%') // nor the context gauge
})

test('no conversation data, no data segments; a segment is never cut, and the line never runs past the edge', () => {
  const fresh = state(usage({}), [])
  expect(statusRow(fresh, 140)).not.toMatch(/[◎◷↑]/)
  fc.assert(
    fc.property(fc.integer({ min: 40, max: 200 }), cols => {
      const row = statusRow(busy, cols)
      expect(textWidth(row)).toBeLessThanOrEqual(cols)
      for (const whole of ['◎ 63%', '◷ 1.2s', '↑ 42 t/s'])
        if (row.includes(whole.slice(0, 1))) expect(row).toContain(whole)
    }),
    { numRuns: 200 },
  )
})
