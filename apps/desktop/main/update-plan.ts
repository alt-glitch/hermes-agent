/**
 * Which way this build updates itself, decided once from facts: packaged or not, the install
 * stamp's `updateMechanism`, the platform, whether it runs as an AppImage, and the feed baked in.
 */

import { darwinFeed, feedChannelOf, linuxFeed } from '../packaging/feed.ts'
import type { Identity } from './identity.ts'

export type UpdatePlan =
  | { readonly kind: 'feed'; readonly url: string; readonly channel: string }
  | { readonly kind: 'none'; readonly reason: string }

export interface PlanFacts {
  readonly packaged: boolean
  readonly platform: NodeJS.Platform
  readonly identity: Identity
  /** The parsed `resources/install-stamp.json`, or null when there is none. */
  readonly stamp: { readonly updateMechanism?: unknown; readonly source?: unknown } | null
  /** `APPIMAGE`: set by the AppImage runtime to the file being run. */
  readonly appImage: string | null
  /** `HERMES_DESKTOP_UPDATE_FEED`: a feed directory URL that overrides everything (tests, staging). */
  readonly feedOverride: string | null
}

export function updatePlan(facts: PlanFacts): UpdatePlan {
  const { identity } = facts
  const channel = feedChannelOf(identity.channel)
  if (facts.feedOverride !== null) return { kind: 'feed', url: facts.feedOverride, channel }
  if (!facts.packaged) return { kind: 'none', reason: 'A development build does not update itself.' }
  const mechanism = facts.stamp?.updateMechanism
  if (facts.stamp?.source === 'commit-build' || mechanism === 'external') {
    return { kind: 'none', reason: 'This build is updated outside the app.' }
  }
  if (mechanism === 'microsoft-store')
    return { kind: 'none', reason: 'The Microsoft Store updates this app.' }
  if (mechanism !== 'electron-updater') {
    return {
      kind: 'none',
      reason: `Updates for this install are run by \`hermes update\` (${String(mechanism ?? 'no stamp')}).`,
    }
  }
  if (identity.feedBase === null || identity.channel === null)
    return { kind: 'none', reason: 'This build has no update feed.' }
  if (facts.platform === 'darwin') {
    return {
      kind: 'feed',
      url: `${identity.feedBase}/${darwinFeed(channel, identity.light).directory}/`,
      channel,
    }
  }
  if (facts.platform === 'linux') {
    if (facts.appImage === null)
      return { kind: 'none', reason: 'Only the AppImage updates itself; use your package manager.' }
    return {
      kind: 'feed',
      url: `${identity.feedBase}/${linuxFeed(channel, process.arch).directory}/`,
      channel,
    }
  }
  return { kind: 'none', reason: 'Windows updates through App Installer.' }
}
