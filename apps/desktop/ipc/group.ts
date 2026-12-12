/** A renderer can change only the room it observed, on the current machine.
 * Each successful change returns a new version, including a retry of identical words. */
import { id, invoke, out, profileId, windowTarget } from './define.ts'
import * as s from './schema.ts'

const integer = s.number({ int: true, min: 0, max: Number.MAX_SAFE_INTEGER })
export const groupIntent = s.object({
  request: id,
  text: s.string({ min: 1, max: 65536 }),
  revision: integer,
  epoch: integer,
  attempts: integer,
})

export type GroupIntent = s.Infer<typeof groupIntent>
export type GroupRecord =
  | { readonly version: string; readonly post: GroupIntent }
  | {
      readonly version: string
      readonly previous: { readonly text: string; readonly event: string; readonly attachments: boolean }
    }
export interface GroupJournalView {
  readonly applied: boolean
  readonly current: GroupRecord | null
}

export const groupPending = invoke(
  s.object({
    target: windowTarget,
    profile: profileId,
    room: id,
    change: s.optional(s.object({ expected: s.nullable(id), next: s.nullable(groupIntent) })),
  }),
  out<GroupJournalView>(),
)
