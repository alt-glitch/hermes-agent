/**
 * The sign-in window: a plain browser window on its own session partition (one per server, so a
 * gateway's cookies never meet the portal's), loading the authorization URL. Main watches every
 * request of that session and, when one goes to the loopback redirect URI, cancels it and takes
 * the URL: the code never reaches a network listener or the page. Closing the window cancels.
 */

import { BrowserWindow, session } from 'electron'
import type { WebContents } from 'electron'
import type { Authorize } from './oauth.ts'

export class OAuthWindows {
  readonly #open = new Set<WebContents>()

  /** Our sign-in pages may navigate within themselves (the identity provider's own forms). */
  owns(contents: WebContents): boolean {
    return this.#open.has(contents)
  }

  /** Clears a partition's cookies and storage (sign-out). */
  async forget(partition: string): Promise<void> {
    await session.fromPartition(partition).clearStorageData()
  }

  readonly authorize: Authorize = ({ url, redirectUri, partition, title, headers }) =>
    new Promise(resolve => {
      const browsing = session.fromPartition(partition)
      const window = new BrowserWindow({
        width: 520,
        height: 720,
        title,
        autoHideMenuBar: true,
        webPreferences: { session: browsing, sandbox: true, contextIsolation: true, nodeIntegration: false },
      })
      const contents = window.webContents
      this.#open.add(contents)
      let settled = false
      const settle = (landed: string | null): void => {
        if (settled) return
        settled = true
        browsing.webRequest.onBeforeRequest(null)
        browsing.webRequest.onBeforeSendHeaders(null)
        this.#open.delete(contents)
        if (!window.isDestroyed()) window.destroy()
        resolve(landed)
      }
      browsing.webRequest.onBeforeRequest({ urls: ['<all_urls>'] }, (details, callback) => {
        if (!details.url.startsWith(redirectUri)) return callback({})
        callback({ cancel: true })
        settle(details.url)
      })
      if (headers && Object.keys(headers).length) {
        // The identity provider and the loopback redirect must never receive gateway credentials.
        const auth = new URL('.', url)
        browsing.webRequest.onBeforeSendHeaders((details, done) => {
          const to = new URL(details.url)
          const ours =
            details.webContentsId === contents.id &&
            to.origin === auth.origin &&
            to.pathname.startsWith(auth.pathname)
          done(ours ? { requestHeaders: { ...details.requestHeaders, ...headers } } : {})
        })
      }
      window.on('closed', () => settle(null))
      window.loadURL(url).catch(() => {
        // A load aborted by the captured redirect is the success path; a real failure shows in the window.
      })
    })
}
