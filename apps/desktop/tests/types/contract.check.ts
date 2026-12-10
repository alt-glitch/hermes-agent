/**
 * Compile-time checks of the derived IPC types. This file is type-checked, never run: each
 * `@ts-expect-error` line fails the check if the mistake it shows stops being an error.
 */

import type { BackendStatus, Bridge, ConnectResult, Handlers, ProfileId } from '@hermes/desktop-ipc'

declare const bridge: Bridge
declare const handlers: Handlers
declare const profile: ProfileId

export async function renderer(): Promise<void> {
  const status: BackendStatus = await bridge.invoke('backend.status')
  const result: ConnectResult = await bridge.invoke('backend.connect', { profile })
  void status
  void result
  bridge.send('app.quit')
  const off = bridge.on('backend.changed', (next: BackendStatus) => void next)
  off()

  // @ts-expect-error: a channel that is not in the table
  await bridge.invoke('backend.nope')
  // @ts-expect-error: wrong parameter shape
  await bridge.invoke('backend.connect', { profile: 3 })
  // @ts-expect-error: a push cannot be invoked
  await bridge.invoke('backend.changed')
  // @ts-expect-error: an invoke cannot be listened to
  bridge.on('backend.status', () => undefined)
  // @ts-expect-error: a channel without parameters takes none
  bridge.send('app.quit', {})
}

export function main(): void {
  // Every invoke and send channel has a handler; leaving one out is an error.
  const { 'backend.status': _status, ...rest } = handlers
  // @ts-expect-error: a handler map without `backend.status`
  const incomplete: Handlers = rest
  void incomplete
}
