/** Every surface resolves the agent on the selected machine, including
 * drafts that have not started a chat. Preview cells share no subscriptions. */
import type { Profile } from '@hermes/wire'
import { useEffect, useState, type CSSProperties } from 'react'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { COLORS, profileTint } from '../profiles/appearance'
import { AVATARS, avatarFor, type Avatar } from '../profiles/avatar'
import './agent-orb.css'

const GRID = 16
// One read per visible roster entry, shared by all its chat rows. Removing
// the entry releases the photo without duplicating it in preferences.
const photos = new WeakMap<Profile, Promise<string | null>>()

const usePhoto = (profile: Profile | undefined) => {
  const { backends } = useServices()
  const [photo, setPhoto] = useState<{ owner: Profile; data: string } | null>(null)
  useEffect(() => {
    if (!profile?.avatar_revision) return
    let active = true
    const fetchPhoto = async () => {
      const client = await backends.client()
      const { data } = await client.call('profiles.avatar', { name: profile.name })
      return data && /^data:image\/(?:png|jpeg|webp);base64,[A-Za-z0-9+/]+=*$/.test(data) ? data : null
    }
    const result = photos.get(profile) ?? fetchPhoto()
    photos.set(profile, result)
    const load = async () => {
      try {
        const data = await result
        if (active && data) setPhoto({ owner: profile, data })
      } catch {
        photos.delete(profile)
      }
    }
    void load()
    return () => {
      active = false
    }
  }, [profile, backends])
  return photo && photo.owner === profile ? photo.data : null
}

export const useAvatar = (name: string) => {
  const { profiles, backends, prefs, kv } = useServices()
  const profile = useStore(profiles.state, state => state.value?.profiles.find(p => p.name === name))
  const stored = useStore(prefs, values => values[AVATARS] ?? null)
  const tint = useStore(prefs, values =>
    profileTint(values[COLORS] === undefined ? { [COLORS]: kv.get(COLORS) ?? '' } : values, name),
  )
  const photo = usePhoto(profile)
  return { ...avatarFor(backends.connection, name, profile, stored ?? kv.get(AVATARS), tint), photo }
}

export const AgentOrb = ({
  profile,
  className,
}: {
  readonly profile: string | null
  readonly className?: string
}) => {
  const avatar = useAvatar(profile || 'default')
  return <Orb {...avatar} className={className} />
}

export const Orb = ({
  cell,
  mask,
  inverted,
  photo,
  className,
}: Avatar & { readonly className?: string | undefined; readonly photo?: string | null }) => {
  const style: CSSProperties & Readonly<Record<'--orb-x' | '--orb-y' | '--agent-orb-mask', string>> = {
    '--orb-x': `${((cell % GRID) / (GRID - 1)) * 100}%`,
    '--orb-y': `${(Math.floor(cell / GRID) / (GRID - 1)) * 100}%`,
    '--agent-orb-mask': `var(--portal-orb-mask-${mask})`,
  }
  return (
    <span
      aria-hidden
      className={className === undefined ? 'agent-orb' : `agent-orb ${className}`}
      data-avatar-index={cell}
      data-mask={mask}
      data-inverted={inverted}
      style={style}
    >
      {photo ? (
        <img className="agent-orb-photo" src={photo} alt="" draggable={false} />
      ) : (
        <>
          <span className="agent-orb-art" />
          <span className="agent-orb-tint" />
        </>
      )}
    </span>
  )
}
