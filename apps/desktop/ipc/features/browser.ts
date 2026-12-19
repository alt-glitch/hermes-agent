/**
 * The in-app browser: web pages in a `<webview>` inside the app windows (main, session, instance,
 * browser), as the chat's preview pane and the browser pop-out show them.
 *
 * Creating one: `document.createElement('webview')` with `partition` set to
 * `browserPartition(profile)` (the profile that owns the chat; null for the default) and `src`
 * set to an `http:`, `https:` or `file:` URL, before it is attached. Any other source, or a
 * partition outside that family, and main refuses the guest (the element stays empty). Nothing
 * else needs setting: whatever `webpreferences`, `preload`, `nodeintegration`, `allowpopups` or
 * `disablewebsecurity` the element carries, main gives every guest the same sandboxed, isolated,
 * Node-free preferences and its own guest preload, which exposes nothing to the page. A guest
 * never opens a window: a click on a `target="_blank"` link opens the system browser (http,
 * https and mailto only), `window.open` returns null.
 *
 * Mouse back/forward buttons (Windows, Linux) and a horizontal three-finger swipe (macOS) never
 * move the app page's own history: main claims them and pushes `browser.navigate` to the window
 * they happened in. `guest` says which `<webview>` holds the keyboard there (compare with
 * `webview.getWebContentsId()`), since a guest's focus is invisible to the host page; the page
 * walks the history of the pane the user is in, and ignores the push when no pane is showing.
 */

import * as s from '../schema.ts'
import { invoke, out, profileId, push, send } from '../define.ts'
import { spellWord } from './edit.ts'
import type { ProfileId } from '../types.ts'

export type BrowserDirection = 'back' | 'forward' | 'reload' | 'close'

export interface BrowserNavigate {
  readonly direction: BrowserDirection
  /** The webContents id of this window's focused `<webview>`, or null when focus is in the app. */
  readonly guest: number | null
}

/** The default profile's jar; main's name, so in-app sign-ins survive the rewrite. */
export const BROWSER_PARTITION = 'persist:hermes-preview'

/** The cookie jar a profile's pages live in: one per profile, so sign-ins never cross profiles. */
export const browserPartition = (profile: ProfileId | null): string =>
  profile === null || profile === 'default' ? BROWSER_PARTITION : `${BROWSER_PARTITION}-${profile}`

/** Hosts that mean "the machine this resolved on". */
const LOOPBACK_HOSTS = new Set(['0.0.0.0', '127.0.0.1', '::1', 'localhost'])

/** The loopback host and port `rawUrl` names (http or https, any port), or null. Against a remote
 * backend such an address is the host's, not this machine's (`browser.reach`). */
export function loopbackTarget(rawUrl: string): { readonly host: string; readonly port: number } | null {
  let parsed: URL
  try {
    parsed = new URL(rawUrl)
  } catch {
    return null
  }
  if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return null
  const host = parsed.hostname.replace(/^\[|\]$/g, '').toLowerCase()
  if (!LOOPBACK_HOSTS.has(host)) return null
  const port = Number(parsed.port || (parsed.protocol === 'https:' ? 443 : 80))
  return Number.isInteger(port) && port > 0 && port < 65_536 ? { host, port } : null
}

const length = s.number({ int: true, min: 0, max: 100_000 })

export const browserChannels = {
  'browser.navigate': push(out<BrowserNavigate>()),
  /**
   * `url` as this machine can load it (main's `hermes:preview:reach`): against an SSH backend, the
   * host's loopback address (`localhost`, `127.0.0.1`, `0.0.0.0`, `::1`, any port) through a
   * forward over that connection for `profile`, as `http://127.0.0.1:<local port>` with the same
   * path, query and hash. Anything else (a local backend, a URL or cloud one, another host, a
   * failed forward) comes back unchanged.
   */
  'browser.reach': invoke(
    s.object({ url: s.string({ min: 1, max: 8192 }), profile: s.nullable(profileId) }),
    out<string>(),
  ),
  /**
   * A PNG data URL of one of the caller's own guests: the visible page, or `rect` of it in CSS
   * pixels. Refused for a guest of another window.
   */
  'browser.capture': invoke(
    s.object({
      guest: s.number({ int: true, min: 1, max: 2 ** 31 - 1 }),
      rect: s.optional(s.object({ x: length, y: length, width: length, height: length })),
    }),
    out<string>(),
  ),
  /**
   * The right-click menu's two verbs a page cannot run on its own guest (main's
   * `context-menu:guest-add-word` and copy image): add `word` to the guest's own dictionary (its
   * partition's), or copy the picture where its menu was opened. Refused for a guest of another window.
   */
  'browser.guestEdit': send(
    s.union(
      s.object({
        guest: s.number({ int: true, min: 1, max: 2 ** 31 - 1 }),
        action: s.literal('learn'),
        word: spellWord,
      }),
      s.object({ guest: s.number({ int: true, min: 1, max: 2 ** 31 - 1 }), action: s.literal('copyImage') }),
    ),
  ),
} as const

/** A browser host may ask its own isolated guest preload for visible tour targets.
 * Only a request ID crosses into the guest, never agent text or selectors. */
export const GUEST_CONTROLS = 'hermes-guest:controls'
const fraction = s.number({ min: 0, max: 1 })
const control = s.object({
  selector: s.string({ min: 1, max: 96 }),
  role: s.string({ min: 1, max: 16 }),
  label: s.string({ min: 1, max: 80 }),
  x: fraction,
  y: fraction,
  width: fraction,
  height: fraction,
})
export type GuestControl = s.Infer<typeof control>
export const guestControls = s.array(control, { max: 64 })
