/**
 * "Applies to": which profile a scoped settings page reads and writes. One chip per profile; the
 * pressed one is the scope. Changing it re-reads that profile's config; nothing is written.
 */

import { useEffect } from 'react'

import { useServices } from '../app/services'
import { NONE } from '../core/store'
import { useStore } from '../core/react'

/** Until the wire carries display names: "Hermes" for the default profile (as main shows it). */
export const profileLabel = (profile: string): string =>
  profile === 'default' ? 'Hermes' : profile.charAt(0).toUpperCase() + profile.slice(1)

/** Avatar colours main gives the first agents, in order. */
const AVATAR_COLOURS = ['#0000f2', '#007a3d', '#b3005c', '#c45500', '#6b2fd6']

export const ProfileAvatar = ({ index }: { readonly index: number }) => (
  <span aria-hidden className="s-avatar">
    <span style={{ background: AVATAR_COLOURS[index % AVATAR_COLOURS.length] }} />
  </span>
)

/** Keep the scope's config read while a scoped page is open. */
export const useScopedConfig = (): string => {
  const { settings } = useServices()
  const profile = useStore(settings.scope)
  useEffect(() => settings.open(profile), [settings, profile])
  return profile
}

export const AppliesTo = () => {
  const { t, settings, profiles } = useServices()
  const scope = useScopedConfig()
  const names = useStore(profiles.state, state => state.value?.profiles ?? NONE)
  return (
    <div className="s-scope">
      <div className="s-scope-label">{t.t('settings.profileScope.appliesTo')}</div>
      <div className="s-scope-chips">
        {names.map((profile, index) => (
          <button
            aria-pressed={profile.name === scope}
            className="s-scope-chip"
            key={profile.name}
            onClick={() => settings.scope.set(profile.name)}
            type="button"
          >
            <ProfileAvatar index={index} />
            <span className="s-scope-name">{profileLabel(profile.name)}</span>
          </button>
        ))}
      </div>
    </div>
  )
}
