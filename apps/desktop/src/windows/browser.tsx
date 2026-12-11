/**
 * The in-app browser popped out into its own window: always drawn in the classic look. Without a
 * tab to show it says how to open a page.
 */

import { useServices } from '../app/services'
import { Codicon } from '../ui/icon'
import { WindowControls } from '../ui/window-controls'
import './browser.css'

export const BrowserWindow = () => {
  const { t, bridge } = useServices()
  return (
    <>
      <div className="browser-window">
        <div aria-hidden className="browser-titlebar" />
        <div className="browser-body">
          <div className="browser-empty">
            <div className="browser-empty-card">
              <div className="browser-empty-stack">
                <Codicon className="browser-empty-icon" name="globe" />
                <p className="browser-empty-text">{t.t('preview.web.blankPageBody')}</p>
              </div>
            </div>
          </div>
        </div>
      </div>
      <WindowControls bridge={bridge} t={t} />
      <section aria-label={t.t('notifications.region')} className="toast-region toast-region-top" />
      <section aria-label={t.t('notifications.region')} className="toast-region toast-region-bottom" />
    </>
  )
}
