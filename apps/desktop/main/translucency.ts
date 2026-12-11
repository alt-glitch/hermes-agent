/**
 * The app windows' look that main owns: translucency (the material behind the page, the page's
 * backing, the window's opacity) and the pinned theme, each persisted in the user-data folder
 * under `main`'s names so a cold launch creates its windows right before any page has loaded:
 * `translucency.json` (the resolved state) and `native-theme.json` (`{"themeSource": ...}`).
 *
 * Why windows are born with their backing: on macOS a page backing changed at run time is lost
 * on a window that has not been compositing for a few seconds (measured by `main` on macOS 26), so
 * the first window must already be transparent-backed when glass is on. Glass is on by default on
 * macOS and Windows 11 (a sidebar tint of 29), as in `main`; the lever starts there, not at 0.
 *
 * Live changes from Settings are diffed: a tint drag under glass changes nothing native (the
 * renderer paints the tint), and `setVibrancy` restarts its animation on every call. On Windows
 * `setOpacity` makes a window layered for good, which costs it its backdrop, so opacity is only
 * set when the window fades or is coming back from a fade.
 */

import type { BrowserWindow, BrowserWindowConstructorOptions } from 'electron'
import type { Translucency, TranslucencySupport } from '@hermes/desktop-ipc'
import {
  glassActive,
  parseTranslucency,
  TRANSLUCENCY_OFF,
  windowOpacity,
} from '../ipc/features/appearance.ts'
import type { GlassMaterial } from '../ipc/features/appearance.ts'
import { JsonFile } from './json-file.ts'

/** Windows 11 22H2: the first build Electron documents `setBackgroundMaterial` for. */
const WINDOWS_GLASS_BUILD = 22621
const WRITE_DELAY_MS = 250

type Backdrop = 'acrylic' | 'tabbed' | 'mica' | 'none'
const BACKDROP: Readonly<Record<GlassMaterial, Exclude<Backdrop, 'none'>>> = {
  'under-window': 'acrylic',
  popover: 'tabbed',
  titlebar: 'mica',
  header: 'mica',
}

export function supportOf(platform: NodeJS.Platform, release: string): TranslucencySupport {
  if (platform === 'darwin') return { supported: true, glass: true }
  if (platform !== 'win32') return { supported: false, glass: false }
  const build = Number.parseInt(release.split('.')[2] ?? '', 10)
  return { supported: true, glass: Number.isFinite(build) && build >= WINDOWS_GLASS_BUILD }
}

/** A first launch: glass at a sidebar tint of 29, with `main`'s frost per platform and appearance. */
export function defaultTranslucency(
  platform: NodeJS.Platform,
  dark: boolean,
  support: TranslucencySupport,
): Translucency {
  if (!support.supported) return TRANSLUCENCY_OFF
  const material: GlassMaterial = platform === 'darwin' ? (dark ? 'titlebar' : 'header') : 'under-window'
  return { intensity: 29, fade: 0, mode: support.glass ? 'glass' : 'clear', material, scope: 'sidebar' }
}

export const themedBacking = (dark: boolean): string => (dark ? '#111111' : '#f7f7f7')

const vibrancyOf = (state: Translucency): GlassMaterial | 'sidebar' =>
  glassActive(state) ? state.material : 'sidebar'
const backdropOf = (state: Translucency): Backdrop => (glassActive(state) ? BACKDROP[state.material] : 'none')

/** What a translucency state looks like on one machine: what the window is actually given. */
interface Native {
  readonly backing: string | null
  readonly vibrancy: GlassMaterial | 'sidebar' | null
  readonly backdrop: Backdrop | null
  readonly opacity: number
}

function nativeOf(
  state: Translucency,
  platform: NodeJS.Platform,
  support: TranslucencySupport,
  dark: boolean,
): Native {
  const effective = support.supported ? state : TRANSLUCENCY_OFF
  const glass = support.glass && glassActive(effective)
  return {
    // Glass: no backing at all, so the material shows from the first frame.
    backing: glass ? null : themedBacking(dark),
    vibrancy: platform === 'darwin' ? vibrancyOf(effective) : null,
    backdrop: platform === 'win32' && support.glass ? backdropOf(effective) : null,
    opacity: support.supported ? windowOpacity(effective) : 1,
  }
}

/** Constructor options for an app window (main, session, instance, browser) under `state`. */
export function surfaceOptions(
  state: Translucency,
  platform: NodeJS.Platform,
  support: TranslucencySupport,
  dark: boolean,
): BrowserWindowConstructorOptions {
  const native = nativeOf(state, platform, support, dark)
  return {
    ...(native.backing === null ? {} : { backgroundColor: native.backing }),
    // Pinned active: several materials collapse to one look when the window loses focus.
    ...(native.vibrancy === null ? {} : { vibrancy: native.vibrancy, visualEffectState: 'active' as const }),
    ...(native.backdrop === null || native.backdrop === 'none'
      ? {}
      : { backgroundMaterial: native.backdrop }),
    ...(native.opacity < 1 ? { opacity: native.opacity } : {}),
  }
}

/** The HUD's frost while its band shows: the chosen material when glass is on, else none. */
export function hudFrost(
  state: Translucency,
  showing: boolean,
): { vibrancy: GlassMaterial | null; backdrop: Backdrop } {
  const on = showing && glassActive(state)
  return { vibrancy: on ? state.material : null, backdrop: on ? BACKDROP[state.material] : 'none' }
}

const translucencyCodec = {
  decode: (raw: Readonly<Record<string, unknown>>): Readonly<Record<string, unknown>> | null =>
    Object.keys(raw).length === 0 ? null : raw,
  encode: (state: Readonly<Record<string, unknown>> | null) => state ?? {},
}

const themeCodec = {
  decode: (raw: Readonly<Record<string, unknown>>): 'system' | 'light' | 'dark' => {
    const source = raw['themeSource']
    return source === 'light' || source === 'dark' ? source : 'system'
  },
  encode: (themeSource: 'system' | 'light' | 'dark') => ({ themeSource }),
}

export interface LookDeps {
  readonly userData: string
  readonly platform: NodeJS.Platform
  readonly support: TranslucencySupport
  /** The OS's dark mode, the only appearance known before a page reports its own. */
  readonly dark: () => boolean
  /** Every live app window (main, session, instance, browser). */
  readonly appWindows: () => readonly BrowserWindow[]
}

export class WindowLook {
  readonly support: TranslucencySupport
  readonly #deps: LookDeps
  readonly #translucencyFile: JsonFile<Readonly<Record<string, unknown>> | null>
  readonly #themeFile: JsonFile<'system' | 'light' | 'dark'>
  #state: Translucency
  #applied = new WeakMap<BrowserWindow, Native>()
  #pending: ReturnType<typeof setTimeout> | undefined

  constructor(deps: LookDeps) {
    this.#deps = deps
    this.support = deps.support
    this.#translucencyFile = new JsonFile(`${deps.userData}/translucency.json`, translucencyCodec)
    this.#themeFile = new JsonFile(`${deps.userData}/native-theme.json`, themeCodec)
    const stored = this.#translucencyFile.get()
    this.#state =
      stored === null
        ? defaultTranslucency(deps.platform, deps.dark(), deps.support)
        : parseTranslucency(stored, deps.support.glass)
  }

  get translucency(): Translucency {
    return this.#state
  }

  /** The theme the user pinned last time, for `nativeTheme.themeSource` before the first window. */
  get themeSource(): 'system' | 'light' | 'dark' {
    return this.#themeFile.get()
  }

  async pinTheme(source: 'system' | 'light' | 'dark'): Promise<void> {
    if (source !== this.#themeFile.get()) await this.#themeFile.update(() => source)
  }

  /** Options for a new app window, under the current state. */
  options(): BrowserWindowConstructorOptions {
    return surfaceOptions(this.#state, this.#deps.platform, this.support, this.#deps.dark())
  }

  /** Records what a new window was born with, so a later change touches only what differs. */
  born(window: BrowserWindow): void {
    this.#applied.set(window, nativeOf(this.#state, this.#deps.platform, this.support, this.#deps.dark()))
  }

  /** A new state from the renderer: every app window follows, and the file is written shortly. */
  set(next: Translucency): void {
    this.#state = parseTranslucency(next, this.support.glass)
    for (const window of this.#deps.appWindows()) this.#apply(window)
    clearTimeout(this.#pending)
    this.#pending = setTimeout(() => void this.flush(), WRITE_DELAY_MS)
  }

  /** Writes a pending change now (at quit, so a change inside the delay is not lost). */
  async flush(): Promise<void> {
    clearTimeout(this.#pending)
    this.#pending = undefined
    const state = { ...this.#state }
    await this.#translucencyFile.update(() => state)
  }

  #apply(window: BrowserWindow): void {
    if (window.isDestroyed()) return
    const next = nativeOf(this.#state, this.#deps.platform, this.support, this.#deps.dark())
    const was = this.#applied.get(window)
    if (next.backdrop !== null && next.backdrop !== was?.backdrop) window.setBackgroundMaterial(next.backdrop)
    // Electron's material setter also resets the backing: set the backing after it, every time.
    if (next.backing !== was?.backing || next.backdrop !== was?.backdrop)
      window.setBackgroundColor(next.backing ?? '#00000000')
    if (next.vibrancy !== null && next.vibrancy !== was?.vibrancy)
      window.setVibrancy(next.vibrancy, { animationDuration: 150 })
    if (next.opacity < 1 || window.getOpacity() < 1) {
      if (next.opacity !== window.getOpacity()) window.setOpacity(next.opacity)
    }
    this.#applied.set(window, next)
  }
}
