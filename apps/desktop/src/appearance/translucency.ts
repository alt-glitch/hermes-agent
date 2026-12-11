/**
 * Window translucency, the renderer's half (the contract is `@hermes/desktop-ipc`'s
 * `features/appearance.ts`). The renderer owns the setting: a book of values kept per light and
 * dark appearance (a tint that whispers over a dark palette is a milky sheet over a light one),
 * stored where main stores it (`hermes.desktop.translucency.v2`, JSON; the flat v1 state seeds
 * it). The window shows the state resolved for the appearance on screen: main is sent it
 * (`appearance.translucency`) for the window's material and opacity, and while glass is active
 * the page itself gets out of the material's way. `<html>` carries main's attributes
 * (`data-hermes-glass`, `data-hermes-glass-on`, `data-hermes-clear`, `data-hermes-glass-scope`)
 * and `--translucency-glass-keep`; `ui/glass.css` turns them into transparent field surfaces and
 * one tint painted by `<body>`.
 *
 * Where the machine has no translucency (Linux), the setting resolves to off whatever is stored:
 * a hidden lever must not move the window.
 */

import type { Bridge, GlassMaterial, GlassScope, Translucency, TranslucencyMode } from '@hermes/desktop-ipc'
import { field, isJsonObject, parseJson, type Json } from '@hermes/wire'

export const BOOK_KEY = 'hermes.desktop.translucency.v2'
const LEGACY_KEY = 'hermes.desktop.translucency.v1'

export const MATERIALS = [
  'under-window',
  'popover',
  'titlebar',
  'header',
] as const satisfies readonly GlassMaterial[]
export const SCOPES = ['window', 'sidebar'] as const satisfies readonly GlassScope[]

export type Appearance = 'light' | 'dark'

/** The values one appearance can carry; the mode is the whole book's. */
export type Values = Omit<Translucency, 'mode'>

/** `base` is what both appearances inherit until one is edited while it is on screen. */
export interface Book {
  readonly mode: TranslucencyMode
  readonly base: Partial<Values>
  readonly light: Partial<Values>
  readonly dark: Partial<Values>
}

/** What the machine can show (`boot.translucency`; absent: nothing). */
export interface Support {
  readonly supported: boolean
  readonly glass: boolean
  readonly windows: boolean
}

/** Main's untouched values: 29 % tint on the sidebar, no fade; the frost per platform. */
const defaults = (appearance: Appearance, windows: boolean): Values => ({
  intensity: 29,
  fade: 0,
  material: windows ? 'under-window' : appearance === 'light' ? 'header' : 'titlebar',
  scope: 'sidebar',
})

export const clampLever = (value: Json | undefined): number => {
  const n =
    typeof value === 'number'
      ? Math.round(value)
      : typeof value === 'string'
        ? Math.round(Number(value))
        : NaN
  return Number.isFinite(n) ? Math.min(100, Math.max(0, n)) : 0
}

const pickOne = <const V extends readonly string[]>(
  values: V,
  value: Json | undefined,
): V[number] | undefined => values.find(candidate => candidate === value)

/** Only the keys present, each made safe; unknown keys drop. */
const valuesOf = (raw: Json | undefined): Partial<Values> => {
  if (!isJsonObject(raw)) return {}
  const material = pickOne(MATERIALS, raw['material'])
  const scope = pickOne(SCOPES, raw['scope'])
  return {
    ...(raw['intensity'] === undefined ? {} : { intensity: clampLever(raw['intensity']) }),
    ...(raw['fade'] === undefined ? {} : { fade: clampLever(raw['fade']) }),
    ...(material === undefined ? {} : { material }),
    ...(scope === undefined ? {} : { scope }),
  }
}

/**
 * A stored book (or a v1 flat state, which lands in `base`) made safe. Without a recorded mode a
 * glass-capable machine gets glass, except a v1 state with its lever up: that one was clear.
 */
export const parseBook = (text: string | undefined, glass: boolean): Book => {
  const raw = text === undefined ? undefined : parseJson(text)
  const migrating = ['base', 'light', 'dark'].every(key => field(raw, key) === undefined)
  const recorded = field(raw, 'mode')
  const legacyLever = migrating ? clampLever(field(raw, 'intensity')) : 0
  const mode: TranslucencyMode = !glass
    ? 'clear'
    : recorded === 'clear' || recorded === 'glass'
      ? recorded
      : legacyLever > 0
        ? 'clear'
        : 'glass'
  return {
    mode,
    base: valuesOf(migrating ? raw : field(raw, 'base')),
    light: migrating ? {} : valuesOf(field(raw, 'light')),
    dark: migrating ? {} : valuesOf(field(raw, 'dark')),
  }
}

/** The stored book: v2, else v1 as its seed. */
export const storedBook = (prefs: Readonly<Record<string, string>>, glass: boolean): Book =>
  parseBook(prefs[BOOK_KEY] ?? prefs[LEGACY_KEY], glass)

/** The state for `appearance`: its own value, else the base's, else main's default, per key. */
export const resolve = (book: Book, appearance: Appearance, support: Support): Translucency => {
  const fallback = defaults(appearance, support.windows)
  const slot = book[appearance]
  const state: Translucency = {
    mode: book.mode,
    intensity: slot.intensity ?? book.base.intensity ?? fallback.intensity,
    fade: slot.fade ?? book.base.fade ?? fallback.fade,
    material: slot.material ?? book.base.material ?? fallback.material,
    scope: slot.scope ?? book.base.scope ?? fallback.scope,
  }
  return support.supported ? state : { ...state, intensity: 0, fade: 0 }
}

/** An edit made while `appearance` is on screen; the other appearance keeps its own. */
export const edit = (book: Book, appearance: Appearance, patch: Partial<Values>): Book => ({
  ...book,
  [appearance]: { ...book[appearance], ...patch },
})

export const setMode = (book: Book, mode: TranslucencyMode, support: Support): Book => ({
  ...book,
  mode: mode === 'glass' && support.glass ? 'glass' : 'clear',
})

/** What `<html>` carries for `state` (the attributes main's stylesheet keys on). */
export interface RootMarks {
  /** The glass setting is live (every window kind). */
  readonly glassOn: boolean
  /** This window's field surfaces are rewritten for glass (chat windows only). */
  readonly glass: boolean
  /** Clear mode with its lever up: the window fades natively. */
  readonly clear: boolean
  /** The share of the field paint kept, as `--translucency-glass-keep`; null when glass is off. */
  readonly keep: number | null
  readonly scope: GlassScope | null
}

export const rootMarks = (state: Translucency, support: Support, chatWindow: boolean): RootMarks => {
  const glassOn = state.mode === 'glass' && state.intensity > 0 && support.glass
  const glass = glassOn && chatWindow
  return {
    glassOn,
    glass,
    clear: state.mode === 'clear' && state.intensity > 0,
    keep: glassOn ? 100 - state.intensity : null,
    scope: glass ? state.scope : null,
  }
}

/** Set `marks` on `root`. */
export const markRoot = (root: HTMLElement, marks: RootMarks): void => {
  root.toggleAttribute('data-hermes-glass-on', marks.glassOn)
  root.toggleAttribute('data-hermes-glass', marks.glass)
  root.toggleAttribute('data-hermes-clear', marks.clear)
  if (marks.keep === null) root.style.removeProperty('--translucency-glass-keep')
  else root.style.setProperty('--translucency-glass-keep', `${marks.keep}%`)
  if (marks.scope === null) root.removeAttribute('data-hermes-glass-scope')
  else root.setAttribute('data-hermes-glass-scope', marks.scope)
}

export const supportOf = (bridge: Bridge): Support => ({
  supported: bridge.boot.translucency?.supported === true,
  glass: bridge.boot.translucency?.glass === true,
  windows: bridge.boot.platform === 'win32',
})

/** Windows whose field surfaces glass may rewrite; the HUD, pet, quick entry and wake own theirs. */
const CHAT_WINDOWS: ReadonlySet<string> = new Set(['main', 'session', 'instance', 'browser'])

/**
 * Keep `root` and main in step with the stored book and the appearance on screen. The rail's
 * edge (`--glass-rail-edge`) follows the element marked `data-glass-rail` while the sidebar scope
 * is showing, so `<body>` can split its paint there.
 */
export const followTranslucency = (deps: {
  readonly bridge: Bridge
  readonly root: HTMLElement
  readonly prefs: { get(): Readonly<Record<string, string>>; subscribe(listener: () => void): () => void }
  readonly appearance: { get(): Appearance; subscribe(listener: () => void): () => void }
}): (() => void) => {
  const support = supportOf(deps.bridge)
  const chatWindow = CHAT_WINDOWS.has(deps.bridge.boot.window.kind)
  let sent = ''
  let rail: { readonly element: Element; readonly observer: ResizeObserver } | null = null
  // The shell mounts after the first paint: until a rail exists, watch for one.
  let waiting: MutationObserver | null = null
  const measure = (): void => {
    const element = deps.root.ownerDocument.querySelector('[data-glass-rail]')
    if (element === null) {
      deps.root.style.setProperty('--glass-rail-edge', '0px')
      if (waiting === null) {
        waiting = new MutationObserver(() => {
          if (deps.root.ownerDocument.querySelector('[data-glass-rail]') === null) return
          waiting?.disconnect()
          waiting = null
          measure()
        })
        waiting.observe(deps.root, { childList: true, subtree: true })
      }
      return
    }
    if (rail?.element !== element) {
      rail?.observer.disconnect()
      const observer = new ResizeObserver(measure)
      observer.observe(element)
      rail = { element, observer }
    }
    const box = element.getBoundingClientRect()
    const view = deps.root.ownerDocument.defaultView
    const edge = deps.root.dir === 'rtl' ? (view?.innerWidth ?? box.right) - box.left : box.right
    deps.root.style.setProperty('--glass-rail-edge', `${Math.max(0, Math.round(edge))}px`)
  }
  const stopRail = (): void => {
    rail?.observer.disconnect()
    rail = null
    waiting?.disconnect()
    waiting = null
    deps.root.style.removeProperty('--glass-rail-edge')
  }
  const apply = (): void => {
    const state = resolve(storedBook(deps.prefs.get(), support.glass), deps.appearance.get(), support)
    const marks = rootMarks(state, support, chatWindow)
    markRoot(deps.root, marks)
    if (marks.scope === 'sidebar') measure()
    else stopRail()
    const text = JSON.stringify(state)
    if (text === sent) return
    sent = text
    deps.bridge.send('appearance.translucency', state)
  }
  apply()
  const view = deps.root.ownerDocument.defaultView
  const onResize = (): void => {
    if (rail !== null) measure()
  }
  view?.addEventListener('resize', onResize)
  const offPrefs = deps.prefs.subscribe(apply)
  const offLook = deps.appearance.subscribe(apply)
  return () => {
    offPrefs()
    offLook()
    stopRail()
    view?.removeEventListener('resize', onResize)
  }
}
