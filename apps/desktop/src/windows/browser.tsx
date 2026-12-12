/** Dock and pop-out use the same isolated guest. The address stays in memory,
 * and main only sees the opaque tab id when creating the new window. */
import { isProfileId } from '@hermes/desktop-ipc'
import { useEffect, useState } from 'react'
import { useServices } from '../app/services'
import { BrowserView } from '../browser/page'
import { addressOf, createPage, popoutChannel, type BrowserPage } from '../browser/tabs'
import { Codicon } from '../ui/icon'
import { WindowControls } from '../ui/window-controls'
import './browser.css'

export const BrowserWindow = () => {
  const { t, bridge } = useServices()
  const [page, setPage] = useState<BrowserPage | null>(null)
  useEffect(
    () =>
      bridge.on('app.command', command => {
        if (command === 'reload') page?.reload.get()?.()
        if (command === 'close-tab') bridge.send('window.control', { action: 'close' })
      }),
    [bridge, page],
  )
  useEffect(() => {
    const slot = bridge.boot.window
    if (slot.kind !== 'browser') return
    let off: (() => void) | null = null
    const channel = popoutChannel(slot.tabId, data => {
      if (
        off ||
        !data ||
        typeof data !== 'object' ||
        !('url' in data) ||
        typeof data.url !== 'string' ||
        !('profile' in data) ||
        typeof data.profile !== 'string' ||
        !isProfileId(data.profile)
      )
        return
      const url = addressOf(data.url)
      if (!url) return
      const current = createPage(data.profile, url, slot.tabId)
      off = current.location.subscribe(() => channel.send(current.location.get().url))
      setPage(current)
    })
    channel.send('ready')
    return () => {
      off?.()
      channel.close()
    }
  }, [bridge])
  return (
    <>
      <div className="browser-window">
        <div aria-hidden className="browser-titlebar" />
        <div className="browser-body">
          {page ? (
            <BrowserView page={page} visible />
          ) : (
            <div className="browser-empty">
              <div className="browser-empty-card">
                <div className="browser-empty-stack">
                  <Codicon className="browser-empty-icon" name="globe" />
                  <p className="browser-empty-text">{t.t('preview.web.blankPageBody')}</p>
                </div>
              </div>
            </div>
          )}
        </div>
      </div>
      <WindowControls bridge={bridge} t={t} />
      <section aria-label={t.t('notifications.region')} className="toast-region toast-region-top" />
      <section aria-label={t.t('notifications.region')} className="toast-region toast-region-bottom" />
    </>
  )
}
