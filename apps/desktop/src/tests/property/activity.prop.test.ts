import { expect, spyOn, test } from 'bun:test'
import { newSessionId, SessionActivity, WireClient, type Activity, type Delegation } from '@hermes/wire'
import fc from 'fast-check'

import { spawnTree } from '../../agents/tree'

test('a late list cannot regress the child event or bring back work from a previous server', async () => {
  const session = newSessionId()
  const client = new WireClient({ client: 'activity-test' })
  const call = spyOn(client, 'call')
  const queued: Delegation = {
    id: 'deleg_one',
    parent: session,
    mode: 'background',
    started_at: 1,
    children: [
      {
        index: 0,
        goal: 'count',
        model: null,
        subagent: 'sa-0',
        session: newSessionId(),
        state: { kind: 'queued' },
      },
    ],
  }
  const done: Delegation = {
    ...queued,
    children: queued.children.map(child => ({
      ...child,
      state: { kind: 'succeeded', summary: 'three', at: 2, duration_s: 1 },
    })),
  }
  const seen: Activity[] = []
  const work = new SessionActivity(session, value => seen.push(value))
  call
    .mockResolvedValueOnce({ processes: [] })
    .mockResolvedValueOnce({ delegations: [{ ...queued, id: 'stale' }] })
  const first = work.reset(client)
  const earlier = { ...queued, id: 'earlier', started_at: 0 }
  call.mockResolvedValueOnce({ processes: [] }).mockResolvedValueOnce({ delegations: [earlier, queued] })
  const second = work.reset(client)
  work.receive({ kind: 'delegation.changed', delegation: done })
  await Promise.all([first, second])
  expect(seen.at(-1)?.delegations).toEqual([earlier, done])
  expect(seen.some(value => value.delegations.some(d => d.id === 'stale'))).toBe(false)
})

test('switching chats keeps every live worker and only the current chat’s finished workers', () => {
  const states = fc.constantFrom(
    { kind: 'queued' } as const,
    { kind: 'running', since: 1, activity: 'read', tools: 1 } as const,
    { kind: 'interrupted', summary: null, at: 2, duration_s: 1 } as const,
    { kind: 'succeeded', summary: 'done', at: 2, duration_s: 1 } as const,
    { kind: 'failed', error: 'failed', at: 2, duration_s: 1 } as const,
    { kind: 'timed_out', error: 'late', at: 2, duration_s: 1 } as const,
  )
  const ids = [newSessionId(), newSessionId(), newSessionId()]
  fc.assert(
    fc.property(fc.array(fc.array(states), { minLength: 3, maxLength: 3 }), batches => {
      const chats = new Map(
        ids.map((parent, i) => {
          const tree: Delegation = {
            parent,
            id: 'same-id',
            mode: 'background',
            started_at: 1,
            children: (batches[i] ?? []).map((state, index) => ({
              index,
              state,
              session: null,
              model: null,
              goal: 'count',
              subagent: i + '/' + index,
            })),
          }
          return [parent, [tree]] as const
        }),
      )
      for (const current of [null, ...ids]) {
        const shown = spawnTree(chats, current).flatMap(group => group.workers.map(worker => worker.subagent))
        const expected = batches.flatMap((batch, i) =>
          batch.flatMap((step, j) =>
            current === ids[i] || step.kind === 'running' || step.kind === 'queued' ? [i + '/' + j] : [],
          ),
        )
        expect(shown).toEqual(expected)
      }
    }),
  )
})

test('spawn tree follows session links even if the nested call arrived first', () => {
  const root = newSessionId()
  const worker = newSessionId()
  const child = {
    index: 0,
    state: { kind: 'queued' as const },
    model: null,
    subagent: 'sa-1',
    goal: 'count',
  }
  const group: Delegation = {
    id: 'deleg_outer',
    mode: 'background',
    parent: root,
    started_at: 1,
    children: [{ ...child, session: worker }],
  }
  const nested: Delegation = {
    ...group,
    id: 'deleg_inner',
    parent: worker,
    children: [{ ...child, session: null }],
  }
  const shown = spawnTree(
    new Map([
      [worker, [nested]],
      [root, [group]],
    ]),
    root,
  )
  expect(shown.map(row => [row.delegation.id, row.depth])).toEqual([
    ['deleg_outer', 0],
    ['deleg_inner', 1],
  ])
})
