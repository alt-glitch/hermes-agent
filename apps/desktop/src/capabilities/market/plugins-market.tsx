/**
 * Hermes Market > Plugins (main `capabilities/plugins/plugins-tab.tsx` + `catalog/catalog-browser.tsx`
 * in the redesigned page): the agent's installed plugins merged with the release catalogue, one
 * discovery page (featured, tiers, categories) or a filtered grid, a card per plugin whose switch
 * turns an installed one on or off and whose body opens it. Installing and enabling always go through
 * the reviewed-revision dialogs (`../plugins.tsx`); the tab row carries Install from Git and the
 * plugin options menu.
 */

import type { PluginInfo, PluginOffer, WireClient } from '@hermes/wire'
import { useCallback, useEffect, useMemo, useState, type CSSProperties } from 'react'

import { useServices } from '../../app/services'
import { DesktopInventory } from '../../plugins/inventory'
import { Button } from '../../ui/button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuTrigger,
} from '../../ui/dropdown-menu'
import { Codicon } from '../../ui/icon'
import { PageStickySecondaryControls, PageStickyTabTrailing } from '../../ui/page/page-search-shell'
import { type Inventory } from '../inventory'
import { PluginDialog, usePluginPanel } from '../plugins'
import { CatalogCard, CatalogSwitch } from './catalog-card'
import { CatalogDiscovery } from './catalog-discovery'
import { CatalogAlert, CatalogToolbar, NO_FACETS, type CatalogFacets } from './catalog-toolbar'
import {
  matches,
  mergeEntries,
  pluginTier,
  sortEntries,
  sortOptions,
  type CardVariant,
  type CatalogEntry,
  type CatalogSort,
  type PluginTier,
} from './entries'

/** The release catalogue's tiers, read whole (each is small) except community, read a few pages at a
 *  time: the wire pages at 50 (`plugins.search`). `included` is the ports this release ships. */
const PAGE = 50
const COMMUNITY_PAGES = 3

type Tier = 'included' | 'official' | 'verified' | 'community'

const readTier = async (client: WireClient, tier: Tier, pages: number): Promise<PluginOffer[]> => {
  const first = await client.call('plugins.search', { tier, limit: PAGE, page: 1 })
  const more = Math.min(pages, Math.ceil(first.total / PAGE)) - 1
  const rest = await Promise.all(
    Array.from({ length: Math.max(0, more) }, (_, index) =>
      client.call('plugins.search', { tier, limit: PAGE, page: index + 2 }),
    ),
  )
  return [first, ...rest].flatMap(page => page.plugins)
}

type Feed =
  | { readonly status: 'loading' }
  | { readonly status: 'ready'; readonly offers: readonly PluginOffer[] }
  | { readonly status: 'failed'; readonly message: string }

const describe = (error: unknown): string => (error instanceof Error ? error.message : String(error))

/** The catalogue for one agent: the included ports, official and verified whole, the first community
 *  pages; and, while searching, the release's best matches for the query across every tier (the
 *  community shelf holds only its first pages, main's feed held all of it). */
const useCatalogFeed = (profile: string, query: string) => {
  const { backends } = useServices()
  const [feed, setFeed] = useState<Feed>({ status: 'loading' })
  const [found, setFound] = useState<readonly PluginOffer[]>([])
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    let live = true
    setFeed(previous => (previous.status === 'ready' ? previous : { status: 'loading' }))
    backends
      .client(profile)
      .then(client =>
        Promise.all([
          readTier(client, 'included', 1),
          readTier(client, 'official', 1),
          readTier(client, 'verified', 1),
          readTier(client, 'community', COMMUNITY_PAGES),
        ]),
      )
      .then(
        tiers => live && setFeed({ status: 'ready', offers: tiers.flat() }),
        (error: unknown) => live && setFeed({ status: 'failed', message: describe(error) }),
      )
    return () => {
      live = false
    }
  }, [backends, profile, attempt])
  const needle = query.trim()
  useEffect(() => {
    if (!needle || feed.status !== 'ready') {
      setFound([])
      return
    }
    let live = true
    const timer = setTimeout(() => {
      void backends
        .client(profile)
        .then(client => client.call('plugins.search', { query: needle, limit: PAGE }))
        .then(
          result => live && setFound(result.plugins),
          () => live && setFound([]),
        )
    }, 150)
    return () => {
      live = false
      clearTimeout(timer)
    }
  }, [backends, profile, needle, feed.status])
  const offers = useMemo(
    () =>
      feed.status === 'ready'
        ? [...feed.offers, ...found.filter(offer => !feed.offers.some(known => known.id === offer.id))]
        : [],
    [feed, found],
  )
  return { feed, offers, retry: () => setAttempt(value => value + 1) }
}

const OptionsMenu = ({ onReload }: { readonly onReload: () => void }) => {
  const { t } = useServices()
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button aria-label={t.t('skills.plugins.pluginOptions')} size="icon-sm" type="button" variant="ghost">
          <Codicon name="ellipsis" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-64">
        <DropdownMenuLabel>{t.t('skills.plugins.localFilesSection')}</DropdownMenuLabel>
        <DropdownMenuItem onSelect={onReload}>
          <Codicon name="refresh" />
          <span className="flex min-w-0 flex-1 flex-col">
            <span>{t.t('skills.plugins.reloadLocalPlugins')}</span>
            <span className="text-(--ui-text-tertiary)">{t.t('skills.plugins.reloadLocalPluginsHint')}</span>
          </span>
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

export const PluginsMarket = ({
  profile,
  catalog,
  changed,
}: {
  readonly profile: string
  readonly catalog: Inventory<readonly PluginInfo[]>
  readonly changed: () => void
}) => {
  const { t } = useServices()
  const [panel, show] = usePluginPanel(profile)
  const [query, setQuery] = useState('')
  const { feed, offers, retry } = useCatalogFeed(profile, query)
  const [facets, setFacets] = useState<CatalogFacets>(NO_FACETS)
  const [sortChoice, setSortChoice] = useState<CatalogSort | null>(null)
  const installed = catalog.value
  const entries = useMemo(() => mergeEntries(installed ?? [], offers), [installed, offers])
  const options = sortOptions(query)
  const sort = sortChoice !== null && options.includes(sortChoice) ? sortChoice : (options[0] ?? 'discover')
  const filtered = sortEntries(
    entries.filter(
      entry =>
        matches(entry, query) &&
        (!facets.installedOnly || entry.installed !== null) &&
        (facets.tiers.length === 0 || facets.tiers.includes(pluginTier(entry))) &&
        (facets.categories.length === 0 || facets.categories.includes(entry.category)),
    ),
    sort,
    query,
  )
  const discover =
    sort === 'discover' && !query.trim() && !facets.installedOnly && facets.categories.length === 0
  const categories = [...new Set(entries.map(entry => entry.category).filter(Boolean))].toSorted()
  const tiers = (['official', 'verified', 'community'] as const).filter(tier =>
    entries.some(entry => pluginTier(entry) === tier),
  )
  const clear = () => {
    setQuery('')
    setFacets(NO_FACETS)
    setSortChoice(null)
  }

  const setEnabled = (plugin: PluginInfo, enabled: boolean) => {
    if (enabled) {
      show({ kind: 'enable', plugin })
      return
    }
    void catalog
      .write(client =>
        client.call('plugins.enable', { plugin: plugin.id, revision: plugin.revision, enabled }),
      )
      .then(done => done && changed())
  }
  const action = (entry: CatalogEntry, labeled: boolean) =>
    entry.installed ? (
      <CatalogSwitch
        aria-label={entry.name}
        checked={entry.installed.enabled}
        disabled={catalog.disabled || (!entry.installed.enabled && !entry.installed.compatible)}
        onCheckedChange={enabled => entry.installed && setEnabled(entry.installed, enabled)}
      />
    ) : entry.offer ? (
      <Button
        aria-label={`${t.t(labeled ? 'catalog.install' : 'catalog.add')} ${entry.name}`}
        disabled={catalog.disabled}
        onClick={() => entry.offer && show({ kind: 'install', offer: entry.offer })}
        size={labeled ? 'xs' : 'icon-xs'}
        variant={labeled ? 'outline' : 'ghost'}
      >
        <Codicon name="add" />
        {labeled && t.t('catalog.install')}
      </Button>
    ) : null
  const open = useCallback(
    (entry: CatalogEntry) => {
      if (entry.installed) show({ kind: 'about', plugin: entry.installed })
      else if (entry.offer) show({ kind: 'install', offer: entry.offer })
    },
    [show],
  )
  const card = (entry: CatalogEntry, index: number, variant: CardVariant, placement?: CSSProperties) => (
    <CatalogCard
      accentIndex={index}
      action={action(entry, variant === 'hero')}
      entry={entry}
      key={entry.id}
      onOpen={open}
      variant={variant}
      {...(placement === undefined ? {} : { style: placement })}
    />
  )

  return (
    <div className="@container/catalog flex h-full min-h-0 min-w-0" data-catalog="plugins">
      <div className="flex min-h-0 min-w-0 flex-1 flex-col" data-catalog-results>
        <PageStickyTabTrailing>
          <Button
            aria-label={t.t('settings.plugins.installModal.installFromGit')}
            disabled={catalog.disabled}
            onClick={() => show({ kind: 'install' })}
            size="icon-sm"
            type="button"
            variant="ghost"
          >
            <Codicon name="add" />
          </Button>
          <OptionsMenu
            onReload={() => {
              void catalog.refresh()
              changed()
            }}
          />
        </PageStickyTabTrailing>
        <PageStickySecondaryControls>
          <CatalogToolbar
            categories={categories}
            facets={facets}
            installedCount={entries.filter(entry => entry.installed !== null).length}
            kind="plugins"
            onClear={clear}
            onFacets={setFacets}
            onQueryChange={setQuery}
            onSort={setSortChoice}
            query={query}
            resultCount={filtered.length}
            sort={sort}
            sortActive={sortChoice !== null && sortChoice !== options[0]}
            sortOptions={options}
            tiers={tiers as readonly PluginTier[]}
          />
        </PageStickySecondaryControls>
        {catalog.error !== null && (
          <CatalogAlert onRetry={() => void catalog.refresh()} title={t.t('skills.plugins.loadFailed')}>
            {catalog.error}
          </CatalogAlert>
        )}
        {feed.status === 'failed' && (
          <CatalogAlert onRetry={retry} title={t.t('catalog.loadFailed')}>
            {feed.message}
          </CatalogAlert>
        )}
        <DesktopInventory needle={query.trim().toLowerCase()} />
        <div className="min-h-0 flex-1">
          {installed === null && feed.status === 'loading' ? (
            <p role="status" className="px-6">
              {t.t('skills.loading')}
            </p>
          ) : filtered.length === 0 ? (
            <div className="catalog-filtered-results grid justify-items-start gap-2">
              <p>{t.t(entries.length ? 'catalog.noResults' : 'skills.plugins.empty')}</p>
              {entries.length > 0 && (
                <Button onClick={clear} size="sm" variant="outline">
                  {t.t('catalog.clearFilters')}
                </Button>
              )}
            </div>
          ) : discover ? (
            <CatalogDiscovery
              card={card}
              entries={filtered}
              kind="plugins"
              onCategory={category => setFacets({ ...facets, categories: [category] })}
            />
          ) : (
            <div className="catalog-filtered-results">
              <div className="catalog-grid">
                {filtered.map((entry, index) => card(entry, index, 'default'))}
              </div>
            </div>
          )}
        </div>
      </div>
      {panel && (
        <PluginDialog catalog={catalog} changed={changed} panel={panel} profile={profile} show={show} />
      )}
    </div>
  )
}
