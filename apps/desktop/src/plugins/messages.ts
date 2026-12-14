/** Inside the opaque frame only a private MessagePort reaches the host. The host
 * validates every message. It offers no generic request or navigation operation. */
import { s } from '@hermes/desktop-ipc'

import { slug } from './discovery'

const slot = s.object({
  id: s.string({ pattern: slug }),
  title: s.string({ min: 1, max: 128 }),
  kind: s.literal('route', 'settings', 'status', 'command'),
})

export const notice = s.union(
  s.object({
    kind: s.literal('ready'),
    name: s.string({ min: 1, max: 120 }),
    slots: s.array(slot, { max: 100 }),
  }),
  s.object({ kind: s.literal('save'), values: s.string({ max: 256 * 1024 }) }),
  s.object({ kind: s.literal('failure'), message: s.string({ max: 1000 }) }),
  s.object({
    kind: s.literal('notify'),
    level: s.literal('error', 'warning', 'info', 'success'),
    message: s.string({ min: 1, max: 500 }),
  }),
  s.object({ kind: s.literal('navigate'), path: s.string({ min: 1, max: 512 }) }),
)

export type Slot = s.Infer<typeof slot>
/** Pages share a route namespace. A settings subpage can have the same
 * local name as its status chip or command. */
export function slotKey(kind: Slot['kind'], id: string): string {
  return (kind === 'status' || kind === 'command' ? kind : 'page') + '/' + id
}
export type Notice = s.Infer<typeof notice>

export type Instruction =
  | { kind: 'run'; id: string }
  | { kind: 'show'; id: string }
  | { kind: 'dispose' }
  | { kind: 'gateway'; state: 'open' | 'closed' }

export interface Load {
  readonly id: string
  readonly source: string
  readonly values: string | null
}
