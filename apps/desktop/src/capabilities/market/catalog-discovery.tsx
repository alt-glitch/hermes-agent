/**
 * The Hermes Market discovery page on main's markup (main `catalog/catalog-discovery.tsx`,
 * `catalog-developer.tsx`): the featured hero, the Official and Verified tier shelves packed as a
 * bento, the community categories (a category too small for a row folds into "More to explore"),
 * and the Developer Mode banner.
 */

import { useCallback, useEffect, useRef, useState, type CSSProperties, type ReactNode } from 'react'

import { useServices } from '../../app/services'
import { Button } from '../../ui/button'
import { cn } from '../../ui/cn'
import { Codicon } from '../../ui/icon'
import {
  BENTO_COLUMNS,
  catalogLabel,
  featuredPicks,
  packBento,
  pluginTier,
  type BentoTile,
  type CardVariant,
  type CatalogEntry,
  type CatalogKind,
} from './entries'

/** Fewest cards a category needs for its own shelf; smaller ones share "More to explore". */
const MIN_SHELF = 3
/** Category shelves shown at first, and how many more each "Show more" adds. */
const CATEGORY_PAGE = 3
/** Rows of a tier shelf shown at first and per "Show more". */
const TIER_ROWS_PAGE = 4
const LOOSE_ROWS_PAGE = 2

export const SUBMIT_MOD_URL = 'https://github.com/NousResearch/hermes-agent/compare'
const CATALOG_ORIGIN = 'https://hermes-agent.nousresearch.com'
const DOCS_URL: Readonly<Record<CatalogKind, string>> = {
  plugins: `${CATALOG_ORIGIN}/docs/user-guide/features/plugin-catalog`,
  skills: `${CATALOG_ORIGIN}/docs/user-guide/features/skills`,
}

export type CardRenderer = (
  entry: CatalogEntry,
  index: number,
  variant: CardVariant,
  placement?: CSSProperties,
) => ReactNode

const TIERS = ['official', 'verified'] as const

const Bento = ({ tiles, card }: { readonly tiles: readonly BentoTile[]; readonly card: CardRenderer }) => (
  <div className="catalog-bento">
    {tiles.map(tile =>
      card(tile.entry, tile.row, tile.variant, {
        '--bento-x': tile.column + 1,
        '--bento-y': tile.row + 1,
        '--bento-w': tile.w,
        '--bento-h': tile.h,
      } as CSSProperties),
    )}
  </div>
)

/** How long a slide holds before the hero advances on its own. */
const SLIDE_MS = 7000

const reducedMotion = (): boolean => window.matchMedia('(prefers-reduced-motion: reduce)').matches

/** main's CatalogFeaturedSlider: one pick renders bare; more become native scroll-snap slides with
 *  previous/next and dots, advancing every SLIDE_MS unless the pointer or focus is inside, the window
 *  is hidden, or the person prefers reduced motion. */
const FeaturedSlider = ({ slides }: { readonly slides: readonly ReactNode[] }) => {
  const { t } = useServices()
  const track = useRef<HTMLDivElement>(null)
  const [index, setIndex] = useState(0)
  const [held, setHeld] = useState(false)
  const count = slides.length
  const go = useCallback(
    (next: number) => {
      const node = track.current
      if (!node) return
      const target = (next + count) % count
      node.scrollTo({ left: target * node.clientWidth, behavior: reducedMotion() ? 'auto' : 'smooth' })
      setIndex(target)
    },
    [count],
  )
  useEffect(() => {
    if (count < 2 || held || reducedMotion()) return
    const timer = window.setInterval(() => {
      if (!document.hidden) go(index + 1)
    }, SLIDE_MS)
    return () => window.clearInterval(timer)
  }, [count, go, held, index])
  if (count < 2) return <>{slides[0]}</>
  return (
    <div
      aria-label={t.t('catalog.featured')}
      aria-roledescription="carousel"
      className="catalog-featured-slider"
      onBlur={() => setHeld(false)}
      onFocus={() => setHeld(true)}
      onPointerEnter={() => setHeld(true)}
      onPointerLeave={() => setHeld(false)}
      role="region"
    >
      <div
        className="catalog-featured-track"
        onScroll={() => {
          const node = track.current
          if (node?.clientWidth) setIndex(Math.round(node.scrollLeft / node.clientWidth))
        }}
        ref={track}
      >
        {slides.map((slide, slideIndex) => (
          <div
            aria-hidden={slideIndex !== index || undefined}
            aria-label={t.t('catalog.slideOf', { index: slideIndex + 1, count })}
            aria-roledescription="slide"
            className="catalog-featured-slide"
            inert={slideIndex !== index || undefined}
            key={slideIndex}
            role="group"
          >
            {slide}
          </div>
        ))}
      </div>
      <div className="catalog-featured-controls">
        <Button
          aria-label={t.t('catalog.previousSlide')}
          onClick={() => go(index - 1)}
          size="icon-xs"
          variant="secondary"
        >
          <Codicon name="chevron-left" />
        </Button>
        <div className="catalog-featured-dots">
          {slides.map((_, slideIndex) => (
            <button
              aria-current={slideIndex === index || undefined}
              aria-label={t.t('catalog.slideOf', { index: slideIndex + 1, count })}
              className={cn('catalog-featured-dot', slideIndex === index && 'is-active')}
              key={slideIndex}
              onClick={() => go(slideIndex)}
              type="button"
            />
          ))}
        </div>
        <Button
          aria-label={t.t('catalog.nextSlide')}
          onClick={() => go(index + 1)}
          size="icon-xs"
          variant="secondary"
        >
          <Codicon name="chevron-right" />
        </Button>
      </div>
    </div>
  )
}

export const CatalogDeveloper = ({ kind }: { readonly kind: CatalogKind }) => {
  const { t, bridge } = useServices()
  const open = (url: string) => void bridge.invoke('shell.openExternal', { url })
  return (
    <section data-catalog-section="developer">
      <header className="catalog-section-heading">
        <h2>{t.t('catalog.developer.heading')}</h2>
      </header>
      <div className="catalog-developer">
        <div aria-hidden className="catalog-developer-art" />
        <div className="catalog-developer-content">
          <span aria-hidden className="catalog-developer-mark" />
          <h3>{t.t('catalog.developer.title')}</h3>
          <p className="text-sm text-(--ui-text-secondary)">
            {t.t('catalog.developer.pitch')}
            <br />
            {t.t('catalog.developer.pitchFollowUp')}
          </p>
          <div className="catalog-developer-ctas">
            <Button onClick={() => open(SUBMIT_MOD_URL)} size="sm" variant="default">
              {t.t('catalog.developer.submit')}
              <Codicon name="arrow-up-right" />
            </Button>
            <Button onClick={() => open(DOCS_URL[kind])} size="sm" variant="secondary">
              {t.t('catalog.developer.docs')}
              <Codicon name="arrow-up-right" />
            </Button>
          </div>
        </div>
      </div>
    </section>
  )
}

export const CatalogDiscovery = ({
  entries,
  kind,
  card,
  onCategory,
}: {
  readonly entries: readonly CatalogEntry[]
  readonly kind: CatalogKind
  readonly card: CardRenderer
  readonly onCategory: (category: string) => void
}) => {
  const { t } = useServices()
  const [categoryLimit, setCategoryLimit] = useState(CATEGORY_PAGE)
  const [looseRows, setLooseRows] = useState(LOOSE_ROWS_PAGE)
  const [tierRows, setTierRows] = useState<Readonly<Record<string, number>>>({})
  const featured = featuredPicks(entries, Date.now(), kind)
  const others = entries.filter(entry => !featured.includes(entry))
  // Plugins shelve Official and Verified by tier; skills (main skillSections) shelve every row by category.
  const tiers =
    kind === 'plugins'
      ? TIERS.map(tier => ({
          tier,
          items: others.filter(entry => pluginTier(entry) === tier),
        })).filter(({ items }) => items.length > 0)
      : []
  const community = kind === 'plugins' ? others.filter(entry => pluginTier(entry) === 'community') : others
  const byCategory = new Map<string, CatalogEntry[]>()
  for (const entry of community) {
    const key = entry.category || 'general'
    byCategory.set(key, [...(byCategory.get(key) ?? []), entry])
  }
  const sections = [...byCategory].toSorted((a, b) => b[1].length - a[1].length || a[0].localeCompare(b[0]))
  const shelves = sections.filter(([, items]) => items.length >= MIN_SHELF)
  const loose = sections.filter(([, items]) => items.length < MIN_SHELF).flatMap(([, items]) => items)
  const title = t.t(kind === 'plugins' ? 'skills.tabPlugins' : 'skills.tabSkills')
  return (
    <div className="catalog-discovery">
      {featured.length > 0 && (
        <section data-catalog-section="featured">
          <header className="catalog-section-heading">
            <h2>{t.t('catalog.discoverKind', { kind: title })}</h2>
          </header>
          <FeaturedSlider slides={featured.map((entry, index) => card(entry, index, 'hero'))} />
        </section>
      )}
      {tiers.map(({ tier, items }) => {
        const rows = tierRows[tier] ?? TIER_ROWS_PAGE
        const tiles = packBento(items, BENTO_COLUMNS, rows)
        return (
          <section data-catalog-section={tier} data-catalog-tier={tier} key={tier}>
            <header className="catalog-section-heading">
              <div>
                <h2>{t.t(`catalog.tiers.${tier}.title`)}</h2>
                <p>{t.t(`catalog.tiers.${tier}.blurb`)}</p>
              </div>
            </header>
            <Bento card={card} tiles={tiles} />
            {items.length > tiles.length && (
              <Button
                className="mt-4"
                onClick={() => setTierRows(current => ({ ...current, [tier]: rows + TIER_ROWS_PAGE }))}
                size="sm"
                variant="text"
              >
                {t.t('catalog.more')}
              </Button>
            )}
          </section>
        )
      })}
      {shelves.slice(0, categoryLimit).map(([category, items]) => {
        const tiles = packBento(items, BENTO_COLUMNS)
        return (
          <section data-catalog-section={category} key={category}>
            <header className="catalog-section-heading">
              <div>
                <h2>
                  <Button
                    className="text-[length:inherit] font-[inherit] text-(--ui-text-primary) hover:text-(--ui-text-primary)"
                    onClick={() => onCategory(category)}
                    size="inline"
                    variant="text"
                  >
                    {catalogLabel(category)}
                  </Button>
                </h2>
              </div>
              {items.length > tiles.length && (
                <Button onClick={() => onCategory(category)} size="inline" variant="text">
                  {t.t('catalog.seeAll')}
                  <Codicon name="arrow-right" />
                </Button>
              )}
            </header>
            <Bento card={card} tiles={tiles} />
          </section>
        )
      })}
      {shelves.length > categoryLimit && (
        <div>
          <Button onClick={() => setCategoryLimit(value => value + CATEGORY_PAGE)} size="sm" variant="text">
            {t.t('catalog.more')}
          </Button>
        </div>
      )}
      {loose.length > 0 && shelves.length <= categoryLimit && (
        <section data-catalog-section="more">
          <header className="catalog-section-heading">
            <div>
              <h2>{t.t('catalog.moreToExplore')}</h2>
              <p>{t.t('catalog.moreToExploreBlurb')}</p>
            </div>
          </header>
          <Bento card={card} tiles={packBento(loose, BENTO_COLUMNS, looseRows)} />
          {loose.length > packBento(loose, BENTO_COLUMNS, looseRows).length && (
            <Button
              className="mt-4"
              onClick={() => setLooseRows(value => value + LOOSE_ROWS_PAGE)}
              size="sm"
              variant="text"
            >
              {t.t('catalog.more')}
            </Button>
          )}
        </section>
      )}
      <CatalogDeveloper kind={kind} />
    </div>
  )
}
