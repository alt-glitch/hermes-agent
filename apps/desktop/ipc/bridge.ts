/**
 * Types derived from the channel table: the renderer's bridge, main's handler map, and the
 * payload of each push. Nothing here is written by hand per channel.
 */

import type { Channels, InvokeChannel, PushChannel, SendChannel } from './channels.ts'
import type { BootFacts } from './types.ts'

type NamesOf<Kind extends Channels[keyof Channels]['kind']> = {
  [K in keyof Channels]: Channels[K]['kind'] extends Kind ? K : never
}[keyof Channels]

export type InvokeName = NamesOf<'invoke'>
export type SendName = NamesOf<'send'>
export type PushName = NamesOf<'push'>
export type ChannelName = keyof Channels

export type ParamsOf<K extends InvokeName | SendName> =
  Channels[K] extends InvokeChannel<infer P, infer _R>
    ? P
    : Channels[K] extends SendChannel<infer P>
      ? P
      : never
export type ResultOf<K extends InvokeName> = Channels[K] extends InvokeChannel<infer _P, infer R> ? R : never
export type PayloadOf<K extends PushName> = Channels[K] extends PushChannel<infer P> ? P : never

/** A channel with no parameters is called with none. */
export type ArgsOf<K extends InvokeName | SendName> = [ParamsOf<K>] extends [undefined]
  ? []
  : [params: ParamsOf<K>]

/** `window.hermes` in the renderer. */
export interface Bridge {
  readonly boot: BootFacts
  invoke<K extends InvokeName>(channel: K, ...args: ArgsOf<K>): Promise<ResultOf<K>>
  send<K extends SendName>(channel: K, ...args: ArgsOf<K>): void
  /** Returns the function that removes the listener. */
  on<K extends PushName>(channel: K, listener: (payload: PayloadOf<K>) => void): () => void
  /** The filesystem path of a file the user dropped or pasted, or '' when it has none. */
  pathForFile(file: Blob): string
}

/** Who sent a call: main resolves this from the IPC event before the handler runs. */
export interface Caller {
  readonly windowId: number
}

/** Main must handle every invoke and send channel; a missing one is a type error. */
export type Handlers = {
  readonly [K in InvokeName]: (params: ParamsOf<K>, caller: Caller) => ResultOf<K> | Promise<ResultOf<K>>
} & {
  readonly [K in SendName]: (params: ParamsOf<K>, caller: Caller) => void
}

/** The IPC channel name on the wire. One prefix so nothing else on `ipcMain` can collide. */
export const wireName = (channel: ChannelName): string => `hermes:${channel}`
