/**
 * Where each platform's update feed lives under the release bucket. The paths are what installed
 * apps already poll, so they are kept exactly.
 */

export type FeedChannel = 'stable' | 'canary'

export interface Feed {
  readonly directory: string
  readonly channel: FeedChannel
  readonly fileName: string
}

/** Builds publishing to `canary` / `light-canary` use the canary feed; all others stable. */
export const feedChannelOf = (channel: string | null): FeedChannel =>
  channel === 'canary' || channel === 'light-canary' ? 'canary' : 'stable'

export const darwinFeed = (channel: FeedChannel, light: boolean): Feed => ({
  directory: `releases/darwin/${light ? 'light/' : ''}${channel}`,
  channel,
  fileName: `${channel}-mac.yml`,
})

export const linuxFeed = (channel: FeedChannel, arch: string): Feed => ({
  directory: `releases/linux/${channel}`,
  channel,
  fileName: `${channel}-linux${arch === 'x64' ? '' : `-${arch}`}.yml`,
})

/** The App Installer descriptor a sideloaded MSIX polls (light builds have no Windows feed). */
export const windowsFeed = (channel: FeedChannel): Feed => ({
  directory: `releases/win32/${channel}`,
  channel,
  fileName: `${channel}.appinstaller`,
})

/** The bucket's public base URL: canonical https, no credentials, query or trailing slash. */
export function feedBaseUrl(raw: string | undefined): string | null {
  if (raw === undefined || raw === '') return null
  const url = new URL(raw)
  const canonical = url.origin + url.pathname.replace(/\/+$/, '')
  if (url.protocol !== 'https:' || url.username || url.password || url.search || url.hash) {
    throw new TypeError(`CLOUDFLARE_R2_PUBLIC_URL must be a plain https base, got ${raw}`)
  }
  return canonical
}
