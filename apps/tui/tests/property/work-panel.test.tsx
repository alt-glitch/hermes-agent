/**
 * The work panel as a user sees it: the Solid view rendered on OpenTUI's test renderer from the
 * panel's state, in each state the value carries (designer SPEC §1.2, §2.3).
 */
import { afterEach, expect, test } from 'bun:test'
import {
  newSessionId,
  parseId,
  type Activity,
  type Child,
  type Delegation,
  type Process,
  type StopBy,
} from '@hermes/wire'
import { testRender } from '@opentui/solid'
import { WorkPanel } from '../../src/run/work'
import { WorkPanelView } from '../../src/ui/work-panel'
import { NIGHT } from '../../src/views/palette'

const NOW = 1_800_000_000
let destroy: (() => void) | null = null
afterEach(() => {
  destroy?.()
  destroy = null
})

async function frame(panel: WorkPanel, value: Activity, width = 120, height = 24): Promise<string> {
  const view = panel.view(value)
  const setup = await testRender(
    () => (
      <WorkPanelView
        frame={{ view, theme: NIGHT, now: NOW, width, height, model: 'main-model', outputAt: () => NOW - 5 }}
      />
    ),
    { width, height },
  )
  destroy = () => setup.renderer.destroy()
  await setup.renderOnce()
  return setup.captureCharFrame()
}

function proc(n: number, state: Process['state'], tail = ''): Process {
  const id = parseId('ProcId', `proc_${String(n).padStart(12, '0')}`)
  if (id === null) throw new Error(String(n))
  return {
    id,
    command: `server-${n} --port 80${n}`,
    cwd: '/work',
    backend: 'local',
    pty: false,
    started_by: { session: 'parent', turn: n, call: null, via: 'terminal' },
    started_at: NOW - 100 * n,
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

const key = (name: string) => ({
  name,
  text: name.length === 1 ? name : '',
  ctrl: false,
  alt: false,
  shift: false,
})

test('processes: counts, keys for the selected row, the output pane and a stop in flight', async () => {
  const value: Activity = {
    delegations: [],
    processes: [
      proc(1, { kind: 'running', since: NOW - 754 }, 'tick 1\ntick 2\n[vite] ready on 8001\n'),
      proc(2, { kind: 'exited', code: 101, at: NOW - 10 }, 'error: could not compile\n'),
      proc(3, { kind: 'signalled', signal: 15, code: -15, stopped_by: 'user', at: NOW - 20 }),
    ],
  }
  const panel = new WorkPanel('processes')
  const shown = await frame(panel, value)
  expect(shown).toContain('Processes  1 running · 1 failed · 1 stopped')
  expect(shown).toContain('x stop')
  expect(shown).not.toContain('k stop')
  expect(shown).toMatch(/▌ ◐ server-1 --port 801\s+running · 12m 34s/)
  expect(shown).toContain('exit 101')
  expect(shown).toContain('stopped by you · signal 15')
  expect(shown).toContain('turn 2')
  expect(shown).toMatch(/proc_000000000001 · \/work · 35 chars · as of \d\d:\d\d:\d\d/)
  expect(shown).toContain('[vite] ready on 8001')
  // At 80 columns the hints the row needs stay whole; the least needed go (designer #15: `pgup/pgd…`).
  const [narrow] = (await frame(panel, value, 80)).split('\n')
  expect(narrow).toMatch(/↑↓ move · x stop · esc\s*$/)
  expect(narrow).not.toContain('…')
  expect(panel.key(value, key('x'))).toMatchObject({ kind: 'stop' })
  const stopping = await frame(panel, value)
  expect(stopping).toMatch(/▌ ■ server-1 --port 801\s+stopping…/)
  expect(stopping).not.toContain('x stop')
  // A settled process has no stop key; Enter shows its output over the whole panel.
  panel.key(value, key('j'))
  expect(await frame(panel, value)).not.toContain('x stop')
  panel.key(value, key('return'))
  const full = await frame(panel, value)
  expect(full).toContain('error: could not compile')
  expect(full).not.toContain('server-3')
})

test('processes: one still running after a backend restart says so, and why its earlier output is missing (#36)', async () => {
  const back = { ...proc(1, { kind: 'running', since: NOW - 600 }), reattached_at: NOW - 30 }
  const panel = new WorkPanel('processes')
  const shown = await frame(panel, { processes: [back], delegations: [] })
  expect(shown).toMatch(/running · 10m 00s · restarted/)
  expect(shown).toContain('still running after a restart')
  expect(shown).toContain('what it printed before Hermes restarted is not shown')
  expect(shown).not.toContain('no output yet')
})

test('processes: an empty conversation says so in words', async () => {
  const shown = await frame(new WorkPanel('processes'), { processes: [], delegations: [] }, 80, 10)
  expect(shown).toContain('No background processes in this conversation.')
  expect(shown).toContain('tab agents · esc')
})

function child(index: number, goal: string, state: Child['state'], model = 'main-model'): Child {
  return {
    index,
    goal,
    subagent: `sa-${index}-${goal.length}`,
    model,
    session: newSessionId(),
    state,
    tokens: { input: 0, output: 0, cache_read: 0, reasoning: 0, calls: 0 },
  }
}

test('agents: one row per live child, the model only when it differs, the selected child in full', async () => {
  const parent = newSessionId()
  const running = child(0, 'Benchmark the query on the largest home', {
    kind: 'running',
    since: NOW - 48,
    activity: 'terminal',
    tools: 4,
  })
  const failed = child(
    1,
    'Port the REST endpoint',
    { kind: 'failed', error: 'HTTP 400: ImportError', at: NOW - 30, duration_s: 2 },
    'other-model',
  )
  const done = child(2, 'Draft the release note', {
    kind: 'succeeded',
    summary: 'Wrote it.',
    at: NOW,
    duration_s: 61,
  })
  const tree: Delegation = {
    id: 'd',
    parent,
    mode: 'sync',
    call: null,
    started_at: NOW - 60,
    children: [running, failed, done],
  }
  const panel = new WorkPanel('agents')
  const value: Activity = { processes: [], delegations: [tree] }
  const shown = await frame(panel, value)
  expect(shown).toContain('Agents  1 running · 1 done · 1 failed')
  expect(shown).toMatch(/▌ ├─ ◐ Benchmark the query on the largest home\s+terminal · 4 tools · 48s/)
  // No second row under a running child; the failed one says why; `main-model` is never repeated.
  const lines = shown.split('\n')
  const at = lines.findIndex(l => l.includes('Benchmark the query'))
  expect(lines[at + 1]).toContain('Port the REST endpoint')
  expect(shown).toContain('other-model · 2.0s')
  expect(shown).toContain('HTTP 400: ImportError')
  expect(shown).toContain('1m 01s')
  expect(lines.filter(l => l.includes('main-model')).length).toBe(1) // the detail pane names it once
  expect(shown).toMatch(
    /sa-0-\d+ · session \S+ · main-model · started \d\d:\d\d:\d\d · running 48s · 4 tools · now: terminal/,
  )
  expect(shown).toContain('s steer · x stop')
  panel.key(value, key('x'))
  expect(await frame(panel, value)).toMatch(/■ Benchmark the query on the largest home\s+stopping…/)
})

test('agents: a stopped child says who stopped it (core R3), and `stopped` when the value cannot say', async () => {
  const stopped = (index: number, goal: string, by: StopBy | null) =>
    child(index, goal, { kind: 'interrupted', summary: null, at: NOW, duration_s: 3, by })
  const tree: Delegation = {
    id: 'd',
    parent: newSessionId(),
    mode: 'sync',
    call: null,
    started_at: NOW - 60,
    children: [
      stopped(0, 'Stopped from the panel', 'user'),
      stopped(1, 'Stopped by the agent above', 'parent'),
      stopped(2, 'Stopped as the chat closed', 'session_close'),
      stopped(3, 'Stopped long ago', null),
    ],
  }
  const panel = new WorkPanel('agents')
  const value: Activity = { processes: [], delegations: [tree] }
  const shown = await frame(panel, value)
  // The selected (first) child's detail says who stopped it in words.
  expect(shown).toContain('stopped by you')
  for (const [n, words] of [
    [1, 'stopped by its parent'],
    [2, 'stopped: chat closed'],
    [3, 'stopped'],
  ] as const) {
    panel.key(value, key('j'))
    const next = await frame(panel, value)
    expect(next.split('\n').some(l => l.trim() === words || l.includes(` ${words}`))).toBe(true)
    expect(next).toContain(tree.children[n]?.goal ?? '')
  }
})

test("agents: a child's own agents hang under it and the parent's rail runs on past them", async () => {
  const parent = newSessionId()
  const running = { kind: 'running' as const, since: NOW - 20, activity: 'terminal', tools: 1 }
  const first = child(0, 'Survey shard 0', running)
  const middle = child(1, 'Survey shard 1', running)
  const last = child(2, 'Survey shard 2', { kind: 'succeeded', summary: 'Clean.', at: NOW, duration_s: 3 })
  const top: Delegation = {
    id: 'top',
    parent,
    mode: 'background',
    call: null,
    started_at: NOW - 30,
    children: [first, middle, last],
  }
  const under: Delegation = {
    id: 'under',
    parent: middle.session ?? parent,
    mode: 'sync',
    call: null,
    started_at: NOW - 15,
    children: [child(0, 'Shard 1a', running)],
  }
  const shown = (await frame(new WorkPanel('agents'), { processes: [], delegations: [top, under] })).split(
    '\n',
  )
  const at = shown.findIndex(l => l.includes('Shard 1a'))
  expect(shown[at]).toMatch(/^ {2}│ {2}└─ ◐ Shard 1a/)
  expect(shown[at + 1]).toMatch(/^ {2}└─ ✓ Survey shard 2/)
})

test('agents: the selected child says what it spent, and with the agents below it (core R4)', async () => {
  const parent = newSessionId()
  const running = { kind: 'running' as const, since: NOW - 20, activity: 'terminal', tools: 1 }
  const spent = (input: number, output: number, calls: number) => ({
    input,
    output,
    cache_read: 0,
    reasoning: 0,
    calls,
  })
  const lead = { ...child(0, 'Lead the survey', running), tokens: spent(12_000, 1_500, 4) }
  const top: Delegation = {
    id: 'top',
    parent,
    mode: 'sync',
    call: null,
    started_at: NOW - 30,
    children: [lead],
  }
  const under: Delegation = {
    id: 'under',
    parent: lead.session ?? parent,
    mode: 'sync',
    call: null,
    started_at: NOW - 15,
    children: [
      { ...child(0, 'Shard a', running), tokens: spent(20_000, 2_000, 3) },
      { ...child(1, 'Shard b', running), tokens: spent(8_000, 500, 1) },
    ],
  }
  const shown = await frame(new WorkPanel('agents'), { processes: [], delegations: [top, under] }, 160, 30)
  expect(shown).toContain('tokens 12k in · 2k out · 4 calls')
  expect(shown).toContain('with 2 below: 40k in · 4k out · 8 calls')
})
