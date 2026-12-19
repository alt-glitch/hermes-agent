import type { Group, GroupAssignment, GroupEvent, GroupLog, GroupMember, RoomId } from '@hermes/wire'
import type { Translator } from '../i18n/load'
import type { Backends } from '../app/backends'
import { cursorPages } from '../core/cursor-pages'

/** Keep a contiguous prefix of one authority's room. A page may bring newer
 * events, but stop at the first advertised end instead of chasing active posts. */
export async function readGroup(
  backends: Pick<Backends, 'client'>,
  room: RoomId,
  previous: GroupLog | null,
  signal: AbortSignal,
): Promise<GroupLog> {
  signal.throwIfAborted()
  const client = await backends.client()
  const hello = client.hello
  const prior = previous?.group.room_id === room ? previous : null
  let epoch = prior?.group.epoch ?? 0
  let retained = prior?.events ?? []
  let after = retained.at(-1)?.seq ?? 0
  const additional: GroupEvent[] = []
  let end: number | undefined
  let last: GroupLog | undefined
  const read = (cursor: number | null) =>
    client.call('groups.log', { room_id: room, after: cursor ?? after, epoch })
  function next(log: GroupLog) {
    const group = log.group
    if (group.room_id !== room) throw new Error('Received history from a different group.')
    if (
      !hello ||
      hello !== client.hello ||
      (last && (epoch !== group.epoch || group.latest < last.group.latest))
    )
      throw new Error('Group history changed during refresh. Retry to read it again.')
    if (!Number.isSafeInteger(group.latest) || group.latest < 0)
      throw new Error('The gateway returned an invalid group history cursor.')
    end ??= group.latest
    if (epoch !== group.epoch || after > group.latest) {
      // An epoch mismatch already asks the gateway for page one. A restored
      // shorter log within the same epoch needs an explicit read from zero.
      const rewind = epoch === group.epoch
      epoch = group.epoch
      retained = []
      after = 0
      if (rewind && group.latest > 0) return 0
    }
    for (const event of log.events) {
      if (event.seq !== after + 1 || event.seq > group.latest)
        throw new Error('The gateway returned a gap or overlap in the group history.')
      after = event.seq
      additional.push(event)
    }
    if (after >= end) return null
    if (!log.events.length) throw new Error('The gateway did not return the full group history.')
    return after
  }
  for await (const page of cursorPages(read, next, { signal })) last = page
  signal.throwIfAborted()
  if (!last) throw new Error('No group history received.')
  return { ...last, events: additional.length === 0 ? retained : retained.concat(additional) }
}

/** A member's id in the group log: a local member's profile, a member on another computer its own id. */
export const memberId = (member: GroupMember): string => member.peer?.member_id ?? member.profile

export function assignmentLabel(t: Translator, group: Group, assignment: GroupAssignment): string | null {
  const byLead = assignment.lead_member_id !== null
  const label = (id: string) => {
    const member = group.local && group.members.find(m => memberId(m) === id)
    return member ? member.display_name || member.handle : byLead ? id : ''
  }
  const names = assignment.member_ids.map(label).filter(Boolean).join(', ')
  if (assignment.lead_member_id !== null) {
    const lead = label(assignment.lead_member_id)
    return assignment.fallback
      ? t.t('plugins.hermesBots.canonical.assignmentFallback', { lead })
      : t.t('plugins.hermesBots.canonical.assignment', { lead, names })
  }
  if (assignment.fallback) return t.t('plugins.hermesBots.canonical.routedFallback')
  if (!assignment.member_ids.length) return t.t('plugins.hermesBots.canonical.routedEveryone')
  return names ? t.t('plugins.hermesBots.canonical.routedTo', { names }) : null
}
