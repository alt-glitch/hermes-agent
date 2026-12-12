/**
 * What pages may do: our windows may not navigate away from the app or open new windows (the
 * renderer opens a web link in the default browser through `shell.openExternal`), and get only the permissions a chat app needs. Every other
 * page gets none. In-app browser guests and who may attach one are `browser.ts`'s.
 */

import { app, BrowserWindow, session, shell } from 'electron'
import type { Session, WebContents } from 'electron'
import type { PdfPreviews } from './workspace/pdf.ts'

const WEB = /^https?:/i
const ALLOWED = new Set([
  'media',
  'notifications',
  'clipboard-read',
  'clipboard-sanitized-write',
  'fullscreen',
])

export interface GuardDeps {
  readonly pdfs: PdfPreviews
  readonly isAppUrl: (url: string) => boolean
  readonly isOurs: (contents: WebContents) => boolean
  /** A sign-in window, which follows its identity provider's pages. */
  readonly mayBrowse: (contents: WebContents) => boolean
}

export function installGuard(deps: GuardDeps): void {
  app.on('web-contents-created', (_event, contents) => {
    if (contents.getType() === 'webview') return
    // Denied with no side effect, as `main` (77ca6a6d12, GHSA-9f4c-93c8-jc8g): a sandboxed iframe
    // of untrusted artifact HTML can reach this handler with no gesture, so opening the URL here
    // would let it drive the system browser. Links the user clicks go through `shell.openExternal`.
    contents.setWindowOpenHandler(() => ({ action: 'deny' }))
    contents.on('did-start-navigation', event => {
      if (!event.isMainFrame || event.isSameDocument) return
      const owner = BrowserWindow.fromWebContents(contents)
      if (owner) deps.pdfs.forget(owner.id)
    })
    // A sandboxed preview can still navigate its own frame. Keep it on its
    // in-memory document, including when a script or a meta refresh redirects it.
    contents.on('will-frame-navigate', event => {
      if (event.isMainFrame || !deps.isOurs(contents)) return
      if (event.url === 'about:srcdoc' || event.url === 'about:blank') return
      const owner = BrowserWindow.fromWebContents(contents)
      if (
        !owner ||
        !deps.isAppUrl(contents.mainFrame.url) ||
        !deps.pdfs.allow(owner.id, contents.mainFrame, event)
      )
        event.preventDefault()
    })
    contents.on('will-navigate', (event, url) => {
      if (deps.isAppUrl(url) || deps.mayBrowse(contents)) return
      event.preventDefault()
      if (WEB.test(url)) void shell.openExternal(url)
    })
  })
  restrictPermissions(session.defaultSession, deps)
}

function restrictPermissions(target: Session, deps: GuardDeps): void {
  const allowed = (
    contents: WebContents | null,
    permission: string,
    mediaTypes?: readonly string[],
  ): boolean => {
    if (contents === null || !deps.isOurs(contents) || !ALLOWED.has(permission)) return false
    // Voice input only: no camera, no screen capture through getUserMedia.
    return permission !== 'media' || (mediaTypes ?? []).every(type => type === 'audio')
  }
  target.setPermissionRequestHandler((contents, permission, callback, details) => {
    const mediaTypes = 'mediaTypes' in details ? details.mediaTypes : undefined
    callback(allowed(contents, permission, mediaTypes))
  })
  target.setPermissionCheckHandler((contents, permission) => allowed(contents, permission))
}
