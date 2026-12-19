/**
 * The values main sends to the renderer: channel results, pushes and the boot facts.
 *
 * Main is the trusted side, so these are types only; what the renderer sends is parsed with the
 * schemas in `channels.ts`.
 */
import type { Translucency, TranslucencySupport } from './features/appearance.ts'

/** A Hermes profile name, the grammar the Python side enforces for `--profile`. */
export type ProfileId = string & { readonly __brand: 'ProfileId' }
export const PROFILE_ID_PATTERN = /^[a-z0-9][a-z0-9_-]{0,63}$/

/** The one guard that makes a `ProfileId`. */
export const isProfileId = (value: string): value is ProfileId => PROFILE_ID_PATTERN.test(value)

/** `value` as a profile id, or null when it does not follow the grammar. */
export const parseProfileId = (value: string): ProfileId | null => (isProfileId(value) ? value : null)

/** The profile every install has, the one used when none is chosen. */
export const DEFAULT_PROFILE: ProfileId = (() => {
  const name = 'default'
  if (!isProfileId(name)) throw new Error('the default profile name breaks the profile grammar')
  return name
})()

export type Platform = 'darwin' | 'linux' | 'win32'

/** Facts the renderer needs before its first paint, handed over with the window, never fetched. */
export interface BootFacts {
  readonly window: WindowRole
  readonly platform: Platform
  readonly arch: string
  readonly version: string
  readonly packaged: boolean
  /** The local app owns desktop plugins independently of any profile or remote gateway. */
  readonly desktopPlugins?: string
  readonly locale: string
  readonly dark: boolean
  /** Windows and Linux draw their own title bar controls; macOS keeps the traffic lights. */
  readonly titleBar: 'native' | 'custom'
  /** `--local`: skip saved remote connections; `--fresh-install`: show first-run onboarding. */
  readonly flags: { readonly local: boolean; readonly freshInstall: boolean }
  /**
   * What this machine can do with translucency, and the state main created the window under.
   * Main always sends it; optional so a stand-in bridge without it reads as unsupported.
   */
  readonly translucency?: TranslucencySupport & { readonly state: Translucency }
  /**
   * Why the GPU is off for a display that is not this machine's (SSH, X forwarding, Remote Desktop),
   * or null; with HERMES_DESKTOP_DISABLE_GPU on, the override. Optional for a stand-in bridge.
   */
  readonly remoteDisplay?: string | null
}

/** Which window a renderer is, and what it shows; each kind is opened by main only. */
export type WindowRole =
  | { readonly kind: 'main' }
  /** One chat, no sidebar. */
  | {
      readonly kind: 'session'
      readonly sessionId: string
      readonly profile: ProfileId | null
      readonly target?: Pick<Connection, 'gateway' | 'generation'>
    }
  /** A peer of the main window showing the whole app (File > New Window). */
  | { readonly kind: 'instance'; readonly profile: ProfileId | null }
  /** A preview/browser tab popped out of a chat. */
  | { readonly kind: 'browser'; readonly tabId: string }
  /** The floating chat bar over other apps. */
  | {
      readonly kind: 'hud'
      readonly sessionId: string | null
      readonly profile: ProfileId | null
      readonly windowing: HudWindowing
    }
  /** The small composer the global chord summons. */
  | { readonly kind: 'quick-entry' }
  /** The popped-out pet. */
  | { readonly kind: 'pet' }
  /** The wake-word cue at the top of the screen. */
  | { readonly kind: 'wake' }

export type WindowKind = WindowRole['kind']

/**
 * What the HUD's window system allows, known before the first paint. `clickThrough`: the window
 * may let clicks fall through (X11 cannot turn that off again, so there the HUD stays solid).
 * `drag`: `main` moves the window from `overlay.move`; `native` means the compositor owns moves
 * (Wayland), so the page uses a CSS drag region. `cursorFeed`: main pushes `hud.cursor`, because
 * a click-through window there hears no mouse moves.
 */
export interface HudWindowing {
  readonly clickThrough: boolean
  readonly drag: 'main' | 'native'
  readonly cursorFeed: boolean
}

/** Why the backend is not available. `retryable` says whether "Try again" can help without a change. */
export interface BackendFailure {
  readonly kind:
    | 'not-installed'
    | 'start-failed'
    | 'disk-full'
    | 'timeout'
    | 'unreachable'
    | 'unauthorized'
    | 'incompatible'
    // A saved connection's own failures: the SSH host's key changed, SSH refused the
    // credentials, the ssh client is missing or broke, the SSH host has no Hermes (installing
    // there is the host's own step: this app never installs locally for it), an OAuth sign-in
    // is needed again, Hermes Cloud does not answer.
    | 'host-key-changed'
    | 'host-not-installed'
    | 'ssh-auth'
    | 'ssh-client'
    | 'reauth'
    | 'cloud-down'
  readonly message: string
  readonly retryable: boolean
}

/**
 * Where a start is. `upgrade`: the backend is bringing this profile's stored history up to this version first
 * (once after an update; minutes for a large history), so the wait is progress, not a stuck start.
 */
export type BackendStep = 'locate' | 'ensure' | 'upgrade' | 'connect'

/** A Desktop preference for one gateway, independently of its CLI default. */
export interface ProfileChoiceView {
  readonly gateway: string
  readonly generation: number
  readonly revision: number
  readonly profile: ProfileId | null
  readonly initial: ProfileId | null
}

/** The backend as main sees it; pushed on every change and readable at any time. */
export type BackendStatus =
  | { readonly state: 'idle' }
  | { readonly state: 'starting'; readonly step: BackendStep; readonly profile: ProfileId }
  | {
      readonly state: 'ready'
      readonly profile: ProfileId
      readonly target: 'local' | 'remote' | 'cloud' | 'ssh'
    }
  | { readonly state: 'failed'; readonly profile: ProfileId; readonly failure: BackendFailure }
  /**
   * A `hermes update` is replacing this computer's Hermes: the local backend starts by itself when
   * it finishes; `backend.startAnyway` starts it now. `message` is `main`'s boot-screen line.
   */
  | {
      readonly state: 'held'
      readonly profile: ProfileId
      readonly hold: { readonly pid: number; readonly message: string; readonly since: number }
    }

/** Everything the renderer needs to open its own WebSocket to the backend. The token is single-use. */
export interface Connection {
  readonly ssh?: true
  readonly gateway: string
  readonly generation: number
  readonly profile: ProfileId
  readonly wsUrl: string
  readonly httpOrigin: string
  readonly token: string
}

export type ConnectResult =
  | { readonly ok: true; readonly connection: Connection }
  | { readonly ok: false; readonly failure: BackendFailure }

export interface WindowState {
  readonly focused: boolean
  readonly maximized: boolean
  readonly fullscreen: boolean
}

/** A menu item or window shortcut whose action lives in the renderer. */
export type AppCommand = 'close-tab' | 'reload' | 'find' | 'open-folder' | 'open-updates' | 'review-unsaved'

/** A `hermes://<kind>/<name>?<params>` link the renderer acts on. */
export interface DeepLink {
  readonly kind: string
  readonly name: string
  readonly params: Readonly<Record<string, string>>
}

export interface FindResult {
  readonly matches: number
  readonly active: number
  readonly final: boolean
}

export interface PickedFile {
  readonly path: string
  readonly name: string
  readonly size: number
}

export interface FileContent {
  readonly name: string
  readonly mime: string
  readonly size: number
  readonly base64: string
}

/** Preferences main applies itself; stored in the user-data files the old app used. */
export type KeepAwake = 'off' | 'while-working' | 'always'

export interface DesktopSettings {
  /** Closing the main window hides it to the tray instead of quitting. */
  readonly minimizeToTray: boolean
  readonly keepAwake: KeepAwake
  /** Chromium zoom level of every window; 0 is 100 %, each step is 0.1. */
  readonly zoomLevel: number
  /** Download an available update in the background so applying it is quick. */
  readonly backgroundPrestage: boolean
  /** F12 does nothing (Ctrl+Shift+I / Alt+Cmd+I still open DevTools), unless a page claimed it (`window.claimF12`). */
  readonly disableF12: boolean
  /** Settings > Sessions "Default project directory": where new terminals start; null for none. */
  readonly projectDir: string | null
  /** Settings > Chat: the largest file read as a data URL (attachments, previews), in MB (1-4096). */
  readonly dataUrlReadMaxMb: number
}

export type UpdateStatus =
  | { readonly state: 'unsupported'; readonly reason: string }
  | { readonly state: 'idle'; readonly current: string; readonly checkedAt: number | null }
  | { readonly state: 'checking'; readonly current: string }
  | {
      readonly state: 'available'
      readonly current: string
      readonly next: string
      readonly notes: string | null
    }
  | {
      readonly state: 'downloading'
      readonly current: string
      readonly next: string
      readonly percent: number
    }
  | { readonly state: 'ready'; readonly current: string; readonly next: string }
  | {
      readonly state: 'failed'
      readonly current: string
      readonly code: 'check-failed' | 'apply-failed'
      readonly message: string
    }

export interface NotificationClick {
  readonly id: string
  readonly sessionId: string | null
}
