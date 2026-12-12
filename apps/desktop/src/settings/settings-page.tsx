/** Resolve an agent link against this machine before mounting any settings editors. */

import { useEffect, useState } from 'react'

import type { PageProps } from '../app/pages'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { Button } from '../ui/button'
import { ClassicSettings } from './classic/classic-settings'
import { PortalSettings } from './portal/portal-settings'
import { parsePlace } from './tabs'

export const SettingsPage = ({ query }: PageProps) => {
  const { settings } = useServices()
  const scope = useStore(settings.scope)
  const target = query['agentProfile'] ?? scope
  // Never carry an editor's drafts or credentials over to a different owner.
  return <AgentSettings key={target} query={query} target={target} scope={scope} />
}

const AgentSettings = ({
  query,
  target,
  scope,
}: Pick<PageProps, 'query'> & { readonly target: string; readonly scope: string }) => {
  const { look, profiles, settings, backends, navigate, t } = useServices()
  const shell = useStore(look, value => value.shell)
  const roster = useStore(profiles.state)
  const machine = query['connection']
  const local = machine === undefined || machine === backends.connection
  const explicit = query['agentProfile'] !== undefined
  const verify = explicit || target !== backends.home()
  const [checked, setChecked] = useState(false)
  useEffect(() => {
    if (!local || !verify) return
    void profiles.load(backends.home()).then(() => setChecked(true))
  }, [profiles, backends, verify, local])
  const waiting = verify && (!checked || roster.status === 'idle' || roster.status === 'loading')
  const valid =
    !verify || (roster.status === 'ready' && roster.value.profiles.some(profile => profile.name === target))
  useEffect(() => {
    if (local && !waiting && valid && explicit && scope !== target) settings.scope.set(target)
  }, [settings, local, waiting, valid, explicit, scope, target])

  if (!local || (!waiting && !valid)) {
    const message = !local
      ? 'This agent belongs to another machine.'
      : roster.status === 'failed'
        ? String(roster.error)
        : t.t('desktop.noProfileNamed', {
            target,
            available: roster.value?.profiles.map(profile => profile.name).join(', ') ?? '',
          })
    return (
      <div className="s-scope-error" role="alert">
        <p>{message}</p>
        {local && <Button onClick={() => void profiles.load(backends.home())}>{t.t('common.retry')}</Button>}
        <Button variant="secondary" onClick={() => navigate({ kind: 'page', page: 'profiles', query: {} })}>
          {t.t('profiles.title')}
        </Button>
      </div>
    )
  }
  if (waiting || scope !== target) return <p role="status">{t.t('common.loading')}</p>
  const place = parsePlace(explicit && !query['tab'] ? { ...query, tab: 'config:model' } : query, shell)
  return shell === 'portal' ? <PortalSettings place={place} /> : <ClassicSettings place={place} />
}
