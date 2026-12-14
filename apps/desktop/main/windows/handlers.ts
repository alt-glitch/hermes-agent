/**
 * Main's handlers for the window feature's channels (`ipc/features/windows.ts`). Calls that act
 * on the caller's own window check its kind here: a main window cannot drive the HUD's bounds,
 * and an overlay cannot publish state or answer for the main window.
 */

import type { Caller, HandlersOf, ProfileId, WindowRole, windowChannels } from '@hermes/desktop-ipc'
import type { BrowserWindow } from 'electron'
import type { Windows } from '../windows.ts'
import { KINDS } from './kinds.ts'
import type { HudController } from './hud.ts'
import type { Overlays } from './overlays.ts'
import type { PetOverlay } from './pet.ts'
import type { QuickEntry } from './quick-entry.ts'
import type { WakeCue } from './wake.ts'

export interface WindowFeatures {
  readonly windows: Windows
  readonly hud: HudController
  readonly quickEntry: QuickEntry
  readonly pet: PetOverlay
  readonly wake: WakeCue
  readonly overlays: Overlays
}

type OverlayRole = Extract<WindowRole, { kind: 'hud' } | { kind: 'pet' }>

const profileOf = (role: WindowRole | null): ProfileId | null =>
  role !== null && 'profile' in role ? role.profile : null

export function windowHandlers(f: WindowFeatures): HandlersOf<typeof windowChannels> {
  /** The caller's own overlay window: the live HUD or the pet, nothing else. */
  const overlayOf = (caller: Caller): [BrowserWindow, OverlayRole] => {
    const role = f.windows.roleOf(caller.windowId)
    const window = f.windows.window(caller.windowId)
    const live = role?.kind === 'hud' ? f.hud.windowFor(caller.windowId) : window
    if (window === null || live === null || (role?.kind !== 'hud' && role?.kind !== 'pet')) {
      throw new Error('Only an overlay window moves itself.')
    }
    return [window, role]
  }

  return {
    'window.openInstance': ({ profile }, caller) => {
      const source = f.windows.window(caller.windowId)
      f.windows.openInstance(profile ?? profileOf(f.windows.roleOf(caller.windowId)), source)
    },
    'window.openBrowser': ({ tabId }) => {
      f.windows.openBrowser(tabId)
    },
    'window.relay': ({ payload }, caller) => f.windows.relay(caller.windowId, payload),
    'window.size': ({ mode }, caller) => f.windows.size(caller.windowId, mode),
    'window.claimF12': ({ claimed }, caller) => f.windows.claimF12(caller.windowId, claimed),
    'window.publish': ({ to, state }, caller) => {
      const role = f.windows.roleOf(caller.windowId)
      if (role === null || KINDS[role.kind].surface !== 'app')
        throw new Error('Only an app window publishes.')
      f.windows.publish(to, state)
    },

    'overlay.move': ({ phase }, caller) => f.overlays.move(...overlayOf(caller), phase),
    'overlay.place': (rect, caller) => f.overlays.place(...overlayOf(caller), rect),
    'overlay.surface': (surface, caller) => f.overlays.surface(...overlayOf(caller), surface),

    'hud.open': ({ sessionId, profile }) => f.hud.open(sessionId ?? null, profile ?? null),
    'hud.close': () => f.hud.close(),
    'hud.session': ({ sessionId }, caller) => f.hud.session(caller.windowId, sessionId ?? null),
    'hud.reset': (_params, caller) => f.hud.reset(caller.windowId),

    'quickEntry.settings': () => f.quickEntry.state,
    'quickEntry.configure': change => f.quickEntry.configure(change),
    'quickEntry.submit': ({ text, target, connection }, caller) =>
      f.quickEntry.submit(caller.windowId, text, target ?? 'current', connection),
    'quickEntry.ack': ({ correlationId, ok, code, message, retryable }, caller) =>
      f.quickEntry.acknowledge(
        caller.windowId,
        correlationId,
        ok
          ? { ok: true }
          : { ok: false, code: code ?? 'failed', message: message ?? '', retryable: retryable ?? false },
      ),
    'quickEntry.dismiss': () => f.quickEntry.dismiss(),

    'pet.open': ({ bounds, screen }) => f.pet.open(bounds, screen),
    'pet.close': () => f.pet.close(),
    'pet.request': (request, caller) => f.pet.request(caller.windowId, request),

    'wake.set': ({ state }) => f.wake.set(state),
  }
}
