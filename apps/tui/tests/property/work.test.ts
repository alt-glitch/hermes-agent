import { expect, test } from 'bun:test'
import { newSessionId, parseId, type Delegation, type Process } from '@hermes/wire'
import { WorkPanel } from '../../src/run/work'
import { DARK } from '../../src/view/theme'

function job(n: number, done = false): Process {
  const id = parseId('ProcId', `proc_${String(n).padStart(12, '0')}`)
  if (id === null) throw new Error(String(n))
  return {
    id,
    command: `build-${n}`,
    cwd: '/work',
    backend: 'local',
    pty: false,
    started_by: { session: 'parent', turn: 1, via: 'terminal' },
    started_at: n,
    notify: false,
    heartbeat_s: 0,
    persist: false,
    state: done ? { kind: 'exited', code: 0, at: 60 } : { kind: 'running', since: n },
    output: { seen: 0, kept: 0, tail: '', tail_cut: 0, truncated: false, receipt: null, read: false },
    watch: { patterns: [], hits: 0, off: null },
  }
}

test('a completion or new job never transfers the stop key to another process', () => {
  const processes = Array.from({ length: 30 }, (_, i) => job(i))
  const initial = { processes, delegations: [] }
  for (let target = 0; target < processes.length; target++) {
    const panel = new WorkPanel('processes')
    panel.panel(initial, 80, 12, DARK)
    panel.move(initial, processes.length - 1 - target)
    const next = { ...initial, processes: [...processes.map((_, i) => job(i, i > target)), job(40)] }
    const rows = panel.panel(next, 60, 10, DARK)
    const selected = rows.map(line => line.map(s => s.text).join('')).find(line => line.includes('▸'))
    expect(selected).toContain(`build-${target} `)
    expect(panel.running(next)).toBe(job(target).id)
    const ended = { ...next, processes: next.processes.map((p, i) => (i === target ? job(i, true) : p)) }
    panel.panel(ended, 80, 12, DARK)
    expect(panel.running(ended)).toBeNull()
  }
})

const key = (name: string) => ({
  name,
  text: name.length === 1 ? name : '',
  ctrl: false,
  alt: false,
  shift: false,
})

test('replayed history and another run of the same child cannot take its stop key or steering draft', () => {
  const parent = newSessionId()
  const session = newSessionId()
  const run = (id: string): Delegation => ({
    id,
    parent,
    mode: 'background',
    call: null,
    started_at: 1,
    children: [
      {
        index: 0,
        goal: 'count',
        subagent: 'same-worker',
        model: 'm',
        session,
        state: { kind: 'running', activity: null, since: 1, tools: 0 },
      },
    ],
  })
  const panel = new WorkPanel('agents')
  const initial = { processes: [], delegations: [run('selected')] }
  panel.panel(initial, 80, 10, DARK)
  const replay = { processes: [], delegations: [run('earlier'), run('selected')] }
  panel.panel(replay, 36, 10, DARK)
  expect(panel.key(replay, key('x'))).toMatchObject({ kind: 'control', target: { delegation: 'selected' } })
  panel.key(replay, key('s'))
  panel.editor?.paste('notes only')
  const replaced = { processes: [], delegations: [run('another')] }
  panel.panel(replaced, 80, 10, DARK)
  expect(panel.key(replaced, key('return'))).toMatchObject({
    kind: 'control',
    target: { delegation: 'selected' },
    action: { kind: 'steer', message: 'notes only' },
  })
})

function child(index: number, session: ReturnType<typeof newSessionId>, kind: 'running' | 'succeeded') {
  return {
    index,
    goal: `goal ${index}`,
    subagent: `worker-${session}`,
    model: 'm',
    session,
    state:
      kind === 'running'
        ? ({ kind: 'running', activity: null, since: 1, tools: 0 } as const)
        : ({ kind: 'succeeded', summary: 'ok', at: 2, duration_s: 1 } as const),
  }
}

test("k and j move like main's agents overlay; no key that moves ever stops work", () => {
  const parent = newSessionId()
  const kids = [newSessionId(), newSessionId(), newSessionId()]
  const value = {
    processes: [job(1), job(2)],
    delegations: [
      {
        id: 'd',
        parent,
        mode: 'sync',
        call: null,
        started_at: 1,
        children: kids.map((s, i) => child(i, s, 'running')),
      } satisfies Delegation,
    ],
  }
  for (const tab of ['agents', 'processes'] as const) {
    const panel = new WorkPanel(tab)
    panel.panel(value, 80, 12, DARK)
    for (const name of ['k', 'j', 'k', 'up', 'down']) expect(panel.key(value, key(name))).toBeUndefined()
  }
  const panel = new WorkPanel('agents')
  panel.panel(value, 80, 12, DARK)
  panel.key(value, key('j'))
  panel.panel(value, 80, 12, DARK)
  expect(panel.key(value, key('x'))).toMatchObject({ kind: 'control', target: { child: { index: 1 } } })
})

test('X stops the selected agent and every live agent below it, deepest first', () => {
  const root = newSessionId()
  const [a, b, c, d] = [newSessionId(), newSessionId(), newSessionId(), newSessionId()]
  const value = {
    processes: [],
    delegations: [
      {
        id: 'top',
        parent: root,
        mode: 'sync',
        call: null,
        started_at: 1,
        children: [child(0, a, 'running'), child(1, d, 'running')],
      },
      {
        id: 'mid',
        parent: a,
        mode: 'sync',
        call: null,
        started_at: 2,
        children: [child(0, b, 'running'), child(1, c, 'succeeded')],
      },
      {
        id: 'low',
        parent: b,
        mode: 'sync',
        call: null,
        started_at: 3,
        children: [child(0, newSessionId(), 'running')],
      },
    ] satisfies Delegation[],
  }
  const panel = new WorkPanel('agents')
  panel.panel(value, 80, 20, DARK)
  const action = panel.key(value, key('X'))
  expect(action?.kind).toBe('subtree')
  const targets = action?.kind === 'subtree' ? action.targets.map(t => t.delegation) : []
  // The settled grandchild is skipped; the sibling `d` is not below the selection; the selection goes last.
  expect(targets).toEqual(['low', 'mid', 'top'])
})
