import type { GroupEvent, GroupLog, RoomId } from '@hermes/wire'
import type { Backends } from '../app/backends'

/** One cursor for one open room. An authority change invalidates all previous pages.
 * Reading to the first advertised high-water mark avoids chasing a busy conversation. */
export async function readGroup(
  backends: Backends,
  room: RoomId,
  previous: GroupLog | null,
  signal: AbortSignal,
): Promise<GroupLog> {
  const client = await backends.client()
  let epoch = previous?.group.epoch ?? 0
  let after = previous?.events.at(-1)?.seq ?? 0
  let end: number | undefined
  const additional: GroupEvent[] = []
  let retained = previous?.events ?? []
  for (;;) {
    signal.throwIfAborted()
    // oxlint-disable-next-line no-await-in-loop -- each page supplies the next cursor
    const log = await client.call('groups.log', { room_id: room, after, epoch })
    if (log.group.room_id !== room) throw new Error('Received history from a different group.')
    if (epoch !== log.group.epoch) {
      retained = []
      additional.length = 0
      after = 0
      epoch = log.group.epoch
      end = undefined
    }
    end ??= log.group.latest
    for (const event of log.events) {
      if (event.seq <= after) throw new Error('The group history cursor did not advance.')
      after = event.seq
      additional.push(event)
    }
    if (after >= end) {
      return { ...log, events: additional.length === 0 ? retained : retained.concat(additional) }
    }
    if (!log.events.length) throw new Error('The gateway did not return the full group history.')
  }
}
