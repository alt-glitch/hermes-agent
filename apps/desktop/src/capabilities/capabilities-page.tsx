/** An agent owns its catalog, switches, editor and the prompt opened from a skill.
 * Switching agents unmounts all four before the new list can be displayed. */
import type { McpServers, WireClient } from '@hermes/wire'
import { Tabs } from 'radix-ui'
import { useState } from 'react'

import { useChatProfile } from '../app/chat-profile'
import type { PageProps } from '../app/pages'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { MessagingPage } from '../messaging/messaging-page'
import { Button } from '../ui/button'
import { Codicon } from '../ui/icon'
import { HostedApps, useHosted } from './hosted-apps'
import { useInventory, type Inventory } from './inventory'
import { Mcp } from './mcp'
import { Plugins } from './plugins'
import { Skills } from './skills'
import { Tools, visibleToolsets } from './tools'
import './capabilities.css'

const skills = async (client: WireClient) => (await client.call('skills.list')).skills
const tools = async (client: WireClient) => visibleToolsets((await client.call('tools.list')).toolsets)
const plugins = async (client: WireClient) => (await client.call('plugins.list')).plugins

const servers = (client: WireClient) => client.call('mcp.list')

type Surface = 'capabilities' | 'connections'
export const CapabilitiesPage = (props: PageProps) => <Scope {...props} page="capabilities" />
export const ConnectionsPage = (props: PageProps) => <Scope {...props} page="connections" />

const Scope = ({ query, page }: PageProps & { readonly page: Surface }) => {
  const { profiles, t, navigate, backends } = useServices()
  const current = useChatProfile()
  const roster = useStore(profiles.state)
  const name = query['agentProfile'] ?? query['profile'] ?? current
  const connection = query['connection'] || backends.connection
  const agent = connection === backends.connection && roster.value?.profiles.find(item => item.name === name)
  const choose = (profile: string) =>
    navigate({
      kind: 'page',
      page,
      query: { ...query, connection: backends.connection, agentProfile: profile },
    })
  return (
    <section className="cap-page" data-shell={t.shell}>
      <div className="cap-inner">
        <header className="cap-header">
          {t.shell === 'portal' && (
            <h1>{page === 'connections' ? t.t('features.connections.page.title') : 'Hermes Market'}</h1>
          )}
          <label>
            {t.t('skills.configuringProfile')}
            <select value={name} onChange={event => choose(event.currentTarget.value)}>
              {!agent && (
                <option value={name} disabled>
                  {name}
                </option>
              )}
              {roster.value?.profiles.map(profile => (
                <option key={profile.name} value={profile.name}>
                  {profile.display_name ||
                    (profile.name === 'default' ? t.t('skills.plugins.defaultProfile') : profile.name)}
                </option>
              ))}
            </select>
          </label>
        </header>
        {agent ? (
          page === 'connections' ? (
            <Connections key={name} profile={name} query={query} />
          ) : (
            <Catalog key={JSON.stringify([name, query['review']])} profile={name} query={query} />
          )
        ) : (
          <p role="alert">
            {roster.status === 'loading' ? t.t('skills.loading') : t.t('profiles.notServedHere')}
          </p>
        )}
      </div>
    </section>
  )
}

type CatalogProps = PageProps & { readonly profile: string }

const Connections = ({ profile, query }: CatalogProps) => {
  const { t, navigate } = useServices()
  const catalog = useInventory(profile, servers)
  const [search, setSearch] = useState('')
  return (
    <Tabs.Root
      value={query['tab'] === 'messaging' ? 'messaging' : 'connectors'}
      onValueChange={tab => navigate({ kind: 'page', page: 'connections', query: { ...query, tab } })}
    >
      <Tabs.List className="cap-tabs" aria-label={t.t('features.connections.page.title')}>
        <Tabs.Trigger value="connectors">{t.t('features.connections.page.appsTab')}</Tabs.Trigger>
        <Tabs.Trigger value="messaging">{t.t('sidebar.nav.messaging')}</Tabs.Trigger>
      </Tabs.List>
      <Tabs.Content value="messaging">
        <MessagingPage embedded query={query} />
      </Tabs.Content>
      <Tabs.Content value="connectors">
        <Apps catalog={catalog} profile={profile} search={search} setSearch={setSearch} />
      </Tabs.Content>
    </Tabs.Root>
  )
}

const Apps = ({
  catalog,
  profile,
  search,
  setSearch,
}: {
  readonly catalog: Inventory<McpServers>
  readonly profile: string
  readonly search: string
  readonly setSearch: (value: string) => void
}) => {
  const { t } = useServices()
  const hosted = useHosted(profile)
  const needle = search.trim().toLowerCase()
  return (
    <>
      <Search
        active={catalog}
        reload={() => {
          void hosted.refresh()
          void catalog.refresh()
        }}
        search={search}
        setSearch={setSearch}
        placeholder={t.t('connectors.search')}
      />
      <HostedApps apps={hosted} profile={profile} needle={needle}>
        <Mcp
          profile={profile}
          catalog={catalog}
          needle={needle}
          hosted={Boolean(hosted.value?.connectors.length)}
        />
      </HostedApps>
    </>
  )
}

const Catalog = ({ query, profile }: CatalogProps) => {
  const { t, navigate, slashCommands } = useServices()
  const installed = useInventory(profile, skills)
  const toolsets = useInventory(profile, tools)
  const extensions = useInventory(profile, plugins)
  const connectors = useInventory(profile, servers)
  // The tabs share a profile and stay mounted across navigation. A plugin can contribute
  // to all three other catalogs and the chat's command palette.
  const refreshContributions = () => {
    void installed.refresh()
    void toolsets.refresh()
    void connectors.refresh()
    void slashCommands(profile).load(profile)
  }
  const tab = query['tab']
  const current =
    tab === 'hub' || tab === 'skills'
      ? 'skills'
      : tab === 'toolsets' || tab === 'connectors'
        ? tab
        : 'plugins'
  const active = { skills: installed, toolsets, plugins: extensions, connectors }[current]
  const [search, setSearch] = useState('')
  const placeholder = t.t(
    (
      {
        skills: 'skills.searchSkills',
        toolsets: 'skills.searchToolsets',
        plugins: 'catalog.searchPlugins',
        connectors: 'connectors.search',
      } as const
    )[current],
  )
  const needle = search.trim().toLowerCase()
  const reload = () => {
    void active.refresh()
    if (current === 'skills') void slashCommands(profile).load(profile)
  }
  return (
    <Tabs.Root
      value={current}
      onValueChange={value => {
        setSearch('')
        navigate({ kind: 'page', page: 'capabilities', query: { ...query, tab: value } })
      }}
    >
      <Tabs.List className="cap-tabs" aria-label={t.t('sidebar.nav.capabilities')}>
        <Tabs.Trigger value="plugins">
          {t.t('skills.tabPlugins')} <small>{extensions.value?.length}</small>
        </Tabs.Trigger>
        <Tabs.Trigger value="skills">
          {t.t('skills.tabSkills')} <small>{installed.value?.length}</small>
        </Tabs.Trigger>
        {(t.shell === 'classic' || current === 'connectors') && (
          <Tabs.Trigger value="connectors">{t.t('connectorsPage.title')}</Tabs.Trigger>
        )}
        <Tabs.Trigger value="toolsets">
          {t.t('skills.tabToolsets')} <small>{toolsets.value?.length}</small>
        </Tabs.Trigger>
      </Tabs.List>
      {current !== 'connectors' && (
        <Search
          active={active}
          reload={reload}
          placeholder={placeholder}
          search={search}
          setSearch={setSearch}
        />
      )}
      <Tabs.Content value="connectors">
        <Apps profile={profile} catalog={connectors} search={search} setSearch={setSearch} />
      </Tabs.Content>
      <Tabs.Content value="plugins">
        <Plugins profile={profile} catalog={extensions} needle={needle} changed={refreshContributions} />
      </Tabs.Content>
      <Tabs.Content value="skills">
        <Skills profile={profile} catalog={installed} needle={needle} />
      </Tabs.Content>
      <Tabs.Content value="toolsets">
        <Tools profile={profile} catalog={toolsets} needle={needle} />
      </Tabs.Content>
    </Tabs.Root>
  )
}

interface SearchProps {
  readonly active: { readonly value: unknown; readonly error: string | null }
  readonly reload: () => void
  readonly placeholder: string
  readonly search: string
  readonly setSearch: (value: string) => void
}

const Search = ({ active, reload, placeholder, search, setSearch }: SearchProps) => {
  const { t } = useServices()
  return (
    <>
      <div className="cap-search">
        <Codicon name="search" />
        <input
          type="search"
          aria-label={placeholder}
          placeholder={placeholder}
          value={search}
          onChange={event => setSearch(event.currentTarget.value)}
        />
        <Button size="icon-sm" variant="ghost" aria-label={t.t('common.refresh')} onClick={reload}>
          <Codicon name="refresh" />
        </Button>
      </div>
      {active.error !== null && (
        <p role="alert" className="cap-error">
          {active.error}{' '}
          <Button variant="textStrong" onClick={reload}>
            {t.t('common.retry')}
          </Button>
        </p>
      )}
      {active.value === null && active.error === null && <p role="status">{t.t('skills.loading')}</p>}
    </>
  )
}
