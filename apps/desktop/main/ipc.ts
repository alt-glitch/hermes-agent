/**
 * Main's side of the channel table: one registration for every invoke and send channel, one
 * typed push. Every call is checked twice before a handler runs: the sender must be the top
 * frame of one of our windows showing our own page, and the parameters must parse.
 */

import { channels, wireName } from '@hermes/desktop-ipc'
import type { Caller, ChannelName, Handlers, PayloadOf, PushName } from '@hermes/desktop-ipc'
import type { IpcMain, IpcMainEvent, IpcMainInvokeEvent, WebContents } from 'electron'
import type { Logger } from './log.ts'

/** Resolves the caller of an IPC event, or null when the sender is not one of our app pages. */
export type TrustSender = (event: IpcMainEvent | IpcMainInvokeEvent) => Caller | null

export class UntrustedSender extends Error {}

type AnyHandler = (params: unknown, caller: Caller) => unknown

/** Registers every invoke and send channel; returns the function that removes them again. */
export function registerHandlers(
  ipcMain: IpcMain,
  handlers: Handlers,
  trust: TrustSender,
  log: Logger,
): () => void {
  const registered: { name: string; kind: 'invoke' | 'send' }[] = []
  for (const [channel, definition] of Object.entries(channels)) {
    if (definition.kind === 'push') continue
    const handler = (handlers as unknown as Record<string, AnyHandler | undefined>)[channel]
    if (handler === undefined) throw new Error(`no handler for IPC channel ${channel}`)
    const name = wireName(channel as ChannelName)
    const accept = (event: IpcMainEvent | IpcMainInvokeEvent, raw: unknown): [unknown, Caller] => {
      const caller = trust(event)
      if (caller === null) throw new UntrustedSender(`${channel}: sender is not a Hermes window`)
      const parsed = definition.params.parse(raw)
      if (!parsed.ok) throw new TypeError(`${channel}: ${parsed.error}`)
      return [parsed.value, caller]
    }
    if (definition.kind === 'invoke') {
      ipcMain.handle(name, (event, raw: unknown) => handler(...accept(event, raw)))
    } else {
      ipcMain.on(name, (event, raw: unknown) => {
        try {
          handler(...accept(event, raw))
        } catch (error) {
          log.warn('ipc', `refused ${channel}`, { error: String(error) })
        }
      })
    }
    registered.push({ name, kind: definition.kind })
  }
  return () => {
    for (const { name, kind } of registered) {
      if (kind === 'invoke') ipcMain.removeHandler(name)
      else ipcMain.removeAllListeners(name)
    }
  }
}

/** Sends a push to one renderer; a destroyed one is skipped, since it can no longer listen. */
export function push<K extends PushName>(target: WebContents, channel: K, payload: PayloadOf<K>): void {
  if (target.isDestroyed()) return
  target.send(wireName(channel), payload)
}
