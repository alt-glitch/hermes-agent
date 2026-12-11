/**
 * `@hermes/desktop-ipc`: the contract between the desktop renderer and the Electron main process.
 *
 * - `channels.ts`: the one channel table (name, direction, parameter schema, result type); it
 *   spreads in each feature's rows from `features/*.ts`, built with `define.ts`.
 * - `bridge.ts`: types derived from it: `Bridge` (`window.hermes`), `Handlers` (main), payloads.
 * - `types.ts`: the values main sends (status, results, boot facts).
 * - `schema.ts`: the small parser main uses on everything the renderer sends.
 */

export { channels, coreChannels } from './channels.ts'
export type { Channels } from './channels.ts'
export type { AnyChannel, InvokeChannel, Out, PushChannel, SendChannel } from './define.ts'
export { wireName } from './bridge.ts'
export type {
  ArgsOf,
  Bridge,
  Caller,
  ChannelName,
  Handlers,
  HandlersOf,
  InvokeName,
  ParamsOf,
  PayloadOf,
  PushName,
  ResultOf,
  SendName,
} from './bridge.ts'
export { PROFILE_ID_PATTERN } from './types.ts'
export { BROWSER_PARTITION, browserPartition } from './features/browser.ts'
export type * from './types.ts'
export type * from './features/runtime.ts'
export type * from './features/preferences.ts'
export type * from './features/edit.ts'
export type * from './features/power.ts'
export type * from './features/windows.ts'
export type * from './features/connections.ts'
export type * from './features/terminal.ts'
export type * from './features/git.ts'
export type * from './features/fs.ts'
export type * from './features/appearance.ts'
export type * from './features/gateway.ts'
export type * from './features/browser.ts'
export type { Infer, Parsed, Schema } from './schema.ts'
