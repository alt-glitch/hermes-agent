/**
 * Builds the windows beyond the main one (HUD, quick entry, pet, wake cue), the global chords
 * they hold, and their channel handlers, for the composition root (`app.ts`).
 */

import type { HandlersOf, windowChannels } from '@hermes/desktop-ipc'
import type { Logger } from '../log.ts'
import type { Settings } from '../settings.ts'
import type { Windows } from '../windows.ts'
import { focusWindow } from '../windows.ts'
import { GlobalChords } from './chords.ts'
import type { GlobalShortcutApi } from './chords.ts'
import { windowHandlers } from './handlers.ts'
import { HudController, hudWindowing } from './hud.ts'
import { Overlays } from './overlays.ts'
import { PetOverlay } from './pet.ts'
import { QuickEntry } from './quick-entry.ts'
import { WakeCue } from './wake.ts'
import type { Translucency } from '@hermes/desktop-ipc'

export interface WindowFeatureDeps {
  readonly windows: Windows
  readonly settings: Settings
  readonly log: Logger
  readonly platform: NodeJS.Platform
  readonly globalShortcut: GlobalShortcutApi
  /** The translucency state the HUD's frost follows. */
  readonly translucency: () => Translucency
}

export interface WindowFeatureSet {
  readonly chords: GlobalChords
  readonly quickEntry: QuickEntry
  readonly handlers: HandlersOf<typeof windowChannels>
}

export function windowFeatures(deps: WindowFeatureDeps): WindowFeatureSet {
  const { windows, settings, log, platform } = deps
  const chords = new GlobalChords(deps.globalShortcut)
  const hud = new HudController({
    windows,
    saved: settings.hud,
    chords,
    windowing: hudWindowing(platform, process.env, process.argv),
    log,
  })
  const quickEntry = new QuickEntry({
    windows,
    saved: settings.quickEntry,
    chords,
    log,
    showApp: () => {
      const main = windows.main
      if (main !== null && !main.isDestroyed()) focusWindow(main)
    },
  })
  const handlers = windowHandlers({
    windows,
    hud,
    quickEntry,
    pet: new PetOverlay(windows),
    wake: new WakeCue(windows, platform),
    overlays: new Overlays(platform, () => windows.main, deps.translucency),
  })
  return { chords, quickEntry, handlers }
}
