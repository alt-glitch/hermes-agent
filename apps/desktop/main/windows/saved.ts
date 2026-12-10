/**
 * What the HUD and quick entry remember, read from the files earlier versions wrote
 * (`hud-state.json`, `quick-entry.json`); `settings.ts` owns the files.
 */

import type { Raw } from '../json-file.ts'
import type { Rect } from '../geometry.ts'
import { HUD_MIN } from '../geometry.ts'
import { parseAccelerator, QUICK_ENTRY_CHORD } from './chords.ts'

export interface QuickEntrySettings {
  readonly enabled: boolean
  /** Always a valid accelerator: a saved chord that no longer parses reads as the default. */
  readonly shortcut: string
}

const finite = (value: unknown): value is number => typeof value === 'number' && Number.isFinite(value)

/** Where the user left the HUD; a too-small or partial rect reads as none (the default place). */
export function decodeHudState(raw: Raw): Rect | null {
  const { x, y, width, height } = raw
  if (!finite(x) || !finite(y) || !finite(width) || !finite(height)) return null
  if (width < HUD_MIN.width || height < HUD_MIN.height) return null
  return { x: Math.round(x), y: Math.round(y), width: Math.round(width), height: Math.round(height) }
}

/** On unless switched off; the shipped chord unless a valid one was saved. */
export function decodeQuickEntry(raw: Raw): QuickEntrySettings {
  const shortcut = typeof raw['shortcut'] === 'string' ? parseAccelerator(raw['shortcut']) : null
  return {
    enabled: raw['enabled'] === undefined ? true : raw['enabled'] === true,
    shortcut: shortcut?.ok === true ? shortcut.accelerator : QUICK_ENTRY_CHORD,
  }
}
