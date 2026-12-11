/**
 * Tools & Keys: the keys tools read from the agent's `.env`. Which keys exist and how each is
 * entered is main's catalog (data below); whether one is set comes from `secrets.list`, and a
 * value typed here goes to `secrets.set` on blur. A value is never shown: a set key shows the
 * last four characters the server hands out, and an empty field leaves the key as it is.
 */

import type { SecretEntry } from '@hermes/wire'
import { IconChevronDown } from '@tabler/icons-react'
import { useCallback, useEffect, useState, type ReactNode } from 'react'

import { useServices } from '../../app/services'
import { Card } from '../blocks'
import { useScopedConfig } from '../scope'
import { AppliesTo } from '../scope'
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

/** The scope's credentials (`secrets.list`) and a writer that keeps the list current. */
export const useSecrets = (): [ReadonlyMap<string, SecretEntry>, (name: string, value: string) => void] => {
  const { backends, settings } = useServices()
  const profile = useScopedConfig()
  const [secrets, setSecrets] = useState<ReadonlyMap<string, SecretEntry>>(new Map())
  useEffect(() => {
    let live = true
    void backends
      .client(profile)
      .then(client => client.call('secrets.list'))
      .then(
        result => live && setSecrets(new Map(result.secrets.map(entry => [entry.name, entry]))),
        () => undefined,
      )
    return () => {
      live = false
    }
  }, [backends, profile])
  const set = useCallback(
    (name: string, value: string) => {
      void backends
        .client(settings.scope.get())
        .then(client => client.call('secrets.set', { name, value }))
        .then(
          entry => setSecrets(current => new Map(current).set(entry.name, entry)),
          () => undefined,
        )
    },
    [backends, settings],
  )
  return [secrets, set]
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
  readonly onSave: (value: string) => void
  readonly shell: 'portal' | 'classic'
  readonly placeholder?: string
  readonly details?: ReactNode
}) => {
  const { t } = useServices()
  const [draft, setDraft] = useState('')
  const [open, setOpen] = useState(false)
  const shown =
    entry?.present === true
      ? `••••${entry.hint}`
      : (placeholder ??
        (name.endsWith('URL')
          ? 'https://…'
          : secret
            ? t.t('settings.credentials.pasteLabelKey', { label })
            : t.t('settings.credentials.optional')))
  const save = (): void => {
    if (draft.trim() === '') return
    onSave(draft.trim())
    setDraft('')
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
          onBlur={save}
          onChange={event => setDraft(event.target.value)}
          onKeyDown={event => event.key === 'Enter' && save()}
          placeholder={shown}
          spellCheck={false}
          type={secret ? 'password' : 'text'}
          value={draft}
        />
      </div>
      {open && expandable && (
        <div className="s-key-details" onClick={event => event.stopPropagation()}>
          {details}
        </div>
      )}
    </div>
  )
}

const KeyList = ({ page, shell }: PageViewProps) => {
  const [secrets, save] = useSecrets()
  const known = new Set([...TOOL_KEYS, ...SETTING_KEYS].map(([name]) => name))
  const rows =
    page === 'settings'
      ? SETTING_KEYS
      : page === 'custom'
        ? [...secrets.keys()].filter(name => !known.has(name)).map(name => [name, true] as const)
        : TOOL_KEYS
  const sorted = rows.toSorted(([a], [b]) => (keyLabel(a) < keyLabel(b) ? -1 : 1))
  const list = sorted.map(([name, secret]) => (
    <KeyRow
      entry={secrets.get(name)}
      key={name}
      name={name}
      onSave={value => save(name, value)}
      secret={secret}
      shell={shell}
    />
  ))
  return shell === 'portal' ? <Card>{list}</Card> : <div className="s-key-list">{list}</div>
}

export const KeysPage = ({ page, shell }: PageViewProps) => {
  const { t } = useServices()
  if (shell === 'classic')
    return (
      <>
        <AppliesTo />
        <KeyList page={page} shell={shell} />
      </>
    )
  return (
    <>
      <AppliesTo />
      <PortalTabs def={tabDef('keys')} page={page} title={t.t('settings.nav.apiKeys')} />
      <KeyList page={page} shell={shell} />
    </>
  )
}
