/**
 * Providers > Custom endpoints: OpenAI-compatible servers the agent can use, kept where main keeps
 * them, as `providers.<id>` entries in config.yaml (`name`, `base_url`, `model`, `api_mode`,
 * `models`, `context_length`, `discover_models`, and `key_env` naming the `.env` key that holds
 * the endpoint's API key, `HERMES_CUSTOM_<ID>_API_KEY`). "Use for new chats" makes it the default
 * model. The probe returns the base URL that actually served the model list.
 */

import type { CustomEndpoint, EndpointList } from '@hermes/wire'
import { IconChevronDown, IconPlayerPlay, IconDeviceFloppy, IconTrash, IconPencil } from '@tabler/icons-react'
import { useEffect, useId, useRef, useState } from 'react'

import { useServices } from '../../app/services'
import { ConfirmDialog } from '../../menus/dialogs'
import { NONE } from '../../core/store'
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

interface Form {
  readonly name: string
  readonly id: string
  readonly baseUrl: string
  readonly apiMode: (typeof API_MODES)[number][0]
  readonly model: string
  readonly context: string
  readonly apiKey: string
  readonly clearKey: boolean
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
  clearKey: false,
  makeDefault: true,
  discover: true,
}

const Field = ({
  label,
  value,
  placeholder,
  onChange,
  secret = false,
  disabled = false,
}: {
  readonly label: string
  readonly value: string
  readonly placeholder: string
  readonly onChange: (next: string) => void
  readonly secret?: boolean
  readonly disabled?: boolean
}) => {
  const id = useId()
  return (
    <div className="s-ce-field">
      <label htmlFor={id}>{label}</label>
      <input
        autoComplete="off"
        className="s-input"
        id={id}
        disabled={disabled}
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

  const [list, setList] = useState<EndpointList | null>(null)
  const [editing, setEditing] = useState<CustomEndpoint | null>(null)
  const [deleting, setDeleting] = useState<CustomEndpoint | null>(null)
  const [refresh, setRefresh] = useState(0)
  const [error, setError] = useState<string | null>(null)
  const endpoints = list?.endpoints ?? []
  useEffect(() => {
    let active = true
    void backends
      .client(scope)
      .then(client => client.call('endpoints.list'))
      .then(
        result => {
          if (!active) return
          setError(null)
          return setList(result)
        },
        failure => active && setError(String(failure)),
      )
    return () => {
      active = false
    }
  }, [backends, scope, refresh])
  const [form, setForm] = useState<Form>(EMPTY)
  const [showOptions, setShowOptions] = useState(false)
  const [status, setStatus] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [discovered, setDiscovered] = useState<readonly string[]>(NONE)
  const [probing, setProbing] = useState(false)
  const probeId = useRef(0)
  const modelsId = useId()
  const modelsLabel = useId()
  const optionsButton = useId()
  const set = <K extends keyof Form>(key: K, value: Form[K]): void => {
    if (key === 'baseUrl' || key === 'apiKey' || key === 'apiMode') {
      probeId.current += 1
      setProbing(false)
      setDiscovered(NONE)
      setStatus(null)
    }
    setForm(current => ({ ...current, [key]: value }))
  }

  const edit = (endpoint: CustomEndpoint | null): void => {
    probeId.current += 1
    setProbing(false)
    setEditing(endpoint)
    setDiscovered(endpoint?.models ?? NONE)
    setStatus(null)
    setShowOptions(false)
    setForm(
      endpoint
        ? {
            id: endpoint.id,
            name: endpoint.name,
            baseUrl: endpoint.base_url,
            apiMode: API_MODES.find(([mode]) => mode === endpoint.api_mode)?.[0] ?? '',
            model: endpoint.model,
            context: endpoint.context_length ? String(endpoint.context_length) : '',
            apiKey: '',
            clearKey: false,
            discover: endpoint.discover_models,
            makeDefault: endpoint.active,
          }
        : EMPTY,
    )
  }
  const ready =
    list !== null && form.name.trim() !== '' && form.baseUrl.trim() !== '' && form.model.trim() !== ''
  const change = async (run: (revision: string) => Promise<EndpointList>): Promise<void> => {
    if (saving || !list) return
    setSaving(true)
    setError(null)
    try {
      const updated = await run(list.revision)
      setList(updated)
      edit(null)
      setStatus(t.t('settings.customEndpoints.endpointSaved'))
      // The response already carries the new list and revision. Refresh
      // cached consumers independently so a slow model listing can't
      // leave the newly displayed endpoint disabled.
      void settings.config(scope).load(scope)
      if (scope === backends.home()) void services.models.load(scope)
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : String(failure))
    } finally {
      setSaving(false)
    }
  }
  const save = (): void => {
    if (!ready) return
    const context = form.context.trim() === '' ? null : Number(form.context)
    if (context !== null && (!Number.isSafeInteger(context) || context <= 0)) {
      setStatus('Context must be a positive integer.')
      return
    }
    void change(async revision => {
      const client = await backends.client(scope)
      return client.call('endpoints.save', {
        revision,
        id: editing?.id ?? endpointId(form.id.trim() || form.name),
        name: form.name.trim(),
        editing: editing !== null,
        base_url: form.baseUrl.trim(),
        model: form.model.trim(),
        models: discovered,
        api_mode: form.apiMode,
        ...(form.context.trim() === String(editing?.context_length ?? '')
          ? {}
          : { context_length: context ?? 0 }),
        api_key: form.clearKey ? '' : form.apiKey.trim() || null,
        discover_models: form.discover,
        make_default: form.makeDefault,
      })
    })
  }
  const test = async (): Promise<void> => {
    setStatus(null)
    const request = ++probeId.current
    setProbing(true)
    try {
      const client = await backends.client(scope)
      const reply = await client.call('endpoints.probe', {
        base_url: form.baseUrl.trim(),
        api_key: form.apiKey.trim(),
        api_mode: form.apiMode,
        model: form.model.trim(),
      })
      if (request !== probeId.current) return
      setDiscovered(reply.models)
      setForm(current => ({
        ...current,
        baseUrl: reply.base_url,
        model: current.model || reply.models[0] || '',
      }))
      setStatus(
        t.t('settings.customEndpoints.endpointReachableModels', {
          reachable: t.t('settings.customEndpoints.endpointReachable'),
          count: reply.models.length,
        }),
      )
    } catch (failure) {
      if (request === probeId.current)
        setStatus(
          failure instanceof Error
            ? failure.message
            : t.t('settings.customEndpoints.endpointValidationFailed'),
        )
    } finally {
      if (request === probeId.current) setProbing(false)
    }
  }

  const act = (method: 'endpoints.activate' | 'endpoints.remove', id: string): Promise<void> =>
    change(async revision => (await backends.client(scope)).call(method, { revision, id }))
  const portal = shell === 'portal'
  const Heading = portal ? 'h3' : 'span'
  const options = [...new Set([...discovered, form.model].filter(item => item !== ''))]
  return (
    <div className="s-ce">
      <section className="s-ce-list">
        {portal && <h3>{t.t('settings.customEndpoints.title')}</h3>}
        {error !== null && (
          <p className="s-ce-status" role="alert">
            {error}{' '}
            <button
              type="button"
              className="s-text-button"
              onClick={() => {
                // Refresh invalidates the draft too. It was based on the old revision.
                edit(null)
                setList(null)
                setRefresh(value => value + 1)
              }}
            >
              {t.t('common.retry')}
            </button>
          </p>
        )}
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
              <span className="s-ce-row-url">{endpoint.base_url}</span>
              {endpoint.has_key && (
                <span className="s-ce-row-key">{t.t('settings.customEndpoints.apiKeySet')}</span>
              )}
            </span>
            {endpoint.active ? (
              <span className="s-pill">{t.t('settings.customEndpoints.active')}</span>
            ) : (
              <button
                className="s-button"
                disabled={saving || !endpoint.model}
                onClick={() => void act('endpoints.activate', endpoint.id)}
                type="button"
              >
                {t.t('settings.customEndpoints.use')}
              </button>
            )}
            <button
              aria-label={t.t('settings.customEndpoints.editTitle')}
              className="s-icon-button"
              disabled={saving}
              onClick={() => edit(endpoint)}
              type="button"
            >
              <IconPencil size={14} />
            </button>
            <button
              disabled={saving}
              aria-label={t.t('settings.customEndpoints.deleteEndpoint')}
              className="s-icon-button"
              onClick={() => setDeleting(endpoint)}
              type="button"
            >
              <IconTrash size={14} />
            </button>
          </div>
        ))}
      </section>
      {deleting && (
        <ConfirmDialog
          busyLabel={t.t('common.remove')}
          confirmLabel={t.t('common.remove')}
          description={deleting.base_url}
          failedLabel={t.t('settings.customEndpoints.deleteFailed')}
          onConfirm={() => act('endpoints.remove', deleting.id)}
          onOpenChange={open => !open && setDeleting(null)}
          open
          title={t.t('settings.customEndpoints.deleteConfirm', { name: deleting.name })}
        />
      )}
      {!portal && <IconChevronDown className="s-ce-divider" size={14} />}
      <section className="s-ce-form">
        <Heading className="s-ce-title">
          {t.t(editing ? 'settings.customEndpoints.editTitle' : 'settings.customEndpoints.addTitle')}
        </Heading>
        {editing && (
          <button className="s-text-button" disabled={saving} type="button" onClick={() => edit(null)}>
            {t.t('settings.customEndpoints.newEndpoint')}
          </button>
        )}{' '}
        <Field
          label={t.t('settings.customEndpoints.fields.name')}
          onChange={value => set('name', value)}
          placeholder={t.t('settings.customEndpoints.namePlaceholder')}
          value={form.name}
        />
        <Field
          disabled={editing !== null}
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
          disabled={form.clearKey}
          placeholder={t.t(
            editing?.has_key
              ? 'settings.customEndpoints.fields.apiKeyNewPlaceholder'
              : 'settings.customEndpoints.fields.apiKeyPlaceholder',
          )}
          secret
          value={form.apiKey}
        />
        {editing?.has_key && (
          <Check
            checked={form.clearKey}
            label={t.t('settings.envActions.clear') + ' ' + t.t('settings.customEndpoints.fields.apiKey')}
            onChange={value => {
              set('clearKey', value)
              set('apiKey', '')
            }}
          />
        )}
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
            disabled={probing || saving || form.baseUrl.trim() === ''}
            onClick={() => void test()}
            type="button"
          >
            {portal ? null : <IconPlayerPlay size={14} />}
            {t.t('settings.customEndpoints.test')}
          </button>
          <button
            className="s-button"
            data-tone="primary"
            disabled={!ready || saving || probing}
            onClick={save}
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
