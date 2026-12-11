// The `main` target: main's renderer build with the fake preload bridge and the fake backend.

import type { BrowserContext, Page } from 'playwright-core'

import type { PageTag, TargetSession } from '../runner'
import type { Push, Scenario, Settings } from '../scenario'
import { startServer } from '../server'
import { type Backdrop, MainBackend } from './backend'
import { installFakeBridge } from './bridge'
import { type CapturePicks, installDrawRecorder, siteTable } from './draws'

const BACKDROP = new URL('./backdrop.json', import.meta.url)

/** Shared UI preferences a scenario's settings imply (machine store keys, see main's ui-preferences/keys.ts). */
function preferencesFor(settings: Settings): Record<string, string> {
  // A returning user has settled every one-time discovery surface; a first run has settled none.
  const guidance = settings.firstRun
    ? {}
    : {
        checkIn: 'dismissed',
        developerViewOffer: 'declined',
        firstTimeSplash: 'seen',
        renameSplash: 'seen',
        usageStatsOffer: 'cleared'
      }

  return {
    'hermes-desktop-mode-v1': settings.theme,
    'hermes.desktop.guidance.v1': JSON.stringify(guidance),
    ...(settings.shell === 'classic' ? { 'hermes.desktop.agentShell.v1': 'false' } : {})
  }
}

export interface MainTargetSession extends TargetSession {
  backend: MainBackend
  bridgeLog: Map<string, number>
  rpcLog: string[]
  /** Per capture, the values behind main's named random picks on screen, when recorded (./draws.ts). */
  picks: CapturePicks
}

export async function mainTarget(
  dist: string,
  scenario: Scenario,
  options: { recordDraws?: boolean } = {}
): Promise<MainTargetSession> {
  const backdrop = (await Bun.file(BACKDROP).json()) as Backdrop
  const backend = new MainBackend(scenario, backdrop)
  const server = startServer({ backend, dist, prefs: preferencesFor(scenario.settings) })
  const bridgeLog = new Map<string, number>()
  const spans = options.recordDraws ? siteTable(dist) : null
  const picks: CapturePicks = {}
  /** Per page: each named site's latest draw. */
  const latest = new Map<string, Record<string, number>>()

  return {
    backend,
    bridgeLog,
    captured(tag: PageTag, capture: string) {
      if (spans && Object.keys(latest.get(tag) ?? {}).length) {
        picks[capture] = { ...latest.get(tag) }
      }
    },
    picks,
    close: async () => server.stop(),
    inFlight: () => server.inFlight(),
    origin: server.origin,
    async prepare(_context: BrowserContext, page: Page, _settings: Settings, tag: PageTag) {
      await page.exposeBinding('__judgeBridgeLog', (_source, kind: string, path: string) => {
        const key = `${kind} ${path}`
        bridgeLog.set(key, (bridgeLog.get(key) ?? 0) + 1)
      })

      if (spans) {
        await page.exposeBinding('__judgeDraw', (_source, site: string, value: number) => {
          latest.set(tag, { ...latest.get(tag), [site]: value })
        })
        await page.addInitScript(installDrawRecorder, spans)
      }
      await page.addInitScript(installFakeBridge, {
        defaultProjectDir: scenario.seed.cwd,
        files: scenario.seed.files ?? {},
        recentSessions: [...scenario.seed.sessions]
          .filter(session => !session.archived)
          .sort((a, b) => Date.parse(b.updatedAt) - Date.parse(a.updatedAt))
          .slice(0, 8)
          .map(session => ({ id: session.id, title: session.title })),
        localStorage: {},
        origin: server.origin,
        page: tag,
        profile: scenario.seed.profiles[0]?.name ?? 'default',
        version: '0.0.0-judge'
      })
    },
    async push(_pages: Page[], push: Push) {
      const frames = backend.framesFor(push)
      const session = 'session' in push && push.session ? push.session : backend.currentStoredSession()
      server.push(frames, session)
    },
    rpcLog: server.rpcLog,
    url(route: string, settings: Settings) {
      const query = settings.window && settings.window !== 'main' ? `?win=${settings.window}` : ''

      return `${server.origin}/index.html${query}#${route}`
    }
  }
}
