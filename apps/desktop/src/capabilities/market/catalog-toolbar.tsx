/**
 * The catalogue's tools row and its load alert on main's markup (main `catalog/catalog-filter-bar.tsx`
 * CatalogToolbar, `catalog-browser.tsx` CatalogSortMenu, `catalog-alert.tsx`): search, the All /
 * Installed quick filter with its count, Filters (tier and category facets) and Sort, a polite
 * live region for the result count, and the chips that undo each active constraint.
 */

import { useState, type ReactNode } from 'react'

import { useServices } from '../../app/services'
import { Alert, AlertDescription, AlertTitle } from '../../ui/alert'
import { Button } from '../../ui/button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuTrigger,
} from '../../ui/dropdown-menu'
import { Codicon } from '../../ui/icon'
import { Popover, PopoverContent, PopoverTrigger } from '../../ui/popover'
import { SearchField } from '../../ui/search-field'
import { SegmentedControl } from '../../ui/segmented-control'
import { catalogLabel, type CatalogKind, type CatalogSort, type PluginTier } from './entries'

export interface CatalogFacets {
  readonly installedOnly: boolean
  readonly tiers: readonly PluginTier[]
  readonly categories: readonly string[]
}

export const NO_FACETS: CatalogFacets = { installedOnly: false, tiers: [], categories: [] }

const toggle = <T,>(values: readonly T[], value: T): T[] =>
  values.includes(value) ? values.filter(item => item !== value) : [...values, value]

/** A load failure above the results that keeps what is already shown. */
export const CatalogAlert = ({
  title,
  children,
  onRetry,
}: {
  readonly title: string
  readonly children?: ReactNode
  readonly onRetry: () => void
}) => {
  const { t } = useServices()
  const [dismissed, setDismissed] = useState(false)
  if (dismissed) return null
  return (
    <Alert className="mx-6 w-auto shrink-0 pr-12" variant="warning">
      <Codicon name="warning" />
      <AlertTitle>{title}</AlertTitle>
      <Button
        aria-label={t.t('common.close')}
        className="absolute top-3 right-3"
        onClick={() => setDismissed(true)}
        size="icon-xs"
        variant="ghost"
      >
        <Codicon name="close" />
      </Button>
      <AlertDescription>
        {children}
        <Button onClick={onRetry} size="xs" variant="text">
          {t.t('catalog.retry')}
        </Button>
      </AlertDescription>
    </Alert>
  )
}

const SORT_LABEL = {
  discover: 'catalog.featured',
  name: 'catalog.alphabetical',
  relevance: 'catalog.relevance',
} as const

const SortMenu = ({
  active,
  value,
  options,
  onChange,
}: {
  readonly active: boolean
  readonly value: CatalogSort
  readonly options: readonly CatalogSort[]
  readonly onChange: (value: CatalogSort) => void
}) => {
  const { t } = useServices()
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          aria-label={
            active ? t.t('catalog.sortedBy', { label: t.t(SORT_LABEL[value]) }) : t.t('catalog.sortBy')
          }
          className="catalog-toolbar-icon"
          data-active={active || undefined}
          size="icon-sm"
          type="button"
          variant="ghost"
        >
          <Codicon name="arrow-swap" />
          {active && <span aria-hidden className="catalog-dot" />}
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end">
        <DropdownMenuRadioGroup onValueChange={next => onChange(next as CatalogSort)} value={value}>
          {options.map(option => (
            <DropdownMenuRadioItem key={option} value={option}>
              {t.t(SORT_LABEL[option])}
            </DropdownMenuRadioItem>
          ))}
        </DropdownMenuRadioGroup>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

interface CatalogToolbarProps {
  readonly kind: CatalogKind
  readonly query: string
  readonly onQueryChange: (value: string) => void
  readonly facets: CatalogFacets
  readonly onFacets: (next: CatalogFacets) => void
  readonly installedCount: number
  readonly resultCount: number
  readonly categories: readonly string[]
  readonly tiers: readonly PluginTier[]
  readonly sort: CatalogSort
  readonly sortActive: boolean
  readonly sortOptions: readonly CatalogSort[]
  readonly onSort: (value: CatalogSort) => void
  readonly onClear: () => void
}

export const CatalogToolbar = ({
  kind,
  query,
  onQueryChange,
  facets,
  onFacets,
  installedCount,
  resultCount,
  categories,
  tiers,
  sort,
  sortActive,
  sortOptions,
  onSort,
  onClear,
}: CatalogToolbarProps) => {
  const { t } = useServices()
  const [filtersOpen, setFiltersOpen] = useState(false)
  const activeCount = facets.categories.length + facets.tiers.length
  const search = t.t(kind === 'plugins' ? 'catalog.searchPlugins' : 'catalog.searchSkills')
  const chips = [
    ...facets.tiers.map(tier => ({
      key: `tier:${tier}`,
      label: t.t(`catalog.tierLabels.${tier}`),
      remove: () => onFacets({ ...facets, tiers: toggle(facets.tiers, tier) }),
    })),
    ...facets.categories.map(category => ({
      key: `category:${category}`,
      label: catalogLabel(category),
      remove: () => onFacets({ ...facets, categories: toggle(facets.categories, category) }),
    })),
    ...(sortActive
      ? [
          {
            key: 'sort',
            label: t.t('catalog.sortedBy', { label: t.t(SORT_LABEL[sort]) }),
            remove: () => onSort(sortOptions[0] ?? 'discover'),
          },
        ]
      : []),
  ]
  return (
    <div className="catalog-toolbar" data-catalog-toolbar>
      <div className="catalog-toolbar-main">
        <SearchField
          aria-label={search}
          containerClassName="catalog-toolbar-search"
          escapeClears
          onChange={onQueryChange}
          placeholder={search}
          value={query}
          variant="box"
        />
        <div className="catalog-quick-filters">
          <SegmentedControl
            onChange={next => onFacets({ ...facets, installedOnly: next === 'installed' })}
            options={[
              { id: 'all', label: t.t('skills.all') },
              {
                id: 'installed',
                label: (
                  <>
                    {t.t('catalog.installed')} <span className="catalog-count">{installedCount}</span>
                  </>
                ),
              },
            ]}
            sizing="content"
            value={facets.installedOnly ? 'installed' : 'all'}
          />
        </div>
        <div className="catalog-toolbar-actions">
          <Popover onOpenChange={setFiltersOpen} open={filtersOpen}>
            <PopoverTrigger asChild>
              <Button
                aria-expanded={filtersOpen}
                aria-label={
                  activeCount > 0
                    ? t.t('catalog.filtersActive', { count: activeCount })
                    : t.t('catalog.filters')
                }
                className="catalog-toolbar-icon"
                data-active={activeCount > 0 || undefined}
                size="icon-sm"
                type="button"
                variant="ghost"
              >
                <Codicon name="filter" />
                {activeCount > 0 && (
                  <span aria-hidden className="catalog-toolbar-badge">
                    {activeCount}
                  </span>
                )}
              </Button>
            </PopoverTrigger>
            <PopoverContent
              align="end"
              aria-label={t.t('catalog.filters')}
              className="w-80 max-w-[calc(100vw-2rem)] p-4"
              side="bottom"
              variant="menu"
            >
              <div
                className="flex max-h-[min(60vh,28rem)] flex-col gap-4 overflow-y-auto"
                data-catalog-expanded-filters
              >
                <div className="flex items-center justify-between gap-3">
                  <span className="text-sm font-medium">{t.t('catalog.filters')}</span>
                  <Button onClick={onClear} size="inline" variant="text">
                    {t.t('catalog.clearFilters')}
                  </Button>
                </div>
                <span className="text-xs text-(--ui-text-tertiary)">
                  {t.t('catalog.results', { count: resultCount })}
                </span>
                {categories.length > 0 && (
                  <div className="flex flex-col gap-2">
                    <span className="text-xs text-(--ui-text-tertiary)">{t.t('catalog.category')}</span>
                    <div className="flex flex-wrap gap-1.5">
                      {categories.map(category => (
                        <Button
                          aria-pressed={facets.categories.includes(category)}
                          key={category}
                          onClick={() =>
                            onFacets({ ...facets, categories: toggle(facets.categories, category) })
                          }
                          size="xs"
                          variant={facets.categories.includes(category) ? 'default' : 'outline'}
                        >
                          {catalogLabel(category)}
                        </Button>
                      ))}
                    </div>
                  </div>
                )}
                {tiers.length > 0 && (
                  <div className="flex flex-col gap-2">
                    <span className="text-xs text-(--ui-text-tertiary)">{t.t('catalog.tier')}</span>
                    <div className="flex flex-wrap gap-1.5">
                      {tiers.map(tier => (
                        <Button
                          aria-pressed={facets.tiers.includes(tier)}
                          key={tier}
                          onClick={() => onFacets({ ...facets, tiers: toggle(facets.tiers, tier) })}
                          size="xs"
                          variant={facets.tiers.includes(tier) ? 'default' : 'outline'}
                        >
                          {t.t(`catalog.tierLabels.${tier}`)}
                        </Button>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            </PopoverContent>
          </Popover>
          <SortMenu active={sortActive} onChange={onSort} options={sortOptions} value={sort} />
        </div>
      </div>
      {(chips.length > 0 || facets.installedOnly) && (
        <div className="catalog-constraints" data-catalog-constraints>
          {chips.map(chip => (
            <span className="catalog-chip" key={chip.key}>
              <span className="catalog-chip-label">{chip.label}</span>
              <button
                aria-label={`${t.t('common.remove')}: ${chip.label}`}
                className="catalog-chip-remove"
                onClick={chip.remove}
                type="button"
              >
                <Codicon name="close" />
              </button>
            </span>
          ))}
          <Button onClick={onClear} size="inline" variant="text">
            {t.t('catalog.clearFilters')}
          </Button>
        </div>
      )}
      {/* The one live region for the filtered count. */}
      <span aria-live="polite" className="sr-only">
        {t.t('catalog.results', { count: resultCount })}
      </span>
    </div>
  )
}
