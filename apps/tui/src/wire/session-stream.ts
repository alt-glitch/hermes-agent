import { parseId, type Event, type SessionId, type Unfollow, type WireClient } from '@hermes/wire'

/** Only user input accepts an alias. Stored IDs (including the literal ID "latest") are exact. */
export async function resolveResume(client: WireClient, target: string): Promise<SessionId> {
  if (target === 'latest') {
    const newest = (await client.call('sessions.list', { limit: 1 })).sessions[0]
    if (!newest) throw new Error('No previous session found to resume.')
    return newest.id
  }
  const id = parseId('SessionId', target)
  if (id === null) throw new Error(`no session ${target}`)
  return id
}

export async function readSession(
  client: WireClient,
  target: SessionId | Promise<SessionId>,
  limit?: number,
) {
  // A compression segment resolves to its conversation root. Read and follow that same root.
  const info = await client.call('sessions.get', { session: await target })
  const page = await client.call('sessions.messages', { session: info.id, ...(limit ? { limit } : {}) })
  return { info, page }
}

interface Reader {
  readonly session: SessionId
  ready?: Promise<boolean>
  leave?: () => void
  /** Asks the server to end the conversation as it is left (`WireClient.endWith`). */
  end?: (reason: NonNullable<Unfollow['end_reason']>) => void
}

/** Navigation changes the reader immediately, even before session.follow replies. */
export class SessionStream {
  private failed = false

  constructor(private readonly notify: (message: string) => void) {}

  get problem(): string | null {
    return this.failed ? 'Cannot follow this chat. Reconnect or open /new.' : null
  }

  private current: Reader | null = null

  get pending(): Promise<boolean> | undefined {
    return this.subscribed ? undefined : this.current?.ready
  }

  get subscribed(): boolean {
    return this.current?.leave !== undefined
  }

  /**
   * Stop following the current conversation. *endReason* says the person left it for good (main's `tui_close` at
   * /new or a switch, `tui_shutdown` at exit): the server ends it once nobody else follows it and nothing runs.
   */
  clear(endReason?: Unfollow['end_reason']): void {
    const old = this.current
    this.current = null
    this.failed = false
    if (endReason) old?.end?.(endReason)
    old?.leave?.()
  }

  /** The conversation followed now (or being followed), if any. */
  get session(): SessionId | null {
    return this.current?.session ?? null
  }

  select(client: WireClient, session: SessionId, receive: (event: Event) => void): Promise<boolean> {
    if (this.current?.session === session && this.current.ready) return this.current.ready
    this.clear()
    const owner: Reader = { session }
    this.current = owner
    owner.ready = this.follow(client, owner, receive)
    return owner.ready
  }

  private async follow(client: WireClient, owner: Reader, receive: (event: Event) => void): Promise<boolean> {
    const stop = await client
      .follow(owner.session, event => {
        if (this.current === owner) receive(event)
      })
      .catch(() => null)
    if (this.current !== owner) {
      stop?.()
      return false
    }
    if (!stop) {
      this.current = null
      this.failed = true
      if (this.problem) this.notify(this.problem)
      return false
    }
    this.current.leave = stop
    this.current.end = reason => client.endWith(owner.session, reason)
    return true
  }
}
