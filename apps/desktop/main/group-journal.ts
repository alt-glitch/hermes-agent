/** Persist before dispatch, including across forced exit. The CAS runs at the file
 * owner. No chat text goes through preference broadcasts or into the logs. */
import { createHash, randomUUID } from 'node:crypto'
import { join } from 'node:path'
import { groupIntent, s, type GroupJournalView, type GroupRecord, type ParamsOf } from '@hermes/desktop-ipc'
import { readDoc, replaceDoc, withLock } from './shared-file.ts'
import type { BackendTarget } from './connections/target.ts'

const digest = (input: string) => createHash('sha256').update(input).digest('hex')
const record = s.object({ version: s.string({ min: 1, max: 200 }), key: s.string(), post: groupIntent })
const unreadable = () => new Error('The saved group message could not be verified. Its file was left intact.')
const identifier = /^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/

/** A connection name can be re-used with another server. Do not put credentials in the key. */
export function groupEndpoint(target: BackendTarget): string {
  if (target.kind === 'local') return 'local'
  if (target.kind === 'ssh') return digest(JSON.stringify([target.kind, target.ssh]))
  const url = URL.parse(target.url)
  return digest(JSON.stringify([target.kind, url?.origin, url?.pathname, target.accountId, target.agentId]))
}

/** Older group posts supply an event id directly. Converting it to a request id
 * would post it twice. Show a reviewable record, never manufacture a retry. */
function previous(raw: unknown, gateway: string, profile: string, room: string): GroupRecord {
  if (!s.isRecord(raw)) throw unreadable()
  const binding = raw['binding']
  const params = raw['params']
  if (
    !s.isRecord(binding) ||
    binding['connectionId'] !== gateway ||
    binding['profile'] !== profile ||
    binding['roomId'] !== room ||
    !s.isRecord(params) ||
    params['room_id'] !== room
  )
    throw unreadable()
  const payload = params['payload']
  const event = params['event_id']
  if (!s.isRecord(payload) || typeof event !== 'string' || !identifier.test(event)) throw unreadable()
  const text = payload['text'] ?? ''
  const attachments = payload['attachments'] ?? []
  if (typeof text !== 'string' || text.length > 65536 || !Array.isArray(attachments)) throw unreadable()
  return {
    version: digest(JSON.stringify(raw)),
    previous: { text, event, attachments: attachments.length > 0 },
  }
}

export function groupJournal(
  directory: string,
  origin: string,
  input: ParamsOf<'group.pending'>,
  authorize: () => string,
): Promise<GroupJournalView> {
  const { room, profile, target, change } = input
  if (!identifier.test(room)) throw new Error('Invalid group room.')
  const file = join(directory, 'prepared-submissions-' + digest(origin) + '.json')
  const endpoint = authorize()
  const key = JSON.stringify(['group-post-v1', target.gateway, endpoint, profile, room])
  const old = JSON.stringify(['canonical-group-send-v1', target.gateway, profile, room])
  return withLock(file, stillOurs => {
    if (authorize() !== endpoint) throw new Error('The active gateway has changed.')
    const { doc, corrupt } = readDoc(file)
    if (corrupt) throw unreadable()
    let current: GroupRecord | null = null
    if (doc && Object.hasOwn(doc, key)) {
      const entry = record.parse(doc[key])
      if (!entry.ok || entry.value.key !== key || !identifier.test(entry.value.post.request))
        throw unreadable()
      current = { version: entry.value.version, post: entry.value.post }
    } else if (doc && Object.hasOwn(doc, old)) {
      current = previous(doc[old], target.gateway, profile, room)
    }
    if (!change || change.expected !== (current?.version ?? null)) return { applied: false, current }
    const next = { ...doc }
    if (current && 'previous' in current) {
      if (change.next) throw new Error('Review the earlier group message before sending.')
      delete next[old]
    } else if (change.next) {
      if (
        !identifier.test(change.next.request) ||
        (!change.next.text.trim() && !change.next.files?.length) ||
        Buffer.byteLength(change.next.text) > 65536
      )
        throw new Error('Group messages need an identifier and at most 64 KiB of text.')
      const saved = { version: randomUUID(), post: change.next }
      next[key] = { key, ...saved }
      replaceDoc(file, next, false, stillOurs)
      return { applied: true, current: saved }
    } else delete next[key]
    replaceDoc(file, next, false, stillOurs)
    return { applied: true, current: null }
  })
}
