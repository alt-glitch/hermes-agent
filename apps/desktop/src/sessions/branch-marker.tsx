import type { Session } from '@hermes/wire'
import { useServices } from '../app/services'
import { openChat } from '../menus/session-actions'
import { Codicon } from '../ui/icon'
import { sessionTitle } from './title'
import './branch-marker.css'

export const BranchMarker = ({
  profile,
  session,
  parent,
}: {
  readonly profile: string
  readonly session: Session
  readonly parent?: Session | undefined
}) => {
  const services = useServices()
  const { t } = services
  const id = session.parent
  if (!id) return null
  const parentTitle = parent?.id === id ? sessionTitle(parent) : id
  return (
    <button
      aria-label={t.t('features.portalBranch.openParentChat', { parentTitle })}
      className="session-branch"
      onClick={() => openChat(services, { profile, session: id })}
      title={t.t('features.portalBranch.branchOf', { parentTitle })}
      type="button"
    >
      <Codicon name="repo-forked" />
    </button>
  )
}
