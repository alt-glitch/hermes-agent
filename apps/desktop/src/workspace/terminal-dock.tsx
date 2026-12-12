import { lazy, Suspense } from 'react'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { Codicon } from '../ui/icon'
import { terminalAction } from './terminals'
import './terminal.css'

const Console = lazy(async () => ({ default: (await import('./terminal-view')).TerminalView }))

export const TerminalDock = () => {
  const services = useServices()
  const { workspace, chat, backends, t, route } = services
  const deck = workspace.terminals
  const { tabs, current, visible } = useStore(deck.state)
  const active = useStore(chat)
  const draftProfile = useStore(workspace.draftProfile)
  const profile = (active.kind === 'session' ? active.owner?.profile : draftProfile) ?? backends.home()
  const local =
    backends.connection === 'local' &&
    (active.kind !== 'session' || !active.owner || active.owner.connection === 'local')
  const page = useStore(route, value => value.kind === 'page')
  const shown = !page && local && visible && current?.profile === profile
  if (tabs.length === 0) return null
  return (
    <section className="workspace-terminal" hidden={!shown} aria-label={t.t('rightSidebar.terminal')}>
      <header>
        <div role="tablist" aria-label={t.t('rightSidebar.terminalsAria')}>
          {tabs
            .filter(tab => tab.profile === profile)
            .map(tab => (
              <div key={tab.id} className="workspace-terminal-tab">
                <button
                  role="tab"
                  title={tab.cwd ?? undefined}
                  type="button"
                  aria-selected={current === tab}
                  onClick={() => deck.select(tab)}
                >
                  <Codicon name="terminal" /> {t.t('rightSidebar.terminal')} {tab.id}
                </button>
                <button
                  type="button"
                  aria-label={t.t('keybinds.actions.view.closeTerminal')}
                  onClick={() => deck.close(tab)}
                >
                  <Codicon name="close" />
                </button>
              </div>
            ))}
        </div>
        <button
          type="button"
          aria-label={t.t('rightSidebar.terminalNew')}
          onClick={() => terminalAction(services, 'new')}
        >
          <Codicon name="add" />
        </button>
        <button type="button" aria-label={t.t('rightSidebar.terminalHide')} onClick={deck.hide}>
          <Codicon name="chevron-down" />
        </button>
      </header>
      {tabs.map(tab => (
        <Suspense key={tab.id}>
          <Console tab={tab} visible={shown && current === tab} />
        </Suspense>
      ))}
    </section>
  )
}
