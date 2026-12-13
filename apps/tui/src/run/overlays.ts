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
import { Switcher } from './switcher'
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

  constructor(private readonly host: OverlayHost) {}

  menu(menu: Menu | Find | Confirm): void {
    this.current = { kind: 'menu', menu }
    this.host.render()
  }

  private lastTab: WorkPanel['tab'] = 'processes'

  /** Ctrl+B opens on the tab with live work: agents if a child runs, else processes if one runs, else the last tab. */
  work(tab?: WorkPanel['tab']): void {
    const { processes, delegations } = this.host.session().activity
    const chosen =
      tab ??
      (delegations.some(d => d.children.some(c => c.state.kind === 'running' || c.state.kind === 'queued'))
        ? 'agents'
        : processes.some(p => p.state.kind === 'running')
          ? 'processes'
          : this.lastTab)
    const panel = new WorkPanel(chosen)
    this.current = { kind: 'work', panel }
    this.host.render()
  }

  async sessions(): Promise<void> {
    const host = this.host
    const owner = host.session()
    const sw = await Switcher.open({
      client: host.client(),
      current: () => ({ id: host.session().id, running: host.session().turn.kind === 'running' }),
      cols: () => host.cols(),
      theme: () => host.theme(),
      note: (level, text) => host.note(level, text),
      render: () => host.render(),
      open: async id => {
        if (this.current?.kind === 'sessions') this.current = null
        await host.open(id)
      },
    })
    if (!sw || host.stopped() || owner !== host.session() || this.current) return
    this.current = { kind: 'sessions', switcher: sw }
    host.render()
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
