/**
 * Main's side of the channel table: one registration for every invoke and send channel, one
 * typed push. Every call is checked twice before a handler runs: the sender must be the top
 * frame of one of our windows showing our own page, and the parameters must parse.
 */

import { channels, isChannelName, wireName } from '@hermes/desktop-ipc'
import type { Caller, Handlers, PayloadOf, PushName } from '@hermes/desktop-ipc'
import type { IpcMain, IpcMainEvent, IpcMainInvokeEvent, WebContents } from 'electron'
import type { Logger } from './log.ts'

/** Resolves the caller of an IPC event, or null when the sender is not one of our app pages. */
export type TrustSender = (event: IpcMainEvent | IpcMainInvokeEvent) => Caller | null

export class UntrustedSender extends Error {}

/** Any one handler: it takes the parameters its own channel's schema produced. */
type AnyHandler = (params: never, caller: Caller) => unknown

/** Registers every invoke and send channel; returns the function that removes them again. */
export function registerHandlers(
  ipcMain: IpcMain,
  handlers: Handlers,
  trust: TrustSender,
  log: Logger,
): () => void {
  const registered: { name: string; kind: 'invoke' | 'send' }[] = []
  const table: { readonly [channel: string]: AnyHandler | undefined } = handlers
  for (const channel of Object.keys(channels)) {
    if (!isChannelName(channel)) continue
    const definition = channels[channel]
    if (definition.kind === 'push') continue
    const handler = table[channel]
    if (handler === undefined) throw new Error(`no handler for IPC channel ${channel}`)
    const name = wireName(channel)
    const call = (event: IpcMainEvent | IpcMainInvokeEvent, raw: unknown): unknown => {
      const caller = trust(event)
      if (caller === null) throw new UntrustedSender(`${channel}: sender is not a Hermes window`)
      const parsed = definition.params.parse(raw)
      if (!parsed.ok) throw new TypeError(`${channel}: ${parsed.error}`)
      // oxlint-disable-next-line typescript/consistent-type-assertions -- SAFETY: `Handlers` is derived from `channels`, so the handler of `channel` takes exactly what this channel's schema just parsed; TypeScript cannot correlate the two lookups by one key.
      return handler(parsed.value as never, caller)
    }
    if (definition.kind === 'invoke') {
      ipcMain.handle(name, (event, raw: unknown) => call(event, raw))
    } else {
      ipcMain.on(name, (event, raw: unknown) => {
        try {
          call(event, raw)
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
