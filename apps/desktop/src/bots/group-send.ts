import {
  isProfileId,
  type Bridge,
  type GroupIntent,
  type GroupRecord,
  type ParamsOf,
  type GroupJournalView,
} from '@hermes/desktop-ipc'
import {
  decode,
  newRequestId,
  RpcError,
  UnsentRequestError,
  type Group,
  type GroupLog,
  type RoomId,
  type WireClient,
} from '@hermes/wire'
import type { Backends } from '../app/backends'

type Change = ParamsOf<'group.pending'>['change']
type Journal = (change?: Change) => Promise<GroupJournalView>

export function roomJournal(bridge: Bridge, backends: Backends, room: RoomId): Journal {
  const profile = backends.home()
  const target = backends.terminal
  return async change => {
    if (
      !target ||
      !isProfileId(profile) ||
      target.gateway !== backends.connection ||
      target.generation !== backends.terminal?.generation ||
      backends.home() !== profile
    )
      throw new Error('Group recovery needs the current connection and profile.')
    return bridge.invoke('group.pending', {
      target: { gateway: target.gateway, generation: target.generation },
      room,
      profile,
      ...(change ? { change } : {}),
    })
  }
}

export function matchesRoom(group: Group, post: GroupIntent): boolean {
  return group.local && post.epoch === group.epoch && post.revision === group.revision
}

/** RoomBook.post stores one event under the hash of the request, independent
 * of the reply reaching us. An identical string from another post proves nothing. */
export async function admitted(
  log: { events: GroupLog['events']; epoch: number },
  post: GroupIntent,
): Promise<boolean> {
  if (log.epoch !== post.epoch) return false
  const bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(post.request))
  const event =
    'user-' + Array.from(new Uint8Array(bytes, 0, 20), n => n.toString(16).padStart(2, '0')).join('')
  return log.events.some(
    item => item.kind === 'message.user' && item.event_id === event && item.text === post.text.trim(),
  )
}

const refused = (error: unknown) =>
  error instanceof UnsentRequestError ||
  (error instanceof RpcError &&
    ['conflict', 'not_found', 'unsupported', 'invalid_params', 'method_not_found'].includes(error.kind))

interface Submit {
  readonly group: Group
  readonly client: WireClient
  readonly journal: Journal
  readonly current: GroupRecord | null
  readonly text: string
  readonly files: readonly { readonly attachment_id: string; readonly name: string }[]
  readonly retry: boolean
  readonly active: () => boolean
  readonly saved: (entry: GroupRecord | null) => void
}

/** Only a click reaches here. An unconfirmed earlier attempt survives even a
 * definitive refusal of a later attempt. A lost CAS never authorizes a post. */
export async function submitGroup({
  group,
  client,
  journal,
  current,
  text,
  files,
  retry,
  active,
  saved,
}: Submit) {
  const previous = current && 'post' in current ? current.post : null
  if (
    (current && !previous) ||
    retry !== !!previous?.attempts ||
    (retry && previous && !matchesRoom(group, previous))
  )
    return 'changed'
  const hello = client.hello
  if (!hello || !active()) return 'changed'
  const exact =
    retry && previous
      ? previous
      : {
          request: newRequestId(),
          text,
          epoch: group.epoch,
          revision: group.revision,
          attempts: 0,
          ...(files.length
            ? { files: files.map(({ attachment_id, name }) => ({ attachment_id, name })) }
            : {}),
        }
  const { attempts, epoch, revision } = exact
  const request = decode('GroupPost', {
    room_id: group.room_id,
    epoch,
    revision,
    request: exact.request,
    text: exact.text,
    files: (exact.files ?? []).map(file => file.attachment_id),
  })
  const reserved = await journal({
    expected: current?.version ?? null,
    next: { ...exact, attempts: attempts + 1 },
  })
  const record = reserved.current
  saved(record)
  if (!reserved.applied || !record) return 'changed'

  try {
    if (client.hello !== hello || !active()) throw new UnsentRequestError()
    await client.call('groups.send', request)
  } catch (error) {
    if (!refused(error)) return 'uncertain'
    const withdrawn = await journal({ expected: record.version, next: exact })
    saved(withdrawn.current)
    if (!withdrawn.applied) return 'changed'
    return attempts > 0 ? 'uncertain' : 'refused'
  }
  try {
    const completed = await journal({ expected: record.version, next: null })
    saved(completed.current)
  } catch {
    // A failed local cleanup cannot undo a server acknowledgement. Keep
    // this entry read-only until a fresh log can verify and retire it.
    return 'acknowledged'
  }
  return 'sent'
}
