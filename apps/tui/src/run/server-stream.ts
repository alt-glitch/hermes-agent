/**
 * The server's own stream (`EventFrame.session` null): what the server says about itself rather than a
 * conversation, such as the one-time index build of a home an older Hermes wrote. Its notices are said in
 * the conversation on screen, once each (keyed by id: a replay after a reconnect does not repeat one).
 */

import type { Event, WireClient } from '@hermes/wire'

export class ServerStream {
  private readonly said = new Set<string>()
  private following = false

  constructor(private readonly note: (level: 'info' | 'warning' | 'error', text: string) => void) {}

  /** Follow it once; the client follows it again by itself after a reconnect. */
  follow(client: WireClient): void {
    if (this.following) return
    this.following = true
    client
      .follow(null, event => this.event(event))
      .catch(() => {
        this.following = false
      })
  }

  private event(e: Event): void {
    if (e.kind !== 'notice' || this.said.has(e.id)) return
    this.said.add(e.id)
    this.note(e.level, e.text)
  }
}
