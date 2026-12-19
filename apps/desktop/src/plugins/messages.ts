/** Inside the opaque frame only a private MessagePort reaches the host. The host
 * validates every message. It offers no generic request or navigation operation. */
import { s } from '@hermes/desktop-ipc'

import { slug } from './discovery'

/** JSON text of one `ctx.rpc` call's params or result (the wire's own limit is 1 MiB). */
export const RPC_LIMIT = 768 * 1024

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
  // `ctx.rpc`: one of the plugin's own `[[rpc]]` methods on the connected Hermes (the host names the plugin).
  s.object({
    kind: s.literal('rpc'),
    call: s.number({ int: true, min: 0 }),
    method: s.string({ min: 1, max: 128 }),
    params: s.string({ max: RPC_LIMIT }),
  }),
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
  | { kind: 'rpc'; call: number; ok: true; result: string }
  | { kind: 'rpc'; call: number; ok: false; error: string }
  /** `ctx.onEvent`: an event of the plugin's own (`runtime.eventFor`) in conversation *session*; JSON text. */
  | { kind: 'event'; type: string; session: string; payload: string }

export interface Load {
  readonly id: string
  readonly source: string
  readonly values: string | null
}
