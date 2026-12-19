/**
 * Agents on other saved connections in a group chat (main's canonical-group-peers.ts): this window's gateway hosts
 * the group; an agent another computer's gateway serves takes part through that gateway. Seating one takes three
 * steps, each on its own socket: that gateway says it can lend the agent (`groups.roomLink`: its catalog and
 * endpoint), the group pins the agent to that catalog when it is made, then that gateway mints a grant for the
 * seat (`groups.peer.invite`) and the home checks it live and keeps it (`groups.peer.register`). The grant only
 * passes through this window. If a step fails the member stays in the group, not joined, with the reason.
 */

import {
  parseId,
  RpcError,
  type Group,
  type GroupMember,
  type MemberId,
  type PeerRoute,
  type Profile,
  type RoomId,
  type RoomLink,
} from '@hermes/wire'

import type { RelayClient, RelayHost } from './relay'

/** Sockets to this window's gateway and to every other saved connection's (`connections.dial`). */
export type PeerSockets = Pick<RelayHost, 'connections' | 'client'>

/** An agent another saved connection's gateway serves, and whether that gateway can lend it to a group here. */
export interface PeerCandidate {
  readonly connection: string
  readonly connectionLabel: string
  readonly profile: string
  readonly label: string
  readonly link: RoomLink | { readonly enabled: false; readonly reason: 'unreachable' }
}

/** The agents of every other connection, each with its gateway's answer. One slow computer holds up no other. */
export const peerCandidates = async (sockets: PeerSockets, active: string): Promise<PeerCandidate[]> => {
  const others = (await sockets.connections()).filter(connection => connection.id !== active)
  const found = await Promise.all(
    others.map(async connection => {
      const listed = await sockets
        .client(connection.id, null)
        .then(client => client.call('profiles.list'))
        .catch(() => null)
      return Promise.all(
        (listed?.profiles ?? []).map(async (profile: Profile) => ({
          connection: connection.id,
          connectionLabel: connection.label,
          profile: profile.name,
          label: profile.display_name || profile.name,
          link: await sockets
            .client(connection.id, profile.name)
            .then(client => client.call('groups.roomLink'))
            .then(state => state.link)
            .catch(() => ({ enabled: false, reason: 'unreachable' }) as const),
        })),
      )
    }),
  )
  return found.flat()
}

/** Its seat in a new group: pinned to the gateway and catalog that answered; named apart from members here. */
export const peerMember = (candidate: PeerCandidate, taken: ReadonlySet<string>): GroupMember | null => {
  const link = candidate.link
  if (!link.enabled) return null
  const base = candidate.profile === 'default' ? 'hermes' : candidate.profile
  // main's rosterEntry: the member id is its handle, made distinct with its connection when another uses it.
  const handle = taken.has(base.toLowerCase())
    ? `${base}-${candidate.connection}`.replace(/[^A-Za-z0-9._:-]/g, '-')
    : base
  const memberId = parseId('MemberId', handle)
  if (!memberId) return null
  return {
    profile: candidate.profile,
    handle,
    display_name: `${candidate.label} (${candidate.connectionLabel})`,
    peer: {
      member_id: memberId,
      installation_id: link.installation_id,
      capability_digest: link.catalog_digest,
    },
  }
}

export interface Unjoined {
  readonly member: GroupMember
  readonly reason: string
}

/** A seat's grant starts turns for a day and its home may renew it for 30 (main's LIFETIME and HORIZON). */
const LIFETIME = { ttl_seconds: 86400, status_ttl_seconds: 30 * 86400 }

/** Seat (or seat again) one pinned member through its own gateway. Null when it joined, else why not. */
export const seatPeer = async (
  sockets: PeerSockets,
  home: RelayClient,
  group: Group,
  member: GroupMember,
  candidates: readonly PeerCandidate[],
): Promise<Unjoined | null> => {
  const pin = member.peer
  if (!pin) return null
  const candidate = candidates.find(
    c => c.profile === member.profile && c.link.enabled && c.link.installation_id === pin.installation_id,
  )
  if (!candidate) return { member, reason: 'peer_connection_missing' }
  try {
    const lender = await sockets.client(candidate.connection, candidate.profile)
    const grant = await lender.call('groups.peer.invite', {
      room_id: group.room_id,
      home_install_id: group.authority,
      authority_gateway_id: group.authority,
      authority_epoch: group.epoch,
      member_id: pin.member_id,
      ...LIFETIME,
    })
    // Only the gateway the group pinned may answer for the member (main: peer_gateway_changed).
    if (grant.installation_id !== pin.installation_id || grant.catalog_digest !== pin.capability_digest)
      return { member, reason: 'peer_gateway_changed' }
    await home.call('groups.peer.register', {
      room_id: group.room_id,
      member_id: pin.member_id,
      target_profile: grant.target_profile,
      grant: grant.grant,
      target_url: grant.endpoint_url,
      catalog: grant.catalog,
    })
    return null
  } catch (error) {
    return { member, reason: reasonOf(error) }
  }
}

/** Seat each pinned member of `group` through its own gateway (`candidates` names it). Returns who did not join. */
export const seatPeers = async (
  sockets: PeerSockets,
  home: RelayClient,
  group: Group,
  candidates: readonly PeerCandidate[],
): Promise<Unjoined[]> => {
  const results = await Promise.all(
    group.members.map(member => seatPeer(sockets, home, group, member, candidates)),
  )
  return results.filter((row): row is Unjoined => row !== null)
}

/** Seat a joined member again this long before its grant stops starting turns (main seats it each 20 h of 24). */
export const RENEW_BEFORE_S = 4 * 60 * 60
/** After a renewal that failed, wait this long before the next automatic one (main's RENEW_AGAIN_MS). */
export const RENEW_AGAIN_S = 5 * 60

/** The members to seat again by themselves now (main's renewPeers): joined ones whose grant ends soon, and ones
 *  whose access ended. One that never joined or is away keeps its row and its Retry. `tried`: when each member was
 *  last tried here. */
export const renewalsDue = (
  routes: readonly PeerRoute[],
  now: number,
  tried: ReadonlyMap<string, number>,
): MemberId[] =>
  routes
    .filter(route =>
      route.status === 'needs_reauthorization'
        ? true
        : route.status === 'ready' &&
          typeof route.renew_by === 'number' &&
          route.renew_by - now < RENEW_BEFORE_S,
    )
    .filter(route => now - (tried.get(route.member_id) ?? -Infinity) >= RENEW_AGAIN_S)
    .map(route => route.member_id)

/** A gateway's refusal reason (main's), else the error's text. */
const reasonOf = (error: unknown): string => {
  if (
    error instanceof RpcError &&
    typeof error.data === 'object' &&
    error.data !== null &&
    'reason' in error.data
  )
    return String(error.data.reason)
  return error instanceof Error ? error.message : String(error)
}

/** main's uniqueGroupChatName: the name, else the name with " 2", " 3"... (64 characters at most). */
export const uniqueGroupName = (base: string, taken: ReadonlySet<string>): string => {
  if (!taken.has(base)) return base
  for (let n = 2; n < 100; n++) {
    const suffix = ` ${n}`
    const candidate = base.slice(0, 64 - suffix.length) + suffix
    if (!taken.has(candidate)) return candidate
  }
  return base
}

export interface StartedAgain {
  readonly group: Group
  /** Members of the new group that did not join; the original is kept while any did not. */
  readonly unjoined: readonly Unjoined[]
  /** The original ended (disbanded) once every member of the new one joined. */
  readonly ended: boolean
  /** Why the original could not be disbanded, when every member joined. */
  readonly disbandError: string
}

/** main's startAgainWithout: a new group of the other members (under `room`, the same id on a retry), each pinned
 *  member seated again there; only when all joined does the original end. Earlier messages are not copied. */
export const startAgainWithout = async (
  sockets: PeerSockets,
  home: RelayClient,
  original: Group,
  leaving: string,
  next: { readonly room: RoomId; readonly name: string },
  candidates: readonly PeerCandidate[],
  /** The original's discussion in progress, if any: stopped before it is disbanded. */
  discussion?: string,
): Promise<StartedAgain> => {
  const members = original.members.filter(member => (member.peer?.member_id ?? member.profile) !== leaving)
  const group = await home.call('groups.create', { room_id: next.room, name: next.name, members })
  const unjoined = await seatPeers(sockets, home, group, candidates)
  if (unjoined.length) return { group, unjoined, ended: false, disbandError: '' }
  try {
    let version: Group = original
    if (discussion) {
      await home.call('groups.stop', { room_id: original.room_id, epoch: original.epoch, discussion })
      // The stop wrote to the group: disband the version it left.
      const read = { room_id: original.room_id, after: original.latest, epoch: original.epoch }
      version = (await home.call('groups.log', read)).group
    }
    const { room_id, epoch, revision, latest } = version
    await home.call('groups.disband', { room_id, epoch, revision, latest })
    return { group, unjoined, ended: true, disbandError: '' }
  } catch (error) {
    return { group, unjoined, ended: false, disbandError: reasonOf(error) }
  }
}
