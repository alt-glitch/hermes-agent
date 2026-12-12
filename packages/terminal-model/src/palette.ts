/**
 * What the slash palette offers for a typed `/word`, by main's rules (INVENTORY.md §6.1):
 * - rows: each command in the order `commands.list` serves them, its aliases right after it
 *   (`(alias for /name)`), then skills (`⚡ description`);
 * - a bare `/` browses: the rows of commands every surface shares, then at most 30 rows of the
 *   terminal-only ones (main's GATEWAY_KNOWN_COMMANDS split), no skill the user has not used (main
 *   prunes never-used bundled skills as noise; this client knows no usage, so it offers user and
 *   hub skills only);
 * - a typed word searches: rows whose name starts with it, then any row whose name or description
 *   matches, ranked by tier (exact, prefix, substring on the name; the same on the description's
 *   words, three tiers lower), stable within a tier; commands keep that order, skills sort by tier
 *   then name; at most 30 of each kind.
 */

import type { Command, Skill } from '@hermes/wire'

export interface PaletteRow {
  readonly name: string
  readonly description: string
}

export interface Item {
  readonly row: PaletteRow
  /** The name without its slash, lowercased: what the user's word is matched against. */
  readonly key: string
  readonly skill: boolean
  readonly browsable: boolean
  /** Offered on every surface (listed first when browsing), as opposed to the terminal's own. */
  readonly shared: boolean
}

/**
 * Whether a command is one every surface offers. `commands.list` does not say yet (plan, "needs
 * from rpc"); until it does every command counts as shared and browsing shows the served order.
 */
export type SharedCommand = (command: Command) => boolean
const ALL_SHARED: SharedCommand = () => true

const LIMIT = 30
const SKILLS = 'Skills'

function usage(command: Command): string {
  return command.args === '' ? '' : ` (usage: /${command.name} ${command.args})`
}

/** Every row the palette can offer, in served order. */
export function paletteItems(
  commands: readonly Command[],
  skills: readonly Skill[],
  isShared: SharedCommand = ALL_SHARED,
): Item[] {
  const sourceOf = new Map(skills.map(skill => [skill.name.toLowerCase(), skill.source]))
  const items: Item[] = []
  for (const command of commands) {
    if (command.category === SKILLS) continue
    const key = command.name.toLowerCase()
    const shared = isShared(command)
    items.push({
      row: { name: `/${command.name}`, description: `${command.description}${usage(command)}` },
      key,
      skill: false,
      browsable: true,
      shared,
    })
    for (const alias of command.aliases)
      items.push({
        row: { name: `/${alias}`, description: `${command.description} (alias for /${command.name})` },
        key: alias.toLowerCase(),
        skill: false,
        browsable: true,
        shared,
      })
  }
  for (const command of commands) {
    if (command.category !== SKILLS) continue
    const key = command.name.toLowerCase()
    const source = sourceOf.get(key)
    items.push({
      row: { name: `/${command.name}`, description: `⚡ ${command.description}` },
      key,
      skill: true,
      browsable: source !== undefined && source !== 'bundled',
      shared: true,
    })
  }
  return items
}

/** A field and its alphanumeric words, lowercased. */
function tokens(value: string): string[] {
  const lower = value.toLowerCase()
  return [lower, ...lower.split(/[^a-z0-9]+/).filter(Boolean)]
}

function tier(fields: readonly string[], query: string, offset: number): number {
  if (fields.some(f => f === query)) return offset
  if (fields.some(f => f.startsWith(query))) return offset + 1
  if (fields.some(f => f.includes(query))) return offset + 2
  return Number.POSITIVE_INFINITY
}

/** Lower is better; infinity is no match. */
export function score(item: Item, query: string): number {
  return Math.min(tier(tokens(item.key), query, 0), tier(tokens(item.row.description), query, 3))
}

/** The rows offered for `text` (the composer's whole draft, `/` first and no space). */
export function offered(items: readonly Item[], text: string): PaletteRow[] {
  const query = text.slice(1).trim().toLowerCase()
  if (query === '') {
    const shared = items.filter(item => !item.skill && item.shared)
    const own = items.filter(item => !item.skill && !item.shared).slice(0, LIMIT)
    const commands = [...shared, ...own]
    const skills = items.filter(item => item.skill && item.browsable).toSorted((a, b) => cmp(a.key, b.key))
    return [...commands, ...skills.slice(0, LIMIT)].map(item => item.row)
  }
  const prefix = items.filter(item => item.key.startsWith(query))
  const rest = items.filter(item => !item.key.startsWith(query))
  const scored = [...prefix, ...rest]
    .map((item, order) => ({ item, order, score: score(item, query) }))
    .filter(entry => Number.isFinite(entry.score))
    .toSorted((a, b) => a.score - b.score || a.order - b.order)
  const commands = scored.filter(entry => !entry.item.skill)
  const skills = scored
    .filter(entry => entry.item.skill)
    .toSorted((a, b) => a.score - b.score || cmp(a.item.key, b.item.key))
  return [...commands.slice(0, LIMIT), ...skills.slice(0, LIMIT)].map(entry => entry.item.row)
}

const cmp = (a: string, b: string): number => (a < b ? -1 : a > b ? 1 : 0)
