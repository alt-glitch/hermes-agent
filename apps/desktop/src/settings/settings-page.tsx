/** Resolve an agent link against this machine before mounting any settings editors. */
import type { Profile } from '@hermes/wire'
import { useEffect } from 'react'

import type { PageProps } from '../app/pages'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { ResolveProfile } from '../profiles/resolve'
import { AgentOverview } from './portal/agent-overview'
import { PortalSettings } from './portal/portal-settings'
import { parsePlace } from './tabs'

export const SettingsPage = ({ query }: PageProps) => {
  const { settings, backends } = useServices()
  const scope = useStore(settings.scope)
  const explicit = query['agentProfile']
  const target = explicit ?? scope
  if (explicit !== undefined || target !== backends.home() || query['connection'] !== undefined)
    return (
      <ResolveProfile name={target} connection={query['connection']}>
        {profile => <AgentSettings query={query} agent={explicit === undefined ? null : profile} />}
      </ResolveProfile>
    )
  return <AgentSettings key={backends.connection} query={query} agent={null} />
}

const AgentSettings = ({ query, agent }: PageProps & { readonly agent: Profile | null }) => {
  const { settings, t } = useServices()
  const scope = useStore(settings.scope)
  useEffect(() => {
    if (agent && scope !== agent.name) settings.scope.set(agent.name)
  }, [settings, agent, scope])
  if (agent && scope !== agent.name) return <p role="status">{t.t('common.loading')}</p>
  const tab = query['tab']
  if (agent && (!tab || tab === 'routines')) {
    return <AgentOverview agent={agent} routines={tab === 'routines'} />
  }
  return <PortalSettings place={parsePlace(query)} agent={agent} />
}

/** Keep links from saved shortcuts and menu commands working inside Settings. */
/**
 * The redesign has no Command Center (main `settings/command-center-redirect.ts`): its chats panel
 * falls back to Chats, Usage moves to Settings > Usage, and every other section (system,
 * maintenance, or none) to Settings > System.
 */
export const CommandCenterPage = ({ query }: PageProps) => {
  const { navigate } = useServices()
  const section = query['section']
  useEffect(() => {
    if (section === 'sessions') navigate({ kind: 'new-chat' })
  }, [navigate, section])
  if (section === 'sessions') return null
  if (section === 'usage') return <PortalSettings place={{ view: 'usage', page: null }} />
  return <PortalSettings place={{ view: 'system', page: null }} />
}
