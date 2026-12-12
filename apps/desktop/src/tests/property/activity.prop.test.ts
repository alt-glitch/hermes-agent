import { expect, spyOn, test } from 'bun:test'
import { newSessionId, SessionActivity, WireClient, type Activity, type Delegation } from '@hermes/wire'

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
