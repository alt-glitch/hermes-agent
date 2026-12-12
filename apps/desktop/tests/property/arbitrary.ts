/** fast-check generators built from a schema's `node`: values it accepts, and near misses it refuses. */

import fc from 'fast-check'
import { FILE_NAME } from '../../ipc/features/fs.ts'
import { MODULE_SHA256, PLUGIN_ID } from '../../ipc/features/plugins.ts'
import { BRANCH, REVISION } from '../../ipc/features/git.ts'
import type { Node } from '../../ipc/schema.ts'

/** Values the schema accepts. Patterned strings come from a small set of known matches. */
export function valid(node: Node): fc.Arbitrary<unknown> {
  switch (node.type) {
    case 'string':
      if (node.pattern !== null) return patterned(node.pattern)
      return fc
        .string({ minLength: node.min, maxLength: Math.min(node.max, 64), unit: 'grapheme' })
        .filter(value => value.length >= node.min && value.length <= node.max)
    case 'number':
      return node.int
        ? fc.integer({ min: Math.max(node.min, -1e9), max: Math.min(node.max, 1e9) })
        : fc.double({
            min: Math.max(node.min, -1e9),
            max: Math.min(node.max, 1e9),
            noNaN: true,
            noDefaultInfinity: true,
          })
    case 'boolean':
      return fc.boolean()
    case 'none':
      return fc.constant(undefined)
    case 'literal':
      return fc.constantFrom(...node.values)
    case 'array':
      return fc.array(valid(node.item), { maxLength: Math.min(node.max, 5) })
    case 'nullable':
      return fc.option(valid(node.inner), { nil: null })
    case 'unknown':
      return fc.jsonValue()
    case 'record':
      return fc.dictionary(fc.string(), valid(node.value), { maxKeys: 5 })
    case 'union':
      return fc.oneof(...node.options.map(valid))
    case 'object': {
      const required = Object.keys(node.fields).filter(key => !node.optional.includes(key))
      const fields = Object.fromEntries(
        Object.entries(node.fields).map(([key, field]) => [key, valid(field)]),
      )
      return fc.record(fields, { requiredKeys: required })
    }
  }
}

const SAMPLES: readonly (readonly [RegExp, readonly string[]])[] = [
  [/^[\w-]+\.[\w-]+$/, ['local.theme', 'paint-night.solar-v2', 'dev_1.color_2']],
  [/^[^\s\p{Cc}]+$/u, ['s1', '20260101_153025_a2f601cf534a', 'work:release.2', "client's-chat", '作業']],
  [
    /^hermes-transfer-\d{4}-\d{2}-\d{2}-\d{6}-[a-f0-9]{16}\.zip$/,
    [
      'hermes-transfer-2026-12-12-182934-0123456789abcdef.zip',
      'hermes-transfer-2025-05-04-001400-ffffffffffffffff.zip',
    ],
  ],
  [/^[a-z0-9][a-z0-9_-]{0,63}$/, ['default', 'work', 'a', 'x-1_y', '0']],
  [
    /^(hermes\.desktop\.|hermes-desktop-|hermes-onboarding-)/,
    ['hermes.desktop.theme', 'hermes-desktop-sidebar', 'hermes-onboarding-done'],
  ],
  [
    /^[\p{L}\p{M}\p{N}](?:[\p{L}\p{M}\p{N}'\u2019-]*[\p{L}\p{M}\p{N}])?$/u,
    ['hermes', "don't", 'naïve', 'x-ray', 'Zürich2'],
  ],
  [
    /^https?:\/\//i,
    ['https://images.example/42', 'http://images.example/sun.png', 'HTTPS://example.org/image?q=23'],
  ],
  [FILE_NAME, ['b.txt', 'New Folder', '.env', '..x']],
  [PLUGIN_ID, ['walks', 'my-Plugin.2', '0'.repeat(96)]],
  [MODULE_SHA256, ['0'.repeat(64), 'deadbeef'.repeat(8)]],
  [BRANCH, ['main', 'feature/x', 'hermes/work-1', 'v1.2']],
  [REVISION, ['HEAD', 'HEAD~1', 'origin/main', 'a1b2c3d']],
  [
    /^data:image\/(png|jpeg|webp|gif);base64,/,
    ['data:image/png;base64,iVBORw0KGgo=', 'data:image/gif;base64,R0lG'],
  ],
]

function patterned(pattern: RegExp): fc.Arbitrary<string> {
  const known = SAMPLES.find(([candidate]) => candidate.source === pattern.source)
  if (known === undefined) throw new Error(`no sample values for pattern ${pattern.source}; add some`)
  return fc.constantFrom(...known[1])
}

/** A value the schema must refuse: the wrong type at the top, or an extra key on an object. */
export function invalid(node: Node): fc.Arbitrary<unknown> {
  const wrongType = fc.anything().filter(value => !sameType(node, value))
  if (node.type !== 'object' || !node.closed) return wrongType
  const extra = fc
    .tuple(valid(node) as fc.Arbitrary<Record<string, unknown>>, fc.string({ minLength: 1 }), fc.jsonValue())
    .filter(([, key]) => !Object.hasOwn(node.fields, key) && key !== '__proto__')
    .map(([value, key, junk]) => ({ ...value, [key]: junk ?? 0 }))
  return fc.oneof(wrongType, extra)
}

function sameType(node: Node, value: unknown): boolean {
  switch (node.type) {
    case 'string':
      return typeof value === 'string'
    case 'number':
      return typeof value === 'number'
    case 'boolean':
      return typeof value === 'boolean'
    case 'none':
      return value === undefined
    case 'literal':
      return node.values.includes(value as string)
    case 'array':
      return Array.isArray(value)
    case 'nullable':
      return value === null || sameType(node.inner, value)
    case 'unknown':
      return true
    case 'union':
      return node.options.some(option => sameType(option, value))
    case 'record':
    case 'object':
      return typeof value === 'object' && value !== null && !Array.isArray(value)
  }
}
