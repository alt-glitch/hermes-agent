/**
 * The terminal pane: the tab rail over the screens (main's `TerminalPaneChrome`, `TerminalRail`
 * and `TerminalInstance`, the portal's horizontal rail; markup and class lists from main). Every
 * open tab stays mounted, stacked, so its screen keeps its size; only the active one is visible.
 * A tab closes from the shell (`exit`), a middle click, Ctrl/Cmd+click, or its right-click menu.
 * A right click on the screen offers Copy, Paste and Select all.
 */

import { useEffect, useRef, useState, type MouseEvent } from 'react'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { cn } from '../ui/cn'
import {
  ContextMenu,
  ContextMenuContent,
  ContextMenuItem,
  ContextMenuSeparator,
  ContextMenuTrigger,
} from '../ui/context-menu'
import { Codicon } from '../ui/icon'
import type { Tab } from './terminals'

const RAIL_ACTION =
  'grid size-6 place-items-center rounded text-(--ui-text-tertiary) transition-colors hover:bg-(--chrome-action-hover) hover:text-foreground focus-visible:bg-(--chrome-action-hover) focus-visible:text-foreground focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-sidebar-ring'

// Absolute-stacked so an inactive tab keeps its size (a display:none host is 0x0 and draws
// garbled when shown again); visibility picks the one that is seen.
const INSTANCE_CLASS = 'absolute inset-0 flex flex-col bg-(--ui-terminal-surface-background) px-2 pb-2 pt-0'

const HOST_CLASS =
  'min-h-0 flex-1 overflow-hidden text-(--ui-text-secondary) [&_.xterm]:h-full [&_.xterm-screen]:bg-(--ui-terminal-surface-background)! [&_.xterm-viewport]:bg-(--ui-terminal-surface-background)!'

export const TerminalPane = () => {
  const { areas } = useServices()
  const panes = areas.panes
  const state = useStore(panes.terminals.state)
  return (
    <div className="flex min-h-0 min-w-0 flex-1 flex-col" data-slot="terminal-pane">
      {state.tabs.length > 0 && <TerminalRail />}
      <div className="relative flex min-h-0 min-w-0 flex-1 flex-col">
        {state.tabs.map(tab => (
          <TerminalScreen active={tab.id === state.active} id={tab.id} key={tab.id} />
        ))}
      </div>
    </div>
  )
}

const TerminalRail = () => {
  const { t, areas } = useServices()
  const panes = areas.panes
  const state = useStore(panes.terminals.state)
  return (
    <div className="group/rail relative z-40 flex h-10 w-full shrink-0 items-center gap-1 border-b border-(--ui-stroke-quaternary) bg-(--ui-terminal-surface-background) px-2.5">
      <ul
        aria-label={t.t('rightSidebar.terminalsAria')}
        aria-orientation="horizontal"
        className="flex min-h-0 min-w-0 flex-1 items-center gap-0.5 self-stretch overflow-x-auto overflow-y-hidden overscroll-contain py-1 [-ms-overflow-style:none] [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
        role="tablist"
      >
        {state.tabs.map((tab, index) => (
          <TerminalRailItem
            active={tab.id === state.active}
            canCloseOthers={state.tabs.length > 1}
            index={index}
            key={tab.id}
            tab={tab}
          />
        ))}
        <li className="flex shrink-0 justify-center">
          <button
            aria-label={t.t('rightSidebar.terminalNew')}
            className={RAIL_ACTION}
            onClick={() => panes.newTerminal()}
            title={t.t('rightSidebar.terminalNew')}
            type="button"
          >
            <Codicon name="add" />
          </button>
        </li>
      </ul>
      <div className="flex shrink-0 items-center">
        <button
          aria-label={t.t('rightSidebar.terminalHide')}
          className={RAIL_ACTION}
          onClick={() => panes.toggle()}
          title={t.t('rightSidebar.terminalHide')}
          type="button"
        >
          <Codicon name="close" />
        </button>
      </div>
    </div>
  )
}

const TerminalRailItem = ({
  active,
  canCloseOthers,
  index,
  tab,
}: {
  readonly active: boolean
  readonly canCloseOthers: boolean
  readonly index: number
  readonly tab: Tab
}) => {
  const { t, bridge, areas } = useServices()
  const panes = areas.panes
  const { terminals } = panes
  const label = `${index + 1}. ${tab.title}`
  const mac = bridge.boot.platform === 'darwin'
  const onClick = (event: MouseEvent) =>
    (mac ? event.metaKey : event.ctrlKey) ? terminals.close(tab.id) : terminals.select(tab.id)
  return (
    <ContextMenu>
      <ContextMenuTrigger asChild>
        <li className="relative flex shrink-0 justify-center">
          <button
            aria-label={label}
            aria-selected={active}
            className={cn(
              'relative flex h-7 max-w-40 items-center justify-center gap-1.5 rounded-[3px] px-2.5 text-[0.8125rem] transition-colors',
              active
                ? 'bg-(--chrome-action-hover) text-foreground'
                : 'text-(--ui-text-tertiary) hover:bg-(--chrome-action-hover) hover:text-foreground',
            )}
            onAuxClick={event => {
              if (event.button === 1) terminals.close(tab.id)
            }}
            onClick={onClick}
            onMouseDown={event => {
              // A middle press would start the browser's autoscroll.
              if (event.button === 1) event.preventDefault()
            }}
            role="tab"
            title={label}
            type="button"
          >
            <Codicon name="terminal" />
            <span className="truncate">{tab.title}</span>
          </button>
        </li>
      </ContextMenuTrigger>
      <ContextMenuContent>
        <ContextMenuItem onSelect={() => terminals.close(tab.id)}>{t.t('common.close')}</ContextMenuItem>
        <ContextMenuItem disabled={!canCloseOthers} onSelect={() => terminals.closeOthers(tab.id)}>
          {t.t('rightSidebar.terminalCloseOthers')}
        </ContextMenuItem>
        <ContextMenuItem onSelect={() => terminals.closeAll()}>
          {t.t('rightSidebar.terminalCloseAll')}
        </ContextMenuItem>
        <ContextMenuSeparator />
        <ContextMenuItem onSelect={() => panes.toggle()}>{t.t('rightSidebar.terminalHide')}</ContextMenuItem>
      </ContextMenuContent>
    </ContextMenu>
  )
}

/** One tab's screen: moved into this slot while it is mounted, fitted whenever the slot resizes. */
const TerminalScreen = ({ active, id }: { readonly active: boolean; readonly id: number }) => {
  const { t, bridge, areas } = useServices()
  const panes = areas.panes
  const slot = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const screen = panes.terminals.screen(id)
    const element = slot.current
    if (screen === null || element === null) return
    screen.attach(element)
    const observer = new ResizeObserver(() => screen.fit())
    observer.observe(element)
    return () => {
      observer.disconnect()
      screen.detach()
    }
  }, [panes, id])
  useEffect(() => {
    if (!active) return
    const screen = panes.terminals.screen(id)
    screen?.fit()
    screen?.focus()
  }, [panes, id, active])
  // Read when the menu opens: xterm's selection is not the page's, so no menu could see it.
  const [selected, setSelected] = useState('')
  const screen = () => panes.terminals.screen(id)
  const paste = async (): Promise<void> => {
    const text = await bridge.invoke('clipboard.readText')
    screen()?.focus()
    if (text !== '') screen()?.paste(text)
  }
  return (
    <ContextMenu onOpenChange={open => setSelected(open ? (screen()?.selection() ?? '') : '')}>
      <ContextMenuTrigger asChild>
        <div
          className={cn(INSTANCE_CLASS, active ? 'visible' : 'pointer-events-none invisible')}
          data-slot="terminal-instance"
          data-terminal=""
        >
          <div className={HOST_CLASS} data-xterm-host="" ref={slot} />
        </div>
      </ContextMenuTrigger>
      <ContextMenuContent>
        <ContextMenuItem
          disabled={selected === ''}
          onSelect={() => bridge.send('clipboard.writeText', { text: selected })}
        >
          {t.t('common.copy')}
        </ContextMenuItem>
        <ContextMenuItem onSelect={() => void paste()}>{t.t('contextMenu.edit.paste')}</ContextMenuItem>
        <ContextMenuItem onSelect={() => screen()?.selectAll()}>
          {t.t('contextMenu.edit.selectAll')}
        </ContextMenuItem>
      </ContextMenuContent>
    </ContextMenu>
  )
}
