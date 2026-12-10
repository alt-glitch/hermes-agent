/**
 * Global chords: key combinations that reach the app while another app has focus (quick entry,
 * the HUD's snap). One owner of Electron's `globalShortcut`, so each feature holds at most one
 * chord, a refused chord is reported as `taken`, and everything is released at quit.
 *
 * Saved chords are Electron accelerators (`CommandOrControl+Shift+Space`), the form the old
 * `quick-entry.json` holds; `parseAccelerator` turns what a user typed into that form.
 */

export const QUICK_ENTRY_CHORD = 'CommandOrControl+Shift+Space'
export const HUD_SNAP_CHORD = 'CommandOrControl+Shift+G'

/** The slice of Electron's `globalShortcut` used here. */
export interface GlobalShortcutApi {
  register(accelerator: string, callback: () => void): boolean
  unregister(accelerator: string): void
  isRegistered(accelerator: string): boolean
}

export type ChordOwner = 'quick-entry' | 'hud-snap'

export class GlobalChords {
  readonly #api: GlobalShortcutApi
  readonly #held = new Map<ChordOwner, string>()

  constructor(api: GlobalShortcutApi) {
    this.#api = api
  }

  /** Registers `accelerator` for `owner`, replacing the chord it held; false when it is taken. */
  claim(owner: ChordOwner, accelerator: string, run: () => void): boolean {
    this.release(owner)
    let ok = false
    try {
      // Our own other chord counts as taken too: one press must do one thing.
      ok = !this.#api.isRegistered(accelerator) && this.#api.register(accelerator, run)
    } catch {
      ok = false
    }
    if (ok) this.#held.set(owner, accelerator)
    return ok
  }

  release(owner: ChordOwner): void {
    const held = this.#held.get(owner)
    if (held === undefined) return
    this.#held.delete(owner)
    try {
      this.#api.unregister(held)
    } catch {
      // A chord the system already dropped needs no release.
    }
  }

  releaseAll(): void {
    for (const owner of this.#held.keys()) this.release(owner)
  }
}

export type AcceleratorError =
  | 'empty'
  | 'invalid-key'
  | 'invalid-modifier'
  | 'no-key'
  | 'no-modifier'
  | 'reserved'

export type ParsedAccelerator =
  | { readonly ok: true; readonly accelerator: string }
  | { readonly ok: false; readonly reason: AcceleratorError }

/** Lower-case spelling -> canonical name, in display order. */
const MODIFIERS: ReadonlyMap<string, string> = new Map([
  ['commandorcontrol', 'CommandOrControl'],
  ['cmdorctrl', 'CommandOrControl'],
  ['command', 'Command'],
  ['cmd', 'Command'],
  ['control', 'Control'],
  ['ctrl', 'Control'],
  ['super', 'Super'],
  ['meta', 'Super'],
  ['alt', 'Alt'],
  ['option', 'Option'],
  ['altgr', 'AltGr'],
  ['shift', 'Shift'],
])
const ORDER = ['CommandOrControl', 'Command', 'Control', 'Super', 'Alt', 'Option', 'AltGr', 'Shift']

const NAMED_KEYS = [
  'Backspace',
  'Delete',
  'Down',
  'End',
  'Enter',
  'Escape',
  'Home',
  'Insert',
  'Left',
  'MediaNextTrack',
  'MediaPlayPause',
  'MediaPreviousTrack',
  'MediaStop',
  'PageDown',
  'PageUp',
  'Plus',
  'PrintScreen',
  'Return',
  'Right',
  'Space',
  'Tab',
  'Up',
  'VolumeDown',
  'VolumeMute',
  'VolumeUp',
]
const KEYS: ReadonlyMap<string, string> = new Map(NAMED_KEYS.map(key => [key.toLowerCase(), key]))
const PUNCTUATION = new Set('!"#$%&\'()*,-./:;<=>?@[\\]^_`{|}~')

function canonicalKey(token: string): string | null {
  const named = KEYS.get(token)
  if (named !== undefined) return named
  if (/^f([1-9]|1\d|2[0-4])$/.test(token)) return token.toUpperCase()
  if (/^num([0-9]|lock|dec|add|sub|mult|div)$/.test(token)) return token
  if (/^[a-z0-9]$/.test(token)) return token.toUpperCase()
  return token.length === 1 && PUNCTUATION.has(token) ? token : null
}

/**
 * A chord the user typed, as an accelerator: modifiers first in a fixed order, then one key.
 * Beyond Electron's grammar, a chord needs a modifier (a bare global key steals that key from
 * every app) and may not be Escape (inside quick entry Escape dismisses it).
 */
export function parseAccelerator(raw: string): ParsedAccelerator {
  // `+` separates parts, so a lone `+` key is spelled `Plus`.
  const parts = raw
    .split('+')
    .map(part => part.trim())
    .filter(part => part !== '')
  if (parts.length === 0) return { ok: false, reason: 'empty' }
  const modifiers = new Set<string>()
  let key: string | null = null
  for (const part of parts) {
    const lower = part.toLowerCase()
    const modifier = MODIFIERS.get(lower)
    if (modifier !== undefined) {
      if (key !== null) return { ok: false, reason: 'invalid-modifier' }
      modifiers.add(modifier)
      continue
    }
    if (key !== null) return { ok: false, reason: 'invalid-key' }
    key = canonicalKey(lower)
    if (key === null) return { ok: false, reason: 'invalid-key' }
  }
  if (key === null) return { ok: false, reason: 'no-key' }
  if (modifiers.size === 0) return { ok: false, reason: 'no-modifier' }
  if (key === 'Escape') return { ok: false, reason: 'reserved' }
  const ordered = [...modifiers].toSorted((a, b) => ORDER.indexOf(a) - ORDER.indexOf(b))
  return { ok: true, accelerator: [...ordered, key].join('+') }
}
