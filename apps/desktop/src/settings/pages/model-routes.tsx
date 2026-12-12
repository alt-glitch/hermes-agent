/** Auxiliary and delegated model pins are one config edit. Never save half a route or carry
 * credentials from a previously configured direct endpoint to another provider. */
import { isJsonObject, type Json, type ModelCatalog, type WireClient } from '@hermes/wire'
import { useId, useState } from 'react'

import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import { Button, Card, Section } from '../blocks'
import { Choice } from '../controls'
import { FieldRow, useConfigValue } from '../fields'
import { usePrefText } from '../machine'
import { SettingRow } from '../row'
import { pick } from '../store'
import { useScopedConfig } from '../scope'
import { useScopeCatalog } from './model-catalog'
import './model-routes.css'

const TASKS = [
  'vision',
  'compression',
  'approval',
  'review',
  'mcp',
  'title_generation',
  'voice_chat',
  'triage_specifier',
  'kanban_decomposer',
  'profile_describer',
  'curator',
] as const
type Task = (typeof TASKS)[number]
const EFFORTS = ['none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max', 'ultra'] as const

export interface RouteChoice {
  readonly provider: string
  readonly model: string
  readonly reasoning_effort: string
}

export const fromConfig = (value: Json | undefined): RouteChoice => {
  const saved = isJsonObject(value) ? value : {}
  const field = (key: string) => (typeof saved[key] === 'string' ? saved[key] : '')
  return { provider: field('provider'), model: field('model'), reasoning_effort: field('reasoning_effort') }
}

const direct = (value: Json | undefined) => isJsonObject(value) && !!value['base_url']

export const useRouteSave = () => {
  const { backends, settings } = useServices()
  const profile = useScopedConfig()
  const config = settings.config(profile)
  const revision = useStore(config.state, state => state.value?.revision)
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState<string | null>(null)
  const commit = async (action: (client: WireClient, revision: string) => Promise<unknown>) => {
    if (busy || !revision) return false
    setBusy(true)
    setFailed(null)
    try {
      const client = await backends.client(profile)
      await action(client, revision)
      await config.load(profile)
      return true
    } catch (error) {
      setFailed(error instanceof Error ? error.message : String(error))
      await config.load(profile)
      return false
    } finally {
      setBusy(false)
    }
  }
  return { commit, busy: busy || !revision, failed }
}

/** Keep manually entered model IDs available even when the gateway does not advertise them. */
export const RouteFields = ({
  catalog,
  title,
  value,
  change,
  effort = true,
  preset = false,
  delegated = false,
}: {
  readonly catalog: ModelCatalog | null
  readonly title: string
  readonly value: RouteChoice
  readonly change: (next: RouteChoice) => void
  readonly effort?: boolean
  readonly preset?: boolean
  readonly delegated?: boolean
}) => {
  const { t } = useServices()
  const id = useId()
  const providers = (catalog?.providers ?? []).filter(entry => !preset || entry.id !== 'moa')
  const models = providers.find(entry => entry.id === value.provider)?.models ?? []
  const providerLabel = delegated
    ? t.t('settings.model.subagents.providerLabel')
    : title + ' ' + t.t('settings.model.provider')
  const modelLabel = delegated
    ? t.t('settings.model.subagents.modelLabel')
    : title + ' ' + t.t('settings.model.model')
  return (
    <div className="s-route-inputs">
      <input
        aria-label={providerLabel}
        className="s-input"
        placeholder={t.t('settings.model.provider')}
        list={id + '-providers'}
        value={value.provider}
        onChange={event => change({ ...value, provider: event.target.value, model: '' })}
      />
      <datalist id={id + '-providers'}>
        {!preset && !delegated && <option value="auto">{t.t('settings.model.autoUseMain')}</option>}
        {providers.map(p => (
          <option key={p.id} value={p.id}>
            {p.name}
          </option>
        ))}
      </datalist>
      <input
        aria-label={modelLabel}
        className="s-input"
        placeholder={t.t(
          delegated ? 'settings.model.subagents.parentModel' : 'settings.model.customModelPlaceholder',
        )}
        list={id + '-models'}
        value={value.model}
        onChange={event => change({ ...value, model: event.target.value })}
      />
      <datalist id={id + '-models'}>
        {models.map(m => (
          <option key={m.id} value={m.id}>
            {m.name}
          </option>
        ))}
      </datalist>
      {effort && (
        <Choice
          label={title + ' ' + t.t('settings.model.reasoning')}
          value={value.reasoning_effort}
          onChange={next => change({ ...value, reasoning_effort: next })}
          options={[
            { value: '', label: t.t('settings.model.inheritMainEffort') },
            ...EFFORTS.map(key => ({
              value: key,
              label: key === 'none' ? t.t('settings.model.reasoningOff') : t.t(`shell.modelOptions.${key}`),
            })),
          ]}
        />
      )}
    </div>
  )
}

const changesFor = (
  path: string,
  route: RouteChoice,
  clearEndpoint: boolean,
  effort: boolean,
): Record<string, Json> => {
  const changes: Record<string, Json> = {
    [path + '.provider']: route.provider.trim() || (path === 'delegation' ? '' : 'auto'),
    [path + '.model']: route.model.trim(),
  }
  if (effort) changes[path + '.reasoning_effort'] = route.reasoning_effort
  if (clearEndpoint) {
    for (const field of [
      'base_url',
      'api_base',
      'baseUrl',
      'api_key',
      'key_env',
      'api_key_env',
      'apiKey',
      'keyEnv',
      'apiKeyEnv',
      'key_cmd',
      'api_mode',
      'apiMode',
      'headers',
      'default_headers',
      'extra_headers',
    ])
      changes[path + '.' + field] = null
  }
  return changes
}
const inherited = { provider: 'auto', model: '', reasoning_effort: '' }

const Pin = ({ task, catalog }: { readonly task: Task | null; readonly catalog: ModelCatalog | null }) => {
  const { t } = useServices()
  const path = task ? 'auxiliary.' + task : 'delegation'
  const { value } = useConfigValue(path)
  const saved = fromConfig(value)
  const [draft, setDraft] = useState<RouteChoice | null>(null)
  const [resetting, setResetting] = useState(false)
  const title = task
    ? t.t(`settings.model.tasks.${task}.label`)
    : t.t('settings.model.subagents.routing.settingsTitle')
  const description = task
    ? t.t(`settings.model.tasks.${task}.hint`)
    : t.t('settings.model.subagents.routing.intro')
  const { commit, busy, failed } = useRouteSave()
  const endpoint = direct(value)
  const clear = !!draft && (resetting || draft.provider.trim() !== saved.provider)
  const apply = async (next: RouteChoice, reset = false) => {
    const changes = changesFor(path, next, reset || clear, task !== 'review')
    if (await commit((client, revision) => client.call('config.set', { changes, revision }))) setDraft(null)
  }
  const useMain = () => {
    const next = task ? inherited : { ...inherited, provider: '' }
    if (endpoint) {
      setResetting(true)
      setDraft(next)
    } else void apply(next, true)
  }
  const summary = endpoint
    ? t.t('settings.model.subagents.direct')
    : !saved.model && (!saved.provider || saved.provider === 'auto')
      ? t.t(task ? 'settings.model.autoUseMain' : 'settings.model.subagents.inherit')
      : [saved.provider, saved.model].filter(Boolean).join(' / ')
  return (
    <div className="s-route" data-task={task ?? 'delegation'}>
      <SettingRow
        label={title}
        description={description}
        status={failed ? <span role="alert">{failed}</span> : summary}
        control={
          draft ? null : (
            <div className="s-route-inputs">
              <Button size="sm" disabled={busy} onClick={useMain}>
                {t.t('settings.model.setToMain')}
              </Button>
              <Button
                size="sm"
                disabled={busy}
                onClick={() => {
                  setResetting(false)
                  setDraft(saved)
                }}
              >
                {t.t('settings.model.change')}
              </Button>
            </div>
          )
        }
      />
      {draft && (
        <div className="s-route-edit">
          <RouteFields
            title={title}
            catalog={catalog}
            value={draft}
            change={setDraft}
            delegated={!task}
            effort={task !== 'review'}
          />
          {endpoint && (
            <p className="s-note">
              {t.t(clear ? 'settings.model.subagents.directClear' : 'settings.model.subagents.directActive')}
            </p>
          )}
          <div className="s-actions">
            <Button size="sm" disabled={busy} onClick={() => setDraft(null)}>
              {t.t('common.cancel')}
            </Button>
            <Button
              tone="primary"
              size="sm"
              disabled={busy || (!!task && !draft.provider.trim())}
              onClick={() => void apply(draft)}
            >
              {t.t('common.apply')}
            </Button>
          </div>
        </div>
      )}
    </div>
  )
}

/** An intentional pin can be acknowledged for this exact set of routes.
 * A notice immediately after changing the main provider always appears. */
export const AuxiliaryNotice = ({ switched }: { readonly switched?: string }) => {
  const { settings, backends, t } = useServices()
  const profile = useStore(settings.scope)
  const config = useStore(settings.config(profile).state, state => state.value)
  const key =
    'hermes.desktop.staleAuxDismissal.v1.profile.' +
    encodeURIComponent(JSON.stringify([backends.connection, profile]))
  const [dismissal, dismiss] = usePrefText(key, '')
  const tasks = TASKS.filter(task => config?.auxiliaryPins[task])
  const fingerprint = tasks.map(task => config?.auxiliaryPins[task]).join('|')
  const names = tasks.map(task => t.t(`settings.model.tasks.${task}.label`)).join(', ')
  const providers = new Set(
    tasks.map(task => String(pick(config?.values ?? {}, 'auxiliary.' + task + '.provider'))),
  )
  const provider = providers.size === 1 ? [...providers][0] : t.t('settings.model.staleAuxOtherProviders')
  const show = tasks.length > 0 && (switched !== undefined || dismissal !== fingerprint)
  const { busy, failed, commit } = useRouteSave()
  const [confirm, setConfirm] = useState(false)
  const reset = async () => {
    const changes: Record<string, Json> = {}
    for (const task of TASKS)
      Object.assign(changes, changesFor('auxiliary.' + task, inherited, true, task !== 'review'))
    if (await commit((client, revision) => client.call('config.set', { changes, revision })))
      setConfirm(false)
  }
  if (switched !== undefined && (!show || !config || pick(config.values, 'model.provider') !== switched))
    return null
  return (
    <>
      <div className="s-pin-notice" data-warning={show || undefined}>
        {show && (
          <span role="status">
            {t.t('settings.model.staleAuxBefore', { count: tasks.length, names })}
            <strong>{provider}</strong>
            {t.t('settings.model.staleAuxAfter')}
          </span>
        )}
        <Button disabled={busy} size="sm" onClick={() => setConfirm(true)}>
          {t.t('settings.model.resetAllToMain')}
        </Button>
        {show && switched === undefined && (
          <Button disabled={busy} size="sm" onClick={() => dismiss(fingerprint)}>
            {t.t('settings.model.staleAuxDismiss')}
          </Button>
        )}
      </div>
      {confirm && (
        <div className="s-route-edit">
          <p>{t.t('settings.model.subagents.directClear')}</p>
          <div className="s-actions">
            <Button disabled={busy} onClick={() => setConfirm(false)}>
              {t.t('common.cancel')}
            </Button>
            <Button disabled={busy} onClick={() => void reset()} tone="primary">
              {t.t('common.apply')}
            </Button>
          </div>
        </div>
      )}
      {failed && <div role="alert">{failed}</div>}
    </>
  )
}

export const Auxiliary = () => {
  const { t } = useServices()
  const [catalog] = useScopeCatalog()
  return (
    <Section title={t.t('settings.model.auxiliaryTitle')} description={t.t('settings.model.auxiliaryDesc')}>
      <AuxiliaryNotice />
      <Card>
        {TASKS.map(task => (
          <Pin key={task} task={task} catalog={catalog} />
        ))}
      </Card>
    </Section>
  )
}

export const Delegation = () => {
  const { t } = useServices()
  const [catalog] = useScopeCatalog()
  return (
    <Section title={t.t('settings.subpages.advancedDelegation')}>
      <Card>
        <Pin task={null} catalog={catalog} />
        {[
          'max_iterations',
          'max_concurrent_children',
          'max_spawn_depth',
          'child_timeout_seconds',
          'max_summary_chars',
        ].map(key => (
          <FieldRow key={key} field={{ kind: 'number', key: 'delegation.' + key }} />
        ))}
        {['inherit_mcp_toolsets', 'orchestrator_enabled', 'independent_completions'].map(key => (
          <FieldRow key={key} field={{ kind: 'switch', key: 'delegation.' + key }} />
        ))}
      </Card>
    </Section>
  )
}
