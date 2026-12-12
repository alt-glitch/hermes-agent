/**
 * The saved-connections list keeps its rules under any sequence of changes (`main` enforced them
 * in a dozen places: connection-registry.ts normalize, save, remove, set-primary, the merge, the
 * v1 migration, and fixed breaks in each, e.g. a removed primary left dangling, a crafted
 * `{id:'local', kind:'remote'}` replacing this device, a case-variant label duplicating a badge).
 *
 * Generated sequences of saves (every kind, colliding labels in other cases, repeated URLs and SSH
 * targets, edits of existing ids including `local`), removes and primary changes, applied the way
 * the app applies them (a refused change leaves the list as it was). After every step:
 * exactly one `local` entry, a primary and last-used that name an entry, labels unique
 * case-insensitively, ids unique, no two entries dialing the same URL or SSH target, and the
 * list survives a write and a read unchanged. Any JSON read as a list keeps the same rules (two
 * entries for one backend that another writer stored stay) and drops no object: each is an entry
 * or quarantined.
 *
 * Broken variant, kept in `tmp/desktop-main/evidence/connections-broken-primary.txt`: a remove
 * that does not move the primary off the removed entry fails the "primary names an entry" rule.
 */

import { describe, expect, test } from 'bun:test'
import fc from 'fast-check'
import type { Registry, SaveInput } from '../../main/connections/registry.ts'
import {
  dialIdentity,
  encodeRegistry,
  labelKey,
  parseRegistry,
  Refusal,
  removeEntry,
  saveEntry,
  setPrimary,
} from '../../main/connections/registry.ts'

const labels = fc.constantFrom(
  'Homelab',
  'homelab ',
  'HOMELAB',
  'Work',
  'This device',
  'box',
  'Box 2',
  '',
  'x'.repeat(70),
)
const urls = fc.constantFrom(
  'http://10.0.0.5:9119',
  'http://10.0.0.5:9119/',
  'HTTP://10.0.0.5:9119',
  'gw.example:8443',
  'ftp://nope',
  '',
)
const hosts = fc.constantFrom(
  'box.lan',
  'alice@box.lan',
  'alice@box.lan:2222',
  'ssh bob@box.lan',
  '[::1]:22',
  '',
)
const ids = fc.constantFrom('local', 'homelab', 'work', 'box-lan', 'nope', undefined)

const save: fc.Arbitrary<SaveInput> = fc
  .record(
    {
      id: ids,
      kind: fc.constantFrom('local' as const, 'remote' as const, 'cloud' as const, 'ssh' as const),
      label: labels,
      url: urls,
      authMode: fc.constantFrom('token' as const, 'oauth' as const),
      token: fc.constantFrom('tok', ''),
      host: hosts,
      remoteProfile: fc.constantFrom('coder', 'bad name'),
    },
    { requiredKeys: ['kind', 'label'] },
  )
  .map(
    input =>
      Object.fromEntries(Object.entries(input).filter(([, v]) => v !== undefined)) as unknown as SaveInput,
  )

type Step =
  | { readonly op: 'save'; readonly input: SaveInput }
  | { readonly op: 'remove'; readonly id: string }
  | { readonly op: 'primary'; readonly id: string }

const step: fc.Arbitrary<Step> = fc.oneof(
  { weight: 4, arbitrary: save.map((input): Step => ({ op: 'save', input })) },
  { weight: 1, arbitrary: ids.map((id): Step => ({ op: 'remove', id: id ?? 'nope' })) },
  { weight: 1, arbitrary: ids.map((id): Step => ({ op: 'primary', id: id ?? 'nope' })) },
)

function apply(registry: Registry, s: Step): Registry {
  try {
    if (s.op === 'save') return saveEntry(registry, s.input).registry
    if (s.op === 'remove') return removeEntry(registry, s.id)
    return setPrimary(registry, s.id)
  } catch (error) {
    if (error instanceof Refusal) return registry
    throw error
  }
}

function expectRules(registry: Registry, saved = true): void {
  const locals = registry.connections.filter(c => c.kind === 'local')
  expect(locals.map(c => c.id)).toEqual(['local'] as never)
  const entryIds: string[] = registry.connections.map(c => c.id)
  expect(new Set(entryIds).size).toBe(entryIds.length)
  expect(entryIds).toContain(registry.primary)
  expect(entryIds).toContain(registry.lastUsed)
  const keys = registry.connections.map(c => labelKey(c.label))
  expect(new Set(keys).size).toBe(keys.length)
  expect(keys).not.toContain('')
  // Saves refuse a second entry for one backend; a read keeps what another writer stored.
  if (!saved) return
  const dials = registry.connections.map(dialIdentity).filter(d => d !== null)
  expect(new Set(dials).size).toBe(dials.length)
}

describe('saved connections list', () => {
  test('every sequence of saves, removes and primary changes keeps the rules', () => {
    fc.assert(
      fc.property(fc.array(step, { maxLength: 40 }), steps => {
        let registry = parseRegistry(null)
        for (const s of steps) {
          registry = apply(registry, s)
          expectRules(registry)
          // A write and a read change nothing: the next write is the same document.
          const written = encodeRegistry(registry)
          expect(encodeRegistry(parseRegistry(JSON.parse(JSON.stringify(written))))).toEqual(written)
        }
      }),
      { numRuns: 500 },
    )
  })

  test('removing the primary falls back to this device; this device cannot be removed', () => {
    let registry = saveEntry(parseRegistry(null), { kind: 'ssh', label: 'Box', host: 'box.lan' }).registry
    registry = setPrimary(registry, 'box')
    registry = removeEntry(registry, 'box')
    expect(registry.primary).toBe('local' as never)
    expect(() => removeEntry(registry, 'local')).toThrow(Refusal)
    expect(() =>
      saveEntry(registry, { id: 'local', kind: 'remote', label: 'X', url: 'h:1', token: 't' }),
    ).toThrow(Refusal)
  })

  test('a credential never follows a change of gateway authority or path', () => {
    const registry = parseRegistry({
      connections: [
        {
          id: 'lab',
          label: 'Lab',
          kind: 'remote',
          url: 'http://lab:8000/One/',
          token: { encoding: 'plain', value: 'first' },
          headers: { 'X-Key': 'first' },
        },
      ],
    })
    const edit = { id: 'lab', label: 'Lab', kind: 'remote' } as const
    expect(() => saveEntry(registry, { ...edit, url: 'http://a:b@lab:8000/One' })).toThrow(Refusal)
    const same = saveEntry(registry, { ...edit, url: 'http://LAB:8000/One' }).registry
    expect(same.connections.find(c => c.id === 'lab')?.rest).toEqual({ headers: { 'X-Key': 'first' } })
    for (const url of ['http://other/One', 'http://lab:8000/one']) {
      expect(() => saveEntry(registry, { ...edit, url })).toThrow(Refusal)
      const changed = saveEntry(registry, { ...edit, url, token: 'second' }).registry
      expect(JSON.stringify(encodeRegistry(changed))).not.toContain('first')
    }
  })

  test('SSH profile names are checked on save and distinguish two profiles on the same host', () => {
    const entry = { kind: 'ssh', label: 'Lab', host: 'ada@machine:2424' } as const
    const first = saveEntry(parseRegistry(null), { ...entry, remoteProfile: 'marketing' }).registry
    const second = { ...entry, label: 'Lab 2' }
    expect(() => saveEntry(first, { ...second, remoteProfile: 'bad name' })).toThrow(Refusal)
    expect(() => saveEntry(first, { ...second, remoteProfile: 'marketing' })).toThrow(Refusal)
    const added = saveEntry(first, { ...second, remoteProfile: 'sales' }).registry
    expect(added.connections).toHaveLength(3)
  })

  const messy = fc.record(
    {
      primary: fc.oneof(fc.string(), fc.constantFrom('local', 'a', 'b')),
      lastUsed: fc.oneof(fc.string(), fc.constant('a')),
      connections: fc.array(
        fc.oneof(
          fc.record(
            {
              id: fc.constantFrom('a', 'b', 'local', ''),
              kind: fc.constantFrom('local', 'remote', 'cloud', 'ssh', 'plugin'),
              label: fc.oneof(labels, fc.string()),
              url: urls,
              host: hosts,
              token: fc.constant({ encoding: 'plain', value: 't' }),
              futureField: fc.jsonValue(),
            },
            { requiredKeys: ['kind'] },
          ),
          fc.string(),
          fc.integer(),
          fc.constant(null),
        ),
        { maxLength: 12 },
      ),
      launchMode: fc.constantFrom('primary', 'last-used'),
    },
    { requiredKeys: [] },
  )

  test('any document reads as a list that keeps the rules and drops nothing it was given', () => {
    fc.assert(
      fc.property(messy, doc => {
        const registry = parseRegistry(doc)
        expectRules(registry, false)
        const items = (doc.connections ?? []).filter(
          (i): i is NonNullable<typeof i> => i !== null && i !== '',
        )
        const locals = items.filter(i => typeof i === 'object' && i.kind === 'local').length
        const kept = registry.connections.length - (locals === 0 ? 1 : 0) + registry.quarantined.length
        // A second `local` entry is the only thing dropped: the first one wins.
        expect(kept + Math.max(0, locals - 1)).toBe(items.length)
        // Fields this build does not model ride along on the entry, or with the quarantined one.
        for (const raw of items) {
          if (typeof raw !== 'object' || raw.kind === 'local' || !('futureField' in raw)) continue
          const carried =
            registry.connections.some(c => c.rest['futureField'] === raw.futureField) ||
            registry.quarantined.some(q => q['entry'] === raw)
          expect(carried).toBe(true)
        }
      }),
      { numRuns: 500 },
    )
  })
})
