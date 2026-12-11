// Window glass in Chromium, the part a Linux host can prove: the renderer's judge build on a
// machine that says it has translucency (`settings.translucency`), in both shells and both themes,
// with the book stored under main's key. Checked: the root marks main's stylesheet keys on, the
// computed field tokens (transparent under glass, kept by the raised and opaque exceptions), the
// one tint <body> paints (window scope: the chrome mix at the kept share; sidebar scope: split at
// the rail's edge), and the state sent to main. The platform material itself cannot show here.
//
// Run: `bun test scripts/contracts/desktop/translucency.test.ts` (builds the judge renderer first).

import { afterAll, beforeAll, describe, expect, test } from 'bun:test'
import { join, resolve } from 'node:path'

import { type Browser, chromium, type Page } from 'playwright-core'

import { preferencesFor } from '../../../apps/desktop/src/judge/fake-bridge'
import { newTarget } from './new/target'
import { VIEWPORT, type TargetSession } from './runner'
import type { Scenario, Seed, Settings } from './scenario'

const ROOT = resolve(import.meta.dir, '../../..')
const DESKTOP = join(ROOT, 'apps/desktop')
const DIST = join(DESKTOP, 'dist/renderer-translucency')
const BOOK_KEY = 'hermes.desktop.translucency.v2'
const PREFS_KEY = 'hermes-judge-prefs'
/** The judge's browser (`judge.ts`), unless JUDGE_CHROMIUM names another. */
const DEFAULT_CHROMIUM =
  '/home/dev/.cache/ms-playwright/chromium_headless_shell-1248/chrome-headless-shell-linux64/chrome-headless-shell'

let browser: Browser

beforeAll(async () => {
  const build = Bun.spawnSync(['bun', '--no-install', 'src/tools/build.ts', '--judge', '--outdir', DIST], {
    cwd: DESKTOP,
    stdout: 'ignore',
    stderr: 'inherit',
  })
  if (build.exitCode !== 0) throw new Error('the judge renderer did not build')
  browser = await chromium.launch({ executablePath: process.env.JUDGE_CHROMIUM ?? DEFAULT_CHROMIUM })
}, 120_000)

afterAll(async () => {
  await browser?.close()
})

const seed = async (): Promise<Seed> =>
  (await Bun.file(join(ROOT, 'contracts/desktop/seeds/base.json')).json()) as Seed

interface Opened {
  readonly page: Page
  readonly session: TargetSession
}

/** The app's main window on `settings`' machine, with `book` stored (null: none). */
const open = async (settings: Settings, book: object | null): Promise<Opened> => {
  const scenario: Scenario = { name: 'translucency', description: '', seed: await seed(), settings, steps: [] }
  const session = await newTarget(DIST, scenario)
  const context = await browser.newContext({ viewport: VIEWPORT })
  const page = await context.newPage()
  await session.prepare(context, page, settings, 'first')
  await page.goto(session.url('/', settings, 'first'))
  await page.waitForSelector('[data-glass-shell]')
  if (book !== null) {
    // The judge's machine keeps written preferences across a reload (`fake-bridge.ts`).
    const prefs = { ...preferencesFor(settings), [BOOK_KEY]: JSON.stringify(book) }
    await page.evaluate(({ key, value }) => sessionStorage.setItem(key, value), {
      key: PREFS_KEY,
      value: JSON.stringify(prefs),
    })
    await page.reload()
    await page.waitForSelector('[data-glass-shell]')
  }
  // The rail's edge is measured after the shell lays out.
  await page.waitForTimeout(100)
  return { page, session }
}

interface Facts {
  readonly glass: boolean
  readonly glassOn: boolean
  readonly clear: boolean
  readonly scope: string | null
  readonly keep: string
  readonly railEdge: string
  /** The field tokens as <html> computes them. */
  readonly chat: string
  readonly sidebar: string
  readonly editor: string
  /** A probe inside `[data-glass-raised]` and one inside `[data-glass-opaque]`. */
  readonly raisedChat: string
  readonly opaqueChat: string
  /** What the shell and <body> paint. */
  readonly shellPaint: string
  readonly bodyColor: string
  readonly bodyImage: string
  /** The colour <body> mixes its tint from (the portal's canvas, else the chrome). */
  readonly tintSource: string
  readonly railRight: number
  readonly sent: unknown[]
}

const facts = (page: Page): Promise<Facts> =>
  page.evaluate(() => {
    const root = document.documentElement
    const css = getComputedStyle(root)
    const probe = (attribute: string): string => {
      const holder = document.createElement('div')
      holder.setAttribute(attribute, '')
      document.body.append(holder)
      const value = getComputedStyle(holder).getPropertyValue('--ui-chat-surface-background').trim()
      holder.remove()
      return value
    }
    const paint = (value: string): string => {
      const swatch = document.createElement('div')
      swatch.style.background = value
      document.body.append(swatch)
      const colour = getComputedStyle(swatch).backgroundColor
      swatch.remove()
      return colour
    }
    const body = getComputedStyle(document.body)
    const shell = document.querySelector('[data-glass-shell]')
    const rail = document.querySelector('[data-glass-rail]')
    return {
      glass: root.hasAttribute('data-hermes-glass'),
      glassOn: root.hasAttribute('data-hermes-glass-on'),
      clear: root.hasAttribute('data-hermes-clear'),
      scope: root.getAttribute('data-hermes-glass-scope'),
      keep: root.style.getPropertyValue('--translucency-glass-keep'),
      railEdge: root.style.getPropertyValue('--glass-rail-edge'),
      chat: css.getPropertyValue('--ui-chat-surface-background').trim(),
      sidebar: css.getPropertyValue('--ui-sidebar-surface-background').trim(),
      editor: css.getPropertyValue('--ui-editor-surface-background').trim(),
      raisedChat: probe('data-glass-raised'),
      opaqueChat: probe('data-glass-opaque'),
      shellPaint: shell === null ? '' : getComputedStyle(shell).backgroundColor,
      bodyColor: body.backgroundColor,
      bodyImage: body.backgroundImage,
      tintSource: paint(root.dataset['shell'] === 'portal' ? 'var(--portal-surface-canvas)' : 'var(--ui-bg-chrome)'),
      railRight: rail === null ? -1 : Math.round(rail.getBoundingClientRect().right),
      sent: (window as unknown as { __judgeTranslucency?: unknown[] }).__judgeTranslucency ?? [],
    }
  })

/** The channels of a computed colour, alpha last (1 when it has none). */
const channels = (colour: string): number[] => {
  const numbers = (colour.match(/-?\d*\.?\d+(?:e-?\d+)?/g) ?? []).map(Number)
  const rgb = colour.startsWith('color(srgb') ? numbers.slice(0, 3).map(n => n * 255) : numbers.slice(0, 3)
  return [...rgb, numbers[3] ?? 1]
}

const close = async ({ page, session }: Opened): Promise<void> => {
  await page.context().close()
  await session.close()
}

const SHELLS = ['portal', 'classic'] as const
const THEMES = ['light', 'dark'] as const

describe.each(SHELLS)('%s shell', shell => {
  describe.each(THEMES)('%s theme', theme => {
    const machine: Settings = { shell, theme, locale: 'en', translucency: { glass: true } }

    test("main's default on a glass machine: glass over the sidebar, 29 % tint", async () => {
      const opened = await open(machine, null)
      const seen = await facts(opened.page)
      expect(seen).toMatchObject({ glass: true, glassOn: true, clear: false, scope: 'sidebar', keep: '71%' })
      expect([seen.chat, seen.sidebar, seen.editor]).toEqual(['transparent', 'transparent', 'transparent'])
      expect(seen.railRight).toBeGreaterThan(0)
      expect(seen.railEdge).toBe(`${seen.railRight}px`)
      expect(seen.bodyImage).toContain('linear-gradient')
      expect(seen.bodyImage).toContain(seen.railEdge)
      expect(channels(seen.shellPaint)[3]).toBe(0)
      expect(seen.sent.at(-1)).toEqual({ mode: 'glass', intensity: 29, fade: 0, material: theme === 'light' ? 'header' : 'titlebar', scope: 'sidebar' })
      await close(opened)
    }, 30_000)

    test('whole-window glass: <body> paints the one tint, raised and opaque surfaces keep a fill', async () => {
      // Edited while light was on screen: dark keeps the base.
      const book = { mode: 'glass', base: { intensity: 40, scope: 'window' }, light: { intensity: 60 } }
      const opened = await open(machine, book)
      const seen = await facts(opened.page)
      const kept = theme === 'light' ? 40 : 60
      expect(seen).toMatchObject({ glass: true, scope: 'window', keep: `${kept}%` })
      expect(seen.chat).toBe('transparent')
      expect(seen.bodyImage).toBe('none')
      const [r, g, b, alpha] = channels(seen.bodyColor)
      const [sr, sg, sb] = channels(seen.tintSource)
      expect(alpha).toBeCloseTo(kept / 100, 2)
      expect([r, g, b].map(Math.round)).toEqual([sr, sg, sb].map(Math.round))
      expect(seen.raisedChat).not.toBe('transparent')
      expect(seen.raisedChat).toContain('94%')
      expect(seen.opaqueChat).not.toBe('transparent')
      expect(seen.sent.at(-1)).toMatchObject({ mode: 'glass', intensity: 100 - kept, scope: 'window' })
      await close(opened)
    }, 30_000)

    test('clear mode fades the window natively; the page keeps its surfaces', async () => {
      const opened = await open(machine, { mode: 'clear', base: { intensity: 50 } })
      const seen = await facts(opened.page)
      expect(seen).toMatchObject({ glass: false, glassOn: false, clear: true, scope: null, keep: '' })
      expect(seen.chat).not.toBe('transparent')
      expect(seen.sent.at(-1)).toMatchObject({ mode: 'clear', intensity: 50 })
      await close(opened)
    }, 30_000)

    test('a lever at zero is off', async () => {
      const opened = await open(machine, { mode: 'glass', base: { intensity: 0 } })
      const seen = await facts(opened.page)
      expect(seen).toMatchObject({ glass: false, glassOn: false, clear: false, keep: '' })
      expect(seen.chat).not.toBe('transparent')
      await close(opened)
    }, 30_000)

    test('a machine without translucency resolves any stored book to off', async () => {
      const { translucency: _none, ...linux } = machine
      const opened = await open(linux, { mode: 'glass', base: { intensity: 80, scope: 'window' } })
      const seen = await facts(opened.page)
      expect(seen).toMatchObject({ glass: false, glassOn: false, clear: false, keep: '' })
      expect(seen.chat).not.toBe('transparent')
      expect(seen.sent.at(-1)).toMatchObject({ intensity: 0, fade: 0 })
      await close(opened)
    }, 30_000)
  })
})
