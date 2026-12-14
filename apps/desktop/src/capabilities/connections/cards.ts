/**
 * One app on the Connections page (main `connectors/types.ts` ConnectorCardModel, the ways an app is
 * reached folded into one card): a hosted connector from the account's catalogue, a local MCP server
 * configured for the agent, or a model provider app (ChatGPT) whose sign-in is the Providers page's.
 * A local server that is the same app as a hosted one (by the taxonomy) joins its card. Grouping and
 * filtering follow main `connectors/redesign/filter-logic.ts`.
 */

import type { ConnectorInfo, McpServer, ProviderAccount } from '@hermes/wire'

import {
  categoryOf,
  categoryOrder,
  identity,
  isLeadCategory,
  previewLimit,
  rankOf,
  subgroupOrder,
  suggestedCards,
  taxonomyApp,
  type ConnectionCategoryId,
  type ConnectionCategoryKey,
  type ConnectionSubgroupId,
  type InterfaceMode,
} from './taxonomy'

export interface AppCard {
  readonly key: string
  readonly slug: string
  readonly name: string
  readonly description: string
  readonly residency: 'hosted' | 'local' | 'provider'
  readonly connected: boolean
  readonly hosted: ConnectorInfo | null
  readonly local: McpServer | null
  /** The model provider this app signs into (`openai-codex` for ChatGPT). */
  readonly provider: string | null
}

/** The provider apps the taxonomy names, by provider id: ChatGPT signs in to `openai-codex`. */
const PROVIDER_APPS: Readonly<Record<string, { readonly slug: string; readonly name: string }>> = {
  'openai-codex': { slug: 'chatgpt', name: 'ChatGPT' },
}

const card = (fields: Omit<AppCard, 'key'>): AppCard => ({ ...fields, key: identity(fields) })

export const buildCards = (
  hosted: readonly ConnectorInfo[],
  servers: readonly McpServer[],
  providers: readonly ProviderAccount[],
): AppCard[] => {
  // A local server that is the same app as a hosted one joins that app's card.
  const joined = new Map<string, McpServer>()
  const loose: McpServer[] = []
  for (const server of servers) {
    const named = taxonomyApp({ slug: server.name, name: server.name })
    const twin = named && hosted.find(app => taxonomyApp(app) === named)
    if (twin && !joined.has(twin.slug)) joined.set(twin.slug, server)
    else loose.push(server)
  }
  const hostedCards = hosted.map(app => {
    const server = joined.get(app.slug) ?? null
    return card({
      slug: app.slug,
      name: app.name,
      description: app.description,
      residency: 'hosted',
      connected: app.connected || server !== null,
      hosted: app,
      local: server,
      provider: null,
    })
  })
  const localCards = loose.map(server => {
    const named = taxonomyApp({ slug: server.name, name: server.name })
    return card({
      slug: server.name,
      name: named?.name ?? server.name,
      description: '',
      residency: 'local',
      connected: true,
      hosted: null,
      local: server,
      provider: null,
    })
  })
  const providerCards = providers.flatMap(account => {
    const app = PROVIDER_APPS[account.id]
    return app
      ? [
          card({
            slug: app.slug,
            name: app.name,
            description: '',
            residency: 'provider',
            connected: account.logged_in,
            hosted: null,
            local: null,
            provider: account.id,
          }),
        ]
      : []
  })
  return [...hostedCards, ...localCards, ...providerCards]
}

export type StatusFilter = 'any' | 'connected' | 'not_connected'

export interface CardFilter {
  readonly categories: readonly ConnectionCategoryId[]
  readonly query: string
  readonly status: StatusFilter
}

export const NO_FILTER: CardFilter = { categories: [], query: '', status: 'any' }

const plain = (value: string): string =>
  value
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, ' ')
    .trim()

export const isFiltered = (filter: CardFilter): boolean =>
  filter.query.trim().length > 0 || filter.status !== 'any' || filter.categories.length > 0

/** Status and each selected category count as one chip; search never does. */
export const chipCount = (filter: CardFilter): number =>
  filter.categories.length + (filter.status === 'any' ? 0 : 1)

/** Query AND status AND categories; categories are OR'd among themselves. */
export const filterCards = (cards: readonly AppCard[], filter: CardFilter): AppCard[] => {
  const needle = plain(filter.query)
  return cards.filter(item => {
    const category = categoryOf(item)
    return (
      (!needle || [item.name, item.slug, item.description].some(part => plain(part).includes(needle))) &&
      (filter.status === 'any' || (filter.status === 'connected') === item.connected) &&
      (filter.categories.length === 0 || (category !== 'other' && filter.categories.includes(category)))
    )
  })
}

export const countByStatus = (cards: readonly AppCard[]) => ({
  any: cards.length,
  connected: cards.filter(item => item.connected).length,
  not_connected: cards.filter(item => !item.connected).length,
})

export const countByCategory = (cards: readonly AppCard[]): ReadonlyMap<ConnectionCategoryKey, number> => {
  const counts = new Map<ConnectionCategoryKey, number>()
  for (const item of cards) counts.set(categoryOf(item), (counts.get(categoryOf(item)) ?? 0) + 1)
  return counts
}

/** Toggling the last missing value selects all, which snaps back to `All` (empty). */
export const toggleCategory = (
  selected: readonly ConnectionCategoryId[],
  category: ConnectionCategoryId,
  available: readonly ConnectionCategoryId[],
): readonly ConnectionCategoryId[] => {
  const chosen = new Set(selected)
  if (chosen.has(category)) chosen.delete(category)
  else chosen.add(category)
  const next = available.filter(entry => chosen.has(entry))
  return next.length === available.length ? [] : next
}

export type SectionId = 'connected' | 'suggested' | ConnectionCategoryKey

export interface CardSection {
  readonly id: SectionId
  readonly kind: 'category' | 'connected' | 'suggested'
  readonly cards: readonly AppCard[]
  /** Apps in the section before its preview cap (`See all N`). */
  readonly totalCount: number
}

const byRank = (a: AppCard, b: AppCard): number => rankOf(a) - rankOf(b) || a.name.localeCompare(b.name)

const sortIn = (cards: readonly AppCard[], category: ConnectionCategoryKey): AppCard[] =>
  cards.toSorted((a, b) => (category === 'other' ? a.name.localeCompare(b.name) : byRank(a, b)))

const otherSection = (cards: readonly AppCard[]): CardSection[] => {
  const others = sortIn(
    cards.filter(item => categoryOf(item) === 'other'),
    'other',
  )
  return others.length ? [{ id: 'other', kind: 'category', cards: others, totalCount: others.length }] : []
}

const orderedSections = (cards: readonly AppCard[], mode: InterfaceMode): CardSection[] => [
  ...categoryOrder(mode).flatMap((category): CardSection[] => {
    const inside = sortIn(
      cards.filter(item => categoryOf(item) === category),
      category,
    )
    return inside.length ? [{ id: category, kind: 'category', cards: inside, totalCount: inside.length }] : []
  }),
  ...otherSection(cards),
]

/**
 * The unfiltered page: Connected, the lead categories (Google), Suggested for you, then each category
 * capped to its preview. Filtered or searching: grouped by category with no cap and no Suggested.
 */
export const sectionsFor = (
  cards: readonly AppCard[],
  mode: InterfaceMode,
  filter: CardFilter,
): CardSection[] => {
  if (isFiltered(filter)) return orderedSections(filterCards(cards, filter), mode)
  const order = categoryOrder(mode)
  const position = (item: AppCard) => {
    const index = order.indexOf(categoryOf(item) as ConnectionCategoryId)
    return index === -1 ? order.length : index
  }
  const connected = cards
    .filter(item => item.connected)
    .toSorted((a, b) => position(a) - position(b) || byRank(a, b))
  const suggested = suggestedCards(cards, mode)
  const shown = new Set([...connected, ...suggested].map(identity))
  const leading: CardSection[] = []
  const following: CardSection[] = []
  for (const category of order) {
    const inside = cards.filter(item => categoryOf(item) === category)
    if (!inside.length) continue
    const preview = sortIn(inside, category)
      .filter(item => !shown.has(identity(item)))
      .slice(0, previewLimit(category))
    ;(isLeadCategory(category) ? leading : following).push({
      id: category,
      kind: 'category',
      cards: preview,
      totalCount: inside.length,
    })
  }
  return [
    ...(connected.length
      ? [
          {
            id: 'connected' as const,
            kind: 'connected' as const,
            cards: connected,
            totalCount: connected.length,
          },
        ]
      : []),
    ...leading,
    ...(suggested.length
      ? [
          {
            id: 'suggested' as const,
            kind: 'suggested' as const,
            cards: suggested,
            totalCount: suggested.length,
          },
        ]
      : []),
    ...following,
    ...otherSection(cards.filter(item => !shown.has(identity(item)))),
  ]
}

/** A category's See-all page: its matching apps by subgroup, each in the static rank order. */
export const subgroupsFor = (
  cards: readonly AppCard[],
  category: ConnectionCategoryId,
  filter: CardFilter,
): { readonly id: ConnectionSubgroupId; readonly cards: readonly AppCard[] }[] => {
  const matched = filterCards(cards, filter).filter(item => categoryOf(item) === category)
  return subgroupOrder(category).flatMap(id => {
    const inside = matched.filter(item => taxonomyApp(item)?.subgroup === id).toSorted(byRank)
    return inside.length ? [{ id, cards: inside }] : []
  })
}
