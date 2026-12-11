// Runs one scenario against one target in headless Chromium and returns its captures.
//
// Determinism (README: "Determinism"): 1280x800 at deviceScaleFactor 1, en-US, UTC, light color
// scheme, reduced motion, a page clock frozen at CLOCK_START that moves only in fixed steps, a
// seeded Math.random, no CSS animations/transitions/caret, and no network outside the judge server.

import type { Browser, BrowserContext, Locator, Page } from 'playwright-core'

import { collectLayout, type Layout } from './layout'
import { CLOCK_START, type Push, type Scenario, type Settings, type Step, type Target } from './scenario'

export const VIEWPORT = { deviceScaleFactor: 1, height: 800, width: 1280 }

/** One settle: SETTLE_STEPS page-clock steps of STEP_MS each. A fixed amount of page time, so every
 *  run shows the same clock; between steps the real world (network, sockets) gets to catch up. */
const STEP_MS = 100
const SETTLE_STEPS = 15
const BOOT_SETTLE_STEPS = 40
/** Real time given to the page between two clock steps, and the longest wait for in-flight requests. */
const REAL_PAUSE_MS = 40
const REAL_IDLE_CAP_MS = 2000

export interface Capture {
  name: string
  description: string
  route: string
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
  /** URL for the first load of `route` in this scenario's settings. */
  url(route: string, settings: Settings): string
  /** Install init scripts on the context before the first page script runs. */
  prepare(context: BrowserContext, page: Page): Promise<void>
  /** Deliver a backend push to the page. */
  push(page: Page, push: Push): Promise<void>
  /** Requests the target is still answering. */
  inFlight(): number
  close(): Promise<void>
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
  private page!: Page
  private context!: BrowserContext
  private loaded = false
  private readonly pageErrors: string[] = []
  readonly log: string[] = []

  constructor(
    private readonly browser: Browser,
    private readonly scenario: Scenario,
    private readonly target: TargetSession,
    private readonly options: RunOptions = {}
  ) {}

  async start(): Promise<void> {
    const { settings } = this.scenario
    this.context = await this.browser.newContext({
      colorScheme: settings.theme === 'dark' ? 'dark' : 'light',
      deviceScaleFactor: VIEWPORT.deviceScaleFactor,
      locale: 'en-US',
      reducedMotion: 'reduce',
      serviceWorkers: 'block',
      timezoneId: 'UTC',
      viewport: { height: VIEWPORT.height, width: VIEWPORT.width }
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
    this.page = await this.context.newPage()
    this.page.on('pageerror', error => this.pageErrors.push(error.message))
    this.page.on('console', message => {
      if (message.type() === 'error') {
        this.log.push(`console error: ${message.text().split('\n')[0].slice(0, 300)}`)
      }
    })
    await this.page.clock.install({ time: new Date(CLOCK_START) })
    await this.page.clock.pauseAt(new Date(CLOCK_START))
    await this.page.addInitScript(installDeterminism, DETERMINISM_CSS)
    await this.target.prepare(this.context, this.page)
  }

  /** Let the page reach a quiet state, moving the page clock a fixed amount. */
  private async settle(steps = SETTLE_STEPS): Promise<void> {
    for (let index = 0; index < steps; index += 1) {
      const deadline = Date.now() + REAL_IDLE_CAP_MS

      while (this.target.inFlight() > 0 && Date.now() < deadline) {
        await Bun.sleep(10)
      }

      await Bun.sleep(REAL_PAUSE_MS)
      await this.page.clock.runFor(STEP_MS)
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

  private async navigate(path: string): Promise<void> {
    if (!this.loaded) {
      await this.page.goto(this.target.url(path, this.scenario.settings), { waitUntil: 'domcontentloaded' })
      this.loaded = true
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

  async step(step: Step): Promise<Capture | null> {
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
        await this.target.push(this.page, step.event)
        await this.settle(3)

        return null
      case 'advance': {
        const steps = Math.max(1, Math.round(step.ms / STEP_MS))
        await this.settle(steps)

        return null
      }
      case 'capture': {
        const png = await this.page.screenshot({ animations: 'disabled', caret: 'hide', fullPage: false, type: 'png' })
        const aria = await this.page.locator('body').ariaSnapshot({ timeout: 10_000 })
        const facts = await pageFacts(this.page)
        const layout = this.options.layout?.(step.name) ? await collectLayout(this.page) : undefined

        return {
          aria: `${aria.trimEnd()}\n`,
          description: step.description,
          ...(layout ? { layout } : {}),
          name: step.name,
          page: facts,
          png,
          route: this.currentRoute()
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
