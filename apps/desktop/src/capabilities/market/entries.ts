/**
 * One row of the Hermes Market catalogue (main `capabilities/catalog/catalog-data.ts` CatalogEntry),
 * merged from what the agent has installed (`plugins.list`) and the release's catalogue
 * (`plugins.search`). Plus main's pure helpers the page orders and lays them out with: the label of
 * a slug, the trust tier, the featured pick (main `apps/shared/src/catalog-featured.ts`) and the
 * bento packing of a shelf (main `catalog-bento.ts`).
 */

import type { PluginInfo, PluginOffer, Skill, SkillOffer } from '@hermes/wire'

import { BUILT_IN_FEATURES, type BuiltInFeature } from '../../plugins/decisions'
import type { DesktopPlugin } from '../../plugins/runtime'

export type CatalogKind = 'plugins' | 'skills'

export interface CatalogEntry {
  /** Stable key: the plugin id. */
  readonly id: string
  /** The slug main labels a card by (its accessible name); `label` humanizes it. */
  readonly name: string
  readonly title: string
  readonly description: string
  readonly category: string
  /** `bundled`, `official`, `verified`, `community`, or an installed-only origin (`user`, `git`). */
  readonly source: string
  readonly author: string
  readonly version: string
  readonly tools: readonly string[]
  readonly repository: string
  /** Installed for this agent (the switch shows), with its current on/off state. */
  readonly installed: PluginInfo | null
  /** The catalogue's offer, when the release lists it. */
  readonly offer: PluginOffer | null
  /** A built-in desktop feature main shipped as a bundled desktop plugin (Agents, Kanban), with its switch. */
  readonly feature: { readonly id: BuiltInFeature; readonly on: boolean } | null
  /** A desktop plugin on this computer (main's desktop half): the package's own row, or joined to the agent
   *  plugin of the same name. */
  readonly desktop: DesktopPlugin | null
  /** Skills tab: the agent's installed skill this row is. */
  readonly skill: Skill | null
  /** Skills tab: an official or Hub skill this agent can add (its install identifier). */
  readonly skillOffer: SkillOffer | null
}

/** Installed for this machine or agent: a plugin the agent has, or a built-in feature. */
export const isInstalled = (entry: CatalogEntry): boolean =>
  entry.installed !== null || entry.feature !== null || entry.skill !== null || entry.desktop !== null

/** main's catalogLabel: a slug as words ("disk-cleanup" -> "Disk Cleanup"); dotted names stay. */
export const catalogLabel = (value: string): string =>
  value.includes('.') ? value : value.replace(/[-_]+/g, ' ').replace(/\b\w/g, letter => letter.toUpperCase())

/** The author line beside the source badge: empty when it would only repeat the badge. */
export const catalogAuthor = ({ author, source }: Pick<CatalogEntry, 'author' | 'source'>): string =>
  author.toLowerCase() === catalogLabel(source).toLowerCase() ? '' : author

export type PluginTier = 'official' | 'verified' | 'community'

/** Official, bundled and the ports this release includes are Nous; verified is granted by Nous;
 *  everything else is community. */
export const pluginTier = ({ source }: Pick<CatalogEntry, 'source'>): PluginTier =>
  source === 'official' || source === 'bundled'
    ? 'official'
    : source === 'verified'
      ? 'verified'
      : 'community'

const fromInstalled = (plugin: PluginInfo, offer: PluginOffer | null): CatalogEntry => ({
  id: plugin.id,
  name: plugin.id,
  title: offer?.title ?? plugin.name,
  description: plugin.description || offer?.description || '',
  category: offer?.category ?? '',
  source: plugin.source === 'bundled' ? 'bundled' : (offer?.tier ?? plugin.source),
  author: offer?.maintainer ?? '',
  version: plugin.version,
  tools: plugin.tools,
  repository: offer?.repository ?? '',
  installed: plugin,
  offer,
  feature: null,
  desktop: null,
  skill: null,
  skillOffer: null,
})

const fromOffer = (offer: PluginOffer): CatalogEntry => ({
  id: offer.id,
  name: offer.id,
  title: offer.title,
  description: offer.description,
  category: offer.category,
  source: offer.tier,
  author: offer.maintainer,
  version: offer.version,
  tools: offer.tools,
  repository: offer.repository,
  installed: null,
  offer,
  feature: null,
  desktop: null,
  skill: null,
  skillOffer: null,
})

const fromFeature = (id: BuiltInFeature, on: boolean): CatalogEntry => ({
  id,
  name: BUILT_IN_FEATURES[id].name,
  title: BUILT_IN_FEATURES[id].name,
  description: BUILT_IN_FEATURES[id].description,
  category: '',
  source: 'bundled',
  author: '',
  version: '',
  tools: [],
  repository: '',
  installed: null,
  offer: null,
  feature: { id, on },
  desktop: null,
  skill: null,
  skillOffer: null,
})

const fromDesktop = (plugin: DesktopPlugin): CatalogEntry => ({
  id: `desktop:${plugin.id}`,
  name: plugin.name || plugin.id,
  title: plugin.name || plugin.id,
  description: '',
  category: 'desktop',
  source: 'local',
  author: '',
  version: '',
  tools: [],
  repository: '',
  installed: null,
  offer: null,
  feature: null,
  desktop: plugin,
  skill: null,
  skillOffer: null,
})

/** Installed plugins with the catalogue's facts for the same id and the desktop half of the same package (main
 *  mergePluginPackages joins on the package folder name), then the built-in features (main merges its bundled
 *  desktop plugins after the agent's, so the hero pick stays an agent plugin), then the desktop plugins no agent
 *  plugin claims (their own row, category desktop), then offers not installed. */
export const mergeEntries = (
  installed: readonly PluginInfo[],
  offers: readonly PluginOffer[],
  features: readonly (readonly [BuiltInFeature, boolean])[] = [],
  desktops: readonly DesktopPlugin[] = [],
): CatalogEntry[] => {
  const byId = new Map(offers.map(offer => [offer.id, offer]))
  const mine = new Set(installed.map(plugin => plugin.id))
  const halves = new Map(desktops.map(plugin => [plugin.id, plugin]))
  return [
    ...installed.map(plugin => ({
      ...fromInstalled(plugin, byId.get(plugin.id) ?? null),
      desktop: halves.get(plugin.id) ?? null,
    })),
    ...features.map(([id, on]) => fromFeature(id, on)),
    ...desktops.filter(plugin => !mine.has(plugin.id)).map(fromDesktop),
    ...offers.filter(offer => !mine.has(offer.id)).map(fromOffer),
  ]
}

/** main's searchText: lowercase, `-`/`_` read as spaces. */
const searchText = (value: string): string =>
  value
    .toLowerCase()
    .replace(/[-_\s]+/g, ' ')
    .trim()

export const matches = (entry: CatalogEntry, query: string): boolean => {
  const needle = searchText(query)
  if (!needle) return true
  return [entry.name, entry.title, entry.description, entry.category, entry.author, ...entry.tools].some(
    field => searchText(field).includes(needle),
  )
}

export type CatalogSort = 'discover' | 'name' | 'relevance'

/** main's Sort menu offers only the orders the feed carries data for: without stars, usage or dates
 *  in the release catalogue that is Featured (the discovery shelves) and A-Z, plus Relevance while
 *  searching. */
export const sortOptions = (query: string): readonly CatalogSort[] =>
  query.trim() ? ['relevance', 'name'] : ['discover', 'name']

const relevance = (entry: CatalogEntry, query: string): number => {
  const needle = searchText(query)
  const name = searchText(entry.name)
  return name === needle ? 0 : name.startsWith(needle) ? 1 : searchText(entry.title).includes(needle) ? 2 : 3
}

export const sortEntries = (
  entries: readonly CatalogEntry[],
  sort: CatalogSort,
  query: string,
): CatalogEntry[] =>
  sort === 'name'
    ? entries.toSorted((a, b) => a.name.localeCompare(b.name))
    : sort === 'relevance'
      ? entries.toSorted((a, b) => relevance(a, query) - relevance(b, query) || a.name.localeCompare(b.name))
      : [...entries]

/** main's curated hero picks (apps/shared/src/catalog-curation.json `featured`), in rank order; the hero
 *  rotates through those the feed holds, weekly. A skill is named `category/name`, as main's feed keys it. */
const CURATED: Readonly<Record<CatalogKind, readonly string[]>> = {
  plugins: [
    'claude-subscription-directsdk',
    'hermes-memory-wiki',
    'blender',
    'touchdesigner',
    'hermes-telegram-business',
  ],
  skills: [
    'autonomous-ai-agents/hermes-agent',
    'autonomous-ai-agents/computer-use',
    'autonomous-ai-agents/codex',
    'autonomous-ai-agents/claude-code',
  ],
}

const WEEK_MS = 7 * 24 * 60 * 60 * 1000

const curatedKey = (entry: CatalogEntry, kind: CatalogKind): string =>
  kind === 'skills' ? `${entry.category}/${entry.name}` : entry.name

/** The hero slides (main featuredPicks): the curated picks starting at this week's; with none in the
 *  feed, main's fallback, the first official entry (the feed has no art or stars to rank by). */
export const featuredPicks = (
  entries: readonly CatalogEntry[],
  now = Date.now(),
  kind: CatalogKind = 'plugins',
): CatalogEntry[] => {
  const curated = CURATED[kind].flatMap(key => entries.filter(entry => curatedKey(entry, kind) === key))
  if (curated.length) {
    const start = Math.floor(now / WEEK_MS) % curated.length
    return [...curated.slice(start), ...curated.slice(0, start)]
  }
  if (kind === 'skills') return []
  const official = entries.find(entry => pluginTier(entry) === 'official')
  return official === undefined ? [] : [official]
}

const skillSource = (skill: Skill): string =>
  skill.source === 'bundled' ? 'built-in' : skill.source === 'hub' ? 'hub' : 'local'

const blank = {
  title: '',
  author: '',
  version: '',
  tools: [],
  repository: '',
  installed: null,
  offer: null,
  feature: null,
  desktop: null,
} as const

const fromSkill = (skill: Skill): CatalogEntry => ({
  ...blank,
  id: `installed:${skill.name}`,
  name: skill.name,
  title: skill.name,
  description: skill.description,
  category: skill.category,
  source: skillSource(skill),
  skill,
  skillOffer: null,
})

const fromSkillOffer = (offer: SkillOffer, source: string): CatalogEntry => ({
  ...blank,
  id: offer.identifier,
  name: offer.name,
  title: offer.name,
  description: offer.description,
  category: offer.category,
  source,
  author: offer.upstream,
  skill: null,
  skillOffer: offer,
})

/**
 * The Skills tab's rows (main skill-catalog.tsx installedSkillCatalog): the agent's skills, then the
 * official optional skills it has not installed, then the Hub's rows. Skills install by name, so a
 * name already installed is never offered beside it; a Hub row that reuses an installed name is a
 * different skill, not this one, and is left out (main isSuperseded). One row per identifier.
 */
export const mergeSkillEntries = (
  installed: readonly Skill[],
  official: readonly SkillOffer[],
  hub: readonly SkillOffer[] = [],
): CatalogEntry[] => {
  const names = new Set(installed.map(skill => skill.name))
  const seen = new Set<string>()
  const offers = (rows: readonly SkillOffer[], source: (offer: SkillOffer) => string) =>
    rows
      .filter(offer => {
        if (offer.installed || names.has(offer.name) || seen.has(offer.identifier)) return false
        seen.add(offer.identifier)
        return true
      })
      .map(offer => fromSkillOffer(offer, source(offer)))
  return [
    ...installed.map(fromSkill),
    ...offers(official, () => 'optional'),
    ...offers(hub, offer => offer.source || 'hub'),
  ]
}

export const BENTO_COLUMNS = 4

export type CardVariant = 'default' | 'hero' | 'showcase' | 'compact'

export interface BentoTile {
  readonly entry: CatalogEntry
  readonly variant: CardVariant
  readonly column: number
  readonly row: number
  readonly w: number
  readonly h: number
}

/**
 * Pack a shelf into a `columns`-wide grid that always closes, as main's packBento: over R rows there
 * are N = columns * R cells; k cards cover them with w two-wide cards and c single cells
 * (2w + c = N, w + c = k, so w = N - k). The catalogue carries no artwork, so no 2x2 showcase.
 * R is the fewest rows that hold every card, up to `maxRows`; the rest wait for "Show more".
 */
export const packBento = (
  items: readonly CatalogEntry[],
  columns = BENTO_COLUMNS,
  maxRows = 3,
): BentoTile[] => {
  const ranked = items.toSorted((a, b) => a.name.localeCompare(b.name))
  if (ranked.length < 2)
    return ranked.map(entry => ({
      entry,
      variant: 'compact',
      column: 0,
      row: 0,
      w: Math.min(2, columns),
      h: 1,
    }))
  const rows = Math.min(maxRows, Math.ceil(ranked.length / columns))
  const cells = columns * rows
  const shown = Math.min(ranked.length, cells)
  let wides = cells - shown
  const tiles: BentoTile[] = []
  let index = 0
  for (let row = 0; row < rows; row++) {
    for (let column = 0; column < columns && index < shown;) {
      const w = wides > 0 && columns - column >= 2 ? 2 : 1
      if (w === 2) wides--
      const entry = ranked[index++]
      if (entry === undefined) break
      tiles.push({ entry, variant: 'compact', column, row, w, h: 1 })
      column += w
    }
  }
  return tiles
}
