/**
 * Bug class: the slash palette offers the wrong rows for what was typed (main's history: a flat cut
 * that offered no skill at all on a large install, `/platform` swapped for `/platforms`, retired
 * names offered; `tui_gateway/command_discovery.py` `_rank_slash_completions`, `slash_fuzzy.py`).
 *
 * Property: for any command list and typed word, every offered row matches the word, no row is
 * offered twice, commands come before skills and each kind is at most 30 rows, commands keep
 * main's tier order (exact, prefix, substring on the name, then the same on the description) and,
 * within a tier, the rows whose name starts with the word first (the completer's own matches), then
 * served order; a bare `/` offers every command row in served order.
 */

import { describe, expect, test } from 'bun:test'
import fc from 'fast-check'
import type { Command, Skill } from '@hermes/wire'
import { offered, paletteItems, score } from '@hermes/terminal-model/palette'

const word = fc.constantFrom('mo', 'model', 'moa', 'queue', 'q', 'status', 'sb', 'memory', 'new', 'x', 'goal')
const nameArb = fc
  .array(word, { minLength: 1, maxLength: 2 })
  .map(parts => parts.join('-'))
  .filter(name => name.length > 0)
const commandArb: fc.Arbitrary<Command> = fc.record({
  name: nameArb,
  description: fc.array(word, { maxLength: 6 }).map(w => w.join(' ')),
  aliases: fc.array(nameArb, { maxLength: 2 }),
  args: fc.constantFrom('', '[name]', '<prompt>'),
  category: fc.constantFrom('Session', 'Info', 'Skills'),
  runs: fc.constant('server' as const),
  shared: fc.boolean(),
})

/** Distinct names across commands and aliases, as a registry guarantees. */
function distinct(commands: readonly Command[]): Command[] {
  const seen = new Set<string>()
  const out: Command[] = []
  for (const command of commands) {
    const names = [command.name, ...command.aliases]
    if (names.some(n => seen.has(n)) || new Set(names).size !== names.length) continue
    for (const n of names) seen.add(n)
    out.push(command.category === 'Skills' ? { ...command, aliases: [] } : command)
  }
  return out
}

const skillsFor = (commands: readonly Command[]): Skill[] =>
  commands
    .filter(c => c.category === 'Skills')
    .map((c, i) => ({
      name: c.name,
      command: '/' + c.name,
      usage: 0,
      locked: false,
      essential: false,
      category: 'x',
      description: c.description,
      enabled: true,
      source: i % 2 === 0 ? 'bundled' : 'user',
      available: true,
    }))

const c = (name: string, description: string, aliases: string[] = []): Command => ({
  name,
  description,
  aliases,
  args: '',
  category: 'Session',
  runs: 'server',
  shared: true,
})

describe('slash palette', () => {
  test('offered rows match, are unique, kinds ordered and bounded, tiers ascend', () => {
    fc.assert(
      fc.property(fc.array(commandArb, { maxLength: 40 }), word, (raw, typed) => {
        const commands = distinct(raw)
        const items = paletteItems(commands, skillsFor(commands))
        const rows = offered(items, `/${typed}`)
        const byName = new Map(items.map(item => [item.row.name, item]))
        expect(new Set(rows.map(r => r.name)).size).toBe(rows.length)
        const kinds = rows.map(r => byName.get(r.name)?.skill)
        expect(kinds.indexOf(true) === -1 || kinds.lastIndexOf(false) < kinds.indexOf(true)).toBe(true)
        expect(kinds.filter(k => k === false).length).toBeLessThanOrEqual(30)
        expect(kinds.filter(k => k === true).length).toBeLessThanOrEqual(30)
        const tiers = rows.map(r => {
          const item = byName.get(r.name)
          if (item === undefined) throw new Error(`offered a row no command has: ${r.name}`)
          const at = items.indexOf(item) + (item.key.startsWith(typed) ? 0 : items.length)
          return { tier: score(item, typed), skill: item.skill, at }
        })
        for (const t of tiers) expect(Number.isFinite(t.tier)).toBe(true)
        const commandTiers = tiers.filter(t => !t.skill)
        for (let i = 1; i < commandTiers.length; i += 1) {
          const [a, b] = [commandTiers[i - 1], commandTiers[i]]
          if (a === undefined || b === undefined) continue
          expect(a.tier < b.tier || (a.tier === b.tier && a.at < b.at)).toBe(true)
        }
      }),
      { numRuns: 1500 },
    )
  })

  test('a bare slash offers every command row in served order', () => {
    fc.assert(
      fc.property(fc.array(commandArb, { maxLength: 40 }), raw => {
        const commands = distinct(raw)
        const items = paletteItems(commands, skillsFor(commands))
        const expected = items.filter(item => !item.skill).map(item => item.row.name)
        const rows = offered(items, '/').map(r => r.name)
        expect(rows.slice(0, expected.length)).toEqual(expected)
      }),
      { numRuns: 500 },
    )
  })

  test("counterexample (main's /mo): registry order breaks ties, a name match outranks a description match", () => {
    const items = paletteItems(
      [
        c('journey', 'Open the learning journey timeline', ['memory-graph']),
        c('queue', 'list/edit/rm/move queued prompts', ['q']),
        c('status', 'Show session, model, token'),
        c('moa', 'Mixture of Agents'),
        c('model', 'Switch model'),
        c('statusbar', 'Toggle the context/model status bar', ['sb']),
        c('memory', 'Review pending memory writes'),
      ],
      [],
    )
    expect(offered(items, '/mo').map(r => r.name)).toEqual([
      '/moa',
      '/model',
      '/memory-graph',
      '/memory',
      '/queue',
      '/q',
      '/status',
      '/statusbar',
      '/sb',
    ])
  })
})
