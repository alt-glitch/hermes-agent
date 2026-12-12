/**
 * The boot facts: what main hands a window with its argv, before any IPC, and the one function
 * that reads them back in the preload. Main writes them in the same build, but they cross a process
 * as a string, so the preload parses them against `bootFacts` (unknown keys are dropped).
 */

import * as s from './schema.ts'
import { profileId, windowTarget } from './define.ts'
import { translucencyBoot } from './features/appearance.ts'
import type { BootFacts, WindowRole } from './types.ts'

/** The renderer argument that carries `BootFacts`. */
export const BOOT_ARG = '--hermes-boot='

const profile = s.nullable(profileId)

const windowRole: s.Schema<WindowRole> = s.union(
  s.looseObject({ kind: s.literal('main') }),
  s.looseObject({
    kind: s.literal('session'),
    sessionId: s.string(),
    profile,
    target: s.optional(windowTarget),
  }),
  s.looseObject({ kind: s.literal('instance'), profile }),
  s.looseObject({ kind: s.literal('browser'), tabId: s.string() }),
  s.looseObject({
    kind: s.literal('hud'),
    sessionId: s.nullable(s.string()),
    profile,
    windowing: s.looseObject({
      clickThrough: s.boolean,
      drag: s.literal('main', 'native'),
      cursorFeed: s.boolean,
    }),
  }),
  s.looseObject({ kind: s.literal('quick-entry') }),
  s.looseObject({ kind: s.literal('pet') }),
  s.looseObject({ kind: s.literal('wake') }),
)

export const bootFacts: s.Schema<BootFacts> = s.looseObject({
  window: windowRole,
  platform: s.literal('darwin', 'linux', 'win32'),
  arch: s.string(),
  version: s.string(),
  packaged: s.boolean,
  desktopPlugins: s.optional(s.string({ min: 1 })),
  locale: s.string(),
  dark: s.boolean,
  titleBar: s.literal('native', 'custom'),
  flags: s.looseObject({ local: s.boolean, freshInstall: s.boolean }),
  translucency: s.optional(translucencyBoot),
})

/** The argv entry main adds to a window it opens. */
export const bootArgument = (facts: BootFacts): string =>
  `${BOOT_ARG}${encodeURIComponent(JSON.stringify(facts))}`

/** The boot facts in `argv`, or why there are none (the window cannot start without them). */
export function readBootFacts(argv: readonly string[]): s.Parsed<BootFacts> {
  const arg = argv.find(value => value.startsWith(BOOT_ARG))
  if (arg === undefined) return { ok: false, error: 'the window was opened without boot facts' }
  let raw: unknown
  try {
    raw = JSON.parse(decodeURIComponent(arg.slice(BOOT_ARG.length)))
  } catch (error) {
    return { ok: false, error: `the boot facts are not JSON: ${String(error)}` }
  }
  return bootFacts.parse(raw, 'boot')
}
