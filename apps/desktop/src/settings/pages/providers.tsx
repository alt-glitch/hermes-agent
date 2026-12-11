/**
 * Providers: the accounts the agent signs in to, the API keys it reads from `.env`, and custom
 * OpenAI-compatible endpoints, each for the profile "Applies to" names.
 *
 * Accounts come from `providers.accounts` (owed by the model lead, `app/owed.ts`). A backend
 * without it gets main's own answer to a backend that lists no sign-ins: the API keys view in
 * the accounts place (main `providers-settings.tsx` `showApiKeys`). Signing in runs the
 * provider's command in a terminal, as onboarding does for Nous; a CLI-managed sign-in is
 * removed by running its own removal command, as main does.
 */

import type { SecretEntry } from '@hermes/wire'
import {
  IconCheck,
  IconChevronDown,
  IconChevronRight,
  IconSearch,
  IconTerminal2,
  IconTrash,
  IconUser,
} from '@tabler/icons-react'
import { Dialog } from 'radix-ui'
import { useState, type ReactElement } from 'react'

import { useServices } from '../../app/services'
import type { MessageKey } from '../../i18n/types'
import { ConfirmDialog } from '../../menus/dialogs'
import nousPortal from '../../onboarding/images/nous-portal.png'
import { providerName } from '../../model/labels'
import { Card } from '../blocks'
import { subpageOf, tabDef } from '../catalog'
import { callOwed, useOwed, type ProviderAccount } from '../owed-verbs'
import { PortalTabs } from '../portal/portal-tabs'
import providerKeys from '../provider-keys.json' with { type: 'json' }
import { AppliesTo, useScopedConfig } from '../scope'
import { settingsRoute } from '../tabs'
import { CustomEndpoints } from './custom-endpoints'
import { KeyRow, useSecrets } from './keys'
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
// Signing in: the provider's own command, run by the user in a terminal.

const SignInDialog = ({
  account,
  onClose,
  onDone,
}: {
  readonly account: { readonly name: string; readonly command: string; readonly docs: string | null } | null
  readonly onClose: () => void
  readonly onDone: () => void
}) => {
  const { t, bridge } = useServices()
  const [copied, setCopied] = useState(false)
  if (account === null) return null
  return (
    <Dialog.Root onOpenChange={open => !open && onClose()} open>
      <Dialog.Portal>
        <Dialog.Overlay className="app-dialog-overlay" />
        <Dialog.Content aria-describedby="s-signin-text" className="app-dialog s-signin">
          <Dialog.Title className="app-dialog-title">
            {t.t('onboarding.signInWith', { provider: account.name })}
          </Dialog.Title>
          <Dialog.Description className="app-dialog-description" id="s-signin-text">
            {t.t('onboarding.externalPending', { provider: account.name })}
          </Dialog.Description>
          <div className="s-signin-command">
            <code>
              <span aria-hidden>$ </span>
              {account.command}
            </code>
            <button
              className="app-dialog-button"
              onClick={() => {
                bridge.send('clipboard.writeText', { text: account.command })
                setCopied(true)
              }}
              type="button"
            >
              {t.t(copied ? 'common.copied' : 'onboarding.copy')}
            </button>
          </div>
          <div className="app-dialog-footer">
            {account.docs !== null && (
              <button
                className="app-dialog-button s-signin-docs"
                onClick={() => void bridge.invoke('shell.openExternal', { url: account.docs ?? '' })}
                type="button"
              >
                {t.t('onboarding.docs', { provider: account.name })}
              </button>
            )}
            <button className="app-dialog-button" onClick={onClose} type="button">
              {t.t('common.cancel')}
            </button>
            <button
              className="app-dialog-button"
              data-variant="primary"
              onClick={() => {
                onDone()
                onClose()
              }}
              type="button"
            >
              {t.t('onboarding.signedIn')}
            </button>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}

/** Run `command` in a shell this window owns and settle when the shell exits. */
const runInShell = async (
  bridge: ReturnType<typeof useServices>['bridge'],
  command: string,
): Promise<void> => {
  const started = await bridge.invoke('terminal.start', { cols: 120, rows: 30 })
  if (!started.ok) throw new Error(started.reason)
  await new Promise<void>(resolve => {
    const off = bridge.on('terminal.exited', exit => {
      if (exit.id !== started.id) return
      off()
      resolve()
    })
    bridge.send('terminal.attach', { id: started.id })
    bridge.send('terminal.write', { id: started.id, data: `${command}; exit\n` })
  })
  bridge.send('terminal.dispose', { id: started.id })
}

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
  onRemove,
  onTerminalDisconnect,
}: {
  readonly account: ProviderAccount
  readonly shell: Shell
  readonly busy: boolean
  readonly onSelect: () => void
  readonly onRemove: () => void
  readonly onTerminalDisconnect: () => void
}) => {
  const { t } = useServices()
  const name = title(account)
  const terminalDisconnect = !account.disconnectable && account.disconnect_command !== null
  const hint =
    account.disconnect_hint?.trim() ||
    t.t(
      account.flow === 'external'
        ? 'settings.providers.removeExternalGeneric'
        : 'settings.providers.removeKeyManaged',
      { provider: name },
    )
  const open = terminalDisconnect ? onTerminalDisconnect : onSelect
  const Trail = account.flow === 'external' ? IconTerminal2 : IconChevronRight
  return (
    <div className="s-provider-connected">
      <button className="s-provider-row" onClick={open} type="button">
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
        {!account.disconnectable && !terminalDisconnect && <p className="s-provider-hint">{hint}</p>}
      </button>
      <span className="s-provider-tools">
        {terminalDisconnect ? (
          <button
            aria-label={`${t.t('settings.providers.disconnect')} ${name} in terminal`}
            className="s-icon-button"
            onClick={onTerminalDisconnect}
            type="button"
          >
            <Glyph shell={shell}>
              <IconTerminal2 size={16} />
            </Glyph>
          </button>
        ) : (
          <button
            aria-label={`${t.t('settings.providers.connectAccount')} ${name}`}
            className="s-icon-button"
            onClick={open}
            type="button"
          >
            <Glyph shell={shell}>
              <Trail size={16} />
            </Glyph>
          </button>
        )}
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
        {terminalDisconnect && (
          <button
            aria-label={`${t.t('settings.providers.disconnect')} ${name}`}
            className="s-icon-button"
            onClick={onTerminalDisconnect}
            title={t.t('settings.providers.disconnectInTerminal')}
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

type SignIn = { readonly name: string; readonly command: string; readonly docs: string | null }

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
  const { t, bridge, backends } = services
  const scope = useScopedConfig()
  const [showAll, setShowAll] = useState(false)
  const [signIn, setSignIn] = useState<SignIn | null>(null)
  const [doomed, setDoomed] = useState<ProviderAccount | null>(null)
  const [running, setRunning] = useState<string | null>(null)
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
  const select = (account: ProviderAccount): void =>
    setSignIn({ name: title(account), command: account.cli_command, docs: account.docs_url })
  const remove = async (account: ProviderAccount): Promise<void> => {
    setBusy(account.id)
    setFailure(null)
    const result = await callOwed(backends, {
      verb: 'providers.disconnect',
      profile: scope,
      params: { id: account.id },
    })
    setBusy(null)
    if (result.kind === 'answered') reload()
    else setFailure(t.t('settings.providers.failedRemove', { provider: title(account) }))
  }
  const disconnectInTerminal = async (account: ProviderAccount): Promise<void> => {
    if (account.disconnect_command === null) return
    setRunning(t.t('settings.providers.removeTerminalRunning', { provider: title(account) }))
    try {
      await runInShell(bridge, account.disconnect_command)
    } finally {
      setRunning(null)
      reload()
    }
  }
  const rows = (
    <>
      {featured !== null && (
        <div className="s-provider-featured">
          <FeaturedRow
            onSelect={() =>
              setSignIn({ name: title(featured), command: featured.cli_command, docs: featured.docs_url })
            }
            shell={shell}
          />
        </div>
      )}
      {linked.length > 0 && <GroupLabel shell={shell}>{t.t('settings.providers.connected')}</GroupLabel>}
      {linked.map(account => (
        <ConnectedRow
          account={account}
          busy={busy === account.id}
          key={account.id}
          onRemove={() => void remove(account)}
          onSelect={() => select(account)}
          onTerminalDisconnect={() => setDoomed(account)}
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
              onClick={() => select(account)}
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
          <PlainRow
            name="OpenRouter"
            onClick={onKeys}
            shell={shell}
            subtitle={t.t('onboarding.openRouterPitch')}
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
      {(running ?? failure) !== null && (
        <p className="s-provider-status" role="status">
          {running ?? failure}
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
      <SignInDialog
        account={signIn}
        onClose={() => setSignIn(null)}
        onDone={() => {
          reload()
          void services.models.load(backends.home())
        }}
      />
      <ConfirmDialog
        busyLabel={t.t('settings.providers.disconnect')}
        confirmLabel={t.t('settings.providers.disconnect')}
        description=""
        failedLabel={t.t('settings.providers.failedRemove', {
          provider: doomed === null ? '' : title(doomed),
        })}
        onConfirm={async () => {
          if (doomed !== null) void disconnectInTerminal(doomed)
        }}
        onOpenChange={open => !open && setDoomed(null)}
        open={doomed !== null}
        title={
          doomed === null
            ? ''
            : t.t('settings.providers.removeTerminalConfirm', {
                provider: title(doomed),
                command: doomed.disconnect_command ?? '',
              })
        }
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
  readonly save: (name: string, value: string) => void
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
  const [secrets, save] = useSecrets()
  const [query, setQuery] = useState('')
  const [adding, setAdding] = useState(false)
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
  const { state, reload } = useOwed('providers.accounts', scope, {}, scope)
  switch (state.kind) {
    case 'loading':
      return null
    case 'answered':
      return state.value.accounts.length === 0 ? (
        <ApiKeys onEndpoints={onEndpoints} shell={shell} />
      ) : (
        <Picker accounts={state.value.accounts} onKeys={onKeys} reload={reload} shell={shell} />
      )
    case 'waiting':
    case 'failed':
      return <ApiKeys onEndpoints={onEndpoints} shell={shell} />
    default: {
      const exhaustive: never = state
      return exhaustive
    }
  }
}

export const ProvidersPage = ({ shell, page }: PageViewProps) => {
  const { t, navigate } = useServices()
  const def = tabDef('providers')
  const current = subpageOf(def, page)?.id ?? 'accounts'
  const go = (view: string) => () => navigate(settingsRoute('providers', view))
  const body =
    current === 'keys' ? (
      <ApiKeys onEndpoints={go('custom-endpoints')} shell={shell} />
    ) : current === 'custom-endpoints' ? (
      <CustomEndpoints shell={shell} />
    ) : (
      <Accounts onEndpoints={go('custom-endpoints')} onKeys={go('keys')} shell={shell} />
    )
  return shell === 'portal' ? (
    <>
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
