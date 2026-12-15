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

export function shortcutFor(
  input: KeyInput,
  platform: Platform,
  f12: F12 = 'devtools',
): ShortcutAction | null {
  if (input.type !== 'keyDown') return null
  if (input.key === 'F12')
    return f12 === 'forward'
      ? { kind: 'forward' }
      : f12 === 'block'
        ? { kind: 'swallow' }
        : { kind: 'devtools' }
  const mod = platform === 'darwin' ? input.meta && !input.control : input.control && !input.meta
  if (!mod) return null
  const key = input.key.toLowerCase()
  const devtools =
    platform === 'darwin'
      ? input.alt && !input.shift && key === 'i'
      : input.shift && !input.alt && key === 'i'
  if (devtools) return { kind: 'devtools' }
  if (input.alt) return null
  // Plus is Shift+= on US layouts, so zoom in accepts Shift; the others must not have it.
  if (key === '+' || key === '=') return { kind: 'zoom', step: 1 }
  if (input.shift) return null
  if (key === '-' || key === '_') return { kind: 'zoom', step: -1 }
  if (key === '0') return { kind: 'zoom', step: 0 }
  const command = COMMAND_KEYS[key]
  if (command === undefined) return null
  // An auto-repeated ⌘W or ⌘R belongs to a key held in the app that just lost focus.
  return input.isAutoRepeat ? { kind: 'swallow' } : { kind: 'command', command }
}
