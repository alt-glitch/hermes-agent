/**
 * The in-app browser's main-process side; `ipc/features/browser.ts` is the renderer's reference.
 *
 * Electron builds a guest's web preferences from the `<webview>` element's attributes, so the
 * page decides them unless main does. On every attach main accepts only our own app page as the
 * host, a web or file source and a preview partition, then wipes the preferences and assigns one
 * fixed set. A guest's links, permissions and fullscreen exit are policed here, and the mouse
 * back/forward buttons and the macOS swipe are claimed here, so the app page's own history never
 * moves, and pushed to the window they happened in.
 */

import { app, BrowserWindow, session, webContents } from 'electron'
import type { MouseInputEvent, NativeImage, Session, WebContents, WebPreferences } from 'electron'
import { BROWSER_PARTITION, PROFILE_ID_PATTERN } from '@hermes/desktop-ipc'
import type { BrowserDirection, browserChannels, HandlersOf } from '@hermes/desktop-ipc'
import { GUEST_OPEN } from '../preload/guest-channel.ts'
import { openExternal } from './handlers.ts'
import type { Logger } from './log.ts'
import type { Windows } from './windows.ts'
import { KINDS } from './windows/kinds.ts'

export interface BrowserDeps {
  readonly windows: Windows
  readonly log: Logger
  /** The bundled guest preload (`dist/guest.cjs`). */
  readonly guestPreload: string
}

export interface BrowserFeature {
  readonly handlers: HandlersOf<typeof browserChannels>
}

/** An attach request decided: the partition the guest lives in, or why it may not exist. */
export type Admission =
  | { readonly ok: true; readonly partition: string }
  | { readonly ok: false; readonly reason: string }

const SOURCES = new Set(['http:', 'https:', 'file:'])
// What a page needs to play a video fullscreen and fill a copy button. The rest (camera,
// microphone, location, notifications) would be granted silently by Electron's default.
const PERMISSIONS = new Set(['fullscreen', 'clipboard-sanitized-write'])
const MAIL = /^mailto:/i

/** Whether `partition` is one `browserPartition` names: the default jar or a profile's. */
export function isBrowserPartition(partition: string): boolean {
  if (partition === BROWSER_PARTITION) return true
  const profile = partition.startsWith(`${BROWSER_PARTITION}-`)
    ? partition.slice(BROWSER_PARTITION.length + 1)
    : ''
  return profile !== 'default' && PROFILE_ID_PATTERN.test(profile)
}

/** Decides an attach from the element's parameters. The reason names no URL: one may carry a token. */
export function admit(params: Readonly<Record<string, string | undefined>>): Admission {
  const { src, partition } = params
  const scheme = src !== undefined && URL.canParse(src) ? new URL(src).protocol : null
  if (scheme === null || !SOURCES.has(scheme)) return { ok: false, reason: `source ${scheme ?? 'missing'}` }
  if (partition === undefined || !isBrowserPartition(partition)) {
    return { ok: false, reason: `partition ${partition === undefined ? 'missing' : 'foreign'}` }
  }
  return { ok: true, partition }
}

/** Replaces whatever the element asked for with the one guest shape; only the app's zoom carries over. */
function harden(preferences: WebPreferences, partition: string, preload: string): void {
  const { zoomFactor } = preferences
  for (const key of Object.keys(preferences)) Reflect.deleteProperty(preferences, key)
  Object.assign(preferences, {
    preload,
    partition,
    sandbox: true,
    contextIsolation: true,
    nodeIntegration: false,
    nodeIntegrationInWorker: false,
    nodeIntegrationInSubFrames: false,
    webSecurity: true,
    allowRunningInsecureContent: false,
    experimentalFeatures: false,
    webviewTag: false,
    plugins: false,
    navigateOnDragDrop: false,
    // Electron's own key for a webview without `allowpopups`: `window.open` returns null.
    disablePopups: true,
    ...(zoomFactor === undefined ? {} : { zoomFactor }),
  })
}

/**
 * Keeps the mouse back/forward buttons from the page: Chromium walks a page's own history on them,
 * which in the app page would leave the app. `app-command` and `swipe` say what the user meant.
 */
function claimHistoryButtons(event: { preventDefault(): void }, mouse: MouseInputEvent): void {
  // Electron's type names only left, middle and right; it sends `back` and `forward` too.
  const button: string | undefined = mouse.button
  if (button === 'back' || button === 'forward') event.preventDefault()
}

export function browserFeatures(deps: BrowserDeps): BrowserFeature {
  const { windows, log } = deps
  const guests = new WeakSet<WebContents>()
  const policed = new WeakSet<Session>()

  /** The host may be only an app window showing our own page. */
  const mayHost = (contents: WebContents): boolean => {
    const window = contents.getType() === 'window' ? BrowserWindow.fromWebContents(contents) : null
    const role = window === null ? null : windows.roleOf(window.id)
    return role !== null && KINDS[role.kind].surface === 'app' && windows.isAppUrl(contents.getURL())
  }

  const police = (jar: Session): void => {
    if (policed.has(jar)) return
    policed.add(jar)
    jar.setPermissionRequestHandler((_contents, permission, callback, details) =>
      callback(
        PERMISSIONS.has(permission) ||
          // A mail link asks the OS for the mail app; nothing else may leave the page.
          (permission === 'openExternal' && 'externalURL' in details && MAIL.test(details.externalURL ?? '')),
      ),
    )
    jar.setPermissionCheckHandler((_contents, permission) => PERMISSIONS.has(permission))
  }

  const wireGuest = (guest: WebContents): void => {
    guests.add(guest)
    guest.on('before-mouse-event', claimHistoryButtons)
    // Deny with no side effect: opening the URL here is GHSA-9f4c-93c8-jc8g's forced-open path.
    guest.setWindowOpenHandler(() => ({ action: 'deny' }))
    guest.on('ipc-message', (_event, channel, url: unknown) => {
      if (channel !== GUEST_OPEN || typeof url !== 'string') return
      // The same rule as `shell.openExternal`: web and mail links only.
      openExternal(url).catch((error: unknown) =>
        log.warn('browser', 'link not opened', { error: String(error) }),
      )
    })
    // A page that took the screen and swallows Esc must not lock the user in.
    guest.on('before-input-event', (event, input) => {
      if (input.type !== 'keyDown' || input.key !== 'Escape') return
      const host = guest.hostWebContents as WebContents | null
      const window = host === null ? null : BrowserWindow.fromWebContents(host)
      if (window === null || !window.isFullScreen()) return
      event.preventDefault()
      window.setFullScreen(false)
    })
  }

  app.on('web-contents-created', (_created, contents) => {
    contents.on('will-attach-webview', (event, preferences, params) => {
      const admission: Admission = mayHost(contents) ? admit(params) : { ok: false, reason: 'host' }
      if (!admission.ok) {
        event.preventDefault()
        log.warn('browser', 'guest refused', { reason: admission.reason })
        return
      }
      harden(preferences, admission.partition, deps.guestPreload)
      police(session.fromPartition(admission.partition))
    })
    contents.on('did-attach-webview', (_event, guest) => wireGuest(guest))
  })

  app.on('browser-window-created', (_created, window) => {
    const navigate = (direction: BrowserDirection): void => {
      if (windows.roleOf(window.id) === null) return
      // A guest holding the keyboard has a focused frame; `isFocused()` is true for every guest of
      // a focused window, so it cannot tell.
      const focused = webContents
        .getAllWebContents()
        .find(c => guests.has(c) && c.hostWebContents === window.webContents && c.focusedFrame !== null)
      const guest = focused?.id ?? null
      windows.pushTo(window.id, 'browser.navigate', { direction, guest })
    }
    window.webContents.on('before-mouse-event', (event, mouse) => {
      if (windows.roleOf(window.id) !== null) claimHistoryButtons(event, mouse)
    })
    window.on('app-command', (event, command) => {
      const direction =
        command === 'browser-backward' ? 'back' : command === 'browser-forward' ? 'forward' : null
      if (direction === null) return
      // On Windows an unclaimed command walks the app page's own history.
      event.preventDefault()
      navigate(direction)
    })
    // A swipe to the left uncovers what was before, as in Safari and Finder: back.
    window.on('swipe', (_event, direction) => {
      if (direction === 'left') navigate('back')
      else if (direction === 'right') navigate('forward')
    })
  })

  return {
    handlers: {
      'browser.capture': async ({ guest: id, rect }, caller) => {
        const guest = webContents.fromId(id)
        const host = windows.window(caller.windowId)?.webContents
        if (
          guest === undefined ||
          !guests.has(guest) ||
          host === undefined ||
          guest.hostWebContents !== host
        ) {
          throw new Error('That page is not in this window.')
        }
        const image = await guest.capturePage()
        if (image.isEmpty()) throw new Error('The page showed nothing to capture.')
        if (rect === undefined) return image.toDataURL()
        // In a world of our own, so the page cannot redefine what its width reads.
        const width: unknown = await guest.executeJavaScriptInIsolatedWorld(1001, [{ code: 'innerWidth' }])
        return cropped(image, rect, typeof width === 'number' && width > 0 ? width : null).toDataURL()
      },
    },
  }
}

/**
 * `rect`, in CSS pixels of a viewport `cssWidth` wide, cut from the page's bitmap. Capturing a
 * guest with a rect is unreliable (empty on Windows, shifted under scaling), so the whole page is
 * captured and cut here; a rect that misses the page gives the whole page, not nothing.
 */
function cropped(
  image: NativeImage,
  rect: { readonly x: number; readonly y: number; readonly width: number; readonly height: number },
  cssWidth: number | null,
): NativeImage {
  const size = image.getSize()
  const scale = cssWidth === null ? 1 : size.width / cssWidth
  const x = Math.min(size.width, Math.floor(rect.x * scale))
  const y = Math.min(size.height, Math.floor(rect.y * scale))
  const width = Math.min(size.width - x, Math.ceil(rect.width * scale))
  const height = Math.min(size.height - y, Math.ceil(rect.height * scale))
  return width < 1 || height < 1 ? image : image.crop({ x, y, width, height })
}
