/**
 * The product identity of this build: its name, app id, user-data folder and update channel.
 *
 * The packaging step bakes it in (`__HERMES_IDENTITY__`, from `packaging/identity.ts`); a working
 * tree run gets the stable identity. Stable keeps the user-data folder `Hermes`, which existing
 * installs already use; canary and commit builds get their own so they never share state.
 */

export interface Identity {
  readonly displayName: string
  readonly appId: string
  /** The user-data folder under the OS app-data dir. */
  readonly userDataName: string
  /** The update feed channel, or null for builds that do not update themselves. */
  readonly channel: string | null
}

// oxlint-disable-next-line no-underscore-dangle -- the bundler's define names it
declare const __HERMES_IDENTITY__: Identity | undefined

export const STABLE: Identity = Object.freeze({
  displayName: 'Hermes',
  appId: 'com.nousresearch.hermes',
  userDataName: 'Hermes',
  channel: 'latest',
})

// oxlint-disable-next-line no-underscore-dangle
export const identity: Identity = typeof __HERMES_IDENTITY__ === 'undefined' ? STABLE : __HERMES_IDENTITY__
