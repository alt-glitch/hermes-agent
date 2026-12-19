/**
 * `@hermes/desktop-ipc`: the contract between the desktop renderer and the Electron main process.
 *
 * - `channels.ts`: the one channel table (name, direction, parameter schema, result type); it
 *   spreads in each feature's rows from `features/*.ts`, built with `define.ts`.
 * - `bridge.ts`: types derived from it: `Bridge` (`window.hermes`), `Handlers` (main), payloads.
 * - `types.ts`: the values main sends (status, results, boot facts).
 * - `schema.ts`: the small parser main uses on everything the renderer sends, also exported as
 *   `s` for every other decoder in the app (files in userData, stored values, JSON from tools).
 * - `boot.ts`: the boot facts main hands a window in argv, and the preload's one reader of them.
 */

export { channels, coreChannels, isChannelName } from './channels.ts'
export { BOOT_ARG, bootArgument, bootFacts, readBootFacts } from './boot.ts'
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
export { DEFAULT_PROFILE, isProfileId, parseProfileId, PROFILE_ID_PATTERN } from './types.ts'
export {
  BROWSER_PARTITION,
  browserPartition,
  GUEST_CONTROLS,
  guestControls,
  loopbackTarget,
} from './features/browser.ts'
export { terminalPalette } from './features/appearance.ts'
export { PLUGIN_ID, pluginReviewKey } from './features/plugins.ts'
export { admittedMedia, mediaEmbed, mediaGuest, mediaProviders, MEDIA_ORIGIN } from './media-embed.ts'
export type { MediaEmbed, MediaProvider } from './media-embed.ts'
export { PREVIEW_POLICY, previewDocument } from './features/fs.ts'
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
export type * from './features/tray.ts'
export type * from './features/notify.ts'
export { NOTIFICATION_KINDS } from './features/notify.ts'
export type * from './features/browser.ts'
export type * from './features/telemetry.ts'
export type * from './features/uninstall.ts'
export { UNINSTALL_MODES } from './features/uninstall.ts'
export type * from './features/mcp-oauth.ts'
export type * from './features/user-device.ts'
export {
  agentUserDeviceMode,
  DEFAULT_USER_DEVICE_MODE,
  DEVICE_CANNOT_RUN,
  DEVICE_NOT_THIS,
  DEVICE_REFUSED,
  keyParts,
  parseAgentKey,
  USER_DEVICE_MODES,
  userDeviceAgentKey,
  userDeviceDeclaration,
} from './features/user-device.ts'
export type { Infer, JsonRecord, Parsed, Schema } from './schema.ts'
export * as s from './schema.ts'
export { groupIntent } from './group.ts'
export type { GroupIntent, GroupRecord, GroupJournalView } from './group.ts'
