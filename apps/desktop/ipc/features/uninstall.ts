/**
 * Settings > About > Uninstall (`main`'s desktop-uninstall.ts and its three `hermes:uninstall:*`
 * channels). Three modes, the command line's own:
 * - `gui`: the desktop app only; the agent and every piece of data stay (`hermes uninstall --gui`);
 * - `lite`: the app and the agent's code; configuration, chats and keys stay (`hermes uninstall`);
 * - `full`: everything, data included (`hermes uninstall --full`).
 * Who may remove code is decided in main from the build's install stamp, never from the page: an
 * install the OS, Nix or another package manager owns gets that owner's removal steps instead.
 */

import * as s from '../schema.ts'
import { invoke, out } from '../define.ts'

export const UNINSTALL_MODES = ['gui', 'lite', 'full'] as const
export type UninstallMode = (typeof UNINSTALL_MODES)[number]

export interface UninstallSummary {
  /** The Hermes home the uninstall works on (data kept by `gui` and `lite`). */
  readonly hermesHome: string
  /** The agent is installed here (hides `lite` and `full` when not). */
  readonly agentInstalled: boolean
  readonly guiInstalled: boolean
  readonly sourceBuiltArtifacts: readonly string[]
  readonly packagedAppPaths: readonly string[]
  readonly userdataDir: string
  readonly userdataExists: boolean
  readonly platform: string
  /** The app bundle or file the uninstall would remove on this machine, when it can name one. */
  readonly runningAppPath: string | null
  /** `cli` when `hermes uninstall --gui-summary` answered; `fallback` when the app filled it in. */
  readonly probe: 'cli' | 'fallback'
  /** The app may remove code (a git install the installer made, or a build from the tree). */
  readonly codeRemovalAllowed: boolean
  /** Set only when the OS or a package manager owns removal; the page shows it as given. */
  readonly nativeRemovalInstructions: string | null
}

export type UninstallError =
  | 'externally-managed'
  | 'agent-missing'
  | 'unsaved-edits'
  | 'script-write-failed'
  | 'spawn-failed'

export type UninstallResult =
  | {
      readonly ok: true
      readonly mode: UninstallMode
      /** The cleanup also removes the app bundle (a packaged app whose bundle was found). */
      readonly willRemoveAppBundle: boolean
      readonly scriptPath: string
    }
  | { readonly ok: false; readonly error: UninstallError; readonly message: string }

export const uninstallChannels = {
  'uninstall.summary': invoke(s.none, out<UninstallSummary>()),
  /** Hands the uninstall to a detached cleanup that waits for this app to exit; the app then quits. */
  'uninstall.run': invoke(s.object({ mode: s.literal(...UNINSTALL_MODES) }), out<UninstallResult>()),
  /** Windows Settings > Apps, for an install Windows owns (a fixed URL: the page cannot pass one). */
  'uninstall.openAppsSettings': invoke(s.none, out<null>()),
} as const
