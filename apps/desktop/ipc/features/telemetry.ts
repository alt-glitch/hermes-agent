/**
 * Shared metrics the main process keeps for the renderer (`main`'s `desktop-shared-metrics.ts`):
 *
 * - `telemetry.startup.claim`: the time from the app's launch to the first renderer that reached a
 *   backend, handed out once per launch (window reloads, extra windows and reconnects get null).
 * - `telemetry.setEnabled`: each window's focused profile and its usage-stats switch; a renderer
 *   crash is kept only for a window whose profile collects, and off drops that profile's records.
 * - `telemetry.crash.take` / `.ack`: the renderer crashes kept for this window's profile, drained
 *   once a backend is attached (a crash can take the socket down before it is sent); `ack` with
 *   `sent: false` keeps them for the next attach.
 *
 * Kept: the bucketed reason and a hash of the profile name, never the name, an exit code or a path.
 */

import * as s from '../schema.ts'
import { invoke, out, profileId } from '../define.ts'

export type RendererCrashReason = 'crash' | 'oom' | 'killed' | 'other'

export const telemetryChannels = {
  'telemetry.startup.claim': invoke(s.none, out<number | null>()),
  'telemetry.setEnabled': invoke(s.object({ profile: profileId, on: s.boolean }), out<void>()),
  'telemetry.crash.take': invoke(s.none, out<{ readonly reasons: readonly RendererCrashReason[] } | null>()),
  'telemetry.crash.ack': invoke(s.object({ sent: s.boolean }), out<void>()),
} as const
