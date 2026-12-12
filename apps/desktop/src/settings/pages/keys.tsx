/**
 * Tools & Keys: the keys tools read from the agent's `.env`. Which keys exist and how each is
 * entered is main's catalog (data below); whether one is set comes from `secrets.list`, and a
 * value typed here goes to `secrets.set` on blur. A value is never shown: a set key shows the
 * last four characters the server hands out, and an empty field leaves the key as it is.
 */

import type { SecretEntry } from '@hermes/wire'
import { IconChevronDown, IconTrash } from '@tabler/icons-react'
import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'

import { useServices } from '../../app/services'
import { ConfirmDialog } from '../../menus/dialogs'
import { Card, Section } from '../blocks'
import providerKeys from '../provider-keys.json' with { type: 'json' }
import { AppliesTo, useScopedConfig } from '../scope'
import { PortalTabs } from '../portal/portal-tabs'
import { tabDef } from '../catalog'
import type { PageViewProps } from './views'

/** Main's tool keys (`OPTIONAL_ENV_VARS`, category `tool`); `true` marks a secret. */
const TOOL_KEYS: readonly (readonly [string, boolean])[] = [
  ['BRAVE_SEARCH_API_KEY', true],
  ['BROWSERBASE_API_KEY', true],
  ['BROWSERBASE_PROJECT_ID', false],
  ['BROWSER_USE_API_KEY', true],
  ['CONNECTOR_GATEWAY_URL', false],
  ['ELEVENLABS_API_KEY', true],
  ['EXA_API_KEY', true],
  ['FAL_KEY', true],
  ['FIRECRAWL_API_KEY', true],
  ['FIRECRAWL_API_URL', false],
  ['FIRECRAWL_BROWSER_TTL', false],
  ['FIRECRAWL_GATEWAY_URL', false],
  ['GITHUB_TOKEN', true],
  ['HINDSIGHT_API_KEY', true],
  ['HINDSIGHT_API_URL', false],
  ['HONCHO_API_KEY', true],
  ['HONCHO_BASE_URL', false],
  ['KEENABLE_API_KEY', true],
  ['KREA_API_KEY', true],
  ['MEM0_API_KEY', true],
  ['MISTRAL_API_KEY', true],
  ['OPENVIKING_API_KEY', true],
  ['OPENVIKING_ENDPOINT', false],
  ['PARALLEL_API_KEY', true],
  ['PERPLEXITY_API_KEY', true],
  ['PORCUPINE_ACCESS_KEY', true],
  ['SEARXNG_URL', false],
  ['SUPERMEMORY_API_KEY', true],
  ['TAVILY_API_KEY', true],
  ['TOOL_GATEWAY_DOMAIN', false],
  ['TOOL_GATEWAY_SCHEME', false],
  ['TOOL_GATEWAY_URL', false],
  ['TOOL_GATEWAY_USER_TOKEN', true],
  ['VOICE_TOOLS_OPENAI_KEY', true],
]

/** Main's `setting` category: values the agent reads from the environment. */
const SETTING_KEYS: readonly (readonly [string, boolean])[] = [
  ['HERMES_EPHEMERAL_SYSTEM_PROMPT', false],
  ['HERMES_PREFILL_MESSAGES_FILE', false],
  ['RAFT_PROFILE', false],
  ['SUDO_PASSWORD', true],
]

/** `BRAVE_SEARCH_API_KEY` -> `BRAVE SEARCH`, as main names a key. */
export const keyLabel = (name: string): string =>
  name.replace(/(_API_KEY|_TOKEN|_KEY)$/, '').replaceAll('_', ' ')

const KNOWN = new Set([
  ...[...TOOL_KEYS, ...SETTING_KEYS].map(([name]) => name),
  ...providerKeys.map(row => row.key),
  ...providerKeys.flatMap(row => row.advanced.map(child => child.key)),
])

export type SaveSecret = (name: string, value: string | null) => Promise<void>

/** Read the profile that owns the form. Even a delayed blur saves to that same profile. */
export const useSecrets = (): [ReadonlyMap<string, SecretEntry>, SaveSecret, ReactNode] => {
  const { backends, models, t } = useServices()
  const profile = useScopedConfig()
  const [secrets, setSecrets] = useState<ReadonlyMap<string, SecretEntry>>(new Map())
  const [state, setState] = useState<'loading' | 'failed' | 'ready'>('loading')
  const [refresh, setRefresh] = useState(0)
  useEffect(() => {
    let live = true
    setState('loading')
    void backends
      .client(profile)
      .then(client => client.call('secrets.list'))
      .then(
        result => {
          if (!live) return
          setSecrets(new Map(result.secrets.map(entry => [entry.name, entry])))
          return setState('ready')
        },
        () => live && setState('failed'),
      )
    return () => {
      live = false
    }
  }, [backends, profile, refresh])
  const save = useCallback<SaveSecret>(
    async (name, value) => {
      const client = await backends.client(profile)
      const entry = await client.call('secrets.set', { name, value })
      setSecrets(current => new Map(current).set(entry.name, entry))
      if (profile === backends.home()) void models.load(profile)
      if (value === null && entry.present)
        throw new Error('Removed from .env. The gateway still inherits this variable from its environment.')
    },
    [backends, models, profile],
  )
  const status =
    state === 'failed' ? (
      <p role="alert">
        {t.t('settings.keys.failedLoad')}{' '}
        <button className="s-text-button" onClick={() => setRefresh(value => value + 1)} type="button">
          {t.t('common.retry')}
        </button>
      </p>
    ) : state === 'loading' ? (
      <p role="status">{t.t('settings.keys.loading')}</p>
    ) : null
  return [secrets, save, status]
}

/**
 * One credential: its name and a field that saves what is typed (on Enter or when it loses focus).
 * The row opens to show what the key is for (`details`), as main's credential cards do.
 */
export const KeyRow = ({
  name,
  label = keyLabel(name),
  secret,
  entry,
  onSave,
  shell,
  placeholder,
  details,
}: {
  readonly name: string
  readonly label?: string
  readonly secret: boolean
  readonly entry: SecretEntry | undefined
  readonly onSave: (value: string | null) => Promise<void>
  readonly shell: 'portal' | 'classic'
  readonly placeholder?: string
  readonly details?: ReactNode
}) => {
  const { t } = useServices()
  const [draft, setDraft] = useState('')
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState<string | null>(null)
  const [confirm, setConfirm] = useState(false)
  const saving = useRef(false)
  const shown =
    entry?.present === true
      ? `••••${entry.hint}`
      : (placeholder ??
        (name.endsWith('URL')
          ? 'https://…'
          : secret
            ? t.t('settings.credentials.pasteLabelKey', { label })
            : t.t('settings.credentials.optional')))
  const save = async (value: string | null): Promise<void> => {
    if (saving.current || value === '') return
    saving.current = true
    setBusy(true)
    setFailure(null)
    try {
      await onSave(value)
      setDraft('')
    } catch (error) {
      setFailure(error instanceof Error ? error.message : t.t('settings.credentials.couldNotSave'))
    } finally {
      saving.current = false
      setBusy(false)
    }
  }
  const expandable = details !== undefined
  return (
    <div
      aria-expanded={expandable ? open : undefined}
      className="s-key-row"
      data-expanded={open || undefined}
      onClick={() => expandable && setOpen(value => !value)}
      onKeyDown={event => {
        if (event.target !== event.currentTarget || !expandable) return
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault()
          setOpen(value => !value)
        }
      }}
      role="button"
      tabIndex={expandable ? 0 : -1}
    >
      <div className="s-key-name">
        <span className="s-key-dot" data-set={entry?.present === true} />
        <span className="s-key-label">{label}</span>
        {shell === 'classic' && <IconChevronDown className="s-key-more" size={14} />}
      </div>
      <div className="s-key-field" onClick={event => event.stopPropagation()}>
        <input
          autoComplete="off"
          className="s-input s-key-input"
          data-secret={secret}
          aria-label={name}
          aria-invalid={failure !== null}
          disabled={busy}
          onBlur={() => void save(draft.trim())}
          onChange={event => {
            setDraft(event.target.value)
            setFailure(null)
          }}
          onKeyDown={event => {
            if (event.key === 'Enter') event.currentTarget.blur()
            if (event.key === 'Escape') {
              setDraft('')
              setFailure(null)
            }
          }}
          placeholder={shown}
          spellCheck={false}
          type={secret ? 'password' : 'text'}
          value={draft}
        />
        {entry?.present && !draft && (
          <button
            aria-label={t.t('settings.credentials.remove') + ' ' + name}
            className="s-icon-button s-key-remove"
            disabled={busy}
            onClick={() => setConfirm(true)}
            type="button"
          >
            <IconTrash size={14} />
          </button>
        )}
        {confirm && (
          <ConfirmDialog
            busyLabel={t.t('settings.credentials.saving')}
            confirmLabel={t.t('settings.credentials.remove')}
            description={name}
            failedLabel={t.t('settings.credentials.couldNotSave')}
            onConfirm={() => save(null)}
            onOpenChange={setConfirm}
            open
            title={t.t('settings.credentials.remove') + ' ' + label + '?'}
          />
        )}
      </div>
      {failure !== null && (
        <p className="s-key-error" role="alert">
          {failure}
        </p>
      )}
      {open && expandable && (
        <div className="s-key-details" onClick={event => event.stopPropagation()}>
          {details}
        </div>
      )}
    </div>
  )
}

const AddKey = ({
  secrets,
  save,
}: {
  readonly secrets: ReadonlyMap<string, SecretEntry>
  readonly save: SaveSecret
}) => {
  const { t } = useServices()
  const [name, setName] = useState('')
  const [value, setValue] = useState('')
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState<string | null>(null)
  const key = name.trim()
  const conflict = !key
    ? null
    : !/^[a-zA-Z_][a-zA-Z0-9_]*$/.test(key)
      ? t.t('settings.keys.invalidKeyName')
      : KNOWN.has(key) || secrets.get(key)?.present
        ? t.t('settings.keys.customKeyExists')
        : null
  const disabled = !!conflict || !key || !value.trim() || busy
  const submit = async (): Promise<void> => {
    if (disabled) return
    setBusy(true)
    setFailed(null)
    try {
      await save(key, value.trim())
      setName('')
      setValue('')
    } catch (error) {
      setFailed(error instanceof Error ? error.message : t.t('settings.credentials.couldNotSave'))
    } finally {
      setBusy(false)
    }
  }
  return (
    <Section title={t.t('settings.keys.addCustomKey')} description={t.t('settings.keys.customHint')}>
      <form
        className="s-key-add"
        onSubmit={event => {
          event.preventDefault()
          void submit()
        }}
      >
        <input
          aria-label={t.t('settings.keys.customKeyName')}
          autoComplete="off"
          className="s-input"
          disabled={busy}
          onChange={event => {
            setName(event.target.value)
            setFailed(null)
          }}
          placeholder={t.t('settings.keys.customKeyNamePlaceholder')}
          spellCheck={false}
          value={name}
        />
        <input
          aria-label={t.t('settings.credentials.pasteKey')}
          autoComplete="off"
          className="s-input"
          disabled={busy}
          onChange={event => {
            setValue(event.target.value)
            setFailed(null)
          }}
          placeholder={t.t('settings.credentials.pasteKey')}
          type="password"
          value={value}
        />
        <button className="s-button" data-tone="primary" disabled={disabled} type="submit">
          {t.t(busy ? 'settings.credentials.saving' : 'settings.keys.add')}
        </button>
        {(conflict || failed) && (
          <p className="s-key-error" role="alert">
            {conflict || failed}
          </p>
        )}
      </form>
    </Section>
  )
}

const KeyList = ({ page, shell }: PageViewProps) => {
  const { t } = useServices()
  const [secrets, save, status] = useSecrets()
  if (status !== null) return status
  const custom = page === 'custom'
  const rows = custom
    ? [...secrets.values()]
        .filter(entry => entry.present && !KNOWN.has(entry.name))
        .map(entry => [entry.name, true] as const)
    : page === 'settings'
      ? SETTING_KEYS
      : TOOL_KEYS
  const sorted = rows.toSorted(([a], [b]) => keyLabel(a).localeCompare(keyLabel(b)))
  const list = sorted.length ? (
    sorted.map(([name, secret]) => (
      <KeyRow
        entry={secrets.get(name)}
        key={name}
        label={custom ? name : keyLabel(name)}
        name={name}
        onSave={value => save(name, value)}
        secret={secret}
        shell={shell}
      />
    ))
  ) : (
    <p className="s-empty-row">{t.t('settings.keys.empty')}</p>
  )
  return (
    <>
      {shell === 'portal' ? <Card>{list}</Card> : <div className="s-key-list">{list}</div>}
      {custom && <AddKey save={save} secrets={secrets} />}
    </>
  )
}

export const KeysPage = ({ page, shell }: PageViewProps) => {
  const { t } = useServices()
  const profile = useScopedConfig()
  if (shell === 'classic')
    return (
      <>
        <AppliesTo />
        <KeyList key={profile} page={page} shell={shell} />
      </>
    )
  return (
    <>
      <AppliesTo />
      <PortalTabs def={tabDef('keys')} page={page} title={t.t('settings.nav.apiKeys')} />
      <KeyList key={profile} page={page} shell={shell} />
    </>
  )
}
