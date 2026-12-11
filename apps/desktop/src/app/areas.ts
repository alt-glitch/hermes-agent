/**
 * The services each area lead owns (`plans/desktop.md`, the split among parallel leads). An area's
 * window services are built by the area's own factory, in the area's own directory, from what the
 * composition root built first (`AreaDeps`); this file lists the areas, one line each in `Areas` and
 * in `createAreas`, so a lead adds its area without touching another's line or `services.ts`.
 * Screens read them as `services.areas.<area>`.
 */

import type { ConfigSnapshot, SessionPage } from '@hermes/wire'

import type { Resource } from '../core/latest'
import type { Toasts } from '../notify/toasts'
import { createPanesArea, type PanesArea } from '../panes/area'
import type { Backends } from './backends'
import type { AppDeps, WindowBasics } from './services'

/** What an area's factory is given: the window, its entry point's deps and the shared server reads. */
export interface AreaDeps {
  readonly window: WindowBasics
  readonly app: AppDeps
  readonly backends: Backends
  readonly config: Resource<ConfigSnapshot>
  sessions(profile: string): Resource<SessionPage>
  readonly toasts: Toasts
}

export interface Areas {
  /** The right sidebar and its terminals (`panes/`). */
  readonly panes: PanesArea
}

export const createAreas = (deps: AreaDeps): Areas => ({
  panes: createPanesArea(deps),
})
