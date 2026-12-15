/**
 * The windows beyond the main one: pop-outs (session, instance, browser), the HUD, quick entry,
 * the pet overlay and the wake cue, and the messages between windows.
 *
 * Each window learns what it is from `boot.window` (`WindowRole`). Calls that act on "my window"
 * (`overlay.*`, `hud.session`, `quickEntry.submit`, `pet.request`) are refused from a window of
 * another kind. Payloads main only carries between renderers are JSON text it never reads.
 */

import * as s from '../schema.ts'
import { id, invoke, out, profileId, push, send } from '../define.ts'
import type { ProfileId, WindowKind } from '../types.ts'

export interface Rect {
  readonly x: number
  readonly y: number
  readonly width: number
  readonly height: number
}

export interface Point {
  readonly x: number
  readonly y: number
}

/** A key main stopped and hands to the page (main's `toF12KeyboardEventPayload`). */
export interface ForwardedKey {
  readonly key: string
  readonly code: string
  readonly alt: boolean
  readonly control: boolean
  readonly meta: boolean
  readonly shift: boolean
  readonly repeat: boolean
}

/** Pushed to every window when the HUD opens, closes or changes session; the main window takes the session back on close. */
export interface HudState {
  readonly open: boolean
  readonly sessionId: string | null
  readonly profile?: ProfileId
}

/** `taken`: the operating system or another app refused the chord. */
export type QuickEntryError = 'invalid' | 'taken'

export interface QuickEntryState {
  readonly enabled: boolean
  /** The chord as saved, in Electron accelerator form (`CommandOrControl+Shift+Space`). */
  readonly shortcut: string
  /** Whether the chord is registered right now. */
  readonly registered: boolean
  readonly error: QuickEntryError | null
}

/**
 * The outcome of a quick-entry submit. `timeout` means unknown, not failed: the prompt may still
 * land, so it is never `retryable`; a late answer arrives as `quickEntry.lateResult`.
 */
export type QuickEntryResult =
  | { readonly ok: true }
  | {
      readonly ok: false
      readonly code: string
      readonly message: string
      readonly retryable: boolean
      /** An unconfirmed prompt may receive its answer later. */
      readonly correlationId?: string
    }

/** A quick-entry prompt handed to the main window, which submits it and answers with `quickEntry.ack`. */
export interface QuickEntrySubmission {
  readonly correlationId: string
  readonly connection?: string
  readonly target: string
  readonly text: string
}

export interface QuickEntryLateResult {
  readonly correlationId: string
  readonly result: QuickEntryResult
}

export type PetRequestType = 'pop-in' | 'ready' | 'submit' | 'bounds' | 'open-app' | 'toggle-app' | 'scale'

/** What the pet overlay asks of the main window; `toggle-app` is done by main and not forwarded. */
export interface PetRequest {
  readonly type: PetRequestType
  readonly text?: string
  readonly bounds?: Rect
  readonly scale?: number
}

export type WakeState = 'hidden' | 'detected' | 'capturing'

export interface Relayed {
  readonly from: WindowKind
  /** JSON text, exactly as the sender wrote it. */
  readonly payload: string
}

const coordinate = s.number({ int: true, min: -100_000, max: 100_000 })
const length = s.number({ int: true, min: 1, max: 100_000 })
const rect = s.object({ x: coordinate, y: coordinate, width: length, height: length })
const jsonText = s.string({ max: 1 << 20 })

export const windowChannels = {
  // Pop-outs and peers of the main window.
  'window.openInstance': invoke(s.object({ profile: s.optional(profileId) }), out<void>()),
  'window.openBrowser': invoke(s.object({ tabId: id }), out<void>()),
  /**
   * From the main window's first-run onboarding: the setup chat's smaller size, then `normal` (which
   * puts back where the window was before, or grows it to the normal size).
   */
  'window.size': send(s.object({ mode: s.literal('normal', 'onboarding') })),
  /**
   * The page has a keybinding on F12 (or is recording one): F12 is the page's key, not DevTools,
   * until it lets go (`main`'s `hermes:f12ShortcutActive`).
   */
  'window.claimF12': send(s.object({ claimed: s.boolean })),
  /**
   * A claimed F12, forwarded to the page that claimed it (`main`'s `hermes:f12-shortcut`): Chromium
   * takes F12 before the page sees it, so main stops it and the page dispatches it as a keydown.
   */
  'window.f12': push(out<ForwardedKey>()),
  /** A browser pop-out closed: the tab id, so a window can dock the tab again. */
  'window.browserClosed': push(out<string>()),
  /** To every other window of ours. */
  'window.relay': send(s.object({ payload: jsonText })),
  'window.relayed': push(out<Relayed>()),
  /** State the main window publishes for a helper window; main keeps the latest and replays it when the helper loads. */
  'window.publish': send(s.object({ to: s.literal('pet', 'quick-entry'), state: jsonText })),
  'window.published': push(out<string>()),

  // The caller's own overlay window (HUD or pet).
  /** A drag the page runs: main keeps the window under the cursor from `start` to `end`. */
  'overlay.move': send(s.object({ phase: s.literal('start', 'move', 'end') })),
  /** Resize or place; answers where the window really went (clamped on screen). */
  'overlay.place': invoke(rect, out<Rect>()),
  /** `frost`: the HUD's band is showing (macOS vibrancy behind it). */
  'overlay.surface': send(
    s.object({
      clickThrough: s.optional(s.boolean),
      focusable: s.optional(s.boolean),
      frost: s.optional(s.boolean),
    }),
  ),

  // The HUD.
  /** Opens the HUD on a session, or points the open one at it; another profile respawns it. */
  'hud.open': invoke(
    s.object({ sessionId: s.optional(id), profile: s.optional(profileId) }),
    out<HudState>(),
  ),
  /** Leaves HUD mode: the HUD closes and the main window comes back. */
  'hud.close': send(s.none),
  /** From the HUD: the session it is on now (absent: a new chat). */
  'hud.session': send(s.object({ sessionId: s.optional(id) })),
  /** From the HUD: back to the default size and place. */
  'hud.reset': invoke(s.none, out<boolean>()),
  'hud.changed': push(out<HudState>()),
  /** To the HUD: show this session. */
  'hud.goto': push(out<string>()),
  /** To the HUD when `cursorFeed`: the cursor in page pixels, or null outside the window. */
  'hud.cursor': push(out<Point | null>()),

  // Quick entry.
  'quickEntry.settings': invoke(s.none, out<QuickEntryState>()),
  'quickEntry.configure': invoke(
    s.object({ enabled: s.optional(s.boolean), shortcut: s.optional(s.string({ min: 1, max: 100 })) }),
    out<QuickEntryState>(),
  ),
  /** From the quick-entry window; resolves when the main window has submitted it, or after 15 s. */
  'quickEntry.submit': invoke(
    s.object({ text: s.string({ max: 100_000 }), target: s.optional(id), connection: s.optional(id) }),
    out<QuickEntryResult>(),
  ),
  /** From the main window: the outcome of a `quickEntry.submitted`. */
  'quickEntry.ack': send(
    s.object({
      correlationId: id,
      ok: s.boolean,
      code: s.optional(s.string({ max: 64 })),
      message: s.optional(s.string({ max: 2000 })),
      retryable: s.optional(s.boolean),
    }),
  ),
  'quickEntry.dismiss': send(s.none),
  'quickEntry.submitted': push(out<QuickEntrySubmission>()),
  'quickEntry.lateResult': push(out<QuickEntryLateResult>()),
  /**
   * To the quick-entry window when the chord brings it back: a fresh capture (empty, aimed at the
   * current chat) unless a submit is still unresolved (`main`'s `hermes:quick-entry:shown`).
   */
  'quickEntry.shown': push(out<null>()),

  // The pet overlay.
  /** `screen: false`: bounds are in the main window's page; answers the screen bounds it opened at. */
  'pet.open': invoke(s.object({ bounds: rect, screen: s.boolean }), out<Rect>()),
  'pet.close': send(s.none),
  'pet.request': send(
    s.object({
      type: s.literal('pop-in', 'ready', 'submit', 'bounds', 'open-app', 'toggle-app', 'scale'),
      text: s.optional(s.string({ max: 100_000 })),
      bounds: s.optional(rect),
      scale: s.optional(s.number({ min: 0.1, max: 10 })),
    }),
  ),
  'pet.requested': push(out<PetRequest>()),

  // The wake cue.
  'wake.set': send(s.object({ state: s.literal('hidden', 'detected', 'capturing') })),
  'wake.state': push(out<WakeState>()),
} as const
