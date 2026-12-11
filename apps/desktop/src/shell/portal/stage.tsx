/**
 * The portal shell's stage: the tab strip and its controls above the open chat, and the chat
 * itself (for now the new-chat landing with its composer).
 */

import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import { NewChatComposer } from '../../composer/portal-composer'
import { Codicon } from '../../ui/icon'
import './stage.css'

/** The tab of a chat not yet sent is named this in every language (it is not in the catalog). */
const NEW_SESSION_TITLE = 'New session'

export const Stage = () => {
  const { t, chatsOpen } = useServices()
  const chatsShown = useStore(chatsOpen)
  return (
    <div className="portal-stage">
      <div className="portal-stage-bar">
        <div className="portal-tabs" role="tablist">
          <div aria-label={NEW_SESSION_TITLE} aria-selected className="portal-tab" role="tab" tabIndex={0}>
            <span className="portal-tab-title">{t.t('sidebar.row.untitledPlaceholder')}</span>
            <button aria-label={t.t('common.close')} className="portal-tab-close" tabIndex={-1} type="button">
              <Codicon name="close" />
            </button>
          </div>
        </div>
        <div className="portal-stage-tools">
          <button
            aria-expanded={chatsShown}
            aria-label={chatsShown ? t.t('simplifiedAgents.hideChats') : t.t('simplifiedAgents.showChats')}
            className="portal-titlebar-button"
            onClick={() => chatsOpen.set(!chatsShown)}
            type="button"
          >
            <Codicon name="layout-sidebar-left-off" />
          </button>
          <button
            aria-label={t.t('titlebar.showRightSidebar')}
            className="portal-titlebar-button"
            type="button"
          >
            <Codicon name="layout-sidebar-right" />
          </button>
          <button
            aria-label={t.t('keybinds.categories.view')}
            className="portal-titlebar-button"
            type="button"
          >
            <Codicon name="chevron-down" />
          </button>
        </div>
      </div>
      <div className="portal-stage-body">
        <section aria-label={t.t('notifications.native.approvalTitle')} className="portal-approval-region" />
        <NewChatComposer />
      </div>
    </div>
  )
}
