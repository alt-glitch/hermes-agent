/**
 * Each feature's round-trip checks, one file per feature (`rows/<feature>.ts`), merged into the
 * app test's table, which fails unless every channel of the IPC table has a row.
 */

import type { ChannelName } from '@hermes/desktop-ipc'
import type { Driver } from './harness.ts'
import { appearanceRows } from './rows/appearance.ts'
import { browserRows } from './rows/browser.ts'
import { editRows } from './rows/edit.ts'
import { gatewayRows } from './rows/gateway.ts'
import { mcpOAuthRows } from './rows/mcp-oauth.ts'
import { userDeviceRows } from './rows/user-device.ts'
import { powerRows } from './rows/power.ts'
import { preferencesRows } from './rows/preferences.ts'
import { connectionsRows } from './rows/connections.ts'
import { runtimeRows } from './rows/runtime.ts'
import { telemetryRows } from './rows/telemetry.ts'
import { trayRows } from './rows/tray.ts'
import { uninstallRows } from './rows/uninstall.ts'
import { windowRows } from './rows/windows.ts'
import { workspaceRows } from './rows/workspace.ts'

export type Rows = Partial<Record<ChannelName, () => Promise<void>>>

/** `driver` is read when a check runs, after the app is up. */
export function featureRows(driver: () => Driver): Rows {
  return {
    ...runtimeRows(driver),
    ...preferencesRows(driver),
    ...editRows(driver),
    ...windowRows(driver),
    ...powerRows(driver),
    ...connectionsRows(driver),
    ...workspaceRows(driver),
    ...appearanceRows(driver),
    ...gatewayRows(driver),
    ...browserRows(driver),
    ...trayRows(driver),
    ...telemetryRows(driver),
    ...uninstallRows(driver),
    ...mcpOAuthRows(driver),
    ...userDeviceRows(driver),
  }
}
