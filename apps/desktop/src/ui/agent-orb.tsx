/** Every surface resolves the agent on the selected machine, including
 * drafts that have not started a chat. Preview cells share no subscriptions. */
import type { CSSProperties } from 'react'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { COLORS, profileTint } from '../profiles/appearance'
import { AVATARS, avatarFor, type Avatar } from '../profiles/avatar'
import './agent-orb.css'

const GRID = 16

export const useAvatar = (name: string) => {
  const { profiles, backends, prefs, kv } = useServices()
  const profile = useStore(profiles.state, state => state.value?.profiles.find(p => p.name === name))
  const stored = useStore(prefs, values => values[AVATARS] ?? null)
  const tint = useStore(prefs, values =>
    profileTint(values[COLORS] === undefined ? { [COLORS]: kv.get(COLORS) ?? '' } : values, name),
  )
  return avatarFor(backends.connection, name, profile, stored ?? kv.get(AVATARS), tint)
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
  className,
}: Avatar & { readonly className?: string | undefined }) => {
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
      <span className="agent-orb-art" />
      <span className="agent-orb-tint" />
    </span>
  )
}
