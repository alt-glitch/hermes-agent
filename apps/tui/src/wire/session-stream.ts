import type { Event, SessionId, WireClient } from '@hermes/wire'

interface Reader {
  readonly session: SessionId
  ready?: Promise<boolean>
  leave?: () => void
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

  clear(): void {
    const old = this.current
    this.current = null
    this.failed = false
    old?.leave?.()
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
    return true
  }
}
