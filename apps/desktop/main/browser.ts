/**
 * The in-app browser's main-process side; `ipc/features/browser.ts` is the renderer's reference.
 *
 * Electron builds a guest's web preferences from the `<webview>` element's attributes, so the
 * page decides them unless main does. On every attach main accepts only our own app page as the
 * host, a web or file source and a preview partition, then wipes the preferences and assigns one
 * fixed set. A guest's links and fullscreen exit are policed here, and the mouse back/forward
 * buttons and the macOS swipe are claimed here, so the app page's own history never moves, and
 * pushed to the window they happened in.
 *
 * A guest's permission requests (camera, microphone, location, external apps) keep Electron's
 * default, which grants them, as `main` does: narrowing them would take away what a previewed page
 * can do today, so that is the operator's call (plans/desktop-main-browser.md).
 */

import { app, BrowserWindow, webContents } from 'electron'
import type { MouseInputEvent, NativeImage, WebContents, WebPreferences } from 'electron'
import { admittedMedia, BROWSER_PARTITION, DEFAULT_PROFILE, PROFILE_ID_PATTERN } from '@hermes/desktop-ipc'
import type { BrowserDirection, browserChannels, HandlersOf, ProfileId } from '@hermes/desktop-ipc'
import { GUEST_OPEN } from '../preload/guest-channel.ts'
import type { Logger } from './log.ts'
import type { Windows } from './windows.ts'
import { shortcutFor } from './shortcuts.ts'
import { KINDS } from './windows/kinds.ts'
import { isMediaSession, prepareMedia } from './media-session.ts'

export interface BrowserDeps {
  readonly windows: Windows
  readonly log: Logger
  /** The bundled guest preload (`dist/guest.cjs`). */
  readonly guestPreload: string
  /** A URL as this machine can load it (an SSH host's loopback through a forward). */
  readonly reach: (profile: ProfileId, url: string) => Promise<string>
  /** The app's external opener (`external-open.ts`: the Windows browser inside WSL). */
  readonly openOutside: (raw: string) => Promise<boolean>
}

export interface BrowserFeature {
  readonly handlers: HandlersOf<typeof browserChannels>
}

/** An attach request decided: the partition the guest lives in, or why it may not exist. */
export type Admission =
  | { readonly ok: true; readonly partition: string; readonly media?: true }
  | { readonly ok: false; readonly reason: string }

const SOURCES = new Set(['http:', 'https:', 'file:'])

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
  if (src && partition && admittedMedia(src, partition)) return { ok: true, partition, media: true }
  const scheme = src !== undefined && URL.canParse(src) ? new URL(src).protocol : null
  if (scheme === null || !SOURCES.has(scheme)) return { ok: false, reason: `source ${scheme ?? 'missing'}` }
  if (partition === undefined || !isBrowserPartition(partition)) {
    return { ok: false, reason: `partition ${partition === undefined ? 'missing' : 'foreign'}` }
  }
  return { ok: true, partition }
}

/** Replaces whatever the element asked for with the one guest shape; only the app's zoom carries over. */
function harden(preferences: WebPreferences, partition: string, preload: string | null): void {
  const { zoomFactor } = preferences
  for (const key of Object.keys(preferences)) Reflect.deleteProperty(preferences, key)
  Object.assign(preferences, {
    ...(preload ? { preload } : {}),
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
  const pointer = new WeakMap<WebContents, { readonly x: number; readonly y: number }>()

  /** The host may be only an app window showing our own page. */
  const mayHost = (contents: WebContents): boolean => {
    const window = contents.getType() === 'window' ? BrowserWindow.fromWebContents(contents) : null
    const role = window === null ? null : windows.roleOf(window.id)
    return role !== null && KINDS[role.kind].surface === 'app' && windows.isAppUrl(contents.getURL())
  }

  const wireGuest = (guest: WebContents): void => {
    const media = isMediaSession(guest.session)
    if (media) guest.on('will-navigate', event => event.preventDefault())
    else guests.add(guest)
    guest.on('before-mouse-event', claimHistoryButtons)
    // Where its right-click menu opened: Copy image copies the picture there.
    guest.on('context-menu', (_event, params) => pointer.set(guest, { x: params.x, y: params.y }))
    // Deny with no side effect: opening the URL here is GHSA-9f4c-93c8-jc8g's forced-open path.
    guest.setWindowOpenHandler(() => ({ action: 'deny' }))
    guest.on('ipc-message', (_event, channel, url: unknown) => {
      if (media || channel !== GUEST_OPEN || typeof url !== 'string') return
      // A web page gets web and mail links only (never a local path), through the app's opener.
      if (!/^(https?|mailto):/i.test(url.trim())) return
      deps
        .openOutside(url)
        .catch((error: unknown) => log.warn('browser', 'link not opened', { error: String(error) }))
    })
    // A page that took the screen and swallows Esc must not lock the user in.
    guest.on('before-input-event', (event, input) => {
      if (input.type !== 'keyDown') return
      // Electron types it as always there; a guest whose host has gone has none.
      const host: WebContents | null = guest.hostWebContents
      const window = host === null ? null : BrowserWindow.fromWebContents(host)
      if (window === null || windows.roleOf(window.id) === null) return
      if (input.key !== 'Escape') {
        // A focused guest receives its own before-input-event. Redirect only
        // the two pane commands, scoped to this exact guest and owning window.
        const action = shortcutFor(
          input,
          process.platform === 'darwin' ? 'darwin' : process.platform === 'win32' ? 'win32' : 'linux',
        )
        if (action?.kind !== 'command' || (action.command !== 'reload' && action.command !== 'close-tab'))
          return
        event.preventDefault()
        if (media) {
          windows.pushTo(window.id, 'app.command', action.command)
          return
        }
        windows.pushTo(window.id, 'browser.navigate', {
          direction: action.command === 'reload' ? 'reload' : 'close',
          guest: guest.id,
        })
        return
      }
      if (!window.isFullScreen()) return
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
      if (admission.media) {
        try {
          prepareMedia(admission.partition)
        } catch {
          event.preventDefault()
          log.warn('browser', 'could not isolate media guest')
          return
        }
      }
      harden(preferences, admission.partition, admission.media ? null : deps.guestPreload)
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

  /** One of the caller's own guests (a guest of another window is refused). */
  const ownGuest = (id: number, windowId: number): WebContents => {
    const guest = webContents.fromId(id)
    const host = windows.window(windowId)?.webContents
    if (guest === undefined || !guests.has(guest) || host === undefined || guest.hostWebContents !== host)
      throw new Error('That page is not in this window.')
    return guest
  }

  return {
    handlers: {
      'browser.reach': ({ url, profile }) => deps.reach(profile ?? DEFAULT_PROFILE, url),
      'browser.guestEdit': (request, caller) => {
        const guest = ownGuest(request.guest, caller.windowId)
        if (request.action === 'learn') guest.session.addWordToSpellCheckerDictionary(request.word)
        else {
          const at = pointer.get(guest)
          if (at !== undefined) guest.copyImageAt(at.x, at.y)
        }
      },
      'browser.capture': async ({ guest: id, rect }, caller) => {
        const guest = ownGuest(id, caller.windowId)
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
