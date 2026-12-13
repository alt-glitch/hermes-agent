import { Dialog } from 'radix-ui'
import { useEffect, useRef } from 'react'

import { useServices } from '../../app/services'
import { useCommands } from '../../commands/commands'
import { useStore } from '../../core/react'
import { Codicon } from '../../ui/icon'
import { ChatsPanel } from './chats-panel'
import { Rail } from './rail'

export const NavToggle = ({ compact = false }: { readonly compact?: boolean }) => {
  const { t, chatsOpen } = useServices()
  const shown = useStore(chatsOpen)
  return (
    <button
      aria-expanded={shown}
      aria-label={shown ? t.t('simplifiedAgents.hideChats') : t.t('simplifiedAgents.showChats')}
      className="portal-titlebar-button"
      data-slot={compact ? 'portal-compact-nav-toggle' : 'portal-sidebar-toggle'}
      onClick={() => chatsOpen.set(!shown)}
      type="button"
    >
      <Codicon name={compact ? 'menu' : 'layout-sidebar-left-off'} />
    </button>
  )
}

export const NavigationSheet = ({ compact }: { readonly compact: boolean }) => {
  const { t, clock, route, workspace } = useServices()
  const { palette, context } = useCommands()
  const { sheet } = workspace.layout
  const open = useStore(sheet)
  const selectedChat = useRef(false)
  const original = useRef<HTMLElement | null>(null)
  useEffect(() => {
    if (!open) return
    const close = () => sheet.set(false)
    const stops = [route.subscribe(close), workspace.tabs.active.subscribe(close), palette.subscribe(close)]
    return () => stops.forEach(stop => stop())
  }, [open, sheet, route, workspace, palette])
  return (
    <Dialog.Root open={open} onOpenChange={sheet.set}>
      <Dialog.Portal>
        <Dialog.Overlay className="portal-navigation-backdrop" />
        <Dialog.Content
          className="portal-navigation-sheet"
          aria-describedby={undefined}
          onEscapeKeyDown={event => {
            // Radix listens during capture. Let the inline field clear or cancel first.
            if (
              event.isComposing ||
              (event.target instanceof HTMLInputElement &&
                event.target.matches('.portal-chat-search input, .portal-project-rename'))
            )
              event.preventDefault()
          }}
          onClick={event => {
            // Selecting the current chat (including an unsent draft) doesn't change the route.
            if (
              ((event.ctrlKey || event.metaKey) && event.shiftKey) ||
              !(event.target instanceof Element) ||
              !event.target.closest(
                '.portal-session-open, .portal-session-source-badge, .portal-new-session-main',
              )
            )
              return
            selectedChat.current = true
            sheet.set(false)
          }}
          onOpenAutoFocus={() => {
            selectedChat.current = false
            original.current = document.activeElement instanceof HTMLElement ? document.activeElement : null
          }}
          onCloseAutoFocus={event => {
            event.preventDefault()
            if (palette.get().open) return
            if (selectedChat.current) context.focusComposer()
            else if (original.current?.isConnected) original.current.focus()
          }}
        >
          <Dialog.Title className="sr-only">{t.t('simplifiedAgents.chats')}</Dialog.Title>
          {compact && <Rail sheet />}
          <ChatsPanel now={clock()} />
          <Dialog.Close
            className="portal-navigation-close portal-titlebar-button"
            aria-label={t.t('simplifiedAgents.hideChats')}
          >
            <Codicon name="close" />
          </Dialog.Close>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}
