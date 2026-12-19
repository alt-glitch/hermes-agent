/**
 * The session switcher as a user sees it (designer SPEC §3), rendered from its view on OpenTUI's test
 * renderer: pinned first then the days in order, a source as a word, a title that keeps its room, the
 * matching line under each hit, and each state said in words.
 */
import { afterEach, expect, test } from 'bun:test'
import { parseId, type ConversationHit, type Session } from '@hermes/wire'
import { testRender } from '@opentui/solid'
import type { SwitcherView } from '../../src/run/switcher'
import { SwitcherPanel } from '../../src/ui/switcher'
import { NIGHT } from '../../src/views/palette'

const NOW = Date.UTC(2026, 11, 13, 15) / 1000
const DAY = 86400
let destroy: (() => void) | null = null
afterEach(() => {
  destroy?.()
  destroy = null
})

function session(n: number, title: string | null, at: number, extra: Partial<Session> = {}): Session {
  const id = parseId('SessionId', `20261213_000000_${String(n).padStart(6, '0')}`)
  if (id === null) throw new Error(String(n))
  return {
    id,
    title,
    source: 'cli',
    model: 'm',
    provider: null,
    started_at: at,
    last_active_at: at,
    message_count: 6,
    preview: `the first words of chat ${n}`,
    pinned: false,
    archived: false,
    unread: false,
    project: null,
    parent: null,
    title_source: null,
    first_branch_message: null,
    cwd: '/home/u/hermes-portal',
    usage: {
      input_tokens: 0,
      output_tokens: 0,
      cache_read_tokens: 0,
      cache_write_tokens: 0,
      reasoning_tokens: 0,
      api_calls: 0,
      cost_usd: 0.85,
      context_tokens: 0,
      prompt_tokens: 0,
      model_seconds: 0,
    },
    ended: false,
    system_prompt_chars: null,
    reasoning: null,
    ...extra,
  }
}

const hit = (s: Session, live = false): ConversationHit => ({ session: s, match: null, live })

function view(over: Partial<SwitcherView>): SwitcherView {
  return {
    query: '',
    rows: [],
    pinned: 0,
    selected: 0,
    state: 'ready',
    complete: false,
    tookMs: 6,
    used: null,
    error: null,
    deleting: null,
    preview: null,
    ...over,
  }
}

async function draw(v: SwitcherView, width = 120, height = 30): Promise<string> {
  const setup = await testRender(
    () => <SwitcherPanel frame={{ view: v, theme: NIGHT, now: NOW, width, height }} />,
    {
      width,
      height,
    },
  )
  destroy = () => setup.renderer.destroy()
  await setup.renderOnce()
  return setup.captureCharFrame()
}

test('pinned rows come first under PINNED, then the days in order, whatever month the pinned ones are from', async () => {
  const rows = [
    hit(session(1, 'Redact connector output before it reaches the log', NOW - 200 * DAY, { pinned: true })),
    hit(session(2, 'Service scroll merge backend', NOW - 600, { source: 'telegram' }), true),
    hit(session(3, null, NOW - 1.2 * DAY, { unread: true })),
    hit(session(4, 'Plan the MCP connectors', NOW - 50 * DAY)),
  ]
  const shown = await draw(view({ rows, pinned: 1 }))
  const order = ['PINNED', 'TODAY', 'YESTERDAY', 'OCTOBER 2026'].map(g => shown.indexOf(g))
  expect(order.every(i => i > 0)).toBe(true)
  expect(order).toEqual(order.toSorted((a, b) => a - b))
  expect(shown).toMatch(
    /★ Redact connector output before it reaches the log\s+hermes-portal\s+cli\s+6 msgs\s+\$0\.85/,
  )
  expect(shown).toContain('● Service scroll merge backend')
  expect(shown).toContain('telegram')
  expect(shown).toContain('• the first words of chat 3')
  expect(shown).not.toMatch(/[⌘✈▣◎]/)
  // Without every row loaded, the header names no count (R5: there is no total on the wire).
  expect(shown).toContain('Sessions  recent conversations · 6.0 ms')
})

test('a title keeps at least 40% of the list at 120 columns; at 80 the where and cost columns go first', async () => {
  const long = 'To Queue Service Server merge the scroll backend into the node shell client'
  const wide = await draw(view({ rows: [hit(session(1, long, NOW - 60))] }))
  expect(wide).toContain(long.slice(0, 48))
  const narrow = await draw(view({ rows: [hit(session(1, long, NOW - 60))] }), 80, 24)
  expect(narrow).not.toContain('hermes-portal')
  expect(narrow).not.toContain('$0.85')
  expect(narrow).toMatch(/6 msgs\s+1m/)
})

test('a text query: best match first, no day groups, the matching line lit with its count and role', async () => {
  const s = session(7, 'Ship the switcher', NOW - 3 * DAY)
  const rows: ConversationHit[] = [
    {
      session: s,
      live: false,
      match: {
        kind: 'message',
        snippet: 'remember the word zanzibar for later',
        ranges: [{ start: 18, end: 22 }],
        message: null,
        role: 'user',
        at: NOW,
        hits: 3,
      },
    },
  ]
  const shown = await draw(view({ query: 'zanz', rows, complete: true, tookMs: 9.6 }))
  expect(shown).toContain('1 match · 9.6 ms')
  expect(shown).toContain('› zanz')
  expect(shown).not.toContain('THIS WEEK')
  expect(shown).toMatch(/remember the word zanzibar for later\s+3 matches · user/)
})

test('each state is said in words: loading, searching, no match, a failed search, a delete that asks', async () => {
  expect(await draw(view({ state: 'loading' }))).toContain('loading…')
  expect(
    await draw(view({ state: 'searching', query: 'zz', rows: [hit(session(1, 'kept on screen', NOW))] })),
  ).toMatch(/searching…[\s\S]*kept on screen/)
  const none = await draw(view({ query: 'zzqx', used: 'none', complete: true }))
  expect(none).toContain('No conversation matches "zzqx".')
  expect(none).toContain('try fewer words')
  expect(
    await draw(
      view({
        error: 'Search failed: boom. Showing recent conversations.',
        rows: [hit(session(1, 'x', NOW))],
      }),
    ),
  ).toContain('Search failed: boom. Showing recent conversations.')
  const s = session(1, 'Old chat', NOW - 99)
  const asking = await draw(view({ rows: [hit(s)], deleting: s.id }))
  expect(asking).toContain('delete "Old chat"? ctrl+d again')
  expect(asking).toContain('ctrl+d again deletes it · any key keeps it')
})

test('from 160 columns the selected conversation shows beside the list', async () => {
  const s = session(1, 'Ship the switcher', NOW - 99)
  const shown = await draw(
    view({
      rows: [hit(s)],
      preview: [
        ['user', 'find where it logs'],
        ['assistant', 'Found it in gmail.py.'],
      ],
    }),
    170,
    30,
  )
  expect(shown).toMatch(/│ Ship the switcher/)
  expect(shown).toContain('❯ find where it logs')
  expect(shown).toContain('Found it in gmail.py.')
  expect(await draw(view({ rows: [hit(s)], preview: null }), 140, 30)).not.toContain('│')
})

test('1,955 loaded conversations: the selected one and its day show, and a frame costs what one screen does', async () => {
  const rows = Array.from({ length: 1955 }, (_, i) =>
    hit(session(i + 1, `Conversation ${i + 1}`, NOW - i * 3600)),
  )
  const shown = await draw(view({ rows, selected: 1500, complete: true }))
  expect(shown).toContain('▌  Conversation 1501')
  expect(shown).toContain('1,955 conversations')
  // The day of the selection heads the window (its heading may be far above in the full list).
  expect(shown).toMatch(/(THIS MONTH|[A-Z]+ 20\d\d)[\s\S]*Conversation 1501/)
  const t0 = performance.now()
  for (let i = 0; i < 20; i++) await draw(view({ rows, selected: 1500 + i, complete: true }))
  expect((performance.now() - t0) / 20).toBeLessThan(50)
})
