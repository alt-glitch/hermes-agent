/**
 * A failed turn's card against main. main's server builds the descriptor (`agent/error_surface.py`
 * build_error_surface_from_result) and its window picks the copy and the actions from it
 * (`lib/error-surface.ts`: errorCardKey, errorCardActions, errorCardSeverity). The rewrite's window
 * derives the descriptor from the wire's typed failure (`conversation/failure.ts`). For every
 * reason the wire can carry, with a hosted, a custom-endpoint and a sign-in provider, and with
 * plain, dropped-stream and disk-full words, both must name the same layer, code, retryability,
 * credential kind, copy key, actions and severity.
 *
 * Needs HERMES_MAIN (a main checkout) and HERMES_MAIN_PYTHON (a command, words split on spaces,
 * that runs main's Python with main's checkout as the working folder: `_refs/b.sh python` here).
 */

import { describe, expect, test } from 'bun:test'
import { spawnSync } from 'node:child_process'
import { mkdtempSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { SHAPES, type ModelFailed } from '@hermes/wire'
import {
  cardActions,
  cardKey,
  cardSeverity,
  surfaceOf,
  type FailureSurface,
} from '../../conversation/failure'

const MAIN = process.env['HERMES_MAIN']
const PYTHON = process.env['HERMES_MAIN_PYTHON']?.split(' ').filter(Boolean)
const NOW = 1_800_000_000_000

const reasons = (): readonly ModelFailed['reason'][] => {
  const shape = SHAPES.ModelFailed
  if (shape.t !== 'obj') throw new Error('ModelFailed is not an object shape')
  const field = shape.fields.find(([name]) => name === 'reason')?.[1]
  if (field?.t !== 'lit') throw new Error('ModelFailed.reason is not a literal')
  return field.v.filter((v): v is ModelFailed['reason'] => typeof v === 'string')
}

const PROVIDERS = ['openrouter', 'custom', 'nous', 'anthropic', 'qwen-oauth']
const WORDS = [
  'The request failed.',
  'peer closed connection without sending a response',
  'No space left on device',
]

interface Case {
  readonly reason: ModelFailed['reason']
  readonly provider: string
  readonly words: string
}

const cases: readonly Case[] = MAIN
  ? reasons().flatMap(reason =>
      PROVIDERS.flatMap(provider => WORDS.map(words => ({ reason, provider, words }))),
    )
  : []

/** main's server descriptors for `cases`, in order. */
const mainSurfaces = (): unknown[] => {
  const script = `
import json, sys
from agent.error_surface import build_error_surface_from_result as build
cases = json.load(open(sys.argv[1]))
print(json.dumps([build({"failed": True, "error": c["words"], "failure_reason": c["reason"]}, c["provider"], "vendor/model-x") for c in cases]))
`
  const dir = mkdtempSync(join(tmpdir(), 'failure-card-'))
  writeFileSync(join(dir, 'cases.json'), JSON.stringify(cases))
  const [command = 'python', ...args] = PYTHON ?? []
  const result = spawnSync(command, [...args, '-c', script, join(dir, 'cases.json')], {
    encoding: 'utf8',
    env: { ...process.env, BENCH_HOME: dir, BENCH_CWD: MAIN },
    maxBuffer: 64 * 1024 * 1024,
  })
  if (result.status !== 0) throw new Error(`main's server: ${result.stderr}`)
  const lines = result.stdout.trim().split('\n')
  return JSON.parse(lines.at(-1) ?? '[]') as unknown[]
}

/** main's window: card key, actions and severity for each server descriptor. */
const mainCards = (surfaces: readonly unknown[]): unknown[] => {
  const dir = mkdtempSync(join(tmpdir(), 'failure-card-ts-'))
  const runner = join(dir, 'run.ts')
  writeFileSync(join(dir, 'surfaces.json'), JSON.stringify(surfaces))
  writeFileSync(
    runner,
    `
const MAIN = ${JSON.stringify(MAIN)}
Bun.plugin({
  name: 'main-aliases',
  setup(build) {
    build.onResolve({ filter: /^@hermes\\/shared$/ }, () => ({ path: MAIN + '/apps/shared/src/index.ts' }))
    build.onResolve({ filter: /^@\\// }, args => ({ path: MAIN + '/apps/desktop/src/' + args.path.slice(2) + '.ts' }))
  },
})
const card = await import(MAIN + '/apps/desktop/src/lib/error-surface.ts')
const surfaces = await Bun.file(${JSON.stringify(join(dir, 'surfaces.json'))}).json()
Date.now = () => ${NOW}
console.log(JSON.stringify(surfaces.map(raw => {
  const surface = card.parseErrorSurface(raw)
  return { key: card.errorCardKey(surface), actions: card.errorCardActions(surface), severity: card.errorCardSeverity(surface) }
})))
`,
  )
  const result = spawnSync('bun', ['--no-install', runner], {
    encoding: 'utf8',
    cwd: dir,
    maxBuffer: 64 * 1024 * 1024,
  })
  if (result.status !== 0) throw new Error(`main's window: ${result.stderr}`)
  return JSON.parse(result.stdout.trim().split('\n').at(-1) ?? '[]') as unknown[]
}

const ours = (c: Case): { surface: FailureSurface; card: unknown } => {
  const surface = surfaceOf(
    {
      kind: 'model',
      reason: c.reason,
      message: c.words,
      provider: c.provider,
      model: 'vendor/model-x',
      status: null,
      retry_after: null,
      attempts: 1,
    },
    null,
    NOW / 1000,
  )
  const { primary, secondary } = cardActions(surface, NOW)
  return {
    surface,
    card: {
      key: cardKey(surface),
      actions: secondary === undefined ? { primary } : { primary, secondary },
      severity: cardSeverity(surface, NOW),
    },
  }
}

describe.skipIf(MAIN === undefined || PYTHON === undefined)('failed-turn card against main', () => {
  test('every wire reason reads as main reads it: layer, code, retry, credential, copy, actions, severity', () => {
    const surfaces = mainSurfaces()
    const cards = mainCards(surfaces)
    expect(surfaces).toHaveLength(cases.length)
    const differ: string[] = []
    cases.forEach((c, i) => {
      const theirs = surfaces[i] as Record<string, unknown>
      const mine = ours(c)
      const left = {
        layer: theirs['layer'],
        code: theirs['code'],
        retryable: theirs['retryable'],
        authKind: theirs['auth_kind'],
        card: cards[i],
      }
      const right = {
        layer: mine.surface.layer,
        code: mine.surface.code,
        retryable: mine.surface.retryable,
        authKind: mine.surface.authKind,
        card: mine.card,
      }
      if (JSON.stringify(left) !== JSON.stringify(right))
        differ.push(`${JSON.stringify(c)}\n  main ${JSON.stringify(left)}\n  ours ${JSON.stringify(right)}`)
    })
    expect(differ).toEqual([])
  }, 120_000)
})
