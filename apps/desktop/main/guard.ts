/**
 * What pages may do: our windows may not navigate away from the app or open new windows (web
 * links go to the default browser), and get only the permissions a chat app needs. Every other
 * page gets none. In-app browser guests and who may attach one are `browser.ts`'s.
 */

import { app, session, shell } from 'electron'
import type { Session, WebContents } from 'electron'

const WEB = /^https?:/i
const ALLOWED = new Set([
  'media',
  'notifications',
  'clipboard-read',
  'clipboard-sanitized-write',
  'fullscreen',
])

export interface GuardDeps {
  readonly isAppUrl: (url: string) => boolean
  readonly isOurs: (contents: WebContents) => boolean
  /** A sign-in window, which follows its identity provider's pages. */
  readonly mayBrowse: (contents: WebContents) => boolean
}

export function installGuard(deps: GuardDeps): void {
  app.on('web-contents-created', (_event, contents) => {
    if (contents.getType() === 'webview') return
    contents.setWindowOpenHandler(({ url }) => {
      if (WEB.test(url)) void shell.openExternal(url)
      return { action: 'deny' }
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
