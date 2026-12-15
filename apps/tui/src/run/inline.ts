/**
 * Inline mode (main's `HERMES_TUI_INLINE`, native mode, Termux): the UI draws at the bottom of the
 * terminal's normal screen, and the transcript's finished messages are printed once into the
 * terminal's own scrollback, where the terminal keeps, scrolls and selects them as any output
 * (main renders in the primary buffer for the same reason). What can still change (the turn
 * running, a message with live background work) stays in the frame and is printed once it settles.
 */

import type { MessageId, SessionId } from '@hermes/wire'
import type { SessionState } from '../state/session'
import type { Line } from '../text/styled'
import type { LayoutOptions } from '../transcript/layout'
import type { Viewport } from '../transcript/viewport'

export class InlineScrollback {
  private session: SessionId | null = null
  /** The newest message printed, and where the frame's transcript starts after it. */
  private last: MessageId | null = null
  private floor = 0

  constructor(private readonly print: (rows: readonly Line[]) => void) {}

  /**
   * Prints the rows of the messages that settled since the last call, in order, into the terminal's scrollback;
   * the viewport's floor moves past them so the frame no longer draws them. Nothing settles while a turn runs or
   * background work (a process, a delegated agent) still changes rows; a new conversation starts over.
   */
  settle(session: SessionState, viewport: Viewport, o: LayoutOptions, key: string): void {
    const store = session.store
    if (session.id !== this.session) {
      this.session = session.id
      this.last = null
      this.floor = 0
    } else if (this.last !== null) {
      // Older pages arriving above move indexes; a message taken back (`/undo`) leaves the printed rows printed.
      const at = store.indexOf(this.last)
      this.floor = at >= 0 ? at + 1 : Math.min(this.floor, store.count)
    }
    const live = session.live()
    const rows: Line[] = []
    if (session.turn.kind === 'idle' && !live.agents && !live.processes)
      for (let i = this.floor; i < store.count; i++) {
        const id = store.idAt(i)
        // A message whose body is not loaded yet would print its placeholder: it waits for the body.
        if (id === undefined || store.body(id) === undefined) break
        rows.push(...viewport.rowsOf(i, o, key))
        this.last = id
        this.floor = i + 1
      }
    viewport.floor = this.floor
    if (rows.length > 0) this.print(rows)
  }
}
