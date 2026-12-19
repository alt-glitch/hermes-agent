/**
 * The Connections page (main `capabilities/index.tsx` surface "connections" + `connectors/redesign/
 * connections-view.tsx`) in the redesigned page shell: the description, Apps and Messaging tabs with
 * their counts, and the agent the page configures in the tools row. Apps is main's directory: hosted
 * apps from the account's catalogue (the public catalogue while signed out), the agent's local MCP
 * servers, and the ChatGPT sign-in, sorted into main's categories. Connecting, accounts and tools
 * keep their dialogs (hosted-apps.tsx, mcp.tsx); ChatGPT signs in on the Providers page.
 */

import '../capabilities.css'
import '../market/market-page.css'
import './connections.css'

import type { McpServers, Profile, WireClient } from '@hermes/wire'
import { useCallback, useState, type ReactNode } from 'react'

import { useChatProfile } from '../../app/chat-profile'
import type { PageProps } from '../../app/pages'
import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import { MessagingPage } from '../../messaging/messaging-page'
import { useProviderAccounts } from '../../settings/provider-accounts'
import { Button } from '../../ui/button'
import { Dialog, DialogContent, DialogTitle } from '../../ui/dialog'
import { Codicon } from '../../ui/icon'
import { PageSearchShell, PageStickyControls } from '../../ui/page/page-search-shell'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '../../ui/select'
import { PortalLogin, useHosted, type Hosted } from '../hosted-apps'
import { useInventory, type Inventory } from '../inventory'
import { McpDialog, useMcpPanel } from '../mcp'
import { ConnectionSheet } from './connection-sheet'
import { buildCards, NO_FILTER, type AppCard, type CardFilter } from './cards'
import { ConnectionsCategory, ConnectionsDirectory } from './connections-directory'
import { ConnectionsToolbar } from './connections-toolbar'
import type { ConnectionCategoryId, InterfaceMode } from './taxonomy'

const servers = (client: WireClient): Promise<McpServers> => client.call('mcp.list')
const channels = async (client: WireClient) => (await client.call('messaging.list')).channels

type Tab = 'connectors' | 'messaging'

const agentLabel = (profile: Profile): string =>
  profile.name === 'default' ? 'Hermes (default)' : profile.name

const ScopeSelect = ({
  value,
  profiles,
  onChange,
}: {
  readonly value: string
  readonly profiles: readonly Profile[]
  readonly onChange: (profile: string) => void
}) => {
  const { t } = useServices()
  if (profiles.length <= 1) return null
  return (
    <div className="capability-header-scope">
      <Select onValueChange={onChange} value={value}>
        <SelectTrigger aria-label={t.t('skills.configuringProfile')}>
          <span aria-hidden className="capability-scope-dot" />
          <SelectValue />
        </SelectTrigger>
        <SelectContent align="end">
          {profiles.map(profile => (
            <SelectItem key={profile.name} value={profile.name}>
              {agentLabel(profile)}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </div>
  )
}

const Apps = ({
  profile,
  mode,
  hosted,
  local,
  server,
}: {
  readonly profile: string
  readonly mode: InterfaceMode
  readonly hosted: Hosted
  readonly local: Inventory<McpServers>
  /** The server to open on arrival (an MCP health toast's Sign in or View). */
  readonly server: string | undefined
}) => {
  const { t, navigate } = useServices()
  const { accounts } = useProviderAccounts(profile)
  const [panel, openPanel] = useMcpPanel(profile, server)
  const [filter, setFilter] = useState<CardFilter>(NO_FILTER)
  const [category, setCategory] = useState<ConnectionCategoryId | null>(null)
  const [hostedOpen, setHostedOpen] = useState<string | null>(null)
  const [login, setLogin] = useState(false)
  const snapshot = hosted.value
  const cards = buildCards(snapshot?.connectors ?? [], local.value?.servers ?? [], accounts ?? [])
  const open = useCallback(
    (card: AppCard) => {
      // A model provider app signs in on the Providers page; an app reached only through a local
      // server opens that server; otherwise the hosted app's accounts.
      if (card.provider !== null) navigate({ kind: 'page', page: 'settings', query: { tab: 'providers' } })
      else if (card.local && !card.hosted?.connected && local.value)
        openPanel({ name: card.local.name, revision: local.value.revision })
      else if (card.hosted) setHostedOpen(card.hosted.slug)
    },
    [local.value, navigate, openPanel],
  )
  const active = snapshot?.connectors.find(row => row.slug === hostedOpen)
  const activeCard = cards.find(card => card.hosted?.slug === hostedOpen)
  return (
    <div className="capabilities-page">
      <PageStickyControls>
        <ConnectionsToolbar
          cards={cards}
          extraAction={
            <Button
              className="conn-add-btn"
              disabled={local.disabled}
              onClick={() => openPanel({ add: null })}
              type="button"
              variant="secondary"
            >
              <Codicon aria-hidden name="add" />
              <span>{t.t('features.connections.filters.addMcpServer')}</span>
            </Button>
          }
          filter={filter}
          mode={mode}
          onFilterChange={next => {
            setFilter(next)
            setCategory(null)
          }}
        />
      </PageStickyControls>
      <div className="conn-page" data-conn-mode={mode}>
        {(hosted.error !== null || local.error !== null) && (
          <div className="conn-banner conn-banner-error" role="alert">
            <span className="conn-banner-text">
              <strong>{t.t('features.connections.errors.loadTitle')}</strong>
              <span>{hosted.error ?? local.error}</span>
            </span>
            <button
              className="conn-retry"
              onClick={() => {
                void hosted.refresh()
                void local.refresh()
              }}
              type="button"
            >
              {t.t('features.connections.errors.tryAgain')}
            </button>
          </div>
        )}
        {snapshot?.notice && (
          <p role="status" className="conn-notices">
            {snapshot.notice}
          </p>
        )}
        {snapshot?.access === 'disabled' && <p className="conn-notices">{t.t('connectors.disabled')}</p>}
        {snapshot?.access === 'sign_in' && (
          <div className="conn-banner">
            <span className="conn-banner-text">
              <strong>{t.t('connectorsPage.page.signInLine')}</strong>
            </span>
            {login ? (
              <PortalLogin
                close={() => {
                  setLogin(false)
                  void hosted.refresh()
                }}
                profile={profile}
              />
            ) : (
              <button className="conn-retry" onClick={() => setLogin(true)} type="button">
                {t.t('connectorsPage.page.signIn')}
              </button>
            )}
          </div>
        )}
        {category === null ? (
          <ConnectionsDirectory
            busyKey={null}
            cards={cards}
            filter={filter}
            loading={snapshot === null && hosted.error === null}
            mode={mode}
            onCategory={setCategory}
            onClear={() => setFilter(NO_FILTER)}
            onCta={open}
            onOpen={open}
          />
        ) : (
          <ConnectionsCategory
            busyKey={null}
            cards={cards}
            category={category}
            filter={filter}
            onBack={() => setCategory(null)}
            onCta={open}
            onOpen={open}
          />
        )}
      </div>
      {hostedOpen !== null && snapshot && active && activeCard ? (
        <ConnectionSheet
          app={active}
          card={activeCard}
          directory={hosted}
          onClose={() => setHostedOpen(null)}
          profile={profile}
          snapshot={snapshot}
        />
      ) : (
        hostedOpen !== null &&
        snapshot && (
          <Dialog open onOpenChange={next => !next && setHostedOpen(null)}>
            <DialogContent
              className="max-h-[86vh] max-w-[min(92vw,38rem)] overflow-y-auto"
              closeLabel={t.t('common.close')}
            >
              <DialogTitle>{t.t('connectorsPage.tools.goneTitle', { name: hostedOpen })}</DialogTitle>
            </DialogContent>
          </Dialog>
        )
      )}
      {panel && <McpDialog catalog={local} open={openPanel} panel={panel} profile={profile} />}
    </div>
  )
}

const ConnectionsView = ({
  profile,
  tab,
  description,
  actions,
  choose,
  query,
}: {
  readonly profile: string
  readonly tab: Tab
  readonly description: string
  readonly actions: ReactNode
  readonly choose: (tab: string) => void
  readonly query: PageProps['query']
}) => {
  const { t, look } = useServices()
  const mode: InterfaceMode = useStore(look).simple ? 'simple' : 'advanced'
  const hosted = useHosted(profile, true)
  const local = useInventory(profile, servers)
  const messaging = useInventory(profile, channels)
  const { accounts } = useProviderAccounts(profile)
  // main's useConnectorsCount: the apps listed under Connected (hosted, local servers, signed-in
  // provider apps), from the same cards the directory draws.
  const connected =
    hosted.value === null || local.value === null
      ? null
      : buildCards(hosted.value.connectors, local.value.servers, accounts ?? []).filter(
          card => card.connected,
        ).length
  return (
    <PageSearchShell
      activeTab={tab}
      className="market-page"
      onTabChange={choose}
      pageDescription={description}
      pageTitle={t.t('features.connections.page.title')}
      searchTrailingAction={actions}
      tabs={[
        { id: 'connectors', label: t.t('features.connections.page.appsTab'), meta: connected },
        {
          id: 'messaging',
          label: t.t('sidebar.nav.messaging'),
          // main's useMessagingCount: the platforms this agent has set up.
          meta:
            messaging.value === null ? null : messaging.value.filter(channel => channel.configured).length,
        },
      ]}
    >
      {tab === 'messaging' ? (
        <MessagingPage embedded query={query} />
      ) : (
        <Apps hosted={hosted} local={local} mode={mode} profile={profile} server={query['server']} />
      )}
    </PageSearchShell>
  )
}

export const ConnectionsPage = ({ query }: PageProps) => {
  const { profiles, t, navigate, backends } = useServices()
  const current = useChatProfile()
  const roster = useStore(profiles.state)
  const name = query['agentProfile'] ?? query['profile'] ?? current
  const connection = query['connection'] || backends.connection
  const agent = connection === backends.connection && roster.value?.profiles.find(item => item.name === name)
  const tab: Tab = query['tab'] === 'messaging' ? 'messaging' : 'connectors'
  const go = (next: Readonly<Record<string, string>>) =>
    navigate({ kind: 'page', page: 'connections', query: { ...query, ...next } })
  const actions = (
    <ScopeSelect
      onChange={profile => go({ connection: backends.connection, agentProfile: profile })}
      profiles={roster.value?.profiles ?? []}
      value={name}
    />
  )
  const description = t.t('features.connections.page.subtitle')
  return agent ? (
    <ConnectionsView
      actions={actions}
      choose={id => go({ tab: id })}
      description={description}
      key={JSON.stringify([name, query['review'], query['server']])}
      profile={name}
      query={query}
      tab={tab}
    />
  ) : (
    <PageSearchShell
      className="market-page"
      pageDescription={description}
      pageTitle={t.t('features.connections.page.title')}
    >
      <p className="capabilities-page" role="alert">
        {roster.status === 'loading' ? t.t('skills.loading') : t.t('profiles.notServedHere')}
      </p>
    </PageSearchShell>
  )
}
