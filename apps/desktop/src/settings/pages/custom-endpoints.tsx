/**
 * Providers > Custom endpoints: OpenAI-compatible servers the agent can use, kept where main keeps
 * them, as `providers.<id>` entries in config.yaml (`name`, `base_url`, `model`, `api_mode`,
 * `models`, `context_length`, `discover_models`, and `key_env` naming the `.env` key that holds
 * the endpoint's API key, `HERMES_CUSTOM_<ID>_API_KEY`). "Use for new chats" makes it the default
 * model (`models.set_default`). Testing an endpoint needs the backend to reach it
 * (`endpoints.probe`, owed by the model lead); until a backend answers, Test stays disabled.
 */

import type { Json } from '@hermes/wire'
import { IconChevronDown, IconPlayerPlay, IconDeviceFloppy, IconTrash } from '@tabler/icons-react'
import { useEffect, useId, useState } from 'react'

import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import { NONE } from '../../core/store'
import { callOwed } from '../owed-verbs'
import { pick } from '../store'
import { useScopedConfig } from '../scope'

type Shell = 'portal' | 'classic'

const API_MODES = [
  ['', 'settings.customEndpoints.autoDetect'],
  ['chat_completions', null],
  ['codex_responses', null],
  ['anthropic_messages', null],
] as const

/** Main's own names for the three transports (not in the catalog). */
const MODE_NAMES: Readonly<Record<string, string>> = {
  chat_completions: 'Chat Completions',
  codex_responses: 'Responses API',
  anthropic_messages: 'Anthropic Messages',
}

/** Main's slug for an endpoint id (`_custom_endpoint_id`). */
export const endpointId = (raw: string): string =>
  raw
    .trim()
    .replace(/[^A-Za-z0-9_-]+/g, '-')
    .replace(/^[-_]+|[-_]+$/g, '')
    .toLowerCase() || 'custom'

/** Main's `.env` name for an endpoint's key (`custom_endpoint_key_env`). */
export const endpointKeyEnv = (id: string): string => {
  const slug = id
    .toUpperCase()
    .replace(/[^A-Z0-9]+/g, '_')
    .replace(/^_+|_+$/g, '')
  return slug === '' ? 'HERMES_CUSTOM_API_KEY' : `HERMES_CUSTOM_${slug}_API_KEY`
}

interface Endpoint {
  readonly id: string
  readonly name: string
  readonly baseUrl: string
  readonly model: string
  readonly hasKey: boolean
}

const text = (value: Json | undefined): string => (typeof value === 'string' ? value : '')

/** The `providers.<id>` entries that are endpoints (they carry a `base_url`). */
const endpointsOf = (values: Readonly<Record<string, Json>>): readonly Endpoint[] => {
  const providers = pick(values, 'providers')
  if (providers === null || typeof providers !== 'object' || Array.isArray(providers)) return []
  return Object.entries(providers).flatMap(([id, entry]): Endpoint[] => {
    if (entry === null || typeof entry !== 'object' || Array.isArray(entry)) return []
    const record = new Map(Object.entries(entry))
    const baseUrl = text(record.get('base_url'))
    if (baseUrl === '') return []
    return [
      {
        id,
        name: text(record.get('name')) || id,
        baseUrl,
        model: text(record.get('model')),
        hasKey: text(record.get('key_env')) !== '' || text(record.get('api_key')) !== '',
      },
    ]
  })
}

interface Form {
  readonly name: string
  readonly id: string
  readonly baseUrl: string
  readonly apiMode: string
  readonly model: string
  readonly context: string
  readonly apiKey: string
  readonly makeDefault: boolean
  readonly discover: boolean
}

const EMPTY: Form = {
  name: '',
  id: '',
  baseUrl: '',
  apiMode: '',
  model: '',
  context: '',
  apiKey: '',
  makeDefault: true,
  discover: true,
}

const Field = ({
  label,
  value,
  placeholder,
  onChange,
  secret = false,
}: {
  readonly label: string
  readonly value: string
  readonly placeholder: string
  readonly onChange: (next: string) => void
  readonly secret?: boolean
}) => {
  const id = useId()
  return (
    <div className="s-ce-field">
      <label htmlFor={id}>{label}</label>
      <input
        autoComplete="off"
        className="s-input"
        id={id}
        onChange={event => onChange(event.target.value)}
        placeholder={placeholder}
        spellCheck={false}
        type={secret ? 'password' : 'text'}
        value={value}
      />
    </div>
  )
}

const Check = ({
  label,
  checked,
  onChange,
}: {
  readonly label: string
  readonly checked: boolean
  readonly onChange: (next: boolean) => void
}) => (
  <label className="s-ce-check">
    <input checked={checked} onChange={event => onChange(event.target.checked)} type="checkbox" />
    <span>{label}</span>
  </label>
)

export const CustomEndpoints = ({ shell }: { readonly shell: Shell }) => {
  const services = useServices()
  const { t, settings, backends } = services
  const scope = useScopedConfig()
  const values = useStore(settings.config(scope).state, state => state.value?.values ?? NONE_VALUES)
  const endpoints = endpointsOf(values)
  const [form, setForm] = useState<Form>(EMPTY)
  const [showOptions, setShowOptions] = useState(false)
  const [status, setStatus] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [discovered, setDiscovered] = useState<readonly string[]>(NONE)
  const [canProbe, setCanProbe] = useState(false)
  const modelsId = useId()
  const modelsLabel = useId()
  const optionsButton = useId()
  useEffect(() => {
    let live = true
    void backends
      .owed(scope)
      .then(call => call('endpoints.probe', {}))
      .then(reply => live && setCanProbe(reply.kind !== 'missing'))
    return () => {
      live = false
    }
  }, [backends, scope])
  const set = <K extends keyof Form>(key: K, value: Form[K]): void =>
    setForm(current => ({ ...current, [key]: value }))
  const id = form.id.trim() === '' ? endpointId(form.name) : endpointId(form.id)
  const ready = form.name.trim() !== '' && form.baseUrl.trim() !== '' && form.model.trim() !== ''
  const save = async (): Promise<void> => {
    if (!ready || saving) return
    setSaving(true)
    setStatus(null)
    const model = form.model.trim()
    const context = Number.parseInt(form.context, 10)
    const keyEnv = endpointKeyEnv(id)
    const entry: Record<string, Json> = {
      name: form.name.trim(),
      base_url: form.baseUrl.trim().replace(/\/+$/, ''),
      model,
      discover_models: form.discover,
      models: Object.fromEntries([...new Set([...discovered, model])].map(name => [name, {}])),
      ...(form.apiMode === '' ? {} : { api_mode: form.apiMode }),
      ...(Number.isFinite(context) && context > 0 ? { context_length: context } : {}),
      ...(form.apiKey.trim() === '' ? {} : { key_env: keyEnv }),
    }
    try {
      const client = await backends.client(scope)
      if (form.apiKey.trim() !== '')
        await client.call('secrets.set', { name: keyEnv, value: form.apiKey.trim() })
      await client.call('config.set', { changes: { [`providers.${id}`]: entry } })
      if (form.makeDefault) await client.call('models.set_default', { choice: { provider: id, model } })
      await Promise.all([settings.config(scope).load(scope), services.models.load(backends.home())])
      setForm(EMPTY)
      setDiscovered(NONE)
      setStatus(t.t('settings.customEndpoints.endpointSaved'))
    } catch (error) {
      setStatus(
        `${t.t('settings.customEndpoints.saveFailed')}: ${error instanceof Error ? error.message : String(error)}`,
      )
    } finally {
      setSaving(false)
    }
  }
  const test = async (): Promise<void> => {
    setStatus(null)
    const reply = await callOwed(backends, {
      verb: 'endpoints.probe',
      profile: scope,
      params: { base_url: form.baseUrl.trim(), api_key: form.apiKey.trim(), api_mode: form.apiMode },
    })
    if (reply.kind !== 'answered') {
      setStatus(t.t('settings.customEndpoints.endpointValidationFailed'))
      return
    }
    const models = reply.value.models
    setDiscovered(models)
    if (form.model === '' && models[0] !== undefined) set('model', models[0])
    setStatus(
      t.t('settings.customEndpoints.endpointReachableModels', {
        reachable: t.t('settings.customEndpoints.endpointReachable'),
        count: models.length,
      }),
    )
  }
  const remove = async (endpoint: Endpoint): Promise<void> => {
    const client = await backends.client(scope)
    await client.call('config.set', { changes: { [`providers.${endpoint.id}`]: null } })
    await settings.config(scope).load(scope)
  }
  const use = async (endpoint: Endpoint): Promise<void> => {
    const client = await backends.client(scope)
    await client.call('models.set_default', { choice: { provider: endpoint.id, model: endpoint.model } })
    await services.models.load(backends.home())
  }
  const current = useStore(services.models.state, state => state.value?.current ?? null)
  const portal = shell === 'portal'
  const Heading = portal ? 'h3' : 'span'
  const options = [...new Set([...discovered, form.model].filter(item => item !== ''))]
  return (
    <div className="s-ce">
      <section className="s-ce-list">
        {portal && <h3>{t.t('settings.customEndpoints.title')}</h3>}
        <div className="s-ce-summary">
          <span className="s-ce-count">{endpoints.length}</span>{' '}
          {endpoints.length === 0 && (
            <>
              <span className="s-ce-empty-title">{t.t('settings.customEndpoints.emptyTitle')}</span>{' '}
              <span className="s-ce-empty-text">{t.t('settings.customEndpoints.emptyDescription')}</span>
            </>
          )}
        </div>
        {endpoints.map(endpoint => (
          <div className="s-ce-row" key={endpoint.id}>
            <span className="s-ce-row-copy">
              <span className="s-ce-row-name">{endpoint.name}</span>{' '}
              <span className="s-ce-row-url">{endpoint.baseUrl}</span>
              {endpoint.hasKey && (
                <span className="s-ce-row-key">{t.t('settings.customEndpoints.apiKeySet')}</span>
              )}
            </span>
            {current?.provider === endpoint.id ? (
              <span className="s-pill">{t.t('settings.customEndpoints.active')}</span>
            ) : (
              <button className="s-button" onClick={() => void use(endpoint)} type="button">
                {t.t('settings.customEndpoints.use')}
              </button>
            )}
            <button
              aria-label={t.t('settings.customEndpoints.deleteEndpoint')}
              className="s-icon-button"
              onClick={() => void remove(endpoint)}
              type="button"
            >
              <IconTrash size={14} />
            </button>
          </div>
        ))}
      </section>
      {!portal && <IconChevronDown className="s-ce-divider" size={14} />}
      <section className="s-ce-form">
        <Heading className="s-ce-title">{t.t('settings.customEndpoints.addTitle')}</Heading>{' '}
        <Field
          label={t.t('settings.customEndpoints.fields.name')}
          onChange={value => set('name', value)}
          placeholder={t.t('settings.customEndpoints.namePlaceholder')}
          value={form.name}
        />
        <Field
          label={t.t('settings.customEndpoints.fields.providerId')}
          onChange={value => set('id', value)}
          placeholder={form.name.trim() === '' ? 'axet-proxy' : endpointId(form.name)}
          value={form.id}
        />
        <Field
          label={t.t('settings.customEndpoints.fields.endpointUrl')}
          onChange={value => set('baseUrl', value)}
          placeholder="http://127.0.0.1:8081/v1"
          value={form.baseUrl}
        />
        <div aria-label={t.t('settings.customEndpoints.apiMode')} className="s-ce-modes" role="group">
          <span>{t.t('settings.customEndpoints.apiMode')}</span>
          {API_MODES.map(([mode, key]) => (
            <button
              aria-pressed={form.apiMode === mode}
              className="s-segment"
              key={mode}
              onClick={() => set('apiMode', mode)}
              type="button"
            >
              {key === null ? MODE_NAMES[mode] : t.t(key)}
            </button>
          ))}
        </div>
        <div className="s-ce-field">
          <label htmlFor={modelsId} id={modelsLabel}>
            {t.t('settings.customEndpoints.fields.defaultModel')}
          </label>
          <div className="s-ce-combo">
            <input
              aria-autocomplete="list"
              aria-expanded={showOptions}
              aria-labelledby={`${modelsLabel} ${optionsButton}`}
              autoComplete="off"
              className="s-input"
              id={modelsId}
              onChange={event => set('model', event.target.value)}
              role="combobox"
              spellCheck={false}
              type="text"
              value={form.model}
            />
            <button
              aria-label={t.t('settings.config.showOptions')}
              className="s-icon-button"
              id={optionsButton}
              onClick={() => setShowOptions(open => !open)}
              type="button"
            >
              <IconChevronDown aria-hidden size={14} />
            </button>
          </div>
          {showOptions && (
            <div className="s-ce-options" role="listbox">
              {options.map(option => (
                <div
                  aria-selected={option === form.model}
                  key={option}
                  onClick={() => {
                    set('model', option)
                    setShowOptions(false)
                  }}
                  role="option"
                >
                  {option}
                </div>
              ))}
            </div>
          )}
        </div>
        <Field
          label={t.t('settings.customEndpoints.fields.context')}
          onChange={value => set('context', value)}
          placeholder={t.t('settings.customEndpoints.contextPlaceholder')}
          value={form.context}
        />
        <Field
          label={t.t('settings.customEndpoints.fields.apiKey')}
          onChange={value => set('apiKey', value)}
          placeholder={t.t('settings.customEndpoints.fields.apiKeyPlaceholder')}
          secret
          value={form.apiKey}
        />
        <Check
          checked={form.makeDefault}
          label={t.t('settings.customEndpoints.fields.useNewChats')}
          onChange={value => set('makeDefault', value)}
        />
        <Check
          checked={form.discover}
          label={t.t('settings.customEndpoints.fields.discoverModels')}
          onChange={value => set('discover', value)}
        />
        <div className="s-ce-actions">
          <button
            className="s-button"
            disabled={!canProbe || form.baseUrl.trim() === ''}
            onClick={() => void test()}
            type="button"
          >
            {portal ? null : <IconPlayerPlay size={14} />}
            {t.t('settings.customEndpoints.test')}
          </button>
          <button
            className="s-button"
            data-tone="primary"
            disabled={!ready || saving}
            onClick={() => void save()}
            type="button"
          >
            {portal ? null : <IconDeviceFloppy size={14} />}
            {t.t('settings.customEndpoints.save')}
          </button>
        </div>
        {status !== null && (
          <p className="s-ce-status" role="status">
            {status}
          </p>
        )}
      </section>
    </div>
  )
}

const NONE_VALUES: Readonly<Record<string, Json>> = {}
