/** The portal shell: rail, chat list, stage, status bar, window controls. */

import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import { ChatsPanel } from './chats-panel'
import { Rail } from './rail'
import { Stage } from './stage'
import { WindowControls } from '../../ui/window-controls'
import { StatusBar } from './status-bar'
import './portal-shell.css'

export const PortalShell = () => {
  const { t, chatsOpen, clock, bridge } = useServices()
  const chatsShown = useStore(chatsOpen)
  return (
    <div className="portal-shell" data-shell="portal">
      <Rail notifications={0} />
      <div className="portal-frame">
        {chatsShown && <ChatsPanel now={clock()} />}
        {chatsShown && (
          <div
            aria-label="Resize panes"
            aria-orientation="vertical"
            className="portal-pane-resize"
            role="separator"
            tabIndex={0}
          />
        )}
        <Stage />
      </div>
      <WindowControls bridge={bridge} t={t} />
      <StatusBar />
      <section aria-label={t.t('notifications.region')} className="portal-toasts" />
    </div>
  )
}
