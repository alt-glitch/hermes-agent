/**
 * Providers: the accounts the agent signs in to, the API keys it reads from `.env`, and custom
 * OpenAI-compatible endpoints, each for the profile "Applies to" names.
 */

import type { ProviderAccount, SecretEntry } from '@hermes/wire'
import { IconCheck, IconChevronDown, IconChevronRight, IconTerminal2, IconTrash } from '@tabler/icons-react'
import { useState } from 'react'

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
import { SearchBox } from '../row'
import { PortalTabs } from '../portal/portal-tabs'
import providerKeys from '../provider-keys.json' with { type: 'json' }
import { useOpenSettings, AppliesTo, useScopedConfig } from '../scope'
import { CustomEndpoints } from './custom-endpoints'
import { LocalModelsPage } from '../local-models/page'
import { KeyRow, useSecrets, type SaveSecret } from './keys'
import type { PageViewProps } from './views'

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

const FeaturedRow = ({ onSelect }: { readonly onSelect: () => void }) => {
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
      <span aria-hidden>
        <IconChevronRight className="s-provider-go" size={16} />
      </span>
    </button>
  )
}

const GroupLabel = ({ children }: { readonly children: string }) => (
  <div className="s-provider-label">
    <span>{children}</span>
  </div>
)

const ConnectedRow = ({
  account,
  busy,
  onSelect,
  reconnect,
  onRemove,
}: {
  readonly account: ProviderAccount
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
            <span aria-hidden>
              <IconCheck size={12} />
            </span>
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
          <span aria-hidden>
            <Trail size={16} />
          </span>
        </button>
        {account.disconnectable && (
          <button
            aria-label={`${t.t('common.remove')} ${name}`}
            className="s-icon-button"
            disabled={busy}
            onClick={onRemove}
            type="button"
          >
            <span aria-hidden>
              <IconTrash size={12} />
            </span>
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
  onClick,
}: {
  readonly name: string
  readonly subtitle: string
  readonly terminal: boolean
  readonly onClick: () => void
}) => {
  const Trail = terminal ? IconTerminal2 : IconChevronRight
  return (
    <button className="s-provider-row s-provider-plain" onClick={onClick} type="button">
      <span className="s-provider-copy">
        <span className="s-provider-name">{name}</span>
        <p>{subtitle}</p>
      </span>
      <span aria-hidden>
        <Trail size={16} />
      </span>
    </button>
  )
}

// ------------------------------------------------------------------------------------------------
// The accounts view.

const Picker = ({
  accounts,
  onKeys,
  reload,
}: {
  readonly accounts: readonly ProviderAccount[]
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
          <FeaturedRow onSelect={() => setSignIn(featured)} />
        </div>
      )}
      {linked.length > 0 && <GroupLabel>{t.t('settings.providers.connected')}</GroupLabel>}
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
        />
      ))}
      {showOthers && (
        <>
          {linked.length > 0 && <GroupLabel>{t.t('settings.providers.otherProviders')}</GroupLabel>}
          {others.map(account => (
            <PlainRow
              key={account.id}
              name={title(account)}
              onClick={() => setSignIn(account)}
              subtitle={t.t(FLOW_SUBTITLES[account.flow])}
              terminal={account.flow === 'external'}
            />
          ))}
          <PlainRow
            name="Fireworks AI"
            onClick={onKeys}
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
            <span aria-hidden>
              <IconChevronDown size={14} />
            </span>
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
    <div className="s-section">
      <div className="s-section-head">
        <h3>{t.t('settings.providers.connectAccount')}</h3>
        <div className="s-section-aside">
          <button className="s-text-button" onClick={onKeys} type="button">
            {t.t('settings.providers.haveApiKey')}
          </button>
        </div>
        <p>{t.t('settings.providers.intro')}</p>
      </div>
      <Card>{rows}</Card>
      {signIn !== null && (
        <ProviderLogin
          profile={scope}
          account={signIn}
          reuse={reuse}
          onUseKey={onKeys}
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
}: {
  readonly group: KeyGroup
  readonly secrets: ReadonlyMap<string, SecretEntry>
  readonly save: SaveSecret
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
    />
  )
}

const LocalEndpointRow = ({ onOpen }: { readonly onOpen: () => void }) => {
  const { t } = useServices()
  return (
    <button className="s-provider-row s-provider-plain" onClick={onOpen} type="button">
      <span className="s-provider-copy">
        <span className="s-provider-name">{t.t('settings.providers.localEndpoint.title')}</span>{' '}
        <span className="s-provider-sub">{t.t('settings.providers.localEndpoint.description')}</span>
      </span>
      <span aria-hidden>
        <IconChevronRight size={16} />
      </span>
    </button>
  )
}

const ApiKeys = ({ onEndpoints }: { readonly onEndpoints: () => void }) => {
  const { t } = useServices()
  const [secrets, save, status] = useSecrets()
  const [query, setQuery] = useState('')
  const [adding, setAdding] = useState(false)
  if (status !== null) return status
  const needle = query.trim().toLowerCase()
  const set = (group: KeyGroup): boolean =>
    [group.key, ...group.advanced.map(item => item.key)].some(key => secrets.get(key)?.present === true)
  const row = (group: KeyGroup) => <GroupRow group={group} key={group.name} save={save} secrets={secrets} />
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
          <SearchBox placeholder={t.t('settings.providers.searchKeys')} onChange={setQuery} value={query} />
          <Card>
            <LocalEndpointRow onOpen={onEndpoints} />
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
  onKeys,
  onEndpoints,
}: {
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
    <ApiKeys onEndpoints={onEndpoints} />
  ) : (
    <Picker accounts={accounts} onKeys={onKeys} reload={reload} />
  )
}

export const ProvidersPage = ({ page }: PageViewProps) => {
  const { t } = useServices()
  const openSettings = useOpenSettings()
  const scope = useScopedConfig()
  const def = tabDef('providers')
  const current = subpageOf(def, page)?.id ?? 'accounts'
  const go = (view: string) => () => openSettings('providers', view)
  const body =
    current === 'keys' ? (
      <ApiKeys key={scope} onEndpoints={go('custom-endpoints')} />
    ) : current === 'custom-endpoints' ? (
      <CustomEndpoints key={scope} />
    ) : current === 'local' ? (
      <LocalModelsPage key={scope} profile={scope} />
    ) : (
      <Accounts key={scope} onEndpoints={go('custom-endpoints')} onKeys={go('keys')} />
    )
  return (
    <>
      <SetupGuide resume />
      <PortalTabs def={def} page={page} title={t.t('settings.nav.providers')} />
      <AppliesTo />
      {body}
    </>
  )
}
