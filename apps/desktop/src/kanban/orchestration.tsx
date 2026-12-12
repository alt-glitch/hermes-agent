/** The standard configuration and profile writers own these settings. Save one
 * change at a time and reread its revision before enabling another edit. */

import { useState } from 'react'
import type { Profile, WireClient } from '@hermes/wire'

import { useChatProfile } from '../app/chat-profile'
import { useServices } from '../app/services'
import { usePageRead } from '../overlay/read'
import { Codicon } from '../ui/icon'

const keys = ['kanban.orchestrator_profile', 'kanban.default_assignee', 'kanban.auto_decompose'] as const
type Setting = (typeof keys)[number]

export const Orchestration = () => {
  const { t, backends, profiles } = useServices()
  const activeProfile = useChatProfile()
  const read = usePageRead(async () => {
    const client = await backends.client(activeProfile)
    const [config, roster] = await Promise.all([
      client.call('config.get', { keys }),
      client.call('profiles.list'),
    ])
    return { config, roster }
  })
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const save = async (write: (client: WireClient) => Promise<unknown>) => {
    if (busy) return
    setBusy(true)
    setError(null)
    try {
      await write(await backends.client(activeProfile))
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : String(failure))
    } finally {
      await read.reload()
      setBusy(false)
    }
  }
  const { state } = read
  if (state.status === 'failed')
    return (
      <p className="kanban-error" role="alert">
        {String(state.error)}
      </p>
    )
  if (!state.value) return <Codicon name="loading" className="kanban-loading" />
  const { config, roster } = state.value
  const change = (key: Setting, value: string | boolean) => {
    void save(client => client.call('config.set', { changes: { [key]: value }, revision: config.revision }))
  }

  return (
    <fieldset className="kanban-orchestration" disabled={busy}>
      <div className="kanban-dispatch-controls">
        {(['kanban.orchestrator_profile', 'kanban.default_assignee'] as const).map(key => {
          const value = config.values[key]
          return (
            <label key={key}>
              {t.t(
                key === 'kanban.orchestrator_profile'
                  ? 'plugins.kanban.orchestratorProfile'
                  : 'plugins.kanban.defaultAssignee',
              )}
              <select
                className="app-dialog-input"
                name={key}
                value={typeof value === 'string' ? value : ''}
                onChange={event => change(key, event.currentTarget.value)}
              >
                <option value="">{t.t('plugins.kanban.defaultParen')}</option>
                {roster.profiles.map(profile => (
                  <option key={profile.name} value={profile.name}>
                    {profile.name}
                  </option>
                ))}
              </select>
            </label>
          )
        })}
        <label className="kanban-check">
          <input
            type="checkbox"
            name="kanban.auto_decompose"
            checked={config.values['kanban.auto_decompose'] !== false}
            onChange={event => change('kanban.auto_decompose', event.currentTarget.checked)}
          />
          {t.t('plugins.kanban.autoDecompose')}
        </label>
      </div>
      <strong>{t.t('plugins.kanban.profileDescriptions')}</strong>
      {roster.profiles.map(profile => (
        <Description
          key={JSON.stringify([profile.name, profile.description])}
          profile={profile}
          auto={() =>
            void save(async client => {
              await client.call('profiles.describe', { name: profile.name })
              await profiles.load(backends.home())
            })
          }
          save={description =>
            void save(async client => {
              await client.call('profiles.update', { name: profile.name, description })
              await profiles.load(backends.home())
            })
          }
        />
      ))}
      {error && (
        <p className="app-dialog-error" role="alert">
          {error}
        </p>
      )}
    </fieldset>
  )
}

const Description = ({
  profile,
  auto,
  save,
}: {
  readonly profile: Profile
  readonly auto: () => void
  readonly save: (text: string) => void
}) => {
  const { t } = useServices()
  const [draft, setDraft] = useState(profile.description ?? '')
  return (
    <form
      className="kanban-profile-description"
      onSubmit={event => {
        event.preventDefault()
        save(draft.trim())
      }}
    >
      <label>
        {profile.name}
        <input
          className="app-dialog-input"
          value={draft}
          onChange={event => setDraft(event.currentTarget.value)}
          placeholder={t.t('plugins.kanban.profileGoodAt')}
        />
      </label>
      <button
        type="button"
        className="app-dialog-button"
        onClick={auto}
        title={t.t('plugins.kanban.makesModelCall')}
        disabled={draft.trim() !== (profile.description ?? '')}
      >
        {t.t('plugins.kanban.auto')}
      </button>
      <button
        type="submit"
        disabled={draft.trim() === (profile.description ?? '')}
        className="app-dialog-button"
      >
        {t.t('plugins.kanban.save')}
      </button>
    </form>
  )
}
