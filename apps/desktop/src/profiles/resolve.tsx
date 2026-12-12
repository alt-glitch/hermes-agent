/** An explicit agent link resolves on its own machine before a profile client
 * can be started. A new connection or owner invalidates the previous result. */
import type { Profile } from '@hermes/wire'
import { useEffect, useState, type ReactNode } from 'react'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { Button } from '../ui/button'

interface Props {
  readonly name: string
  readonly connection: string | undefined
  readonly children: (profile: Profile) => ReactNode
}

export const ResolveProfile = (props: Props) => {
  const { backends } = useServices()
  return <Resolve key={JSON.stringify([backends.connection, props.connection, props.name])} {...props} />
}

const Resolve = ({ name, connection, children }: Props) => {
  const { backends, profiles, navigate, t } = useServices()
  const roster = useStore(profiles.state)
  const local = connection === undefined || connection === backends.connection
  const [checked, setChecked] = useState(false)
  useEffect(() => {
    if (!local) return
    const verify = () => void profiles.load(backends.home()).then(() => setChecked(true))
    verify()
    return backends.connected.subscribe(() => {
      if (backends.connected.get()) verify()
    })
  }, [backends, profiles, local])
  // A same-machine refresh keeps the verified roster. Keep its editors
  // mounted so saving artwork cannot discard an in-progress name or bio.
  if (local && (!checked || roster.status === 'idle' || (roster.status === 'loading' && !roster.value)))
    return <p role="status">{t.t('common.loading')}</p>
  const profile =
    local && roster.status !== 'failed' && roster.value?.profiles.find(item => item.name === name)
  if (profile) return children(profile)
  const message = !local
    ? 'This agent belongs to another machine.'
    : roster.status === 'failed'
      ? String(roster.error)
      : t.t('desktop.noProfileNamed', {
          target: name,
          available: roster.value?.profiles.map(item => item.name).join(', ') ?? '',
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
