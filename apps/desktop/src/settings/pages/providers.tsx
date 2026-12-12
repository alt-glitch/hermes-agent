/**
 * Providers: the accounts the agent signs in to, the API keys it reads from `.env`, and custom
 * OpenAI-compatible endpoints, each for the profile "Applies to" names.
 */

import type { ProviderAccount, SecretEntry } from '@hermes/wire'
import {
  IconCheck,
  IconChevronDown,
  IconChevronRight,
  IconSearch,
  IconTerminal2,
  IconTrash,
  IconUser,
} from '@tabler/icons-react'
import { useState, type ReactElement } from 'react'

import { useServices } from '../../app/services'
import type { MessageKey } from '../../i18n/types'
import { ConfirmDialog } from '../../menus/dialogs'
import nousPortal from '../../onboarding/images/nous-portal.png'
import { providerName } from '../../model/labels'
import { Card } from '../blocks'
import { subpageOf, tabDef } from '../catalog'
import { useProviderAccounts } from '../provider-accounts'
import { ProviderLogin } from '../provider-login'
import { SetupGuide } from '../../onboarding/guide'
import { PortalTabs } from '../portal/portal-tabs'
import providerKeys from '../provider-keys.json' with { type: 'json' }
import { AppliesTo, useScopedConfig } from '../scope'
import { settingsRoute } from '../tabs'
import { CustomEndpoints } from './custom-endpoints'
import { KeyRow, useSecrets, type SaveSecret } from './keys'
import type { PageViewProps } from './views'

type Shell = 'portal' | 'classic'

const FEATURED = 'nous'

/** Main's featured order; both Anthropic sign-ins last (onboarding `providers.tsx`). */
const ORDER: Readonly<Record<string, number>> = {
  nous: 0,
  'openai-codex': 1,
  'minimax-oauth': 2,
  'qwen-oauth': 3,
  'xai-oauth': 4,
  anthropic: 5,
  'claude-code': 6,
}

const sorted = (accounts: readonly ProviderAccount[]): ProviderAccount[] =>
  accounts.toSorted((a, b) => (ORDER[a.id] ?? 99) - (ORDER[b.id] ?? 99) || a.name.localeCompare(b.name))

const title = (account: ProviderAccount): string => {
  const named = providerName(account.id)
  return named === account.id ? account.name : named
}

/** Nous's free tier holds a token but no account: never "connected". */
const connected = (account: ProviderAccount): boolean => account.logged_in && !account.free_tier

const FLOW_SUBTITLES: Readonly<Record<ProviderAccount['flow'], MessageKey>> = {
  pkce: 'onboarding.flowSubtitles.pkce',
  device_code: 'onboarding.flowSubtitles.device_code',
  external: 'onboarding.flowSubtitles.external',
}

/** An icon main draws as decoration in the portal and as an image in classic. */
const Glyph = ({ shell, children }: { readonly shell: Shell; readonly children: ReactElement }) =>
  shell === 'portal' ? <span aria-hidden>{children}</span> : children

// ------------------------------------------------------------------------------------------------
// Rows.

const FeaturedRow = ({ shell, onSelect }: { readonly shell: Shell; readonly onSelect: () => void }) => {
  const { t } = useServices()
  return (
    <button className="s-provider-card" onClick={onSelect} type="button">
      <span className="s-provider-copy">
        <span className="s-block-title">
          <img alt="" className="s-provider-logo" src={nousPortal} />
          <span className="s-provider-name">{providerName(FEATURED)}</span>{' '}
          <span className="s-provider-tag">
            <span aria-hidden className="s-dither" />
            {t.t('onboarding.recommended')}
          </span>
        </span>
        <p>{t.t('onboarding.featuredPitch')}</p>
      </span>
      <Glyph shell={shell}>
        <IconChevronRight className="s-provider-go" size={16} />
      </Glyph>
    </button>
  )
}

const GroupLabel = ({ shell, children }: { readonly shell: Shell; readonly children: string }) =>
  shell === 'portal' ? (
    <div className="s-provider-label">
      <span>{children}</span>
    </div>
  ) : (
    <p className="s-provider-label">{children}</p>
  )

const ConnectedRow = ({
  account,
  shell,
  busy,
  onSelect,
  reconnect,
  onRemove,
}: {
  readonly account: ProviderAccount
  readonly shell: Shell
  readonly busy: boolean
  readonly onSelect: () => void
  readonly reconnect: () => void
  readonly onRemove: () => void
}) => {
  const { t } = useServices()
  const name = title(account)
  const hint =
    account.disconnect_hint?.trim() ||
    t.t(
      account.flow === 'external'
        ? 'settings.providers.removeExternalGeneric'
        : 'settings.providers.removeKeyManaged',
      { provider: name },
    )
  const Trail = account.flow === 'external' ? IconTerminal2 : IconChevronRight
  return (
    <div className="s-provider-connected">
      <button className="s-provider-row" onClick={onSelect} type="button">
        <span className="s-provider-row-head">
          <span className="s-provider-name">{name}</span>{' '}
          <span className="s-connected-tag">
            <Glyph shell={shell}>
              <IconCheck size={12} />
            </Glyph>
            {t.t('settings.providers.connected')}
          </span>
        </span>
        <p>{t.t(FLOW_SUBTITLES[account.flow])}</p>
        {!account.disconnectable && <p className="s-provider-hint">{hint}</p>}
      </button>
      <span className="s-provider-tools">
        <button
          aria-label={`${t.t('settings.providers.connectAccount')} ${name}`}
          className="s-icon-button"
          onClick={reconnect}
          type="button"
        >
          <Glyph shell={shell}>
            <Trail size={16} />
          </Glyph>
        </button>
        {account.disconnectable && (
          <button
            aria-label={`${t.t('common.remove')} ${name}`}
            className="s-icon-button"
            disabled={busy}
            onClick={onRemove}
            type="button"
          >
            <Glyph shell={shell}>
              <IconTrash size={12} />
            </Glyph>
          </button>
        )}
      </span>
    </div>
  )
}

const PlainRow = ({
  name,
  subtitle,
  terminal,
  shell,
  onClick,
}: {
  readonly name: string
  readonly subtitle: string
  readonly terminal: boolean
  readonly shell: Shell
  readonly onClick: () => void
}) => {
  const Trail = terminal ? IconTerminal2 : IconChevronRight
  return (
    <button className="s-provider-row s-provider-plain" onClick={onClick} type="button">
      <span className="s-provider-copy">
        <span className="s-provider-name">{name}</span>
        <p>{subtitle}</p>
      </span>
      <Glyph shell={shell}>
        <Trail size={16} />
      </Glyph>
    </button>
  )
}

// ------------------------------------------------------------------------------------------------
// The accounts view.

const Picker = ({
  accounts,
  shell,
  onKeys,
  reload,
}: {
  readonly accounts: readonly ProviderAccount[]
  readonly shell: Shell
  readonly onKeys: () => void
  readonly reload: () => void
}) => {
  const services = useServices()
  const { t, backends } = services
  const scope = useScopedConfig()
  const [showAll, setShowAll] = useState(false)
  const [signIn, setSignIn] = useState<ProviderAccount | null>(null)
  const [reuse, setReuse] = useState(false)
  const [doomed, setDoomed] = useState<ProviderAccount | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [failure, setFailure] = useState<string | null>(null)
  const ordered = sorted(accounts)
  if (ordered.length === 0) return null
  const featured = ordered.find(account => account.id === FEATURED && !connected(account)) ?? null
  const rest = featured === null ? ordered : ordered.filter(account => account.id !== FEATURED)
  const linked = rest.filter(connected)
  const others = rest.filter(account => !connected(account))
  const collapsible = others.length > 0
  const showOthers = !collapsible || showAll
  const changed = (): void => {
    reload()
    void services.modelCatalog(scope).load(scope)
  }
  const remove = async (account: ProviderAccount): Promise<void> => {
    setBusy(account.id)
    setFailure(null)
    try {
      const client = await backends.client(scope)
      await client.call('providers.disconnect', { id: account.id })
      changed()
    } catch (error) {
      setFailure(error instanceof Error ? error.message : String(error))
      throw error
    } finally {
      setBusy(null)
    }
  }
  const rows = (
    <>
      {featured !== null && (
        <div className="s-provider-featured">
          <FeaturedRow onSelect={() => setSignIn(featured)} shell={shell} />
        </div>
      )}
      {linked.length > 0 && <GroupLabel shell={shell}>{t.t('settings.providers.connected')}</GroupLabel>}
      {linked.map(account => (
        <ConnectedRow
          account={account}
          busy={busy === account.id}
          key={account.id}
          onRemove={() => setDoomed(account)}
          onSelect={() => {
            setReuse(true)
            setSignIn(account)
          }}
          reconnect={() => setSignIn(account)}
          shell={shell}
        />
      ))}
      {showOthers && (
        <>
          {linked.length > 0 && (
            <GroupLabel shell={shell}>{t.t('settings.providers.otherProviders')}</GroupLabel>
          )}
          {others.map(account => (
            <PlainRow
              key={account.id}
              name={title(account)}
              onClick={() => setSignIn(account)}
              shell={shell}
              subtitle={t.t(FLOW_SUBTITLES[account.flow])}
              terminal={account.flow === 'external'}
            />
          ))}
          <PlainRow
            name="Fireworks AI"
            onClick={onKeys}
            shell={shell}
            subtitle={t.t('onboarding.fireworksPitch')}
            terminal={false}
          />
        </>
      )}
      {collapsible && (
        <div className="s-provider-actions">
          <button className="s-provider-more" onClick={() => setShowAll(value => !value)} type="button">
            <span>
              {t.t(
                showAll
                  ? 'settings.providers.collapse'
                  : linked.length > 0
                    ? 'settings.providers.connectAnother'
                    : 'settings.providers.otherProviders',
              )}
            </span>
            <Glyph shell={shell}>
              <IconChevronDown size={14} />
            </Glyph>
          </button>
        </div>
      )}
      {failure !== null && (
        <p className="s-provider-status" role="status">
          {failure}
        </p>
      )}
    </>
  )
  return (
    <div className={shell === 'portal' ? 's-section' : 's-accounts'}>
      <div className="s-section-head">
        {shell === 'portal' ? (
          <h3>{t.t('settings.providers.connectAccount')}</h3>
        ) : (
          <span className="s-block-title">
            <IconUser size={16} /> {t.t('settings.providers.connectAccount')}
          </span>
        )}
        <div className="s-section-aside">
          <button className="s-text-button" onClick={onKeys} type="button">
            {t.t('settings.providers.haveApiKey')}
          </button>
        </div>
        <p>{t.t('settings.providers.intro')}</p>
      </div>
      {shell === 'portal' ? <Card>{rows}</Card> : rows}
      {signIn !== null && (
        <ProviderLogin
          profile={scope}
          account={signIn}
          reuse={reuse}
          onClose={() => {
            setSignIn(null)
            setReuse(false)
          }}
          onDone={() => {
            setSignIn(null)
            setReuse(false)
            changed()
          }}
        />
      )}
      <ConfirmDialog
        busyLabel={t.t('settings.providers.disconnect')}
        confirmLabel={t.t('settings.providers.disconnect')}
        description=""
        failedLabel={t.t('settings.providers.failedRemove', {
          provider: doomed === null ? '' : title(doomed),
        })}
        onConfirm={async () => {
          if (doomed !== null) await remove(doomed)
        }}
        onOpenChange={open => !open && setDoomed(null)}
        open={doomed !== null}
        title={doomed === null ? '' : `${t.t('settings.providers.disconnect')} ${title(doomed)}?`}
      />
    </div>
  )
}

// ------------------------------------------------------------------------------------------------
// The API keys view: main's provider key catalog (`provider-keys.json`, from its env catalog),
// whether each is set from `secrets.list`.

interface KeyGroup {
  readonly name: string
  readonly key: string
  readonly password: boolean
  readonly description: string | null
  readonly docsUrl: string | null
  readonly advanced: readonly {
    readonly key: string
    readonly description: string | null
    readonly password: boolean
  }[]
}

const GROUPS: readonly KeyGroup[] = providerKeys

const matches = (group: KeyGroup, needle: string): boolean =>
  needle === '' ||
  [group.name, group.description ?? '', group.key, ...group.advanced.map(item => item.key)].some(text =>
    text.toLowerCase().includes(needle),
  )

const GroupRow = ({
  group,
  secrets,
  save,
  shell,
}: {
  readonly group: KeyGroup
  readonly secrets: ReadonlyMap<string, SecretEntry>
  readonly save: SaveSecret
  readonly shell: Shell
}) => {
  const { t, bridge } = useServices()
  return (
    <KeyRow
      details={
        <>
          {group.description !== null && <p className="s-key-about">{group.description}</p>}
          {group.docsUrl !== null && (
            <button
              className="s-text-button"
              onClick={() => void bridge.invoke('shell.openExternal', { url: group.docsUrl ?? '' })}
              type="button"
            >
              {t.t('settings.credentials.getKey')}
            </button>
          )}
          {group.advanced.map(item => (
            <KeyRow
              entry={secrets.get(item.key)}
              key={item.key}
              label={item.description ?? item.key}
              name={item.key}
              onSave={value => save(item.key, value)}
              secret={item.password}
              shell={shell}
            />
          ))}
        </>
      }
      entry={secrets.get(group.key)}
      label={group.name}
      name={group.key}
      onSave={value => save(group.key, value)}
      placeholder={t.t('settings.credentials.pasteLabelKey', { label: group.name })}
      secret={group.password}
      shell={shell}
    />
  )
}

const SearchKeys = ({
  value,
  onChange,
  shell,
}: {
  readonly value: string
  readonly onChange: (next: string) => void
  readonly shell: Shell
}) => {
  const { t } = useServices()
  const label = t.t('settings.providers.searchKeys')
  return (
    <label className="s-search-box">
      <Glyph shell={shell}>
        <IconSearch size={16} />
      </Glyph>
      <input
        aria-label={label}
        onChange={event => onChange(event.target.value)}
        onKeyDown={event => event.key === 'Escape' && onChange('')}
        placeholder={label}
        type="text"
        value={value}
      />
    </label>
  )
}

const LocalEndpointRow = ({ shell, onOpen }: { readonly shell: Shell; readonly onOpen: () => void }) => {
  const { t } = useServices()
  return (
    <button className="s-provider-row s-provider-plain" onClick={onOpen} type="button">
      <span className="s-provider-copy">
        <span className="s-provider-name">{t.t('settings.providers.localEndpoint.title')}</span>{' '}
        <span className="s-provider-sub">{t.t('settings.providers.localEndpoint.description')}</span>
      </span>
      <Glyph shell={shell}>
        <IconChevronRight size={16} />
      </Glyph>
    </button>
  )
}

const ApiKeys = ({ shell, onEndpoints }: { readonly shell: Shell; readonly onEndpoints: () => void }) => {
  const { t } = useServices()
  const [secrets, save, status] = useSecrets()
  const [query, setQuery] = useState('')
  const [adding, setAdding] = useState(false)
  if (status !== null) return status
  const needle = query.trim().toLowerCase()
  const set = (group: KeyGroup): boolean =>
    [group.key, ...group.advanced.map(item => item.key)].some(key => secrets.get(key)?.present === true)
  const row = (group: KeyGroup) => (
    <GroupRow group={group} key={group.name} save={save} secrets={secrets} shell={shell} />
  )
  if (shell === 'classic') {
    const shown = GROUPS.filter(group => matches(group, needle))
    return (
      <div className="s-provider-keys">
        <LocalEndpointRow onOpen={onEndpoints} shell={shell} />
        <SearchKeys onChange={setQuery} shell={shell} value={query} />
        {shown.length > 0 ? (
          <div className="s-key-list">{shown.map(row)}</div>
        ) : (
          <p className="s-empty-row">{t.t('settings.providers.noKeysMatch')}</p>
        )}
      </div>
    )
  }
  const configured = GROUPS.filter(set)
  const others = GROUPS.filter(group => !set(group) && matches(group, needle))
  return (
    <div className="s-stack">
      <Card>
        {configured.length === 0 && (
          <div className="s-empty-row">{t.t('settings.providers.noProviderKeys')}</div>
        )}
        {configured.map(row)}
        <button
          aria-expanded={adding}
          className="s-add-row"
          onClick={() => setAdding(value => !value)}
          type="button"
        >
          <span aria-hidden>+</span> {t.t('features.settingsPages.providers.addKey')}
        </button>
      </Card>
      {adding && (
        <>
          <SearchKeys onChange={setQuery} shell={shell} value={query} />
          <Card>
            <LocalEndpointRow onOpen={onEndpoints} shell={shell} />
            {others.length > 0 ? (
              others.map(row)
            ) : (
              <p className="s-empty-row">{t.t('settings.providers.noKeysMatch')}</p>
            )}
          </Card>
        </>
      )}
    </div>
  )
}

// ------------------------------------------------------------------------------------------------
// The page.

const Accounts = ({
  shell,
  onKeys,
  onEndpoints,
}: {
  readonly shell: Shell
  readonly onKeys: () => void
  readonly onEndpoints: () => void
}) => {
  const scope = useScopedConfig()
  const { t } = useServices()
  const { accounts, failed, reload } = useProviderAccounts(scope)
  if (failed !== null)
    return (
      <p role="alert">
        {failed}{' '}
        <button type="button" onClick={reload}>
          {t.t('common.retry')}
        </button>
      </p>
    )
  if (accounts === null) return null
  return accounts.length === 0 ? (
    <ApiKeys onEndpoints={onEndpoints} shell={shell} />
  ) : (
    <Picker accounts={accounts} onKeys={onKeys} reload={reload} shell={shell} />
  )
}

export const ProvidersPage = ({ shell, page }: PageViewProps) => {
  const { t, navigate } = useServices()
  const scope = useScopedConfig()
  const def = tabDef('providers')
  const current = subpageOf(def, page)?.id ?? 'accounts'
  const go = (view: string) => () => navigate(settingsRoute('providers', view))
  const body =
    current === 'keys' ? (
      <ApiKeys key={scope} onEndpoints={go('custom-endpoints')} shell={shell} />
    ) : current === 'custom-endpoints' ? (
      <CustomEndpoints key={scope} shell={shell} />
    ) : (
      <Accounts key={scope} onEndpoints={go('custom-endpoints')} onKeys={go('keys')} shell={shell} />
    )
  return shell === 'portal' ? (
    <>
      <SetupGuide resume />
      <PortalTabs def={def} page={page} title={t.t('settings.nav.providers')} />
      <AppliesTo />
      {body}
    </>
  ) : (
    <>
      <AppliesTo />
      {body}
    </>
  )
}
