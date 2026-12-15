/**
 * The Hermes Market page (main `capabilities/index.tsx` CapabilitiesView, surface "capabilities", in
 * the redesigned page shell): title, the one-line description with its inline Agent settings link, the
 * agent the page configures on the H1 row, and the Plugins and Skills tabs with their counts. Tools
 * moved to an agent's settings in main; a `?tab=toolsets` link still opens its tab here so a saved deep
 * link keeps working, and an old `?tab=connectors` link goes to Connections, where main moved apps.
 */

import '../capabilities.css'
import './catalog.css'
import './catalog-discovery.css'
import './market-page.css'

import type { Profile, Skill, WireClient } from '@hermes/wire'
import { useEffect, useState, type ReactNode } from 'react'

import { useChatProfile } from '../../app/chat-profile'
import type { PageProps } from '../../app/pages'
import { formatRoute } from '../../app/routes'
import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import { PageSearchShell, PageStickySecondaryControls } from '../../ui/page/page-search-shell'
import { SearchField } from '../../ui/search-field'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '../../ui/select'
import { useInventory } from '../inventory'
import { Skills } from '../skills'
import { Tools, visibleToolsets } from '../tools'
import { PluginsMarket } from './plugins-market'

const skills = async (client: WireClient) => (await client.call('skills.list')).skills
const tools = async (client: WireClient) => visibleToolsets((await client.call('tools.list')).toolsets)
const plugins = async (client: WireClient) => (await client.call('plugins.list')).plugins

type Tab = 'plugins' | 'skills' | 'toolsets'

const tabOf = (value: string | undefined): Tab =>
  value === 'skills' || value === 'hub' ? 'skills' : value === 'toolsets' ? 'toolsets' : 'plugins'

/** main's option labels: the default agent is "Hermes (default)", the others their profile name. */
const agentLabel = (profile: Profile): string =>
  profile.name === 'default' ? 'Hermes (default)' : profile.name

/** The header's agent picker (main CapabilityScopeSelector, `quiet` in the redesigned header). */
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

/** A tab this page still opens but no longer lists (Skills until its catalogue lands, Tools): the
 *  shared search in the bar's second row over the tab's own list. */
const LegacyTab = ({ profile, tab }: { readonly profile: string; readonly tab: 'skills' | 'toolsets' }) => {
  const { t } = useServices()
  const installed = useInventory(profile, skills)
  const toolsets = useInventory(profile, tools)
  const [search, setSearch] = useState('')
  const needle = search.trim().toLowerCase()
  const placeholder = t.t(tab === 'skills' ? 'catalog.searchSkills' : 'skills.searchToolsets')
  return (
    <div className="capabilities-page">
      <PageStickySecondaryControls>
        <div className="catalog-toolbar" data-catalog-toolbar>
          <div className="catalog-toolbar-main">
            <SearchField
              aria-label={placeholder}
              containerClassName="catalog-toolbar-search"
              escapeClears
              onChange={setSearch}
              placeholder={placeholder}
              value={search}
              variant="box"
            />
          </div>
        </div>
      </PageStickySecondaryControls>
      {tab === 'skills' ? (
        <Skills catalog={installed} needle={needle} profile={profile} />
      ) : (
        <Tools catalog={toolsets} needle={needle} profile={profile} />
      )}
    </div>
  )
}

interface ShellProps {
  readonly description: ReactNode
  readonly actions: ReactNode
  readonly tab: Tab
  readonly choose: (tab: string) => void
}

const MarketView = ({
  profile,
  description,
  actions,
  tab,
  choose,
}: ShellProps & { readonly profile: string }) => {
  const { t, slashCommands } = useServices()
  const extensions = useInventory(profile, plugins)
  const installed = useInventory<readonly Skill[]>(profile, skills)
  const refreshContributions = () => {
    void installed.refresh()
    void slashCommands(profile).load(profile)
  }
  // main's usePluginsCount: the agent's plugins that are on.
  const userPlugins = extensions.value?.filter(plugin => plugin.enabled).length ?? null
  const tabs = [
    { id: 'plugins', label: t.t('skills.tabPlugins'), meta: userPlugins },
    { id: 'skills', label: t.t('skills.tabSkills'), meta: installed.value?.length ?? null },
    ...(tab === 'toolsets' ? [{ id: 'toolsets', label: t.t('skills.tabToolsets') }] : []),
  ]
  return (
    <PageSearchShell
      activeTab={tab}
      className="market-page"
      onTabChange={choose}
      pageActions={actions}
      pageDescription={description}
      pageTitle="Hermes Market"
      secondaryAction={null}
      tabs={tabs}
    >
      {tab === 'plugins' ? (
        <PluginsMarket catalog={extensions} changed={refreshContributions} profile={profile} />
      ) : (
        <LegacyTab key={tab} profile={profile} tab={tab} />
      )}
    </PageSearchShell>
  )
}

export const MarketPage = ({ query }: PageProps) => {
  const { profiles, t, navigate, backends } = useServices()
  useEffect(() => {
    if (query['tab'] === 'connectors') navigate({ kind: 'page', page: 'connections', query })
  }, [navigate, query])
  const current = useChatProfile()
  const roster = useStore(profiles.state)
  const name = query['agentProfile'] ?? query['profile'] ?? current
  const connection = query['connection'] || backends.connection
  const agent = connection === backends.connection && roster.value?.profiles.find(item => item.name === name)
  const tab = tabOf(query['tab'])
  const go = (next: Readonly<Record<string, string>>) =>
    navigate({ kind: 'page', page: 'capabilities', query: { ...query, ...next } })
  const settingsHref =
    '#' +
    formatRoute({
      kind: 'page',
      page: 'settings',
      query: {
        agentProfile: name,
        panel: 'capabilities',
        tab: tab === 'toolsets' ? 'tools' : tab,
        connection,
      },
    })
  const description = (
    <>
      {t.t('features.capabilitiesPage.what')}
      {t.t('features.capabilitiesPage.beforeAgentSettings')}
      <a className="page-description-link" href={settingsHref}>
        {t.t('skills.openAgentSettings')}
      </a>
      {t.t('features.capabilitiesPage.afterAgentSettings')}
    </>
  )
  const actions = (
    <ScopeSelect
      onChange={profile => go({ connection: backends.connection, agentProfile: profile })}
      profiles={roster.value?.profiles ?? []}
      value={name}
    />
  )
  return agent ? (
    <MarketView
      actions={actions}
      choose={id => go({ tab: id })}
      description={description}
      key={JSON.stringify([name, query['review']])}
      profile={name}
      tab={tab}
    />
  ) : (
    <PageSearchShell
      className="market-page"
      pageActions={actions}
      pageDescription={description}
      pageTitle="Hermes Market"
    >
      <p className="capabilities-page" role="alert">
        {roster.status === 'loading' ? t.t('skills.loading') : t.t('profiles.notServedHere')}
      </p>
    </PageSearchShell>
  )
}
