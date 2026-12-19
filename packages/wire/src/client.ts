// A typed JSON-RPC client for the Hermes wire, over any line or message transport.
//
// - `call(method, params)` is typed by the generated `Methods` map and decodes the result.
// - `follow(session, onEvent)` delivers a stream's events exactly once and in seq order. The
//   client keeps (epoch, seq) per stream; frames at or below the cursor are dropped, and a gap
//   makes it ask the server to replay from the cursor. Reconnecting is `attach(newTransport)`:
//   it says hello again and re-follows every stream from its cursor, so nothing is lost and
//   nothing is applied twice.
// - Reconnect policy (when and how often to dial) belongs to the caller.
//
// Everything the server sends is decoded here, once: the envelope by hand (`readEnvelope`), the
// frame header before the cursor moves (`readHeader`), then the event or result against its
// generated shape. Nothing past this file sees an unchecked value.

import {
  ERROR_CODES,
  EVENT_KINDS,
  METHODS,
  PROTOCOL,
  type NO_PARAMS,
  type Epoch,
  type ErrorKind,
  type Event,
  type EventFrame,
  type EventKind,
  type Hello,
  type MethodName,
  type Params,
  type Result,
  type SessionId,
  type Unfollow,
} from './contract'
import { assertShape, ShapeError } from './decode'
import { isId } from './ids'
import { isJson, isJsonObject, type JsonObject } from './json'

export type DesktopMethod = NonNullable<Params<'hello'>['desktop']>[number]
export interface DesktopEndpoint {
  readonly methods: readonly DesktopMethod[]
  handle(session: SessionId, method: DesktopMethod, args: JsonObject): Promise<JsonObject>
}

/** A Desktop handler refuses a `device.*` request with one of main's codes by throwing an error whose `code` is
 * 4403 (refused, unknown grant), 4404 (another device) or 4500 (could not run); any other failure is -32603. */
const refusalCode = (error: unknown): number => {
  const code = typeof error === 'object' && error !== null && 'code' in error ? error.code : undefined
  return code === 4403 || code === 4404 || code === 4500 ? code : -32603
}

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

/** No transport existed when this call was made. A disconnect after
 * dispatch has no such guarantee, even with the same error message. */
export class UnsentRequestError extends RpcError {
  constructor() {
    super('disconnected', 'not connected')
  }
}

type NoParams = (typeof NO_PARAMS)[number]
type Args<M extends MethodName> = M extends NoParams ? [params?: Params<M>] : [params: Params<M>]

export type EventHandler = (event: Event, frame: EventFrame) => void

interface Stream {
  epoch: Epoch | null
  seq: number
  handlers: Set<EventHandler>
  starting: Promise<void> | null
}

interface Pending {
  readonly method: MethodName
  /** Decodes the raw result as this call's result type and resolves the caller's promise. */
  readonly settle: (result: unknown) => void
  readonly reject: (error: RpcError) => void
}

/** What a server message is, read from its JSON-RPC envelope. */
type Envelope =
  | { readonly kind: 'request'; readonly id: string; readonly method: string; readonly params: unknown }
  | { readonly kind: 'event'; readonly params: unknown }
  /** Well-formed, but not for this client (another notification, or no id): ignored. */
  | { readonly kind: 'other' }
  | { readonly kind: 'result'; readonly id: number; readonly result: unknown }
  | { readonly kind: 'error'; readonly id: number; readonly error: RpcError }

/** The part of a frame the cursor logic needs, read before the event itself is decoded. */
interface Header {
  readonly session: SessionId | null
  readonly epoch: Epoch
  readonly seq: number
  readonly kind: string | null
}

const KNOWN_EVENTS: ReadonlySet<string> = new Set(EVENT_KINDS)

function isKnownEvent(kind: string | null): kind is EventKind {
  return kind !== null && KNOWN_EVENTS.has(kind)
}

function isErrorKind(value: unknown): value is ErrorKind {
  return typeof value === 'string' && Object.hasOwn(ERROR_CODES, value)
}

function readEnvelope(text: string): Envelope | null {
  let message: unknown
  try {
    message = JSON.parse(text)
  } catch {
    return null
  }
  if (typeof message !== 'object' || message === null) return null
  if ('method' in message && message.method === 'event') {
    return { kind: 'event', params: 'params' in message ? message.params : undefined }
  }
  if (
    'id' in message &&
    typeof message.id === 'string' &&
    message.id.startsWith('desktop:') &&
    'jsonrpc' in message &&
    message.jsonrpc === '2.0' &&
    'method' in message &&
    typeof message.method === 'string'
  ) {
    return {
      kind: 'request',
      id: message.id,
      method: message.method,
      params: 'params' in message ? message.params : undefined,
    }
  }
  if (!('id' in message) || typeof message.id !== 'number') return { kind: 'other' }
  if ('error' in message && typeof message.error === 'object' && message.error !== null) {
    const error = message.error
    const said = 'message' in error && typeof error.message === 'string' ? error.message : 'error'
    const code = 'code' in error && typeof error.code === 'number' ? error.code : 0
    const data = 'data' in error && error.data !== undefined ? error.data : null
    const kind =
      typeof data === 'object' && data !== null && 'kind' in data && isErrorKind(data.kind)
        ? data.kind
        : 'internal'
    return { kind: 'error', id: message.id, error: new RpcError(kind, said, code, data) }
  }
  return { kind: 'result', id: message.id, result: 'result' in message ? message.result : undefined }
}

function readHeader(params: unknown): Header | null {
  if (typeof params !== 'object' || params === null) return null
  if (!('seq' in params) || !Number.isInteger(params.seq) || typeof params.seq !== 'number') return null
  if (!('epoch' in params) || typeof params.epoch !== 'string' || !isId('Epoch', params.epoch)) return null
  const session = 'session' in params ? params.session : undefined
  let stream: SessionId | null
  if (session === null) stream = null
  else if (typeof session === 'string' && isId('SessionId', session)) stream = session
  else return null
  const event = 'event' in params ? params.event : undefined
  const kind =
    typeof event === 'object' && event !== null && 'kind' in event && typeof event.kind === 'string'
      ? event.kind
      : null
  return { session: stream, epoch: params.epoch, seq: params.seq, kind }
}

/** Throws `ShapeError` unless `value` is the result type of `method`. */
function assertResult<M extends MethodName>(method: M, value: unknown): asserts value is Result<M> {
  assertShape(METHODS[method].result, value)
}

function asError(error: unknown): Error {
  return error instanceof Error ? error : new Error(String(error))
}

/** A still-running local gateway can predate tours. Its literal decoder rejects hello before
 * establishing the session. Only that exact refusal permits a second, narrower greeting. */
const declinedGuidance = (error: unknown, requested: readonly DesktopMethod[]): boolean => {
  if (
    !(error instanceof RpcError) ||
    error.kind !== 'invalid_params' ||
    error.code !== ERROR_CODES.invalid_params
  )
    return false
  const data = error.data
  if (typeof data !== 'object' || data === null || !('path' in data)) return false
  return requested.some((method, index) => {
    if (method !== 'tour' && method !== 'tip.show') return false
    const path = `$.desktop[${index}]`
    const previous =
      "['preview.open', 'preview.close', 'preview.read', 'terminal.read', 'terminal.close', 'pane.reveal']"
    return data.path === path && error.message === `${path}: expected one of ${previous}, got '${method}'`
  })
}

export class WireClient {
  private transport: Transport | null = null
  private desktopMethods: readonly DesktopMethod[] | null = null
  private nextId = 1
  private readonly pending = new Map<number, Pending>()
  /** Keyed by session; `null` is the server stream. */
  private readonly streams = new Map<SessionId | null, Stream>()
  /** The `session.unfollow` calls not yet answered. */
  private readonly leaving = new Set<Promise<void>>()
  /** The end reason a stream's last release sends (`endWith`). */
  private readonly ending = new Map<SessionId, NonNullable<Unfollow['end_reason']>>()
  hello: Hello | null = null

  constructor(
    private readonly options: {
      client: string
      version?: string
      desktop?: DesktopEndpoint
      onError?: (error: Error) => void
      onDisconnect?: () => void
    },
  ) {}

  /** Use `transport` from now on: say hello, then re-follow every stream from its cursor. */
  async attach(transport: Transport, expectedProfile?: string): Promise<Hello> {
    this.detach('replaced')
    this.transport = transport
    transport.listen(
      text => {
        if (this.transport === transport) this.receive(text)
      },
      reason => {
        if (this.transport === transport) {
          this.detach(reason)
          this.options.onDisconnect?.()
        }
      },
    )
    try {
      let desktop = this.options.desktop?.methods
      const greet = () =>
        this.call('hello', {
          protocol: PROTOCOL,
          client: this.options.client,
          version: this.options.version ?? '',
          ...(desktop ? { desktop } : {}),
        })
      let hello: Hello
      try {
        hello = await greet()
      } catch (error) {
        if (!desktop || this.transport !== transport || !declinedGuidance(error, desktop)) throw error
        desktop = desktop.filter(method => method !== 'tour' && method !== 'tip.show')
        hello = await greet()
      }
      if (expectedProfile !== undefined && hello.profile !== expectedProfile) {
        throw new RpcError('bad_response', `Expected profile ${expectedProfile}, got ${hello.profile}.`)
      }
      if (this.transport !== transport) throw new RpcError('disconnected', 'replaced')
      this.hello = hello
      this.desktopMethods = desktop ?? null
      await Promise.all([...this.streams.keys()].map(key => this.refollow(key)))
      return hello
    } catch (error) {
      if (this.transport === transport) this.detach()
      throw error
    }
  }

  /** Drop the transport; pending calls fail with `disconnected`. Stream cursors are kept. */
  detach(reason = 'closed'): void {
    const transport = this.transport
    this.transport = null
    this.desktopMethods = null
    for (const pending of this.pending.values()) pending.reject(new RpcError('disconnected', reason))
    this.pending.clear()
    transport?.close()
  }

  call<M extends MethodName>(method: M, ...args: Args<M>): Promise<Result<M>> {
    const transport = this.transport
    if (transport === null) return Promise.reject(new UnsentRequestError())
    const id = this.nextId++
    return new Promise<Result<M>>((resolve, reject) => {
      const settle = (result: unknown): void => {
        try {
          assertResult(method, result)
          resolve(result)
        } catch (error) {
          reject(new RpcError('bad_response', `${method}: ${asError(error).message}`))
        }
      }
      this.pending.set(id, { method, settle, reject })
      transport.send(JSON.stringify({ jsonrpc: '2.0', id, method, params: args[0] ?? {} }))
    })
  }

  /** Receive a stream's events (a session, or null for the server stream). Returns an unfollow. */
  async follow(session: SessionId | null, onEvent: EventHandler): Promise<() => void> {
    let stream = this.streams.get(session)
    const first = stream === undefined
    if (stream === undefined) {
      stream = { epoch: null, seq: 0, handlers: new Set(), starting: null }
      this.streams.set(session, stream)
    }
    // Each caller has a distinct lease, even when two views share a callback.
    const handler: EventHandler = (event, frame) => onEvent(event, frame)
    stream.handlers.add(handler)
    const release = () => {
      const current = this.streams.get(session)
      if (!current || current !== stream || !current.handlers.delete(handler)) return
      if (current.handlers.size === 0) {
        this.streams.delete(session)
        const endReason = session === null ? undefined : this.ending.get(session)
        if (session !== null) this.ending.delete(session)
        if (this.transport === null) return
        const params = endReason ? { session, end_reason: endReason } : { session }
        const sent = this.call('session.unfollow', params).then(
          () => undefined,
          () => undefined,
        )
        this.leaving.add(sent)
        void sent.finally(() => this.leaving.delete(sent))
      }
    }
    if (first && this.transport !== null) stream.starting = this.refollow(session)
    if (stream.starting) {
      // Concurrent subscribers share the first request's fate. A failed call returns
      // no release function, so its callback must be detached here.
      try {
        await stream.starting
        stream.starting = null
      } catch (error) {
        release()
        throw error
      }
    }
    return release
  }

  /**
   * The person leaves *session* for good: when its last lease is released, the unfollow asks the server to end the
   * conversation with *endReason* once nobody else follows it (the terminal UI at /new, a switch or exit).
   */
  endWith(session: SessionId, endReason: NonNullable<Unfollow['end_reason']>): void {
    if (this.streams.has(session)) this.ending.set(session, endReason)
  }

  /** Settles once the server has answered every `session.unfollow` sent so far (a client about to exit waits). */
  async unfollowed(): Promise<void> {
    await Promise.all(this.leaving)
  }

  /** The cursor held for a stream, for callers that persist it across restarts. */
  cursor(session: SessionId | null): { epoch: Epoch | null; seq: number } | null {
    const stream = this.streams.get(session)
    return stream === undefined ? null : { epoch: stream.epoch, seq: stream.seq }
  }

  private async refollow(session: SessionId | null): Promise<void> {
    const stream = this.streams.get(session)
    if (stream === undefined) return
    await this.call('session.follow', {
      session,
      epoch: stream.epoch,
      after: stream.epoch === null ? null : stream.seq,
    })
  }

  private receive(text: string): void {
    const envelope = readEnvelope(text)
    if (envelope === null) {
      this.options.onError?.(new RpcError('bad_response', `not JSON: ${text.slice(0, 80)}`))
      return
    }
    switch (envelope.kind) {
      case 'other':
        return
      case 'request':
        void this.answer(envelope)
        return
      case 'event':
        this.frame(envelope.params)
        return
      case 'result':
      case 'error': {
        const pending = this.pending.get(envelope.id)
        if (pending === undefined) return
        this.pending.delete(envelope.id)
        if (envelope.kind === 'error') pending.reject(envelope.error)
        else pending.settle(envelope.result)
        return
      }
      default: {
        const _exhaustive: never = envelope
        return _exhaustive
      }
    }
  }

  /** Server requests are private to this socket. Never send a stale reply through a
   * replacement connection, including when reattaching to the same gateway. */
  private async answer({ id, method, params }: Extract<Envelope, { kind: 'request' }>): Promise<void> {
    const transport = this.transport
    const endpoint = this.options.desktop
    if (transport === null || !endpoint || !this.desktopMethods) return
    let response
    try {
      const matched = this.desktopMethods.find(name => name === method)
      if (!matched) throw new Error('This window does not support that request.')
      if (
        !isJson(params) ||
        !isJsonObject(params) ||
        typeof params['session'] !== 'string' ||
        !isId('SessionId', params['session']) ||
        !isJsonObject(params['args'])
      )
        throw new Error('Invalid Desktop request.')
      response = { result: await endpoint.handle(params['session'], matched, params['args']) }
    } catch (error) {
      response = { error: { code: refusalCode(error), message: asError(error).message } }
    }
    if (this.transport === transport) {
      try {
        transport.send(JSON.stringify({ jsonrpc: '2.0', id, ...response }))
      } catch (error) {
        this.options.onError?.(asError(error))
      }
    }
  }

  private frame(params: unknown): void {
    const header = readHeader(params)
    if (header === null) {
      this.options.onError?.(
        new RpcError('bad_response', 'an event frame without a valid session, epoch or seq'),
      )
      return
    }
    const stream = this.streams.get(header.session)
    if (stream === undefined) return
    // A reset is only ever the first frame of a follow, and replacing state is idempotent, so it
    // is always applied and moves the cursor to its seq.
    if (header.kind !== 'reset') {
      if (header.epoch !== stream.epoch || header.seq <= stream.seq) return // another epoch's, or already applied
      if (header.seq !== stream.seq + 1) {
        void this.refollow(header.session).catch((error: unknown) => this.options.onError?.(asError(error)))
        return
      }
    }
    stream.epoch = header.epoch
    stream.seq = header.seq
    if (!isKnownEvent(header.kind)) return // from a newer server: skip, keep order
    try {
      assertShape('EventFrame', params)
    } catch (error) {
      this.options.onError?.(
        error instanceof ShapeError ? new RpcError('bad_response', error.message) : asError(error),
      )
      return
    }
    for (const handler of stream.handlers) handler(params.event, params)
  }
}
