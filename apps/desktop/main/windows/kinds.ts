/**
 * One row per window kind: how its window is built and behaves. Every kind shares the same web
 * preferences (sandboxed, isolated, no Node, our preload); what differs is here, as data.
 *
 * - `app` windows (main, session, instance, browser) have the platform's title bar, follow the
 *   app zoom, reload a crashed page and may show web pages in a `<webview>` (`browser.ts`).
 * - `overlay` windows (HUD, quick entry, pet, wake cue) are frameless, transparent and above
 *   other apps; a crashed page is logged, never resurrected over the user's work.
 */

import type { BrowserWindowConstructorOptions } from 'electron'
import type { WindowKind } from '@hermes/desktop-ipc'
import { BROWSER_MIN, HUD_MIN, MAIN_MIN, PET_MIN, SESSION_MIN } from '../geometry.ts'
import type { Size } from '../geometry.ts'

export interface KindPolicy {
  readonly surface: 'app' | 'overlay'
  readonly min: Size | null
  /**
   * How the first paint is shown: `focus` takes the keyboard; `inactive` shows without taking it;
   * `manual` leaves it to the window's owner (the wake cue shows only while it has a state).
   */
  readonly reveal: 'focus' | 'inactive' | 'manual'
  /** A window that never paints: shown anyway (an app window), or closed (a transparent overlay would be an invisible click trap). */
  readonly unpainted: 'show' | 'close'
  readonly zoom: boolean
  readonly reloadOnCrash: boolean
  /** Cmd/Ctrl+W: the page's `close-tab` command, or closing this window (leaving the HUD, popping the pet in). */
  readonly closeChord: 'page' | 'window'
  /** Keeps animating and streaming while hidden or behind other apps. */
  readonly background: boolean
  /** Where clicks start out falling through: never, where the OS still forwards moves (not Linux), or always. */
  readonly clickThrough: 'never' | 'forwarding' | 'always'
  readonly allWorkspaces: 'never' | 'darwin' | 'always'
  readonly extra: (platform: NodeJS.Platform) => BrowserWindowConstructorOptions
}

const app = (min: Size): KindPolicy => ({
  surface: 'app',
  min,
  reveal: 'focus',
  unpainted: 'show',
  zoom: true,
  reloadOnCrash: true,
  closeChord: 'page',
  background: false,
  clickThrough: 'never',
  allWorkspaces: 'never',
  extra: () => ({}),
})

const overlay = (
  rest: Pick<
    KindPolicy,
    'min' | 'reveal' | 'zoom' | 'closeChord' | 'clickThrough' | 'allWorkspaces' | 'extra'
  >,
): KindPolicy => ({ surface: 'overlay', unpainted: 'close', reloadOnCrash: false, background: true, ...rest })

export const KINDS: Readonly<Record<WindowKind, KindPolicy>> = {
  main: app(MAIN_MIN),
  session: app(SESSION_MIN),
  instance: app(MAIN_MIN),
  browser: app(BROWSER_MIN),
  hud: overlay({
    min: HUD_MIN,
    reveal: 'focus',
    // It shows the real chat, so it reads at the app's zoom.
    zoom: true,
    closeChord: 'window',
    clickThrough: 'never',
    allWorkspaces: 'darwin',
    extra: platform => ({
      // Moved by the page through `overlay.move`, so AppKit must let it cross displays.
      enableLargerThanScreen: true,
      roundedCorners: true,
      // The frost must keep rendering while another app has focus: that is the whole feature.
      visualEffectState: 'active',
      // An ordinary window, not a panel: a panel hides when the app deactivates.
      skipTaskbar: platform !== 'darwin',
    }),
  }),
  'quick-entry': overlay({
    min: null,
    reveal: 'focus',
    // It sizes its own window; a zoomed composer would overflow it.
    zoom: false,
    closeChord: 'page',
    clickThrough: 'never',
    allWorkspaces: 'always',
    extra: platform => ({
      ...(platform === 'darwin' ? { type: 'panel' } : {}),
      // The card draws its own shadow; a macOS shadow of the first opaque frame shows as a stray blur.
      hasShadow: platform !== 'darwin',
    }),
  }),
  pet: overlay({
    min: { width: PET_MIN, height: PET_MIN },
    reveal: 'inactive',
    zoom: false,
    closeChord: 'window',
    clickThrough: 'forwarding',
    allWorkspaces: 'always',
    // Never the app's key window, or the app drops out of Cmd/Alt+Tab; focusable only while its composer is open.
    extra: platform => ({ ...(platform === 'darwin' ? { type: 'panel' } : {}), focusable: false }),
  }),
  wake: overlay({
    min: null,
    reveal: 'manual',
    zoom: false,
    closeChord: 'page',
    clickThrough: 'always',
    allWorkspaces: 'always',
    extra: platform => ({
      ...(platform === 'darwin' ? { type: 'panel' } : {}),
      focusable: false,
      movable: false,
    }),
  }),
}

/** The constructor options for a kind, apart from bounds and web preferences. */
export function windowOptions(kind: WindowKind, platform: NodeJS.Platform): BrowserWindowConstructorOptions {
  const policy = KINDS[kind]
  const min = policy.min === null ? {} : { minWidth: policy.min.width, minHeight: policy.min.height }
  if (policy.surface === 'app') {
    return {
      ...min,
      title: 'Hermes',
      show: false,
      // The backing, material and opacity come from the window's look (`translucency.ts`).
      ...(platform === 'linux' ? { frame: false } : { titleBarStyle: 'hidden' }),
      ...policy.extra(platform),
    }
  }
  return {
    ...min,
    title: kind === 'hud' ? 'Hermes HUD' : 'Hermes',
    show: false,
    frame: false,
    transparent: true,
    backgroundColor: '#00000000',
    // A transparent frameless window that is resizable keeps an OS resize zone at its edges, and
    // drags there grow it; sizes change only through `overlay.place`.
    resizable: false,
    minimizable: false,
    maximizable: false,
    fullscreenable: false,
    hasShadow: false,
    alwaysOnTop: true,
    skipTaskbar: platform !== 'darwin',
    hiddenInMissionControl: platform === 'darwin',
    ...policy.extra(platform),
  }
}
