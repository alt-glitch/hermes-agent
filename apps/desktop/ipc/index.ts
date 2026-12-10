/**
 * `@hermes/desktop-ipc`: the contract between the desktop renderer and the Electron main process.
 *
 * - `channels.ts`: the one channel table (name, direction, parameter schema, result type).
 * - `bridge.ts`: types derived from it: `Bridge` (`window.hermes`), `Handlers` (main), payloads.
 * - `types.ts`: the values main sends (status, results, boot facts).
 * - `schema.ts`: the small parser main uses on everything the renderer sends.
 */

export { channels } from './channels.ts'
export type { Channels, InvokeChannel, Out, PushChannel, SendChannel } from './channels.ts'
export { wireName } from './bridge.ts'
export type {
  ArgsOf,
  Bridge,
  Caller,
  ChannelName,
  Handlers,
  InvokeName,
  ParamsOf,
  PayloadOf,
  PushName,
  ResultOf,
  SendName,
} from './bridge.ts'
export { PROFILE_ID_PATTERN } from './types.ts'
export type * from './types.ts'
export type { Infer, Parsed, Schema } from './schema.ts'
