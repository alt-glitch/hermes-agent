// Runs one scenario against one target in headless Chromium and returns its captures.
//
// Determinism (README: "Determinism"): 1280x800 (or the scenario's viewport) at deviceScaleFactor 1,
// en-US, UTC, the scenario's color scheme, reduced motion, a page clock frozen at CLOCK_START that
// moves only in fixed steps, a seeded Math.random, no CSS animations/transitions/caret, and no
// network outside the judge server.
//
// A scenario may open more than one page (`open`, `focus`): every page lives in one browser context
// against the same target, all page clocks move together, and the fake bridges relay between pages
// what main's Electron process relays between windows (README: "Several windows").

import type { Browser, BrowserContext, Locator, Page } from 'playwright-core'

import { collectLayout, type Layout } from './layout'
import {
  CLOCK_START,
  type Push,
  type Rendered,
  type Scenario,
  type Settings,
  type Step,
  type Target,
  type Viewport,
  type WindowKind
} from './scenario'

export const VIEWPORT = { deviceScaleFactor: 1, height: 800, width: 1280 }

/** One settle: SETTLE_STEPS page-clock steps of STEP_MS each. A fixed amount of page time, so every
 *  run shows the same clock; between steps the real world (network, sockets) gets to catch up. */
const STEP_MS = 100
const SETTLE_STEPS = 15
const BOOT_SETTLE_STEPS = 40
/** Real time given to the page between two clock steps, and the longest wait for in-flight requests. */
const REAL_PAUSE_MS = 40
const REAL_IDLE_CAP_MS = 2000

/** The longest real-time wait for a `wait` step, and how often it looks. */
const WAIT_CAP_MS = 10_000
const WAIT_POLL_MS = 25

/** Runs in the page: how many of `until` it shows (scenario.ts `Rendered` says what counts). */
function countRendered(until: Rendered): number {
  switch (until) {
    case 'math':
      return document.querySelectorAll('.katex').length
    case 'highlight':
      // The innermost `pre` per block: an app may wrap shiki's own `pre` in one of its own.
      return [...document.querySelectorAll('pre')].filter(
        pre => pre.querySelector('pre') === null && pre.querySelector('code span[style*="color"]') !== null
      ).length
  }
}

/**
 * Runs in the page: the middle of the visible part of the scrolling pane that holds `element` (the
 * nearest ancestor that scrolls vertically), or of the window when none does.
 */
function scrollPoint(element: Element): { x: number; y: number } {
  let pane: Element | null = element.parentElement

  while (pane) {
    const overflow = getComputedStyle(pane).overflowY

    if ((overflow === 'auto' || overflow === 'scroll') && pane.scrollHeight > pane.clientHeight) {
      break
    }

    pane = pane.parentElement
  }

  const box = pane?.getBoundingClientRect() ?? new DOMRect(0, 0, window.innerWidth, window.innerHeight)
  const left = Math.max(0, box.left)
  const top = Math.max(0, box.top)
  const right = Math.min(window.innerWidth, box.right)
  const bottom = Math.min(window.innerHeight, box.bottom)

  return { x: Math.round((left + right) / 2), y: Math.round((top + bottom) / 2) }
}

export interface Capture {
  name: string
  description: string
  route: string
  /** The window kind of the page the capture was taken on. */
  window: WindowKind
  /** That page's name, when the scenario opened more than one page. */
  pageName?: string
  viewport: Viewport
  transparent: boolean
  png: Buffer
  aria: string
  /** Page facts the aria snapshot leaves out (see pageFacts), as stable JSON text. */
  page: string
  /** Element boxes and computed styles, read after the screenshot when RunOptions.layout asks for it. */
  layout?: Omit<Layout, 'capture' | 'route' | 'scenario' | 'target'>
}

export interface RunOptions {
  /** Read the layout (layout.ts) at the captures this returns true for. */
  layout?: (capture: string) => boolean
}

/**
 * What the aria snapshot does not carry but a user meets: the document language and writing
 * direction (an RTL locale lays the whole app out mirrored), the window title, and which element
 * has keyboard focus (where typing goes).
 */
async function pageFacts(page: Page): Promise<string> {
  const facts = await page.evaluate(() => ({
    dir: document.documentElement.dir || getComputedStyle(document.documentElement).direction,
    lang: document.documentElement.lang,
    title: document.title
  }))
  const focused = page.locator(':focus')
  const focus = (await focused.count()) ? (await focused.first().ariaSnapshot({ timeout: 5_000 })).split('\n')[0] : null

  return `${JSON.stringify({ ...facts, focus }, null, 2)}\n`
}

/** What a target must provide: where its page is, and how a backend push reaches it. */
export interface TargetSession {
  /** Origin whose requests are allowed; everything else is blocked. */
  origin: string
  /** URL for the first load of `route` in a page with these settings (`settings.window` is its kind). */
  url(route: string, settings: Settings, page: PageTag): string
  /** Install init scripts on the page before its first page script runs. */
  prepare(context: BrowserContext, page: Page, settings: Settings, tag: PageTag): Promise<void>
  /** Deliver a backend push; `pages` are every open page, the current one first. */
  push(pages: Page[], push: Push): Promise<void>
  /** Requests the target is still answering. */
  inFlight(): number
  /** Before each step: the name of the next capture step from here on (null: none left). */
  upcoming?(capture: null | string): void
  /** Right after a capture was taken on the page `tag`. */
  captured?(tag: PageTag, capture: string): void
  close(): Promise<void>
}

/** Which page of a scenario: `first` is the page the scenario starts on (its tag changes nothing). */
export type PageTag = 'first' | (string & {})

/** A window request the app made of its (fake) Electron process: open this kind at this route. */
export interface WindowRequest {
  window: WindowKind
  path: string
  from: string
}

interface OpenPage {
  name: string
  tag: PageTag
  page: Page
  settings: Settings
  viewport: Viewport
  transparent: boolean
  loaded: boolean
}

const DETERMINISM_CSS = `
*, *::before, *::after {
  animation-delay: 0s !important;
  animation-duration: 0s !important;
  animation-iteration-count: 1 !important;
  transition-delay: 0s !important;
  transition-duration: 0s !important;
  caret-color: transparent !important;
  scroll-behavior: auto !important;
}
`

/** Runs in the page before any page script: seeded Math.random and the determinism stylesheet. */
function installDeterminism(css: string): void {
  let state = 0x9e3779b9

  Math.random = () => {
    state = (state + 0x6d2b79f5) | 0
    let t = Math.imul(state ^ (state >>> 15), 1 | state)
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t

    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }

  const inject = () => {
    const style = document.createElement('style')
    style.setAttribute('data-judge', 'determinism')
    style.textContent = css
    ;(document.head ?? document.documentElement).appendChild(style)
  }

  if (document.documentElement) {
    inject()
  } else {
    document.addEventListener('DOMContentLoaded', inject, { once: true })
  }
}

export function locate(page: Page, target: Target): Locator {
  const scope: Page | Locator = target.within ? locate(page, target.within) : page
  const base =
    'role' in target
      ? scope.getByRole(target.role as Parameters<Page['getByRole']>[0], {
          ...(target.name !== undefined ? { name: target.name } : {}),
          exact: target.exact ?? false
        })
      : scope.getByText(target.text, { exact: target.exact ?? false })

  return base.nth(target.nth ?? 0)
}

export class ScenarioRun {
  private context!: BrowserContext
  private readonly pages = new Map<string, OpenPage>()
  private current!: OpenPage
  /** Page time since CLOCK_START; a page opened later starts its clock here. */
  private elapsedMs = 0
  private relaying = 0
  private stepIndex = 0
  private readonly requests: WindowRequest[] = []
  private readonly pageErrors: string[] = []
  readonly log: string[] = []

  constructor(
    private readonly browser: Browser,
    private readonly scenario: Scenario,
    private readonly target: TargetSession,
    private readonly options: RunOptions = {}
  ) {}

  private get page(): Page {
    return this.current.page
  }

  async start(): Promise<void> {
    const { settings } = this.scenario
    const viewport = settings.viewport ?? { height: VIEWPORT.height, width: VIEWPORT.width }
    this.context = await this.browser.newContext({
      colorScheme: settings.theme === 'dark' ? 'dark' : 'light',
      deviceScaleFactor: VIEWPORT.deviceScaleFactor,
      locale: 'en-US',
      reducedMotion: 'reduce',
      serviceWorkers: 'block',
      timezoneId: 'UTC',
      viewport: { height: viewport.height, width: viewport.width }
    })
    const allowed = this.target.origin

    await this.context.route('**/*', route =>
      route.request().url().startsWith(allowed) || route.request().url().startsWith('data:')
        ? route.continue()
        : (this.log.push(`blocked ${route.request().url()}`), route.abort('blockedbyclient'))
    )
    await this.context.routeWebSocket(
      url => !url.toString().startsWith(allowed.replace(/^http/, 'ws')),
      ws => {
        this.log.push(`blocked websocket ${ws.url()}`)
        void ws.close()
      }
    )
    // The fake bridges' door to the fake Electron process: relays between pages and window requests.
    await this.context.exposeBinding('__judgeRelay', (source, channel: string, payload: unknown) =>
      this.relay(source.page, channel, payload)
    )
    this.current = await this.openPage(settings.window ?? 'main', 'first', settings, viewport, settings.transparent ?? false)
  }

  private async openPage(
    name: string,
    tag: PageTag,
    settings: Settings,
    viewport: Viewport,
    transparent: boolean
  ): Promise<OpenPage> {
    if (this.pages.has(name)) {
      throw new Error(`a page named ${name} is already open`)
    }

    const page = await this.context.newPage()

    if (tag !== 'first') {
      await page.setViewportSize(viewport)
    }

    page.on('pageerror', error => this.pageErrors.push(error.message))
    page.on('console', message => {
      if (message.type() === 'error') {
        this.log.push(`console error: ${message.text().split('\n')[0].slice(0, 300)}`)
      }
    })
    const now = new Date(Date.parse(CLOCK_START) + this.elapsedMs)
    await page.clock.install({ time: now })
    await page.clock.pauseAt(now)
    await page.addInitScript(installDeterminism, DETERMINISM_CSS)
    await this.target.prepare(this.context, page, settings, tag)
    const open: OpenPage = { loaded: false, name, page, settings, tag, transparent, viewport }
    this.pages.set(name, open)

    return open
  }

  /**
   * A fake bridge spoke to the fake Electron process (see installFakeBridge's `relay`). Answers how
   * many pages heard it (a window request counts as heard).
   */
  private async relay(source: Page, channel: string, payload: unknown): Promise<number> {
    const from = [...this.pages.values()].find(open => open.page === source)?.name ?? '?'

    if (channel === 'window.open') {
      const request = payload as { window: WindowKind; path: string }
      this.requests.push({ from, path: request.path, window: request.window })
      this.log.push(`window request from ${from}: ${request.window} ${request.path}`)

      return 1
    }

    // Every other page hears it; each fake bridge keeps what its window kind would receive.
    this.relaying += 1
    let heard = 0

    try {
      for (const open of this.pages.values()) {
        if (open.page !== source && open.loaded) {
          heard += 1
          await open.page.evaluate(
            ([name, body, sender]) =>
              (window as unknown as { __judgeDeliver?: (c: string, p: unknown, f: string) => void }).__judgeDeliver?.(
                name as string,
                body,
                sender as string
              ),
            [channel, payload, from] as const
          )
        }
      }
    } finally {
      this.relaying -= 1
    }

    return heard
  }

  /** Let the pages reach a quiet state, moving every page clock a fixed amount. */
  private async settle(steps = SETTLE_STEPS): Promise<void> {
    for (let index = 0; index < steps; index += 1) {
      const deadline = Date.now() + REAL_IDLE_CAP_MS

      while ((this.target.inFlight() > 0 || this.relaying > 0) && Date.now() < deadline) {
        await Bun.sleep(10)
      }

      await Bun.sleep(REAL_PAUSE_MS)

      for (const open of this.pages.values()) {
        if (open.loaded) {
          await open.page.clock.runFor(STEP_MS)
        }
      }

      this.elapsedMs += STEP_MS
    }

    await this.page.evaluate(() => document.fonts.ready.then(() => undefined))

    for (let tries = 0; tries < 50; tries += 1) {
      const pending = await this.page.evaluate(() => [...document.images].filter(image => !image.complete).length)

      if (!pending) {
        break
      }

      await Bun.sleep(20)
    }
  }

  /**
   * Hold until the page shows `count` of what `until` names (scenario.ts `Rendered`), polling in
   * real time with the page clock still: a lazily loaded chunk, a grammar or a formula lands on
   * network and promise time, not on timers. Runs out after WAIT_CAP_MS and logs it.
   */
  private async waitRendered(until: Rendered, count: number): Promise<void> {
    const deadline = Date.now() + WAIT_CAP_MS
    let seen = 0

    while (Date.now() < deadline) {
      seen = await this.page.evaluate(countRendered, until)

      if (seen >= count && this.target.inFlight() === 0) {
        return
      }

      await Bun.sleep(WAIT_POLL_MS)
    }

    this.log.push(`wait timed out: ${until} ${seen} of ${count}`)
  }

  private async navigate(path: string): Promise<void> {
    if (!this.current.loaded) {
      await this.page.goto(this.target.url(path, this.current.settings, this.current.tag), { waitUntil: 'domcontentloaded' })
      this.current.loaded = true
      await this.settle(BOOT_SETTLE_STEPS)

      return
    }

    await this.page.evaluate(hash => {
      window.location.hash = hash
    }, path)
    await this.settle()
  }

  private currentRoute(): string {
    const hash = new URL(this.page.url()).hash.replace(/^#/, '')

    return hash || '/'
  }

  private async open(step: Extract<Step, { do: 'open' }>): Promise<void> {
    let path = step.path

    if (path === undefined) {
      const at = this.requests.findIndex(request => request.window === step.window)

      if (at < 0) {
        throw new Error(`the app asked for no ${step.window} window`)
      }

      path = this.requests.splice(at, 1)[0].path
    }

    const settings: Settings = {
      ...this.scenario.settings,
      transparent: step.transparent,
      viewport: step.viewport,
      window: step.window
    }
    const viewport = step.viewport ?? { height: VIEWPORT.height, width: VIEWPORT.width }
    this.current = await this.openPage(step.page, step.page, settings, viewport, step.transparent ?? false)
    await this.navigate(path)
  }

  async step(step: Step): Promise<Capture | null> {
    const at = this.scenario.steps.indexOf(step, this.stepIndex)
    this.stepIndex = at < 0 ? this.stepIndex : at + 1
    const next = this.scenario.steps.slice(at < 0 ? this.stepIndex : at).find(item => item.do === 'capture')
    this.target.upcoming?.(next && next.do === 'capture' ? next.name : null)

    switch (step.do) {
      case 'navigate':
        await this.navigate(step.path)

        return null
      case 'reload':
        await this.page.reload({ waitUntil: 'domcontentloaded' })
        await this.settle(BOOT_SETTLE_STEPS)

        return null
      case 'click':
        await locate(this.page, step.target).click({ timeout: 10_000 })
        await this.settle()

        return null
      case 'hover':
        await locate(this.page, step.target).hover({ timeout: 10_000 })
        await this.settle()

        return null
      case 'type':
        if (step.target) {
          await locate(this.page, step.target).click({ timeout: 10_000 })
        }

        await this.page.keyboard.type(step.text)
        await this.settle()

        return null
      case 'press':
        if (step.target) {
          await locate(this.page, step.target).focus({ timeout: 10_000 })
        }

        await this.page.keyboard.press(step.key)
        await this.settle()

        return null
      case 'push':
        await this.target.push(
          [this.page, ...[...this.pages.values()].filter(open => open.loaded && open !== this.current).map(open => open.page)],
          step.event
        )
        await this.settle(3)

        return null
      case 'advance': {
        const steps = Math.max(1, Math.round(step.ms / STEP_MS))
        await this.settle(steps)

        return null
      }
      case 'scroll': {
        // Not `hover`: it would scroll the target into view first, which is a scroll of its own.
        const point = await locate(this.page, step.target).evaluate(scrollPoint, undefined, { timeout: 10_000 })
        await this.page.mouse.move(point.x, point.y)
        await this.page.mouse.wheel(0, step.deltaY)
        await this.settle()

        return null
      }
      case 'wait':
        await this.waitRendered(step.until, step.count)

        return null
      case 'open':
        await this.open(step)

        return null
      case 'focus': {
        const open = this.pages.get(step.page)

        if (!open) {
          throw new Error(`no page named ${step.page}`)
        }

        this.current = open
        await open.page.bringToFront()

        return null
      }
      case 'capture': {
        const { transparent, viewport } = this.current
        const png = await this.page.screenshot({
          animations: 'disabled',
          caret: 'hide',
          fullPage: false,
          omitBackground: transparent,
          type: 'png'
        })
        const aria = await this.page.locator('body').ariaSnapshot({ timeout: 10_000 })
        const facts = await pageFacts(this.page)
        const layout = this.options.layout?.(step.name) ? await collectLayout(this.page) : undefined
        this.target.captured?.(this.current.tag, step.name)

        return {
          aria: `${aria.trimEnd()}\n`,
          description: step.description,
          ...(layout ? { layout } : {}),
          name: step.name,
          ...(this.pages.size > 1 ? { pageName: this.current.name } : {}),
          page: facts,
          png,
          route: this.currentRoute(),
          transparent,
          viewport,
          window: (this.current.settings.window ?? 'main') as WindowKind
        }
      }
    }
  }

  errors(): string[] {
    return [...this.pageErrors]
  }

  async close(): Promise<void> {
    await this.context?.close()
  }
}
