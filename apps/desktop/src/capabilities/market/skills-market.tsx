/**
 * Hermes Market > Skills (main `capabilities/skills/skills-tab.tsx` + `catalog/skill-catalog.tsx` over
 * `catalog-browser.tsx`, in the redesigned page): the agent's skills merged with the official optional
 * skills it can add, one discovery page (featured, category shelves) or a filtered grid, a card per
 * skill whose switch turns an installed one on or off and whose body opens it. The tab row carries
 * Hub search (main's library search, `hermes skills search`), the Hub updates review and the bulk
 * menu (All on/off and Disable unused, over the whole agent, never a filtered view).
 *
 * Not built: main also lists the public ~100k-skill snapshot the docs site publishes; here the Hub is
 * reached through Hub search, which asks the same registries through the backend.
 */

import type { Skill, SkillOffer, WireClient } from '@hermes/wire'
import { useCallback, useMemo, useState, type CSSProperties } from 'react'

import { useInstallLink } from '../../app/deep-link-relay'
import { useServices } from '../../app/services'
import { Button } from '../../ui/button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '../../ui/dropdown-menu'
import { Codicon } from '../../ui/icon'
import { PageStickySecondaryControls, PageStickyTabTrailing } from '../../ui/page/page-search-shell'
import { Switch } from '../../ui/switch'
import { useInventory, type Inventory } from '../inventory'
import { SkillDialog } from '../skill-dialog'
import { SkillOfferDialog } from '../skill-offer'
import { SkillUpdatesDialog } from '../skill-updates'
import { CatalogCard, CatalogSwitch } from './catalog-card'
import { CatalogDiscovery } from './catalog-discovery'
import { CatalogAlert, CatalogToolbar, NO_FACETS, type CatalogFacets } from './catalog-toolbar'
import {
  isInstalled,
  matches,
  mergeSkillEntries,
  sortEntries,
  sortOptions,
  type CardVariant,
  type CatalogEntry,
  type CatalogSort,
} from './entries'

const officialSkills = async (client: WireClient): Promise<readonly SkillOffer[]> =>
  (await client.call('skills.catalog')).skills

/** main's usageOf: a missing activity record counts as unused, an unreadable one (null) never does. */
const unused = (skill: Skill): boolean => skill.enabled && skill.usage === 0

/** The tab row's bulk menu (main ListStripMenu): the All switch, then Disable unused. */
const BulkMenu = ({
  skills,
  disabled,
  change,
}: {
  readonly skills: readonly Skill[]
  readonly disabled: boolean
  readonly change: (names: readonly string[], enabled: boolean) => void
}) => {
  const { t } = useServices()
  // Essential skills cannot be turned off; they are never part of a bulk change.
  const optional = skills.filter(skill => !skill.essential)
  const all = optional.length > 0 && optional.every(skill => skill.enabled)
  const idle = optional.filter(unused)
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          aria-label={t.t('skills.tabSkills')}
          data-skills-bulk-menu
          size="icon-sm"
          type="button"
          variant="ghost"
        >
          <Codicon name="kebab-vertical" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-44">
        <DropdownMenuItem
          disabled={disabled || optional.length === 0}
          onSelect={event => {
            // Keep the menu open so the switch is seen flipping.
            event.preventDefault()
            change(
              optional.filter(skill => skill.enabled === all).map(skill => skill.name),
              !all,
            )
          }}
        >
          <span className="min-w-0 flex-1 truncate">{t.t('skills.all')}</span>
          <Switch checked={all} className="pointer-events-none shrink-0" size="xs" tabIndex={-1} />
        </DropdownMenuItem>
        <DropdownMenuItem
          disabled={disabled || idle.length === 0}
          onSelect={() =>
            change(
              idle.map(skill => skill.name),
              false,
            )
          }
        >
          {t.t('skills.disableUnused')}
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

export const SkillsMarket = ({
  profile,
  catalog,
}: {
  readonly profile: string
  readonly catalog: Inventory<readonly Skill[]>
}) => {
  const { t, slashCommands } = useServices()
  const official = useInventory(profile, officialSkills)
  const link = useInstallLink(profile, 'skills')
  const [linked, setLinked] = useState(link?.tab === 'skills')
  const [identifier, preview] = useState<string | null>(link?.tab === 'skills' ? link.identifier : null)
  const [selected, select] = useState<Skill | null>(null)
  const [updates, setUpdates] = useState(false)
  const [query, setQuery] = useState('')
  const [facets, setFacets] = useState<CatalogFacets>(NO_FACETS)
  const [sortChoice, setSortChoice] = useState<CatalogSort | null>(null)
  const installed = catalog.value
  const entries = useMemo(
    () => mergeSkillEntries(installed ?? [], official.value ?? []),
    [installed, official.value],
  )
  const options = sortOptions(query)
  const sort = sortChoice !== null && options.includes(sortChoice) ? sortChoice : (options[0] ?? 'discover')
  const filtered = sortEntries(
    entries.filter(
      entry =>
        matches(entry, query) &&
        (!facets.installedOnly || isInstalled(entry)) &&
        (facets.categories.length === 0 || facets.categories.includes(entry.category)),
    ),
    sort,
    query,
  )
  const discover =
    sort === 'discover' && !query.trim() && !facets.installedOnly && facets.categories.length === 0
  const categories = [...new Set(entries.map(entry => entry.category).filter(Boolean))].toSorted()
  const clear = () => {
    setQuery('')
    setFacets(NO_FACETS)
    setSortChoice(null)
  }
  const refresh = async () => {
    await Promise.all([catalog.refresh(), official.refresh(), slashCommands(profile).load(profile)])
  }
  const change = (names: readonly string[], enabled: boolean) => {
    if (names.length === 0) return
    void catalog.write(async client => {
      await client.call('skills.set_enabled', { names, enabled })
      await slashCommands(profile).load(profile)
    })
  }
  const action = (entry: CatalogEntry, labeled: boolean) =>
    entry.skill ? (
      <span className="inline-flex items-center gap-2">
        {entry.skill.locked && (
          <span
            aria-label={t.t('skills.locked')}
            className="inline-flex text-(--ui-text-tertiary)"
            data-slot="skill-locked-indicator"
            role="img"
            title={t.t('skills.lockHint')}
          >
            <Codicon name="lock" />
          </span>
        )}
        <CatalogSwitch
          aria-label={entry.skill.name}
          checked={entry.skill.enabled}
          disabled={catalog.disabled || entry.skill.essential}
          onCheckedChange={enabled => entry.skill && change([entry.skill.name], enabled)}
        />
      </span>
    ) : entry.skillOffer ? (
      <Button
        aria-label={`${t.t(labeled ? 'catalog.install' : 'catalog.add')} ${entry.name}`}
        disabled={catalog.disabled}
        onClick={() => entry.skillOffer && preview(entry.skillOffer.identifier)}
        size={labeled ? 'xs' : 'icon-xs'}
        variant={labeled ? 'outline' : 'ghost'}
      >
        <Codicon name="add" />
        {labeled && t.t('catalog.install')}
      </Button>
    ) : null
  const open = useCallback((entry: CatalogEntry) => {
    if (entry.skill) select(entry.skill)
    else if (entry.skillOffer) preview(entry.skillOffer.identifier)
  }, [])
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
    <div className="@container/catalog flex h-full min-h-0 min-w-0" data-catalog="skills">
      <div className="flex min-h-0 min-w-0 flex-1 flex-col" data-catalog-results>
        <PageStickyTabTrailing>
          <Button
            aria-label={t.t('skills.hub.searchPlaceholder')}
            disabled={catalog.disabled}
            onClick={() => preview('')}
            size="icon-sm"
            type="button"
            variant="ghost"
          >
            <Codicon name="add" />
          </Button>
          <Button
            aria-label={t.t('skills.hub.updateAll')}
            onClick={() => setUpdates(true)}
            size="icon-sm"
            type="button"
            variant="ghost"
          >
            <Codicon name="refresh" />
          </Button>
          <BulkMenu change={change} disabled={catalog.disabled} skills={installed ?? []} />
        </PageStickyTabTrailing>
        <PageStickySecondaryControls>
          <CatalogToolbar
            categories={categories}
            facets={facets}
            installedCount={entries.filter(isInstalled).length}
            kind="skills"
            onClear={clear}
            onFacets={setFacets}
            onQueryChange={setQuery}
            onSort={setSortChoice}
            query={query}
            resultCount={filtered.length}
            sort={sort}
            sortActive={sortChoice !== null && sortChoice !== options[0]}
            sortOptions={options}
            tiers={[]}
          />
        </PageStickySecondaryControls>
        {catalog.error !== null && (
          <CatalogAlert onRetry={() => void catalog.refresh()} title={t.t('skills.skillsLoadFailed')}>
            {catalog.error}
          </CatalogAlert>
        )}
        {official.error !== null && (
          <CatalogAlert onRetry={() => void official.refresh()} title={t.t('catalog.loadFailed')}>
            {official.error}
          </CatalogAlert>
        )}
        <div className="min-h-0 flex-1">
          {installed === null ? (
            <p role="status" className="px-6">
              {t.t('skills.loading')}
            </p>
          ) : filtered.length === 0 ? (
            <div className="catalog-filtered-results grid justify-items-start gap-2">
              <p>
                {entries.length
                  ? t.t('catalog.noResults')
                  : `${t.t('skills.noSkillsTitle')} ${t.t('skills.noSkillsDesc')}`}
              </p>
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
              kind="skills"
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
      {updates && <SkillUpdatesDialog close={() => setUpdates(false)} profile={profile} refresh={refresh} />}
      {identifier !== null && (
        <SkillOfferDialog
          close={() => {
            setLinked(false)
            preview(null)
          }}
          fromLink={linked}
          identifier={identifier}
          profile={profile}
          refresh={refresh}
        />
      )}
      {selected && (
        <SkillDialog
          close={() => select(null)}
          profile={profile}
          refresh={refresh}
          skill={installed?.find(row => row.name === selected.name) ?? selected}
        />
      )}
    </div>
  )
}
