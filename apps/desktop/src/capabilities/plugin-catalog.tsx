/** Browse the release catalog without contacting a repository. A selection opens its
 * source and commit first. Only a separate review action asks the selected agent to fetch it. */
import type { PluginInfo, PluginOffer, SearchPlugins, WireClient } from '@hermes/wire'
import { useCallback, useState } from 'react'

import { useServices } from '../app/services'
import { Button } from '../ui/button'
import { Input } from '../ui/input'
import { useInventory } from './inventory'

const tiers = ['all', 'included', 'official', 'verified', 'community'] as const
const limit = 12

interface CatalogProps {
  readonly profile: string
  readonly installed: readonly PluginInfo[]
  readonly select: (offer: PluginOffer) => void
}

export const PluginCatalog = ({ profile, installed, select }: CatalogProps) => {
  const { t } = useServices()
  const [query, edit] = useState('')
  const [filter, search] = useState<SearchPlugins>({ query: '', tier: 'all', page: 1, limit })
  const load = useCallback((client: WireClient) => client.call('plugins.search', filter), [filter])
  const { value, disabled, error, refresh } = useInventory(profile, load)
  const page = filter.page ?? 1
  const tierName = (tier: string) => {
    switch (tier) {
      case 'included':
        return 'Included with Hermes'
      case 'official':
        return t.t('catalog.tierLabels.official')
      case 'verified':
        return t.t('catalog.tierLabels.verified')
      case 'community':
        return t.t('catalog.tierLabels.community')
      default:
        return t.t('catalog.allSources')
    }
  }
  return (
    <div className="grid gap-3 text-xs">
      <form
        className="flex flex-wrap items-center gap-2"
        onSubmit={event => {
          event.preventDefault()
          search({ ...filter, query: query.trim(), page: 1 })
        }}
      >
        <Input
          name="plugin-query"
          type="search"
          value={query}
          className="min-w-36 flex-1"
          placeholder={t.t('catalog.searchPlugins')}
          aria-label={t.t('catalog.searchPlugins')}
          onChange={event => edit(event.currentTarget.value)}
        />
        <select
          aria-label={t.t('catalog.tier')}
          name="plugin-tier"
          className="rounded bg-(--ui-bg-quaternary) p-1.5"
          value={filter.tier}
          onChange={event => {
            const tier = tiers.find(item => item === event.currentTarget.value)
            if (tier) search({ ...filter, tier, page: 1, query: query.trim() })
          }}
        >
          {tiers.map(tier => (
            <option key={tier} value={tier}>
              {tierName(tier)}
            </option>
          ))}
        </select>
        <Button type="submit" loading={disabled} disabled={disabled}>
          {t.t('skills.hub.search')}
        </Button>
      </form>
      <p className="text-(--ui-text-secondary)">{t.t('catalog.snapshotHint')}</p>
      {error && (
        <div role="alert" className="cap-error">
          {error}
          <Button variant="ghost" onClick={() => void refresh()}>
            {t.t('catalog.retry')}
          </Button>
        </div>
      )}
      {value && (
        <>
          <p role="status">
            {value.total ? t.t('catalog.results', { count: value.total }) : t.t('catalog.noResults')}
          </p>
          <div key={page} className="grid max-h-[40vh] gap-1 overflow-auto">
            {value.plugins.map(offer => {
              const present = installed.some(item => item.id === offer.id)
              return (
                <button
                  type="button"
                  key={offer.id}
                  data-catalog-plugin={offer.id}
                  disabled={disabled || present}
                  onClick={() => select(offer)}
                  className="grid gap-1 rounded-md p-2 text-start wrap-anywhere enabled:hover:bg-(--ui-bg-hover) disabled:opacity-60"
                >
                  <span className="flex flex-wrap items-center gap-2">
                    <strong>{offer.title}</strong>
                    {offer.version}
                    <span className="ms-auto text-(--ui-text-secondary)">
                      {present ? t.t('catalog.installed') : tierName(offer.tier)}
                    </span>
                  </span>
                  <span className="line-clamp-2 text-(--ui-text-secondary)">{offer.description}</span>
                  {offer.maintainer && <small>{offer.maintainer}</small>}
                </button>
              )
            })}
          </div>
          {value.total > limit && (
            <div className="flex items-center justify-center gap-2">
              <Button
                variant="ghost"
                disabled={disabled || page <= 1}
                onClick={() => search({ ...filter, page: page - 1 })}
              >
                {t.t('ui.pagination.previous')}
              </Button>
              {page} / {Math.ceil(value.total / limit)}
              <Button
                variant="ghost"
                disabled={disabled || page * limit >= value.total}
                onClick={() => search({ ...filter, page: page + 1 })}
              >
                {t.t('ui.pagination.next')}
              </Button>
            </div>
          )}
        </>
      )}
    </div>
  )
}

export const PluginSource = ({ offer }: { readonly offer: PluginOffer }) => {
  const { t } = useServices()
  return (
    <div className="grid gap-2 text-xs select-text wrap-anywhere">
      <strong>
        {offer.title} · {offer.id} {offer.version}
      </strong>
      <p>{offer.description}</p>
      {offer.tools.length > 0 && (
        <div>
          {t.t('catalog.tools')} · {offer.tools.join(', ')}
        </div>
      )}
      {offer.repository ? (
        <>
          <div>
            {t.t('catalog.repository')} · {offer.repository}
            {offer.subdir && ' / ' + offer.subdir}
          </div>
          <div>
            {t.t('catalog.pinned')} · <code>{offer.ref}</code>
          </div>
          <p>
            Review downloads this revision to check the plugin manifest and compatibility. No plugin code runs
            during review.
          </p>
        </>
      ) : (
        <p>Included with Hermes. Review and installation work offline.</p>
      )}
    </div>
  )
}
