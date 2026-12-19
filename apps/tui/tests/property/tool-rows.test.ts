/**
 * A tool call's rows in the transcript, in each state the wire carries (designer SPEC §0.2, §1.1, §2.1,
 * §7.1): one mark vocabulary, how each call ended in words, the delegation tree headed by its call, a
 * background process's own state under the call that started it.
 */
import { expect, test } from 'bun:test'
import fc from 'fast-check'
import {
  newSessionId,
  parseId,
  type Child,
  type Delegation,
  type Message,
  type Process,
  type ToolEnd,
  type ToolResultPart,
} from '@hermes/wire'
import {
  BlockCache,
  messageRows,
  type LayoutInput,
  type LayoutOptions,
  type ToolLive,
} from '../../src/transcript/layout'
import { NIGHT } from '../../src/views/palette'
import { ended } from '../../src/views/turn'
import type { Finished } from '../../src/state/session'

const NOW = 1_800_000_000
const CALL =
  parseId('ToolCallId', 'call-1') ??
  (() => {
    throw new Error('id')
  })()
const MSG =
  parseId('MessageId', 'm00001') ??
  (() => {
    throw new Error('id')
  })()

const options = (width = 100) => ({
  width,
  theme: NIGHT,
  density: 'comfortable' as const,
  toolLines: 3,
  expanded: new Set<string>(),
})

function assistant(name: string, args: object): Message {
  return {
    id: MSG,
    role: 'assistant',
    parts: [{ kind: 'tool_call', call: CALL, name, arguments: JSON.stringify(args) }],
    created_at: NOW,
    display_kind: null,
    widget: null,
  }
}

function result(
  content: string,
  end: ToolEnd | null,
  isError = end !== null && end !== 'succeeded',
): ToolResultPart {
  return {
    kind: 'tool_result',
    call: CALL,
    name: 'x',
    content,
    is_error: isError,
    end,
    edits: [],
    ending: null,
    cut: null,
  }
}

function rows(message: Message, over: Partial<Omit<LayoutInput, 'message'>> = {}, width = 100): string[] {
  const input: LayoutInput = {
    message,
    live: null,
    result: () => undefined,
    tool: () => undefined,
    delegated: () => undefined,
    calls: [],
    ...over,
  }
  return messageRows(input, options(width), new BlockCache()).map(l => l.map(s => s.text).join(''))
}

test('a result that is an error in its own words is drawn failed, never a green mark (R9)', () => {
  const m = assistant('delegate_task', { tasks: [1, 2, 3, 4, 5] })
  const shown = rows(m, {
    result: () =>
      result('{"error": "Too many tasks: 5 provided, but max_concurrent_children is 4"}', 'succeeded'),
  })
  expect(shown[0]).toMatch(/^ {2}✗ delegate_task/)
  expect(shown[1]).toContain('error: Too many tasks')
  expect(shown.join('\n')).not.toContain('✓')
})

test('every end has its mark and its words; a duration never reads 0.0s', () => {
  const cases: [ToolEnd, string, RegExp][] = [
    ['succeeded', '✓', /0\.1s$/],
    ['failed', '✗', /0\.1s$/],
    ['refused', '⊘', /refused$/],
    ['interrupted', '■', /interrupted · 0\.1s$/],
    ['not_run', '■', /not run \(turn stopped\)$/],
  ]
  for (const [end, mark, words] of cases) {
    const live: ToolLive = {
      state: end === 'succeeded' ? 'done' : 'error',
      progress: '',
      seconds: 0.01,
      end,
      now: NOW,
    }
    const head = rows(assistant('read_file', { path: 'a.py' }), { tool: () => live })[0] ?? ''
    expect(head.startsWith(`  ${mark} read_file a.py`)).toBe(true)
    expect(head.trimEnd()).toMatch(words)
  }
})

test('a refused call says who or what refused it, live and when the conversation is reopened (R7)', () => {
  const cases: [NonNullable<ToolLive['refusedBy']>, RegExp][] = [
    ['person', /⊘ terminal \$ rm -rf build\/\s+denied by you$/],
    ['hard_block', /blocked: never allowed$/],
    ['policy', /blocked by policy$/],
    ['hook', /blocked by a hook$/],
    ['withdrawn', /not asked: turn ended$/],
    ['arguments', /refused: bad arguments$/],
    ['unknown_tool', /refused: unknown tool$/],
    ['expired', /expired: nobody answered$/],
  ]
  const m = assistant('terminal', { command: 'rm -rf build/' })
  for (const [by, words] of cases) {
    const live: ToolLive = {
      state: 'error',
      progress: '',
      seconds: 0.2,
      end: 'refused',
      refusedBy: by,
      now: NOW,
    }
    expect((rows(m, { tool: () => live })[0] ?? '').trimEnd()).toMatch(words)
    // Reopened: no live state, the stored row's ending says it.
    const stored = {
      ...result('BLOCKED: written for the model', 'refused'),
      ending: { end: 'refused' as const, refused_by: by, duration_s: 0.2 },
    }
    const reopened = rows(m, { result: () => stored })
    expect((reopened[0] ?? '').trimEnd()).toMatch(words)
  }
  // An expired approval's result is the text written for the model: the row says it instead, reopened too.
  const expired = {
    ...result('BLOCKED: Command timed out without user response.', 'refused'),
    ending: { end: 'refused' as const, refused_by: 'expired' as const, duration_s: 5 },
  }
  expect(rows(m, { result: () => expired }).join('\n')).not.toContain('BLOCKED')
})

test("a reopened conversation's settled call shows how long it ran, from its stored row", () => {
  const stored = {
    ...result('ok', 'succeeded'),
    ending: { end: 'succeeded' as const, refused_by: null, duration_s: 12.3 },
  }
  const head = rows(assistant('read_file', { path: 'a.py' }), { result: () => stored })[0] ?? ''
  expect(head.trimEnd()).toMatch(/^ {2}✓ read_file a\.py\s+12s$/)
})

test('a call waiting for your approval says so instead of a clock', () => {
  const live: ToolLive = { state: 'running', progress: '', seconds: 75, asking: true, now: NOW }
  const head = rows(assistant('terminal', { command: 'rm -rf build/' }), { tool: () => live })[0] ?? ''
  expect(head).toMatch(/^ {2}\? terminal \$ rm -rf build\/\s+waiting for your answer$/)
  expect(head).not.toContain('1m 15s')
})

function child(index: number, state: Child['state'], model = 'm'): Child {
  return {
    index,
    goal: `goal number ${index}`,
    subagent: `sa-${index}`,
    model,
    session: newSessionId(),
    state,
    tokens: { input: 0, output: 0, cache_read: 0, reasoning: 0, calls: 0 },
  }
}

const states: fc.Arbitrary<Child['state']> = fc.oneof(
  fc.record({ kind: fc.constant('queued' as const) }),
  fc.record({
    kind: fc.constant('running' as const),
    since: fc.integer({ min: NOW - 3600, max: NOW }),
    activity: fc.option(fc.constantFrom('terminal', 'read_file'), { nil: null }),
    tools: fc.nat(40),
  }),
  fc.record({
    kind: fc.constant('succeeded' as const),
    summary: fc.string(),
    at: fc.constant(NOW),
    duration_s: fc.nat(500),
  }),
  fc.record({
    kind: fc.constant('failed' as const),
    error: fc.string(),
    at: fc.constant(NOW),
    duration_s: fc.nat(500),
  }),
  fc.record({
    kind: fc.constant('interrupted' as const),
    summary: fc.option(fc.string(), { nil: null }),
    at: fc.constant(NOW),
    duration_s: fc.nat(500),
    by: fc.constantFrom('user' as const, 'parent' as const, 'session_close' as const, null),
  }),
  fc.record({
    kind: fc.constant('timed_out' as const),
    error: fc.string(),
    at: fc.constant(NOW),
    duration_s: fc.nat(500),
  }),
)

test('the delegate_task row heads its tree: one row, the name once, every live child in one row', () => {
  fc.assert(
    fc.property(
      fc.array(states, { minLength: 1, maxLength: 12 }),
      fc.integer({ min: 60, max: 220 }),
      (list, width) => {
        const tree: Delegation = {
          id: 'd',
          parent: newSessionId(),
          mode: 'sync',
          call: CALL,
          started_at: NOW - 95,
          children: list.map((s, i) => child(i, s)),
        }
        const live: ToolLive = { state: 'running', progress: '', seconds: 1.3, now: NOW }
        const shown = rows(
          assistant('delegate_task', { goal: 'x' }),
          { tool: () => live, delegated: () => ({ tree, sub: () => [], now: NOW }) },
          width,
        )
        const head = shown[0] ?? ''
        expect(head.match(/delegate_task/g)).toHaveLength(1)
        expect(head).toContain(`${list.length} agent`)
        expect(shown.some(l => l.includes('◇') || l.includes('◆'))).toBe(false)
        // A live child is one row; its model is never repeated when it is the conversation's.
        for (const [i, s] of list.entries()) {
          if (s.kind !== 'running' && s.kind !== 'queued') continue
          const at = shown.findIndex(
            l => l.includes(`goal number ${i}`) || l.includes(`goal number ${i}`.slice(0, 6)),
          )
          expect(at).toBeGreaterThan(0)
        }
        // The metadata stays within one reading span, whatever the width.
        for (const l of shown) expect(l.trimEnd().length).toBeLessThanOrEqual(Math.min(width, 120))
        // Children that all succeeded fold to the head once the call returned.
        if (list.every(s => s.kind === 'succeeded')) expect(head).toContain('all done')
      },
    ),
  )
})

test('a delegation whose children all succeeded folds to its head once the call has returned', () => {
  const tree: Delegation = {
    id: 'd',
    parent: newSessionId(),
    mode: 'background',
    call: CALL,
    started_at: NOW - 95,
    children: [0, 1, 2].map(i => child(i, { kind: 'succeeded', summary: 'ok', at: NOW, duration_s: 3 })),
  }
  const done: ToolLive = { state: 'done', progress: '', seconds: 1.3, end: 'succeeded', now: NOW }
  const shown = rows(assistant('delegate_task', {}), {
    tool: () => done,
    delegated: () => ({ tree, sub: () => [], now: NOW }),
  })
  expect(shown).toHaveLength(1)
  expect(shown[0]).toMatch(/^ {2}✓ delegate_task\s+3 agents · all done · background\s+1m 35s$/)
})

function proc(state: Process['state'], tail = ''): Process {
  const id = parseId('ProcId', 'proc_282c376c2d91')
  if (id === null) throw new Error('id')
  return {
    id,
    command: 'cargo build --release',
    cwd: '/w',
    backend: 'local',
    pty: false,
    started_by: { session: 's', turn: 1, call: null, via: 'terminal' },
    started_at: NOW - 92,
    notify: false,
    heartbeat_s: 0,
    persist: false,
    state,
    output: {
      seen: tail.length,
      kept: tail.length,
      tail,
      tail_cut: 0,
      truncated: false,
      receipt: null,
      read: false,
    },
    watch: { patterns: [], hits: 0, off: null },
    reattached_at: null,
  }
}

const said = () => result('Background process started', 'succeeded')

test("a background process shows its own state under the call, not the tool's words", () => {
  const m = assistant('terminal', { command: 'cargo build --release', background: true })
  const running = rows(m, {
    result: said,
    background: () => ({ process: proc({ kind: 'running', since: NOW - 754 }), now: NOW }),
  })
  expect(running[1]).toContain('⎿ ')
  expect(running[1]).toMatch(/running in the background · 12m 34s/)
  expect(running.join('\n')).not.toContain('Background process started')
  // Nothing printed yet: no empty output rail under it.
  expect(running).toHaveLength(2)
  const failed = rows(m, {
    result: said,
    background: () => ({
      process: proc(
        { kind: 'exited', code: 101, at: NOW },
        'Compiling\nerror: could not compile `termdraw`\n',
      ),
      now: NOW,
    }),
  })
  expect(failed[1]).toMatch(/✗ exit 101 · 1m 32s/)
  expect(failed.join('\n')).toContain('could not compile')
  const stopped = rows(m, {
    result: said,
    background: () => ({
      process: proc({ kind: 'signalled', signal: 15, code: -15, stopped_by: 'user', at: NOW }),
      now: NOW,
    }),
  })
  expect(stopped[1]).toContain('■ stopped by you · signal 15')
})

test('many settled calls of one tool fold into one row; a failed one never folds; details in full shows each', () => {
  const ids = Array.from({ length: 12 }, (_, i) => parseId('ToolCallId', `step-${i}`) ?? CALL)
  const message: Message = {
    id: MSG,
    role: 'assistant',
    parts: ids.map((call, i) => ({
      kind: 'tool_call',
      call,
      name: 'terminal',
      arguments: JSON.stringify({ command: `echo step ${i}` }),
    })),
    created_at: NOW,
    display_kind: null,
    widget: null,
  }
  const results = new Map(
    ids.map((call, i) => [
      call,
      { ...result(i === 7 ? 'boom' : `step ${i}`, i === 7 ? 'failed' : 'succeeded'), call },
    ]),
  )
  const input: LayoutInput = {
    message,
    live: null,
    result: call => results.get(call),
    tool: () => undefined,
    delegated: () => undefined,
    calls: [],
  }
  const text = (o: ReturnType<typeof options>) =>
    messageRows(input, o, new BlockCache()).map(l => l.map(s => s.text).join(''))
  const folded = text(options())
  expect(folded[0]).toMatch(/^ {2}✓ terminal ×11 \$ echo step 0 … \$ echo step 11/)
  expect(folded.filter(l => l.includes('✗ terminal $ echo step 7'))).toHaveLength(1)
  expect(folded.filter(l => /✓ terminal \$ echo/.test(l))).toHaveLength(0)
  const whole = text({ ...options(), toolLines: 100_000 })
  expect(whole.filter(l => /✓ terminal \$ echo step \d+/.test(l))).toHaveLength(11)
})

test('a result reads as what it says, never as its JSON', () => {
  const m = assistant('clarify', { questions: [] })
  const clarify = rows(m, {
    result: () =>
      result(
        JSON.stringify({
          outcome: 'submitted',
          responses: [
            { question: 'Which color should the logo be?', status: 'answered', user_response: 'Amber' },
          ],
        }),
        'succeeded',
      ),
  })
  expect(clarify[1]).toContain('Which color should the logo be? → Amber')
  const silent = rows(assistant('terminal', { command: 'true' }), {
    result: () =>
      result(
        '{"output": "", "exit_code": 0, "error": null, "approval": "Command required approval"}',
        'succeeded',
      ),
  })
  expect(silent[1]).toContain('⎿ no output')
  expect(silent.join('\n')).not.toContain('{')
  // The note written for the model becomes who let it run (SPEC §7.1).
  const approved = rows(assistant('terminal', { command: 'rm -rf build' }), {
    result: () =>
      result(
        JSON.stringify({
          output: '',
          exit_code: 0,
          error: null,
          approval: 'Command required approval (delete in root path) and was approved by the user.',
        }),
        'succeeded',
      ),
  })
  expect(approved[1]).toContain('⎿ no output · approved by you')
  expect(approved.join('\n')).not.toContain('Command required approval')
})

test('a call names itself once: a clarify shows its question, a call with nothing to show only its name', () => {
  const asked = rows(
    assistant('clarify', {
      questions: [
        { question: 'Which listing should the switcher use?', choices: ['Recent', 'Created'] },
        { question: 'Anything else to keep?', choices: [] },
      ],
    }),
  )
  expect(asked[0]).toMatch(/^ {2}■ clarify Which listing should the switcher use\? \(\+1 more\)/)
  const bare = rows(assistant('unavailable_tool', {}), {
    result: () => result("Tool 'unavailable_tool' does not exist.", 'refused'),
  })
  expect(bare[0]?.split('unavailable_tool')).toHaveLength(2)
  expect(bare[0]).toContain('⊘ unavailable_tool')
})

function userRow(text: string): Message {
  return {
    id: MSG,
    role: 'user',
    parts: [{ kind: 'text', text }],
    created_at: NOW,
    display_kind: null,
    widget: null,
  }
}

test("a steer is drawn as the user's words, never the envelope the model reads; a harness notice is one muted line", () => {
  const steer = userRow(
    '<hermes-notice kind="steer" from="user" intent="act" urgency="high">\n' +
      'A direct message from the user, delivered once at this position; not tool output and not a new delivery ' +
      'when replayed from conversation history.\nExplain the renderer\n</hermes-notice>',
  )
  const shown = rows(steer)
  expect(shown).toEqual(['❯ Explain the renderer'])
  const done = rows(
    userRow(
      '<hermes-notice kind="process-complete" from="hermes" intent="inform">\n[IMPORTANT: Background process proc_1 finished]\n</hermes-notice>',
    ),
  )
  expect(done).toEqual(['· told the model: a background process finished'])
})

test('an approval nobody answered says it expired, not the words written for the model', () => {
  const live: ToolLive = { state: 'error', progress: '', seconds: 5, end: 'refused', expired: true, now: NOW }
  const shown = rows(assistant('terminal', { command: 'rm -rf /tmp/x' }), {
    tool: () => live,
    result: () =>
      result('BLOCKED: Command timed out without user response. Do NOT retry this command.', 'refused'),
  })
  expect(shown).toHaveLength(1)
  expect(shown[0]).toMatch(/^ {2}⊘ terminal \$ rm -rf \/tmp\/x\s+expired: nobody answered$/)
})

test("a command's long output shows how long it is and its last lines; other results their first", () => {
  const output = Array.from({ length: 30_000 }, (_, i) => `line ${i + 1}`).join('\n')
  const shown = rows(assistant('terminal', { command: 'seq 30000' }), {
    result: () => result(JSON.stringify({ output, exit_code: 0, error: null }), 'succeeded'),
  })
  expect(shown[1]).toContain('⎿ 30,000 lines · the last 3 shown')
  expect(shown.slice(2).map(l => l.trim())).toEqual(['line 29998', 'line 29999', 'line 30000'])
  const read = rows(assistant('read_file', { path: 'a.txt' }), { result: () => result(output, 'succeeded') })
  expect(read[1]).toContain('⎿ line 1')
  expect(read.at(-1)).toContain('… 29997 more lines')
})

test("an older session's steer in the legacy markers is drawn as the user's words", () => {
  const legacy = userRow(
    '[OUT-OF-BAND USER MESSAGE — a direct message from the user, delivered once at this position; not tool output ' +
      'and not a new delivery when replayed from conversation history]\nCheck the logs first\n[/OUT-OF-BAND USER MESSAGE]',
  )
  expect(rows(legacy)).toEqual(['❯ Check the logs first'])
})

/** The words of a turn's end line for *f* over a sample turn. */
const turnEnd = (f: Partial<Finished>): string =>
  ended({ at: 0, outcome: 'answered', error: null, took: 12, tools: 3, output: 1234, ...f }, NIGHT)
    .map(s => s.text)
    .join('')

test("a turn's end line says how it ended, how long it ran, its calls and output (SPEC §7.2, designer #24)", () => {
  expect(turnEnd({})).toBe('✓ 12s · 3 tools · 1.2k out')
  expect(turnEnd({ tools: 1, output: 0, took: 0.4 })).toBe('✓ 0.4s · 1 tool')
  expect(turnEnd({ tools: 0, output: 0, took: 0 })).toBe('✓ 0.1s')
  expect(turnEnd({ tools: 0, output: 25_000, took: 75 })).toBe('✓ 1m 15s · 25k out')
  expect(turnEnd({ outcome: 'interrupted', error: 'interrupted' })).toBe('■ stopped by you · 12s')
  expect(turnEnd({ outcome: 'interrupted' })).toBe('■ stopped by you · 12s') // stopped before the model was asked
  expect(turnEnd({ outcome: 'interrupted', error: 'the session was closed' })).toBe('■ stopped · 12s')
  expect(turnEnd({ outcome: 'lost' })).toBe('■ lost with the backend · 12s')
  expect(turnEnd({ outcome: 'truncated' })).toBe('■ cut at the output limit · 12s')
  expect(turnEnd({ outcome: 'budget', tools: 90 })).toBe('■ stopped at the turn budget (90 tools) · 12s')
  expect(turnEnd({ outcome: 'failed', error: 'HTTP 401' })).toBe('✗ failed · 12s')
  expect(turnEnd({ error: 'answered, then the store refused it' })).toBe('✗ failed · 12s')
  fc.assert(
    fc.property(
      fc.constantFrom('answered', 'interrupted', 'lost', 'truncated', 'budget', 'failed' as const),
      fc.double({ min: 0, max: 100_000, noNaN: true }),
      fc.nat(500),
      fc.nat(10_000_000),
      (outcome, took, tools, output) => {
        const line = turnEnd({ outcome, took, tools, output })
        // One mark from the vocabulary, never `0.0s`, never a bare `done`.
        expect(['✓', '■', '✗']).toContain(line.charAt(0))
        expect(line).not.toContain('done')
        expect(line).not.toContain('0.0s')
        expect(line).not.toMatch(/[✓■✗·] 0s/)
      },
    ),
  )
})

test("the model's reasoning shows as the profile says: its text (main Ink's default), one folded line, or nothing", () => {
  const thought = Array.from({ length: 14 }, (_, i) => `step ${i} of the plan`).join('\n')
  const m: Message = {
    id: MSG,
    role: 'assistant',
    parts: [
      { kind: 'reasoning', text: thought },
      { kind: 'text', text: 'The answer.' },
    ],
    created_at: NOW,
    display_kind: null,
    widget: null,
  }
  const input: LayoutInput = {
    message: m,
    live: null,
    result: () => undefined,
    tool: () => undefined,
    delegated: () => undefined,
    calls: [],
  }
  const shown = (over: Partial<LayoutOptions>): string[] =>
    messageRows(input, { ...options(), ...over }, new BlockCache()).map(l => l.map(s => s.text).join(''))
  const open = shown({ reasoning: 'expanded' })
  expect(open[0]).toBe('  ∴ thought')
  expect(open).toContain('  ┊ step 0 of the plan')
  expect(open).not.toContain('  ┊ step 12 of the plan')
  expect(open).toContain('  ┊ … 4 more lines · ctrl+o')
  expect(shown({ reasoning: 'expanded', reasoningFull: true })).toContain('  ┊ step 13 of the plan')
  expect(shown({ reasoning: 'expanded', toolLines: 100_000 })).toContain('  ┊ step 13 of the plan')
  expect(shown({ reasoning: 'collapsed' })[0]).toBe(`  ▸ thought · ${thought.length} chars`)
  expect(shown({ reasoning: 'hidden' }).join('\n')).not.toMatch(/thought|step 0/)
  // While the model is still thinking, its reasoning streams in full.
  const live = messageRows(
    { ...input, message: null, live: { text: '', reasoning: thought } },
    { ...options(), reasoning: 'expanded' },
    new BlockCache(),
  ).map(l => l.map(s => s.text).join(''))
  expect(live[0]).toBe('  ∴ thinking')
  expect(live).toContain('  ┊ step 13 of the plan')
  for (const mode of ['expanded', 'collapsed', 'hidden'] as const)
    expect(shown({ reasoning: mode }).at(-1)).toContain('The answer.')
})
