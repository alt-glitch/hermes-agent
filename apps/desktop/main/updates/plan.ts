/**
 * Which way this build updates itself, decided once from facts: packaged or not, the install
 * stamp's `updateMechanism`, the platform, whether it runs as an AppImage, and the feed baked in.
 */

import { darwinFeed, feedChannelOf, linuxFeed, windowsFeed } from '../../packaging/feed.ts'
import type { Identity } from '../identity.ts'
import { textOf } from '../json-file.ts'

export type UpdatePlan =
  | { readonly kind: 'feed'; readonly url: string; readonly channel: string }
  /** Windows MSIX from an `.appinstaller` feed (`updates/windows.ts`). */
  | { readonly kind: 'app-installer'; readonly descriptorUrl: string }
  /** The Microsoft Store package. */
  | { readonly kind: 'store' }
  /** An install the installer made: `hermes update` takes over (`updates/handoff.ts`). */
  | { readonly kind: 'handoff' }
  | { readonly kind: 'none'; readonly reason: string }

export interface PlanFacts {
  readonly packaged: boolean
  readonly platform: NodeJS.Platform
  readonly identity: Identity
  /** The parsed `resources/install-stamp.json`, or null when there is none. */
  readonly stamp: { readonly updateMechanism?: unknown; readonly source?: unknown } | null
  /** The AppImage this app runs from (`ownAppImage`: never one inherited from another AppImage). */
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
  if (mechanism === 'microsoft-store') return { kind: 'store' }
  if (mechanism === 'self') return { kind: 'handoff' }
  if (mechanism !== 'electron-updater' && mechanism !== 'app-installer') {
    return {
      kind: 'none',
      reason: `This build does not say how it updates (${textOf(mechanism) || 'no stamp'}).`,
    }
  }
  if (identity.feedBase === null || identity.channel === null)
    return { kind: 'none', reason: 'This build has no update feed.' }
  if (facts.platform === 'win32') {
    if (mechanism !== 'app-installer' || identity.light || identity.msix === null)
      return { kind: 'none', reason: 'This Windows build has no App Installer feed.' }
    const feed = windowsFeed(channel)
    return { kind: 'app-installer', descriptorUrl: `${identity.feedBase}/${feed.directory}/${feed.fileName}` }
  }
  if (facts.platform === 'darwin') {
    return {
      kind: 'feed',
      url: `${identity.feedBase}/${darwinFeed(channel, identity.light).directory}/`,
      channel,
    }
  }
  if (facts.platform === 'linux') {
    if (facts.appImage === null)
      // main's ExternalStrategy text for a deb or rpm (updater/external.ts EXTERNAL_UNSUPPORTED_MESSAGE).
      return { kind: 'none', reason: 'Updates are managed by the package owner outside this app.' }
    return {
      kind: 'feed',
      url: `${identity.feedBase}/${linuxFeed(channel, process.arch).directory}/`,
      channel,
    }
  }
  return { kind: 'none', reason: `No update mechanism for ${facts.platform}.` }
}
