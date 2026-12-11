/**
 * First run: when no Hermes runtime is installed (`backend.connect` fails with `not-installed`),
 * the renderer offers to install it; main runs the installer stage by stage and reports each.
 * When the install is done main dials the backend again, and the renderer hands over to
 * onboarding.
 *
 * `main`'s boot screen ways out map here: "Continue on this computer" is `runtime.install`;
 * "Reload and retry" is `backend.retry`; "Repair" is `runtime.repair`, which runs the installer
 * over the existing install (its stages are idempotent) and dials again, and is refused for a
 * bundled build, whose runtime is sealed inside the app (repairing it means reinstalling the app).
 */

import * as s from '../schema.ts'
import { invoke, out, push, send } from '../define.ts'

export type InstallStageState = 'pending' | 'running' | 'succeeded' | 'skipped' | 'failed'

/** One installer stage, as the installer's manifest names it. */
export interface InstallStage {
  readonly name: string
  readonly title: string
  /** `runtime` stages make Hermes runnable; `configuration` ones the onboarding screens take over. */
  readonly category: string
  readonly needsUserInput: boolean
  readonly state: InstallStageState
  readonly reason: string | null
}

export type InstallStatus =
  | { readonly state: 'idle' }
  | { readonly state: 'running'; readonly stages: readonly InstallStage[]; readonly current: string | null }
  | { readonly state: 'done'; readonly stages: readonly InstallStage[] }
  | {
      readonly state: 'failed'
      readonly stages: readonly InstallStage[]
      readonly stage: string | null
      readonly reason: string
    }
  | { readonly state: 'cancelled'; readonly stages: readonly InstallStage[] }

/** One line the installer printed, escapes stripped. */
export interface InstallLine {
  readonly stage: string | null
  readonly stream: 'stdout' | 'stderr'
  readonly line: string
}

export const runtimeChannels = {
  'runtime.status': invoke(s.none, out<InstallStatus>()),
  /** Starts the install, or joins the one running; resolves when it ends. */
  'runtime.install': invoke(s.none, out<InstallStatus>()),
  'runtime.repair': invoke(
    s.none,
    out<
      | { readonly ok: true; readonly status: InstallStatus }
      | { readonly ok: false; readonly error: 'bundled-immutable' }
    >(),
  ),
  'runtime.cancel': send(s.none),
  'runtime.changed': push(out<InstallStatus>()),
  'runtime.line': push(out<InstallLine>()),
} as const
