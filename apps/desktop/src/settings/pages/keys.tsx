/**
 * Tools & Keys: the keys tools read from the agent's `.env`. Which keys exist and how each is
 * entered is main's catalog (data below); whether one is set comes from `secrets.list`, and a
 * value typed here goes to `secrets.set` on blur. A value is never shown: a set key shows the
 * last four characters the server hands out, and an empty field leaves the key as it is.
 */

import type { SecretEntry } from '@hermes/wire'
import { IconChevronDown } from '@tabler/icons-react'
import { useCallback, useEffect, useState } from 'react'

import { useServices } from '../../app/services'
import { Card } from '../blocks'
import { useScopedConfig } from '../scope'
import { AppliesTo } from '../scope'
import { PortalTabs } from '../portal/portal-pages'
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

const useSecrets = (): [ReadonlyMap<string, SecretEntry>, (name: string, value: string) => void] => {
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

const KeyRow = ({
  name,
  secret,
  entry,
  onSave,
  shell,
}: {
  readonly name: string
  readonly secret: boolean
  readonly entry: SecretEntry | undefined
  readonly onSave: (value: string) => void
  readonly shell: 'portal' | 'classic'
}) => {
  const { t } = useServices()
  const label = keyLabel(name)
  const [draft, setDraft] = useState('')
  const placeholder =
    entry?.present === true
      ? `••••${entry.hint}`
      : name.endsWith('URL')
        ? 'https://…'
        : secret
          ? t.t('settings.credentials.pasteLabelKey', { label })
          : t.t('settings.credentials.optional')
  return (
    <div className="s-key-row" role="button" tabIndex={-1}>
      <div className="s-key-name">
        <span className="s-key-dot" data-set={entry?.present === true} />
        <span className="s-key-label">{label}</span>
        {shell === 'classic' && <IconChevronDown className="s-key-more" size={14} />}
      </div>
      <div className="s-key-field">
        <input
          autoComplete="off"
          className="s-input s-key-input"
          data-secret={secret}
          onBlur={() => {
            if (draft.trim() === '') return
            onSave(draft.trim())
            setDraft('')
          }}
          onChange={event => setDraft(event.target.value)}
          placeholder={placeholder}
          spellCheck={false}
          type="text"
          value={draft}
        />
      </div>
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
  const sorted = [...rows].sort(([a], [b]) => (keyLabel(a) < keyLabel(b) ? -1 : 1))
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
