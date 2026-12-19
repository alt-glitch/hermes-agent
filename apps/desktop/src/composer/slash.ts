/**
 * The slash commands the composer offers, and what a typed line runs.
 *
 * The server lists its commands (`commands.list`); the desktop offers the ones it has a surface
 * for: the registry marks each command with why the desktop has none (`terminal`, `messaging`,
 * `advanced`, `settings`, `composer-voice`, `hidden`), the same table main's desktop keeps. The wire
 * does not carry that mark yet, so it is read from the registry's own data file. A `runs: "client"`
 * command is offered only when this app has its action.
 *
 * Rows: browsing (a bare `/`) lists every offered command under the server's category, aliases and
 * skills left out (main shows skills by use, which the wire does not carry); a query lists the
 * commands whose name starts with it, then those whose name holds it, then skills, an alias only
 * when typed in full. Descriptions: main's desktop wording when the catalog has one, the server's
 * otherwise, then `(usage: /name args)`.
 */

import type { Command } from '@hermes/wire'

import registry from '../../../../src/hermes/slash/commands.json'
import type { Translator } from '../i18n/load'

/** Commands the desktop has no surface for, by name (the registry's `desktop` mark). */
const NO_SURFACE: ReadonlySet<string> = new Set(
  registry.commands.flatMap(row => ('desktop' in row && typeof row.desktop === 'string' ? [row.name] : [])),
)

/** Commands whose action this app runs itself, by name. */
export type ClientAction = 'new' | 'backup' | 'skin'

const CLIENT_ACTIONS: ReadonlyMap<string, ClientAction> = new Map([
  ['new', 'new'],
  ['backup', 'backup'],
  ['skin', 'skin'],
])

// These commands live on Desktop even before the terminal catalog arrives.
const LOCAL: readonly Command[] = registry.commands
  .filter(row => row.name === 'backup' || row.name === 'skin')
  .map(row => ({
    name: row.name,
    description: row.description,
    category: row.category,
    args: row.name === 'backup' ? 'export [profile] | import' : '[name]',
    aliases: [],
    runs: 'client',
    shared: false,
  }))

export const desktopCommands = (server: readonly Command[]): readonly Command[] => [
  ...server.filter(command => !LOCAL.some(local => local.name === command.name)),
  ...LOCAL,
]

/** The server's category for skills (`commands.list` appends them under it). */
const SKILLS = 'Skills'

export const isOffered = (command: Command): boolean =>
  !NO_SURFACE.has(command.name) && (command.runs === 'server' || CLIENT_ACTIONS.has(command.name))

export const clientAction = (command: Command): ClientAction | null =>
  command.runs === 'client' ? (CLIENT_ACTIONS.get(command.name) ?? null) : null

export interface SlashRow {
  readonly command: Command
  /** The name as typed: the command's own, or the alias the query named. */
  readonly name: string
  readonly description: string
  readonly group: string
}

/**
 * Main's desktop words for commands its catalog has no `composer.commandDescs` entry for (its
 * desktop command table, `desktop-slash-commands.ts`): `/skills` here reviews staged skill writes.
 */
const DESKTOP_WORDS: ReadonlyMap<string, string> = new Map([
  ['skills', 'Review staged skill writes and approval mode'],
])

export const describe = (t: Translator, command: Command): string => {
  const key = `composer.commandDescs./${command.name}`
  const words = t.has(key) ? t.t(key) : (DESKTOP_WORDS.get(command.name) ?? command.description)
  return command.args === '' ? words : `${words} (usage: /${command.name} ${command.args})`
}

const row = (t: Translator, command: Command, name: string, group: string): SlashRow => ({
  command,
  name,
  description: describe(t, command),
  group,
})

/** The list for `query` (the text after `/`, no whitespace), in display order. */
export const slashRows = (t: Translator, commands: readonly Command[], query: string): SlashRow[] => {
  const offered = commands.filter(isOffered)
  const q = query.toLowerCase()
  if (q === '') {
    // Each category once, in the order the server first names it (main's catalog sections).
    const browsed = offered.filter(c => c.category !== SKILLS)
    const categories = [...new Set(browsed.map(c => c.category))]
    return categories.flatMap(category =>
      browsed.filter(c => c.category === category).map(c => row(t, c, c.name, category)),
    )
  }
  const commandsGroup = t.t('catalog.commands')
  const skillsGroup = t.t('skills.tabSkills')
  const byName = (test: (name: string) => boolean): SlashRow[] =>
    offered
      .filter(c => test(c.name))
      .map(c => row(t, c, c.name, c.category === SKILLS ? skillsGroup : commandsGroup))
  const starts = byName(name => name.startsWith(q))
  const holds = byName(name => !name.startsWith(q) && name.includes(q))
  const aliases = offered.flatMap(c =>
    c.aliases.includes(q) && !c.name.startsWith(q) && !c.name.includes(q)
      ? [row(t, c, q, c.category === SKILLS ? skillsGroup : commandsGroup)]
      : [],
  )
  const all = [...starts, ...holds, ...aliases]
  return [...all.filter(r => r.group === commandsGroup), ...all.filter(r => r.group === skillsGroup)]
}

/** Why the desktop has no surface for a command (the registry's `desktop` mark), in main's words. */
const NO_SURFACE_WORDS = new Map<string, (command: string) => string>([
  [
    'advanced',
    command =>
      `${command} is not shown in the desktop slash palette. Use the relevant desktop control or terminal interface instead.`,
  ],
  [
    'composer-voice',
    () =>
      'Voice chat lives in the composer here: click the microphone button and choose "Start voice chat", or use the voice shortcut from Settings → Keyboard Shortcuts.',
  ],
  ['messaging', command => `${command} is only used from messaging platforms.`],
  ['settings', command => `${command} is managed from the desktop sidebar.`],
  ['terminal', command => `${command} is only available in the terminal interface.`],
])

/** What a typed command the desktop does not run on the server does here instead (main's desktop). */
export type HereAnswer =
  | { readonly kind: 'notice'; readonly command: string; readonly text: string }
  | { readonly kind: 'model-picker' }

/**
 * A typed `/name` main's desktop answers itself instead of running: a command with no desktop surface
 * says where it lives (main's `desktopSlashUnavailableMessage`), `/model` opens the model picker, a
 * subcommand the desktop does not offer says which ones it does (`desktopSubcommandUnavailableMessage`).
 * Null for every other line: it runs, or it is a prompt.
 */
export const answerHere = (line: string): HereAnswer | null => {
  const match = /^\/([^\s/]+)(?:\s+(\S+))?/.exec(line.trimStart())
  const word = match?.[1]?.toLowerCase()
  if (word === undefined) return null
  const spec = registry.commands.find(r => r.name === word || ('aliases' in r && r.aliases.includes(word)))
  if (spec === undefined) return null
  const command = `/${spec.name}`
  const mark = 'desktop' in spec ? spec.desktop : undefined
  if (mark === 'hidden' && spec.name === 'model') return { kind: 'model-picker' }
  const said = mark === undefined ? undefined : NO_SURFACE_WORDS.get(mark)
  if (said !== undefined) return { kind: 'notice', command, text: said(command) }
  if (!('desktop_subcommands' in spec)) return null
  const allowed = spec.desktop_subcommands
  const first = match?.[2]?.toLowerCase() ?? ''
  if (allowed.length === 0)
    return {
      kind: 'notice',
      command,
      text: `${command} is not available in the desktop app — use the terminal for it.`,
    }
  if (first === '')
    return { kind: 'notice', command, text: `${command} needs a subcommand here: ${allowed.join(', ')}.` }
  if (!allowed.some(sub => sub.toLowerCase() === first))
    return {
      kind: 'notice',
      command,
      text: `${command} ${first} is not available in the desktop app — use the terminal for it. Available here: ${allowed.join(', ')}.`,
    }
  return null
}

/** A line the composer would send, read as a command: `/name rest` with `name` offered here. */
export const commandOf = (commands: readonly Command[], line: string): Command | null => {
  const match = /^\/([^\s/]+)(?:\s|$)/.exec(line.trimStart())
  const word = match?.[1]?.toLowerCase()
  if (word === undefined) return null
  return commands.find(c => isOffered(c) && (c.name === word || c.aliases.includes(word))) ?? null
}
