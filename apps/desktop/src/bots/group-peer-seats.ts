/**
 * The group page's members on other computers (main's renewPeers and the not-joined rows): each one's state as the
 * group's gateway reports it, a renewal of a joined member's grant before it stops starting turns and of one whose
 * access ended, and Retry for a member that never joined or could not be seated again. Seating goes through the
 * member's own connection (`seatPeer`); the grant only passes through this window.
 */

import { parseId, type Group, type GroupMember, type PeerRoute, type RoomId } from '@hermes/wire'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { useCommands } from '../commands/commands'
import { peerCandidates, renewalsDue, seatPeer, startAgainWithout, uniqueGroupName } from './group-peers'
import { windowRelayHost } from './relay-host'

export interface PeerSeats {
  /** Each pinned member's route; absent while the group has none. */
  readonly routes: ReadonlyMap<string, PeerRoute>
  /** Why the last seat attempt for a member failed, by member id. */
  readonly failed: ReadonlyMap<string, string>
  readonly seating: ReadonlySet<string>
  retry(member: GroupMember): void
  /** main's "Start new group chat without": throws (with the reason) when nothing was started. */
  startWithout(member: GroupMember): Promise<void>
}

export const usePeerSeats = (
  group: Group | null,
  routes: readonly PeerRoute[],
  reload: () => void,
  discussion?: string,
): PeerSeats => {
  const { bridge, backends, t, toasts } = useServices()
  const { bots } = useCommands()
  // The stored list itself: a selector that maps it would answer a new array each read and never settle.
  const listed = useStore(bots.groups.state, state => state.value?.groups)
  // The new group's id for each member left out, kept until it ends the original: a retry reuses it.
  const intents = useRef(new Map<string, { room: RoomId; name: string }>())
  const pinned = !!group?.members.some(member => member.peer)
  const sockets = useMemo(
    () => (pinned ? windowRelayHost(bridge, backends) : null),
    [pinned, bridge, backends],
  )
  useEffect(() => () => sockets?.close(), [sockets])
  const tried = useRef(new Map<string, number>())
  const [failed, setFailed] = useState<ReadonlyMap<string, string>>(new Map())
  const [seating, setSeating] = useState<ReadonlySet<string>>(new Set())
  const current = useRef(group)
  current.current = group

  const seat = useCallback(
    async (ids: readonly string[]) => {
      const room = current.current
      if (!sockets || !room || !ids.length) return
      const now = Date.now() / 1000
      for (const id of ids) tried.current.set(id, now)
      setSeating(old => new Set([...old, ...ids]))
      try {
        const home = await backends.client()
        const candidates = await peerCandidates(sockets, backends.connection)
        const results = await Promise.all(
          room.members
            .filter(member => member.peer && ids.includes(member.peer.member_id))
            .map(
              async member =>
                [
                  member.peer?.member_id ?? '',
                  await seatPeer(sockets, home, room, member, candidates),
                ] as const,
            ),
        )
        setFailed(old => {
          const next = new Map(old)
          for (const [id, outcome] of results) {
            if (outcome) next.set(id, outcome.reason)
            else next.delete(id)
          }
          return next
        })
      } catch (error) {
        setFailed(old => new Map([...old, ...ids.map(id => [id, String(error)] as const)]))
      } finally {
        setSeating(old => new Set([...old].filter(id => !ids.includes(id))))
        reload()
      }
    },
    [sockets, backends, reload],
  )

  // Renew by itself only what main renews: joined members near their grant's end, and ones whose access ended.
  // The key names the due members, so a poll that returns the same routes seats nobody again.
  const due = renewalsDue(routes, Date.now() / 1000, tried.current).join('\0')
  const local = !!group?.local
  useEffect(() => {
    if (due && local) void seat(due.split('\0'))
  }, [due, local, seat])

  const startWithout = async (member: GroupMember) => {
    const room = current.current
    if (!sockets || !room) return
    const leaving = member.peer?.member_id ?? member.profile
    const known = intents.current.get(leaving)
    const id = known?.room ?? parseId('RoomId', crypto.randomUUID())
    if (!id) return
    const intent = known ?? {
      room: id,
      name: uniqueGroupName(room.name, new Set([room.name, ...(listed ?? []).map(row => row.name)])),
    }
    intents.current.set(leaving, intent)
    const home = await backends.client()
    const candidates = await peerCandidates(sockets, backends.connection)
    const started = await startAgainWithout(sockets, home, room, leaving, intent, candidates, discussion)
    void bots.groups.load(backends.home())
    if (started.ended) {
      intents.current.delete(leaving)
    } else {
      const reason = started.unjoined.length
        ? started.unjoined.map(row => `@${row.member.handle} (${row.reason})`).join(', ') +
          ' ' +
          t.t('plugins.hermesBots.canonical.peerStartWithoutRetry')
        : started.disbandError || t.t('plugins.hermesBots.canonical.disbandUnconfirmed')
      toasts.show({
        kind: 'warning',
        message: t.t('plugins.hermesBots.canonical.peerStartWithoutKept', { reason }),
      })
    }
    bots.group(started.group.room_id)
  }

  return {
    startWithout,
    routes: new Map(routes.map(route => [route.member_id, route])),
    failed,
    seating,
    retry: member => {
      if (member.peer) void seat([member.peer.member_id])
    },
  }
}
