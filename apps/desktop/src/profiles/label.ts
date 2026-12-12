/** How a profile is named and drawn: its label, its colour, its folder as the user reads it. */

import type { Profile } from '@hermes/wire'

/** The folder the default profile lives in; every other profile has a name of its own. */
export const DEFAULT_PROFILE = 'default'

/** Presentation only: the profile's display name, else "Hermes" for the default, else its name. */
export const profileLabel = (profile: Pick<Profile, 'name' | 'display_name'>): string =>
  (profile.display_name ?? '').trim() ||
  (profile.name.trim().toLowerCase() === DEFAULT_PROFILE ? 'Hermes' : profile.name)

/** main's per-profile hue (a stable hash of the name); the default profile stays neutral. */
export const profileColor = (name: string): string | null => {
  const key = name.trim()
  if (key === '' || key === DEFAULT_PROFILE) return null
  let hash = 0
  for (let index = 0; index < key.length; index += 1) hash = (hash * 31 + key.charCodeAt(index)) >>> 0
  return `hsl(${hash % 360} 68% 58%)`
}

/** A path with the user's home folder written `~`, as main shows profile folders. */
export const displayPath = (path: string): string => {
  const normalized = path.replaceAll('\\', '/')
  const home = /^(\/Users\/[^/]+|\/home\/[^/]+|[A-Za-z]:\/Users\/[^/]+)(?:\/|$)/.exec(normalized)?.[1]
  if (home === undefined) return normalized
  return normalized === home ? '~' : `~${normalized.slice(home.length)}`
}

/** main's profile name rule: lowercase letters, digits, `-` and `_`, starting with a letter or digit. */
export const isValidProfileName = (name: string): boolean => /^[a-z0-9][a-z0-9_-]{0,63}$/.test(name.trim())

/** Agent surfaces title-case an unlabelled folder. A configured name keeps its own casing. */
export const agentName = (name: string, display?: string | null): string =>
  display?.trim() || (name === DEFAULT_PROFILE ? 'Hermes' : name.charAt(0).toUpperCase() + name.slice(1))
