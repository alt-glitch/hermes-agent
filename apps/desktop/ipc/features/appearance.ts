/**
 * Window translucency: what the setting means, shared by the renderer (which owns the setting
 * and thins its surfaces) and main (which owns the window: its material, backing and opacity).
 *
 * One lever, 0-100, in one of two modes:
 * - `clear`: the lever is the window's native opacity, so the whole window fades, text too;
 * - `glass`: the window stays opaque; the renderer thins its surfaces by the lever over a
 *   platform material (macOS vibrancy, Windows 11 22H2+ backdrop), and only the separate `fade`
 *   lever reaches the window's opacity.
 * macOS and Windows only; Linux has no first-party material and the setting is hidden there, so
 * it resolves to opaque whatever a state copied from another machine says.
 *
 * The renderer sends the state resolved for the appearance on screen (`appearance.translucency`);
 * main persists it (`translucency.json`) so the next launch creates its windows with the right
 * backing before any page has loaded, and hands it back in `boot.translucency`.
 */

import * as s from '../schema.ts'
import { invoke, out, send } from '../define.ts'

export type TranslucencyMode = 'clear' | 'glass'

/** Glass frost levels, sheer to heavy: macOS vibrancy materials (`main`'s curated four). */
export const GLASS_MATERIALS = ['under-window', 'popover', 'titlebar', 'header'] as const
export type GlassMaterial = (typeof GLASS_MATERIALS)[number]

/** Where the glass shows: every field surface, or the sidebar rail only (the Finder shape). */
export const GLASS_SCOPES = ['window', 'sidebar'] as const
export type GlassScope = (typeof GLASS_SCOPES)[number]

export interface Translucency {
  /** The lever, 0-100: clear's opacity, glass's tint. 0 is off. */
  readonly intensity: number
  /** Glass only: the window's own fade, 0-100, on clear's ramp. */
  readonly fade: number
  readonly mode: TranslucencyMode
  readonly material: GlassMaterial
  readonly scope: GlassScope
}

/** What this machine can do, known before the first paint. */
export interface TranslucencySupport {
  /** Any translucency (macOS, Windows): the Settings row shows. */
  readonly supported: boolean
  /** Glass, which needs a platform material (macOS, Windows 11 22H2 and later). */
  readonly glass: boolean
}

export const TRANSLUCENCY_OFF: Translucency = {
  intensity: 0,
  fade: 0,
  mode: 'clear',
  material: 'under-window',
  scope: 'sidebar',
}

const lever = s.number({ int: true, min: 0, max: 100 })

const translucencyFields = {
  intensity: lever,
  fade: lever,
  mode: s.literal('clear', 'glass'),
  material: s.literal(...GLASS_MATERIALS),
  scope: s.literal(...GLASS_SCOPES),
}

/** The boot facts' translucency: what the machine supports and the state main opened the window with. */
export const translucencyBoot = s.looseObject({
  supported: s.boolean,
  glass: s.boolean,
  state: s.looseObject(translucencyFields),
}) satisfies s.Schema<TranslucencySupport & { readonly state: Translucency }>

export interface MarketplaceEntry {
  readonly id: string
  readonly label: string
}

export interface PaletteColors {
  readonly background: string
  readonly foreground: string
  readonly primary: string
  readonly primaryForeground?: string
  readonly sidebarBackground: string
  readonly popover: string
}

const base = ['black', 'red', 'green', 'yellow', 'blue', 'magenta', 'cyan', 'white'] as const
const optional = [
  'brightBlack',
  'brightRed',
  'brightGreen',
  'brightYellow',
  'brightBlue',
  'brightMagenta',
  'brightCyan',
  'brightWhite',
  'foreground',
  'selectionBackground',
  'cursor',
] as const
type TerminalSlot = (typeof base)[number] | (typeof optional)[number]
export type TerminalPalette = Readonly<Partial<Record<TerminalSlot, string>>>

/** Only use complete ANSI palettes, both on import and when reopening stored themes. */
export function terminalPalette(
  read: (slot: TerminalSlot) => string | undefined,
): TerminalPalette | undefined {
  const result: Partial<Record<TerminalSlot, string>> = {}
  for (const key of base) {
    const value = read(key)
    if (!value) return
    result[key] = value
  }
  for (const key of optional) {
    const value = read(key)
    if (value) result[key] = value
  }
  return result
}

export interface MarketplaceTheme extends MarketplaceEntry {
  readonly colors: PaletteColors
  readonly darkColors: PaletteColors
  readonly terminal?: TerminalPalette
  readonly darkTerminal?: TerminalPalette
}

export const appearanceChannels = {
  'appearance.searchThemes': invoke(
    s.object({ query: s.string({ max: 256 }) }),
    out<readonly MarketplaceEntry[]>(),
  ),
  'appearance.fetchTheme': invoke(
    s.object({ id: s.string({ max: 256, pattern: /^[\w-]+\.[\w-]+$/ }) }),
    out<MarketplaceTheme>(),
  ),
  /** The state for the appearance on screen, whenever it changes (a slider sends many). */
  'appearance.translucency': send(s.object(translucencyFields)),
} as const

const clampLever = (value: unknown): number => {
  const n = Math.round(Number(value))
  return Number.isFinite(n) ? Math.min(100, Math.max(0, n)) : 0
}

const oneOf = <const V extends readonly string[]>(
  values: V,
  value: unknown,
  fallback: V[number],
): V[number] => (s.isOneOf(values, value) ? value : fallback)

/**
 * A stored or received state made safe. Without a recorded mode, a glass-capable machine gets
 * glass, except a state that already has a lever up: it predates the mode and has been clear.
 */
export function parseTranslucency(raw: unknown, glass: boolean): Translucency {
  const record = s.isRecord(raw) ? raw : {}
  const intensity = clampLever(record['intensity'])
  const recorded = record['mode']
  const mode: TranslucencyMode = !glass
    ? 'clear'
    : recorded === 'clear' || recorded === 'glass'
      ? recorded
      : intensity > 0
        ? 'clear'
        : 'glass'
  return {
    intensity,
    fade: clampLever(record['fade']),
    mode,
    material: oneOf(GLASS_MATERIALS, record['material'], 'under-window'),
    scope: oneOf(GLASS_SCOPES, record['scope'], 'sidebar'),
  }
}

/** Glass is showing: the mode is glass and its tint is up. */
export const glassActive = (state: Translucency): boolean => state.mode === 'glass' && state.intensity > 0

/** The lever as a window opacity: a square ramp from 1 down to a floor of 0.3, so it stays usable. */
const ramp = (value: number): number => 1 - 0.7 * (clampLever(value) / 100) ** 2

/** The window's native opacity for `state` (glass fades only through `fade`, and only while active). */
export function windowOpacity(state: Translucency): number {
  if (state.mode !== 'glass') return ramp(state.intensity)
  return ramp(glassActive(state) ? state.fade : 0)
}
