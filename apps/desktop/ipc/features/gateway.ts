/**
 * Whether this computer starts its Hermes gateway when the user logs in: the Settings switch and
 * the onboarding offer. Main asks the CLI (`hermes gateway service-status --json`), which reads the
 * login unit (launchd, systemd or a Windows Startup entry) and changes nothing.
 *
 * Offered only when windows dial this device: for a remote, cloud or SSH target, and when no
 * `hermes` is installed here or it predates `service-status`, `status` answers `available: false`
 * with `reason: 'unsupported'` and the renderer hides the switch.
 *
 * Turning it off never stops a running gateway or its chats; it only removes start-at-login and
 * records the user's decline, so the offer is not made again. `set` answers the state the machine
 * is in afterwards, re-read from the CLI, and every window gets it as `gatewayService.changed`.
 * A failure (a timeout, the CLI failing, output it cannot read, a change that did not land) is
 * `ok: false` with a message to show beside Retry.
 */

import * as s from '../schema.ts'
import { invoke, out, push } from '../define.ts'

export interface GatewayServiceStatus {
  /** The switch can be offered. */
  readonly available: boolean
  readonly backend: 'launchd' | 'systemd' | 'windows' | null
  /** A login unit, plist or Startup entry exists (it may be disabled). */
  readonly installed: boolean
  /** Start at login is on: what the switch shows. */
  readonly enabled: boolean
  /** What the user last chose; `decline` means do not offer it again. */
  readonly choice: 'install' | 'decline' | null
  /** A package manager or a container owns the service, not the user. */
  readonly managed: boolean
  /** Why `available` is false: container, managed, termux, unsupported or alias_unavailable. */
  readonly reason: string | null
}

export type GatewayServiceResult =
  | { readonly ok: true; readonly status: GatewayServiceStatus }
  /** `status` is the machine's state when it could be read after the failure, else null. */
  | { readonly ok: false; readonly message: string; readonly status: GatewayServiceStatus | null }

export const gatewayServiceChannels = {
  /** Waits for a change in flight, so a screen that opens during one reads the settled state. */
  'gatewayService.status': invoke(s.none, out<GatewayServiceResult>()),
  /** Changes run one at a time in call order, so a double click cannot interleave them. */
  'gatewayService.set': invoke(s.object({ enabled: s.boolean }), out<GatewayServiceResult>()),
  /** The state after any change attempt that reached the CLI, to every window. */
  'gatewayService.changed': push(out<GatewayServiceStatus>()),
} as const
