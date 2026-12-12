import { lazy, Suspense, useEffect, useRef, useState } from 'react'
import { ContextMenu } from 'radix-ui'
import { DialogFrame } from '../menus/dialogs'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { TERMINAL_HEIGHT, terminalHeightPercent } from '../panes/layout'
import { Codicon } from '../ui/icon'
import { terminalAction, type TerminalTab } from './terminals'
import { useWorkspace } from './use-workspace'
import './terminal.css'

const Console = lazy(async () => ({ default: (await import('./terminal-view')).TerminalView }))

/** A saved tab starts a fresh shell only when revealed. Thereafter keep
 * xterm and the PTY mounted while the panel or tab is hidden. */
const RetainedConsole = ({ tab, visible }: { readonly tab: TerminalTab; readonly visible: boolean }) => {
  const [opened, setOpened] = useState(visible)
  useEffect(() => {
    if (visible) setOpened(true)
  }, [visible])
  if (!opened) return null
  return (
    <Suspense>
      <Console tab={tab} visible={visible} />
    </Suspense>
  )
}

const ProcessOutput = ({ process }: { readonly process: NonNullable<TerminalTab['process']> }) => {
  const job = useStore(
    process.live.activity,
    value => value.processes.find(item => item.id === process.job.id) ?? process.job,
  )
  return (
    <pre tabIndex={0} className="workspace-job-output">
      {job.output.tail}
    </pre>
  )
}

const TerminalButton = ({
  tab,
  selected,
  others,
}: {
  readonly tab: TerminalTab
  readonly selected: boolean
  readonly others: boolean
}) => {
  const { workspace, t, bridge } = useServices()
  const deck = workspace.terminals
  const { cwd, name, shell } = useStore(tab.details)
  const [editing, edit] = useState<string | null>(null)
  const title = name || tab.process?.job.command || (shell || t.t('rightSidebar.terminal')) + ' ' + tab.id
  return (
    <div className="workspace-terminal-tab">
      <ContextMenu.Root>
        <ContextMenu.Trigger asChild>
          <button
            role="tab"
            title={cwd ?? undefined}
            type="button"
            aria-selected={selected}
            onClick={event => {
              const close = bridge.boot.platform === 'darwin' ? event.metaKey : event.ctrlKey
              if (close) deck.close(tab)
              else if (selected) tab.focus?.()
              else deck.select(tab)
            }}
            onAuxClick={event => {
              if (event.button === 1) deck.close(tab)
            }}
            onDoubleClick={() => edit(title)}
            onKeyDown={event => {
              if (event.key === 'F2') {
                event.preventDefault()
                edit(title)
              }
            }}
          >
            <Codicon name="terminal" /> <span title={tab.process?.job.command}>{title}</span>
          </button>
        </ContextMenu.Trigger>
        <ContextMenu.Portal>
          <ContextMenu.Content className="menu menu-panel">
            <ContextMenu.Item className="menu-item" onSelect={() => edit(title)}>
              {t.t('fileMenu.rename')}
            </ContextMenu.Item>
            <ContextMenu.Item className="menu-item" onSelect={() => deck.close(tab)}>
              {t.t('keybinds.actions.view.closeTerminal')}
            </ContextMenu.Item>
            <ContextMenu.Item
              className="menu-item"
              disabled={!others}
              onSelect={() => deck.close(tab, 'others')}
            >
              {t.t('rightSidebar.terminalCloseOthers')}
            </ContextMenu.Item>
            <ContextMenu.Item className="menu-item" onSelect={() => deck.close(tab, 'all')}>
              {t.t('rightSidebar.terminalCloseAll')}
            </ContextMenu.Item>
          </ContextMenu.Content>
        </ContextMenu.Portal>
      </ContextMenu.Root>
      <button
        type="button"
        aria-label={t.t('keybinds.actions.view.closeTerminal')}
        onClick={() => deck.close(tab)}
      >
        <Codicon name="close" />
      </button>
      {editing !== null && (
        <DialogFrame open title={t.t('fileMenu.renameTitle')} onOpenChange={() => edit(null)}>
          <form
            onSubmit={event => {
              event.preventDefault()
              tab.details.update(value => ({ ...value, name: editing.trim() }))
              edit(null)
            }}
          >
            <input
              aria-label={t.t('fileMenu.renameLabel')}
              className="app-dialog-input"
              value={editing}
              onFocus={event => event.currentTarget.select()}
              onChange={event => edit(event.currentTarget.value)}
            />
            <div className="app-dialog-footer">
              <button className="app-dialog-button" type="button" onClick={() => edit(null)}>
                {t.t('common.cancel')}
              </button>
              <button className="app-dialog-button" data-variant="primary" type="submit">
                {t.t('common.save')}
              </button>
            </div>
          </form>
        </DialogFrame>
      )}
    </div>
  )
}

export const TerminalDock = () => {
  const services = useServices()
  const { workspace, t, route } = services
  const deck = workspace.terminals
  const { tabs, current, visible } = useStore(deck.state)
  const height = workspace.layout.terminalHeight
  const percent = useStore(height)
  const drag = useRef({ y: 0, pixels: 0 })
  const { profile, cwd, local, remote } = useWorkspace()
  const ssh = services.backends.terminal?.ssh
  useEffect(() => {
    if ((local || (remote && ssh)) && cwd) deck.follow(profile, cwd)
  }, [deck, local, remote, ssh, profile, cwd])
  const page = useStore(route, value => value.kind === 'page')
  const shown = !page && (local || remote) && visible && current?.profile === profile
  if (tabs.length === 0) return null
  const localTabs = tabs.filter(tab => tab.profile === profile)
  return (
    <section
      className="workspace-terminal"
      hidden={!shown}
      aria-label={t.t('rightSidebar.terminal')}
      style={{ height: percent + 'vh' }}
    >
      <div
        className="workspace-terminal-resize"
        role="separator"
        aria-label={t.t('zones.resizePanes')}
        aria-orientation="horizontal"
        aria-valuenow={percent}
        aria-valuemin={TERMINAL_HEIGHT.min}
        aria-valuemax={TERMINAL_HEIGHT.max}
        tabIndex={0}
        onPointerDown={event => {
          if (event.button !== 0) return
          event.preventDefault()
          const panel = event.currentTarget.parentElement
          drag.current = { y: event.clientY, pixels: panel?.getBoundingClientRect().height ?? 0 }
          event.currentTarget.setPointerCapture(event.pointerId)
        }}
        onPointerMove={event => {
          if (!event.currentTarget.hasPointerCapture(event.pointerId)) return
          const pixels = drag.current.pixels + drag.current.y - event.clientY
          height.set(terminalHeightPercent((100 * pixels) / window.innerHeight))
        }}
        onKeyDown={event => {
          if (event.key === 'ArrowUp' || event.key === 'ArrowDown') {
            event.preventDefault()
            height.set(terminalHeightPercent(percent + (event.key === 'ArrowUp' ? 2 : -2)))
          }
        }}
        onDoubleClick={() => height.set(TERMINAL_HEIGHT.initial)}
      />
      <header>
        {remote && (
          <span className="workspace-terminal-host">
            {ssh ? `SSH · ${services.backends.connection}` : t.t('commandCenter.thisDevice')}
          </span>
        )}
        <div role="tablist" aria-label={t.t('rightSidebar.terminalsAria')}>
          {localTabs.map(tab => (
            <TerminalButton key={tab.id} tab={tab} selected={current === tab} others={localTabs.length > 1} />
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
      {tabs.map(tab =>
        tab.process ? (
          shown && current === tab && <ProcessOutput key={tab.id} process={tab.process} />
        ) : (
          <RetainedConsole key={tab.id} tab={tab} visible={shown && current === tab} />
        ),
      )}
    </section>
  )
}
