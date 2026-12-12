/**
 * The preload of every in-app browser guest (`<webview>`); main forces it whatever the page asked
 * for. It exposes nothing to the page's world.
 *
 * A guest gets no popups, so Chromium drops a `target="_blank"` link click before
 * any handler sees it, and the link would do nothing. A trusted primary-button click on one is
 * handed to main, which opens it in the system browser if it is a web or mail link. A page's own
 * `window.open` stays refused, and `isTrusted` keeps script from opening anything: a synthetic
 * `click()` is never trusted.
 */

import { ipcRenderer } from 'electron'
import { GUEST_CONTROLS } from '../ipc/features/browser.ts'
import { collectControls } from './guest-controls.ts'
import { GUEST_OPEN } from './guest-channel.ts'

// The little of the DOM this file touches; the desktop tsconfig has no DOM library (main runs in Node).
interface Click {
  readonly isTrusted: boolean
  readonly button: number
  composedPath(): readonly unknown[]
}
interface Link {
  readonly target: string
  readonly href: string
}
declare const window: {
  addEventListener(type: 'click', listener: (event: Click) => void, capture: boolean): void
}
declare const HTMLAnchorElement: abstract new () => Link

if (process.isMainFrame)
  ipcRenderer.on(GUEST_CONTROLS, (_event, id: unknown) => {
    if (typeof id === 'string' && id.length === 36)
      ipcRenderer.sendToHost(GUEST_CONTROLS, id, collectControls())
  })

window.addEventListener(
  'click',
  event => {
    if (!event.isTrusted || event.button !== 0) return
    // The composed path climbs out of shadow roots too, to the link around whatever was hit.
    const link = event.composedPath().find((node): node is Link => node instanceof HTMLAnchorElement)
    if (link !== undefined && link.target.toLowerCase() === '_blank' && link.href !== '') {
      ipcRenderer.send(GUEST_OPEN, link.href)
    }
  },
  true,
)
