/**
 * What is drawn over the transcript: the work panel (processes and agents), the session switcher, or a menu (model,
 * history, find, a confirm card). One at a time; each opener checks that the conversation it was asked from is
 * still the one on screen when its data arrives.
 */

import type { MessageId, SessionId, WireClient } from '@hermes/wire'
import type { SessionState } from '../state/session'
import type { Theme } from '../view/theme'
import type { Confirm } from './confirm'
import { Find } from './find'
import type { ChatInputs } from './inputs'
import type { Key } from './key'
import { Menu } from './menu'
import { Listed, Switcher } from './switcher'
import { WorkPanel } from './work'

export type Overlay =
  | { readonly kind: 'work'; readonly panel: WorkPanel }
  | { readonly kind: 'sessions'; readonly switcher: Switcher }
  | { readonly kind: 'menu'; readonly menu: Menu | Find | Confirm }

export interface OverlayHost {
  session(): SessionState
  client(): WireClient
  inputs(): ChatInputs
  stored(): boolean
  stopped(): boolean
  cols(): number
  theme(): Theme
  open(target: SessionId): Promise<void>
  /** Run *action* for the conversation on screen; an error is said there. */
  work(action: Promise<void>): Promise<void>
  /** The transcript of *session* opened at *message*. */
  jump(session: SessionState, message: MessageId): Promise<void>
  note(level: 'info' | 'warning' | 'error', text: string): void
  render(): void
}

export class Overlays {
  current: Overlay | null = null
  /** The switcher's rows between openings, so it opens with them. */
  private readonly listed = new Listed()

  constructor(private readonly host: OverlayHost) {}

  menu(menu: Menu | Find | Confirm): void {
    this.current = { kind: 'menu', menu }
    this.host.render()
  }

  private lastTab: WorkPanel['tab'] = 'processes'

  /** Ctrl+B opens on the tab with live work: agents if a child runs, else processes if one runs, else the last tab. */
  work(tab?: WorkPanel['tab']): void {
    const live = this.host.session().live()
    const chosen = tab ?? (live.agents ? 'agents' : live.processes ? 'processes' : this.lastTab)
    const panel = new WorkPanel(chosen)
    this.current = { kind: 'work', panel }
    this.host.render()
  }

  /** The switcher's frame opens at once; its rows arrive into it. */
  sessions(): void {
    const host = this.host
    if (host.stopped() || this.current) return
    const sw = Switcher.open(
      {
        client: host.client(),
        current: () => ({ id: host.session().id, running: host.session().turn.kind === 'running' }),
        cols: () => host.cols(),
        note: (level, text) => host.note(level, text),
        render: () => host.render(),
        open: async id => {
          if (this.current?.kind === 'sessions') this.current = null
          await host.open(id)
        },
      },
      this.listed,
    )
    this.current = { kind: 'sessions', switcher: sw }
    host.render()
  }

  /** On the UI's clock: list the conversations again once the one on screen changed and idles (`Listed`). */
  tick(): Promise<void> {
    const session = this.host.session()
    if (this.current?.kind === 'sessions' || session.turn.kind !== 'idle') return Promise.resolve()
    const state = [session.id, session.turn.finished?.at ?? '', session.info?.title ?? ''].join('\u0000')
    return this.listed.refresh(this.host.client(), state)
  }

  find(text: string): void {
    const host = this.host
    const session = host.session()
    const jump = (m: MessageId) => void host.work(host.jump(session, m))
    this.menu(new Find(text, host.client(), session.id, jump, () => host.render()))
  }

  async models(args: string): Promise<void> {
    const host = this.host
    const [session, stored] = [host.session(), host.stored()]
    const current = () => !host.stopped() && session === host.session() && host.stored() === stored
    const owner = host.inputs().owner(session, stored, current)
    const menu = await Menu.modelCommand(owner, host.inputs().route, args, p => void host.work(p))
    if (menu && owner.current() && !this.current) this.current = { kind: 'menu', menu }
  }

  key(k: Key): void {
    const o = this.current
    if (o === null) return
    if (o.kind === 'work') return this.workKey(o.panel, k)
    const menu = o.kind === 'sessions' ? o.switcher : o.menu
    if (!menu.key(k) && this.current === o) this.current = null
    this.host.render()
  }

  private workKey(panel: WorkPanel, k: Key): void {
    const host = this.host
    const { activity, work } = host.session()
    const action = panel.key(activity, k)
    this.lastTab = panel.tab
    if (action?.kind === 'close' || action?.kind === 'open') this.current = null
    if (action?.kind === 'open') void host.work(host.open(action.session))
    if (action?.kind === 'stop') void host.work(work.stop(host.client(), action.process))
    if (action?.kind === 'control') void host.work(panel.send(work, host.client(), action))
    if (action?.kind === 'subtree') void host.work(panel.stopAll(work, host.client(), action.targets))
    host.render()
  }
}
