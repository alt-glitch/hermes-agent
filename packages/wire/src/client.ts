// A typed JSON-RPC client for the Hermes wire, over any line or message transport.
//
// - `call(method, params)` is typed by the generated `Methods` map and checks the result's shape.
// - `follow(session, onEvent)` delivers a stream's events exactly once and in seq order. The
//   client keeps (epoch, seq) per stream; frames at or below the cursor are dropped, and a gap
//   makes it ask the server to replay from the cursor. Reconnecting is `attach(newTransport)`:
//   it says hello again and re-follows every stream from its cursor, so nothing is lost and
//   nothing is applied twice.
// - Reconnect policy (when and how often to dial) belongs to the caller.

import {
  EVENT_KINDS,
  METHODS,
  NO_PARAMS,
  PROTOCOL,
  type ErrorKind,
  type Event,
  type EventFrame,
  type Hello,
  type MethodName,
  type Params,
  type RequestId,
  type Result,
  type SessionId,
} from './contract'
import { parse, ShapeError } from './validate'

export interface Transport {
  send(text: string): void
  /** Register the handler for every message received; called once by the client. */
  listen(onMessage: (text: string) => void, onClose: (reason: string) => void): void
  close(): void
}

export class RpcError extends Error {
  constructor(
    readonly kind: ErrorKind | 'disconnected' | 'bad_response',
    message: string,
    readonly code = 0,
    readonly data: unknown = null,
  ) {
    super(message)
  }
}

type NoParams = (typeof NO_PARAMS)[number]
type Args<M extends MethodName> = M extends NoParams ? [params?: Params<M>] : [params: Params<M>]

export type EventHandler = (event: Event, frame: EventFrame) => void

interface Stream {
  epoch: string | null
  seq: number
  handlers: Set<EventHandler>
}

interface Pending {
  method: MethodName
  resolve: (value: never) => void
  reject: (error: RpcError) => void
}

const KNOWN_EVENTS: ReadonlySet<string> = new Set(EVENT_KINDS)

export class WireClient {
  private transport: Transport | null = null
  private nextId = 1
  private readonly pending = new Map<number, Pending>()
  private readonly streams = new Map<string, Stream>()
  hello: Hello | null = null

  constructor(
    private readonly options: { client: string; version?: string; onError?: (error: Error) => void },
  ) {}

  /** Use `transport` from now on: say hello, then re-follow every stream from its cursor. */
  async attach(transport: Transport): Promise<Hello> {
    this.detach('replaced')
    this.transport = transport
    transport.listen(
      (text) => this.receive(text),
      (reason) => {
        if (this.transport === transport) this.detach(reason)
      },
    )
    const hello = await this.call('hello', { protocol: PROTOCOL, client: this.options.client, version: this.options.version ?? '' })
    this.hello = hello
    await Promise.all([...this.streams.keys()].map((key) => this.refollow(key)))
    return hello
  }

  /** Drop the transport; pending calls fail with `disconnected`. Stream cursors are kept. */
  detach(reason = 'closed'): void {
    const transport = this.transport
    this.transport = null
    for (const pending of this.pending.values()) pending.reject(new RpcError('disconnected', reason))
    this.pending.clear()
    transport?.close()
  }

  call<M extends MethodName>(method: M, ...args: Args<M>): Promise<Result<M>> {
    const transport = this.transport
    if (transport === null) return Promise.reject(new RpcError('disconnected', 'not connected'))
    const id = this.nextId++
    return new Promise<Result<M>>((resolve, reject) => {
      this.pending.set(id, { method, resolve: resolve as (value: never) => void, reject })
      transport.send(JSON.stringify({ jsonrpc: '2.0', id, method, params: args[0] ?? {} }))
    })
  }

  /** Receive a stream's events (a session, or null for the server stream). Returns an unfollow. */
  async follow(session: SessionId | null, onEvent: EventHandler): Promise<() => void> {
    const key = session ?? ''
    let stream = this.streams.get(key)
    const first = stream === undefined
    if (stream === undefined) {
      stream = { epoch: null, seq: 0, handlers: new Set() }
      this.streams.set(key, stream)
    }
    stream.handlers.add(onEvent)
    if (first && this.transport !== null) await this.refollow(key)
    return () => {
      const current = this.streams.get(key)
      if (current === undefined) return
      current.handlers.delete(onEvent)
      if (current.handlers.size === 0) {
        this.streams.delete(key)
        if (this.transport !== null) void this.call('session.unfollow', { session }).catch(() => undefined)
      }
    }
  }

  /** The cursor held for a stream, for callers that persist it across restarts. */
  cursor(session: SessionId | null): { epoch: string | null; seq: number } | null {
    const stream = this.streams.get(session ?? '')
    return stream === undefined ? null : { epoch: stream.epoch, seq: stream.seq }
  }

  private async refollow(key: string): Promise<void> {
    const stream = this.streams.get(key)
    if (stream === undefined) return
    const session = (key === '' ? null : key) as SessionId | null
    await this.call('session.follow', {
      session,
      epoch: stream.epoch as Hello['epoch'] | null,
      after: stream.epoch === null ? null : stream.seq,
    })
  }

  private receive(text: string): void {
    let message: { id?: number; method?: string; params?: unknown; result?: unknown; error?: { code: number; message: string; data?: { kind?: ErrorKind } } }
    try {
      message = JSON.parse(text)
    } catch {
      this.options.onError?.(new RpcError('bad_response', `not JSON: ${text.slice(0, 80)}`))
      return
    }
    if (message.method === 'event') {
      this.frame(message.params)
      return
    }
    const pending = typeof message.id === 'number' ? this.pending.get(message.id) : undefined
    if (pending === undefined || message.id === undefined) return
    this.pending.delete(message.id)
    if (message.error !== undefined) {
      const { code, message: text, data } = message.error
      pending.reject(new RpcError(data?.kind ?? 'internal', text, code, data ?? null))
      return
    }
    try {
      pending.resolve(parse(METHODS[pending.method].result, message.result) as never)
    } catch (error) {
      pending.reject(new RpcError('bad_response', `${pending.method}: ${(error as Error).message}`))
    }
  }

  private frame(params: unknown): void {
    const raw = params as EventFrame
    const stream = this.streams.get(raw?.session ?? '')
    if (stream === undefined) return
    const kind = (raw.event as { kind?: unknown } | undefined)?.kind
    // A reset is only ever the first frame of a follow, and replacing state is idempotent, so it
    // is always applied and moves the cursor to its seq.
    if (kind !== 'reset') {
      if (raw.epoch !== stream.epoch || raw.seq <= stream.seq) return // another epoch's, or already applied
      if (raw.seq !== stream.seq + 1) {
        void this.refollow(raw.session ?? '').catch((error) => this.options.onError?.(error))
        return
      }
    }
    stream.epoch = raw.epoch
    stream.seq = raw.seq
    if (typeof kind !== 'string' || !KNOWN_EVENTS.has(kind)) return // from a newer server: skip, keep order
    let frame: EventFrame
    try {
      frame = parse<EventFrame>('EventFrame', raw)
    } catch (error) {
      this.options.onError?.(error instanceof ShapeError ? new RpcError('bad_response', error.message) : (error as Error))
      return
    }
    for (const handler of stream.handlers) handler(frame.event, frame)
  }
}

/** A fresh request id for a user action (Enter, branch, run command). Journal it before sending. */
export function newRequestId(): RequestId {
  return crypto.randomUUID() as RequestId
}

/** A fresh id for a conversation the user is starting. */
export function newSessionId(now = new Date()): SessionId {
  const pad = (n: number) => String(n).padStart(2, '0')
  const stamp = `${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}_${pad(now.getHours())}${pad(now.getMinutes())}${pad(now.getSeconds())}`
  return `${stamp}_${crypto.randomUUID().replaceAll('-', '').slice(0, 12)}` as SessionId
}
