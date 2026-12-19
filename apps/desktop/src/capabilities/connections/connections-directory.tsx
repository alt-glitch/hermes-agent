/**
 * The Connections directory on main's markup (main `connectors/redesign/connections-directory.tsx`
 * and `category-detail.tsx`): Connected, Google, Suggested for you, then every category in the
 * interface mode's order, each a two-column card of app rows (the mark, a name and one clipped
 * description, and its action), with "See all N" opening the category by subgroup.
 */

import { useState } from 'react'

import { useServices } from '../../app/services'
import { Button } from '../../ui/button'
import { cn } from '../../ui/cn'
import { Codicon } from '../../ui/icon'
import { PageCard, PageSection } from '../../ui/page/page-section'
import { sectionsFor, subgroupsFor, type AppCard, type CardFilter, type CardSection } from './cards'
import { categoryOf, ctaKind, type ConnectionCategoryId, type InterfaceMode } from './taxonomy'

/** The vendor's mark (main `connectorIconUrl`), a monogram where none loads or the app is local. */
export const AppMark = ({ card }: { readonly card: AppCard }) => {
  const [failed, setFailed] = useState(false)
  const url = card.residency === 'hosted' ? `https://logos.composio.dev/api/${card.slug}` : null
  return (
    <span className="conn-logo-tile">
      {url && !failed ? (
        <img
          alt=""
          className="conn-logo-mark"
          decoding="async"
          loading="lazy"
          onError={() => setFailed(true)}
          referrerPolicy="no-referrer"
          src={url}
        />
      ) : (
        <span aria-hidden className="conn-logo-mark">
          {card.name.charAt(0).toUpperCase()}
        </span>
      )}
    </span>
  )
}

export const AppRow = ({
  busy,
  card,
  onCta,
  onOpen,
}: {
  readonly busy: boolean
  readonly card: AppCard
  readonly onCta: (card: AppCard) => void
  readonly onOpen: (card: AppCard) => void
}) => {
  const { t } = useServices()
  const kind = ctaKind(card)
  const category = categoryOf(card)
  const description =
    card.description.trim() ||
    // ChatGPT is the one provider app (cards.ts PROVIDER_APPS); main words it from its own copy.
    (card.provider !== null
      ? t.t('features.connections.provider.descriptions.chatgpt')
      : category === 'other'
        ? t.t('features.connections.sections.other')
        : t.t(`features.connections.categories.${category}.subtitle`))
  return (
    <div className="conn-app-row" data-app={card.slug}>
      <button className="conn-app-trigger" onClick={() => onOpen(card)} type="button">
        <AppMark card={card} />
        <span className="conn-app-text">
          <span className="conn-app-name">{card.name}</span>
          <span className="conn-app-desc">{description}</span>
        </span>
      </button>
      <Button
        className={cn('conn-cta-btn', kind === 'manage' && 'is-manage')}
        disabled={busy}
        onClick={() => onCta(card)}
        size="sm"
        type="button"
        variant="secondary"
      >
        {t.t(busy ? 'features.connections.card.waiting' : `features.connections.card.${kind}`)}
      </Button>
    </div>
  )
}

const title = (t: ReturnType<typeof useServices>['t'], section: CardSection): string =>
  section.id === 'connected' || section.id === 'suggested' || section.id === 'other'
    ? t.t(`features.connections.sections.${section.id}`)
    : t.t(`features.connections.categories.${section.id}.name`)

interface DirectoryProps {
  readonly cards: readonly AppCard[]
  readonly filter: CardFilter
  readonly mode: InterfaceMode
  readonly busyKey: string | null
  readonly loading: boolean
  readonly onClear: () => void
  readonly onCta: (card: AppCard) => void
  readonly onOpen: (card: AppCard) => void
  readonly onCategory: (category: ConnectionCategoryId) => void
}

export const ConnectionsDirectory = ({
  cards,
  filter,
  mode,
  busyKey,
  loading,
  onClear,
  onCta,
  onOpen,
  onCategory,
}: DirectoryProps) => {
  const { t } = useServices()
  const sections = sectionsFor(cards, mode, filter)
  if (loading && cards.length === 0)
    return (
      <div aria-busy="true" className="conn-sections">
        {[0, 1].map(section => (
          <section className="portal-section conn-section" key={section}>
            <div className="portal-section-head">
              <span className="conn-skeleton-heading" />
            </div>
            <PageCard>
              <div className="conn-grid">
                {[0, 1, 2, 3].map(row => (
                  <div className="conn-app-row conn-skeleton-row" key={row}>
                    <span className="conn-skeleton-tile" />
                    <span className="conn-skeleton-lines">
                      <span className="conn-skeleton-line" />
                      <span className="conn-skeleton-line is-short" />
                    </span>
                    <span className="conn-skeleton-cta" />
                  </div>
                ))}
              </div>
            </PageCard>
          </section>
        ))}
      </div>
    )
  if (sections.length === 0) {
    const query = filter.query.trim()
    return (
      <PageCard className="conn-empty">
        <p className="conn-empty-title">{t.t('features.connections.filters.noResultsTitle')}</p>
        <p className="conn-empty-body">
          {query
            ? t.t('features.connections.filters.noResultsQuery', { query })
            : t.t('features.connections.filters.noResultsBody')}
        </p>
        <button className="conn-chips-clear" onClick={onClear} type="button">
          {t.t('features.connections.filters.clear')}
        </button>
      </PageCard>
    )
  }
  return (
    <div className="conn-sections">
      {sections.map(section => {
        const category =
          section.id === 'connected' || section.id === 'suggested' || section.id === 'other'
            ? null
            : section.id
        return (
          <PageSection
            action={
              category !== null ? (
                <button className="conn-section-link" onClick={() => onCategory(category)} type="button">
                  {t.t('features.connections.sections.seeAll', { count: section.totalCount })}
                </button>
              ) : undefined
            }
            className="conn-section"
            key={`${section.kind}:${section.id}`}
            meta={category === null && section.kind === 'category' ? section.totalCount : undefined}
            title={title(t, section)}
          >
            {section.cards.length === 0 ? (
              <p className="conn-section-note">{t.t('features.connections.sections.shownAbove')}</p>
            ) : (
              <PageCard>
                <div className="conn-grid">
                  {section.cards.map(card => (
                    <AppRow
                      busy={busyKey === card.key}
                      card={card}
                      key={card.key}
                      onCta={onCta}
                      onOpen={onOpen}
                    />
                  ))}
                </div>
              </PageCard>
            )}
          </PageSection>
        )
      })}
    </div>
  )
}

/** A category's See-all page: back to Connections, the category, then its subgroups. */
export const ConnectionsCategory = ({
  category,
  cards,
  filter,
  busyKey,
  onBack,
  onCta,
  onOpen,
}: Omit<DirectoryProps, 'mode' | 'loading' | 'onClear' | 'onCategory'> & {
  readonly category: ConnectionCategoryId
  readonly onBack: () => void
}) => {
  const { t } = useServices()
  const groups = subgroupsFor(cards, category, filter)
  return (
    <div className="conn-category">
      <Button className="conn-back" onClick={onBack} size="sm" variant="ghost">
        <Codicon name="arrow-left" />
        {t.t('features.connections.filters.backToConnections')}
      </Button>
      <header className="conn-category-head">
        <h2>{t.t(`features.connections.categories.${category}.name`)}</h2>
        <p>{t.t(`features.connections.categories.${category}.subtitle`)}</p>
      </header>
      <div className="conn-sections">
        {groups.map(group => (
          <PageSection
            className="conn-section"
            key={group.id}
            title={t.t(`features.connections.subgroups.${group.id}`)}
          >
            <PageCard>
              <div className="conn-grid">
                {group.cards.map(card => (
                  <AppRow
                    busy={busyKey === card.key}
                    card={card}
                    key={card.key}
                    onCta={onCta}
                    onOpen={onOpen}
                  />
                ))}
              </div>
            </PageCard>
          </PageSection>
        ))}
      </div>
    </div>
  )
}
