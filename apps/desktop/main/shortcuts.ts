/**
 * Window keyboard shortcuts main claims before the page sees them. Windows and Linux have no
 * application menu, so these are the only place the chords exist there; on macOS the menu shows
 * the same chords without registering them, so a press is handled once.
 */

import type { AppCommand, Platform } from '@hermes/desktop-ipc'

export interface KeyInput {
  readonly type: string
  readonly key: string
  readonly code: string
  readonly control: boolean
  readonly meta: boolean
  readonly alt: boolean
  readonly shift: boolean
  readonly isAutoRepeat: boolean
}

export type ShortcutAction =
  | { readonly kind: 'command'; readonly command: AppCommand }
  | { readonly kind: 'zoom'; readonly step: -1 | 0 | 1 }
  | { readonly kind: 'devtools' }
  /** F12 a page claimed: stopped here and forwarded to that page (`window.f12`). */
  | { readonly kind: 'forward' }
  /** A key the page must not see (an auto-repeated ⌘W or ⌘R from the app that lost focus). */
  | { readonly kind: 'swallow' }

const COMMAND_KEYS: Readonly<Record<string, AppCommand>> = { w: 'close-tab', r: 'reload', f: 'find' }

/**
 * What F12 does in a window (main's `f12ShortcutDecision`): a page that claimed it (a keybinding on
 * F12, or one being recorded) gets it forwarded; else Settings > Advanced "Disable F12" stops it;
 * else it toggles DevTools.
 */
export type F12 = 'forward' | 'block' | 'devtools'

/**
 * How long after a window gains focus a close-tab or reload keyDown is taken to belong to the
 * app that just lost focus (main FOCUS_GRACE_MS, #105498: Windows synthesizes the held Ctrl+W
 * into the window that comes forward).
 */
export const FOCUS_GRACE_MS = 200

/**
 * What a key press in an app window means to main, before the page sees it. The window chords
 * follow main's windowAcceleratorAction (the platform's Ctrl or Cmd without Alt; another modifier
 * held as well does not matter); DevTools and F12 follow main's own handlers.
 */
export function shortcutFor(
  input: KeyInput,
  platform: Platform,
  f12: F12 = 'devtools',
  msSinceFocus = Number.POSITIVE_INFINITY,
): ShortcutAction | null {
  if (input.type !== 'keyDown') return null
  if (input.key === 'F12')
    return f12 === 'forward'
      ? { kind: 'forward' }
      : f12 === 'block'
        ? { kind: 'swallow' }
        : { kind: 'devtools' }
  const mac = platform === 'darwin'
  const key = input.key.toLowerCase()
  // Only Ctrl+Shift+I (Cmd+Alt+I on macOS) opens DevTools.
  const devtools = mac
    ? input.meta && !input.control && input.alt && !input.shift && key === 'i'
    : input.control && !input.meta && input.shift && !input.alt && key === 'i'
  if (devtools) return { kind: 'devtools' }
  if (!(mac ? input.meta : input.control) || input.alt) return null
  const command = COMMAND_KEYS[key]
  if ((command === 'close-tab' || command === 'reload') && !input.shift) {
    // Claimed but not acted on: a held key repeating, or a keyDown arriving with the focus.
    return input.isAutoRepeat || msSinceFocus < FOCUS_GRACE_MS
      ? { kind: 'swallow' }
      : { kind: 'command', command }
  }
  // Find is claimed here on Linux only, where GNOME-based desktops keep Ctrl+F from the page
  // (main #81727). On macOS and Windows the page's own find keybinding has it, so the user can
  // rebind it (main installs its find hook on Linux alone).
  if (command === 'find' && platform === 'linux' && !input.shift) return { kind: 'command', command }
  // Ctrl/Cmd+Shift+0 is not a zoom chord.
  if (input.key === '0') return input.shift ? null : { kind: 'zoom', step: 0 }
  // Plus is Shift+= on US layouts, so zoom in accepts Shift (#43517).
  if (input.key === '=' || input.key === '+') return { kind: 'zoom', step: 1 }
  // Shift+- is _ on most layouts, not zoom out.
  if (input.key === '-' && !input.shift) return { kind: 'zoom', step: -1 }
  return null
}
