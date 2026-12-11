// The `new` target: any renderer build that implements the judge contract (README: "New target").
//
// - The judge serves `<dist>` on 127.0.0.1 and loads `<dist>/judge.html#<route>` (`?win=<kind>` for an
//   auxiliary window kind).
// - Before any page script, `window.__HERMES_JUDGE__ = { scenario, settings, push: null }`, where
//   `scenario` is the resolved Scenario (./scenario.ts) and `settings` is `scenario.settings`.
// - The renderer answers itself from `scenario.seed` and sets `__HERMES_JUDGE__.push` to a function
//   at boot. The judge waits for it, then delivers each backend push with
//   `page.evaluate(ev => window.__HERMES_JUDGE__.push(ev), ev)`; a returned promise is awaited.
// - The same determinism applies as for main (runner.ts).

import type { BrowserContext, Page } from 'playwright-core'

import type { PageTag, TargetSession } from '../runner'
import type { Push, Scenario, Settings } from '../scenario'
import { startServer } from '../server'

const PUSH_READY_TIMEOUT_MS = 10_000

interface JudgeGlobal {
  __HERMES_JUDGE__?: { push: ((event: Push) => unknown) | null; scenario: Scenario; settings: Settings }
}

function installJudgeGlobal(payload: { scenario: Scenario; settings: Settings }): void {
  ;(window as unknown as JudgeGlobal).__HERMES_JUDGE__ = { push: null, scenario: payload.scenario, settings: payload.settings }
}

export async function newTarget(dist: string, scenario: Scenario): Promise<TargetSession> {
  const server = startServer({ backend: null, dist })

  return {
    close: async () => server.stop(),
    inFlight: () => server.inFlight(),
    origin: server.origin,
    async prepare(_context: BrowserContext, page: Page, settings: Settings, _tag: PageTag) {
      await page.addInitScript(installJudgeGlobal, { scenario, settings })
    },
    // Each page runs its own fake backend from the same seed, so every open page hears the push, as
    // every window following a session hears main's gateway. The current page must take it.
    async push(pages: Page[], push: Push) {
      const [page, ...others] = pages

      const deadline = Date.now() + PUSH_READY_TIMEOUT_MS

      while (!(await page.evaluate(() => typeof (window as unknown as JudgeGlobal).__HERMES_JUDGE__?.push === 'function'))) {
        if (Date.now() > deadline) {
          throw new Error('the renderer never set window.__HERMES_JUDGE__.push')
        }

        await Bun.sleep(25)
      }

      await page.evaluate(event => (window as unknown as JudgeGlobal).__HERMES_JUDGE__!.push!(event), push)

      for (const other of others) {
        await other.evaluate(event => (window as unknown as JudgeGlobal).__HERMES_JUDGE__?.push?.(event), push)
      }
    },
    url(route: string, settings: Settings) {
      const query = settings.window && settings.window !== 'main' ? `?win=${settings.window}` : ''

      return `${server.origin}/judge.html${query}#${route}`
    }
  }
}
